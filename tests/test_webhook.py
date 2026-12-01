import json
import logging
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils.timezone import now
from django_scopes import scopes_disabled
from pretix.base.models import Order, OrderPayment

from .helpers import reload, set_payment_state

URL = "/_epay/webhook/"

pytestmark = pytest.mark.django_db


def _payload(payment, state="COMPLETED", transaction_id="txn-1", session_id="sess-1"):
    return {
        "session": {"id": session_id, "reference": str(payment.pk), "state": state},
        "transaction": {"id": transaction_id} if transaction_id else None,
    }


def _post(client, data, token):
    body = data if isinstance(data, str) else json.dumps(data)
    headers = {"HTTP_AUTHORIZATION": token} if token is not None else {}
    return client.post(URL, body, content_type="application/json", **headers)


# --- Authentifizierung -----------------------------------------------------


def test_get_not_allowed(client, webhook_token):
    assert client.get(URL).status_code == 405


def test_rejected_without_configured_token(client, monkeypatch, payment):
    monkeypatch.delenv("EPAY_WEBHOOK_TOKEN", raising=False)
    # Auch ein leerer Header darf nicht gegen ein leeres Secret "passen".
    assert _post(client, _payload(payment), "").status_code == 403
    assert reload(payment).state == OrderPayment.PAYMENT_STATE_CREATED


def test_rejected_without_header(client, webhook_token, payment):
    assert _post(client, _payload(payment), None).status_code == 403


def test_rejected_with_wrong_token(client, webhook_token, payment):
    assert _post(client, _payload(payment), "Bearer wrong").status_code == 403
    assert reload(payment).state == OrderPayment.PAYMENT_STATE_CREATED


def test_token_must_include_scheme(client, webhook_token, payment):
    # Der komplette Header-Wert inkl. Schema ist das Secret (laut epay-Doku).
    bare = webhook_token.removeprefix("Bearer ")
    assert _post(client, _payload(payment), bare).status_code == 403


def test_secret_is_not_logged(client, webhook_token, payment, caplog):
    with caplog.at_level(logging.WARNING, logger="pretix_epay"):
        _post(client, _payload(payment), "Bearer wrong-but-long-enough")
    assert caplog.records
    assert webhook_token not in caplog.text
    assert "wrong-but-long-enough" not in caplog.text


# --- Payload-Validierung ---------------------------------------------------


@pytest.mark.parametrize("body", ["not json", "[1, 2]", '"string"', '{"session": "nope"}'])
def test_invalid_payload(client, webhook_token, body):
    assert _post(client, body, webhook_token).status_code == 400


def test_missing_reference(client, webhook_token):
    resp = _post(client, {"session": {"state": "COMPLETED"}}, webhook_token)
    assert resp.status_code == 400


@pytest.mark.parametrize("reference", ["999999", "not-a-number"])
def test_unknown_reference_requests_retry(client, webhook_token, reference):
    payload = {"session": {"reference": reference, "state": "COMPLETED"}}
    # Non-2xx, damit epay.eu erneut zustellt.
    assert _post(client, payload, webhook_token).status_code == 500


def test_reference_of_other_provider_is_ignored(client, webhook_token, order):
    with scopes_disabled():
        other = order.payments.create(
            provider="banktransfer",
            amount=order.total,
            state=OrderPayment.PAYMENT_STATE_CREATED,
        )
    assert _post(client, _payload(other), webhook_token).status_code == 500
    assert reload(other).state == OrderPayment.PAYMENT_STATE_CREATED


# --- Zustandsuebergaenge ---------------------------------------------------


def test_completed_confirms_payment_and_marks_order_paid(client, webhook_token, payment):
    resp = _post(client, _payload(payment, transaction_id="txn-42"), webhook_token)

    assert resp.status_code == 200
    payment = reload(payment)
    assert payment.state == OrderPayment.PAYMENT_STATE_CONFIRMED
    assert payment.info_data["transaction_id"] == "txn-42"
    assert payment.info_data["session_id"] == "sess-1"
    assert payment.info_data["state"] == "COMPLETED"
    assert reload(payment.order).status == Order.STATUS_PAID


def test_completed_twice_is_idempotent(client, webhook_token, payment):
    assert _post(client, _payload(payment), webhook_token).status_code == 200
    assert _post(client, _payload(payment), webhook_token).status_code == 200
    with scopes_disabled():
        assert (
            payment.order.all_logentries()
            .filter(action_type="pretix.event.order.payment.confirmed")
            .count()
            == 1
        )


def test_completed_does_not_resurrect_refunded_payment(client, webhook_token, payment):
    set_payment_state(payment, OrderPayment.PAYMENT_STATE_REFUNDED)
    assert _post(client, _payload(payment), webhook_token).status_code == 200
    assert reload(payment).state == OrderPayment.PAYMENT_STATE_REFUNDED


def test_completed_with_quota_exceeded_still_acknowledged(client, webhook_token, event, payment):
    # Abgelaufene Bestellung + ausverkauftes Kontingent: pretix bestaetigt
    # die Zahlung, kann die Bestellung aber nicht auf "bezahlt" setzen. Das
    # loest ein Retry von epay.eu nicht, also 200.
    with scopes_disabled():
        item = event.items.create(name="Ticket", default_price=Decimal("23.00"))
        quota = event.quotas.create(name="Sold out", size=0)
        quota.items.add(item)
        order = payment.order
        order.positions.create(item=item, price=Decimal("23.00"), positionid=1)
        order.status = Order.STATUS_EXPIRED
        order.expires = now() - timedelta(days=1)
        order.save()

    resp = _post(client, _payload(payment), webhook_token)

    assert resp.status_code == 200
    assert reload(payment).state == OrderPayment.PAYMENT_STATE_CONFIRMED
    assert reload(order).status == Order.STATUS_EXPIRED


def test_unexpected_confirm_error_is_not_swallowed(client, webhook_token, payment, monkeypatch):
    # Alles ausser Quota-Problemen soll zu einem 500 fuehren, damit epay.eu
    # erneut zustellt, statt dass die Zahlung still verloren geht.
    def boom(self, *args, **kwargs):
        raise RuntimeError("database on fire")

    monkeypatch.setattr(OrderPayment, "confirm", boom)
    with pytest.raises(RuntimeError):
        _post(client, _payload(payment), webhook_token)


@pytest.mark.parametrize(
    "initial_state",
    [OrderPayment.PAYMENT_STATE_CREATED, OrderPayment.PAYMENT_STATE_PENDING],
)
def test_expired_fails_open_payment(client, webhook_token, payment, initial_state):
    set_payment_state(payment, initial_state)

    resp = _post(client, _payload(payment, state="EXPIRED", transaction_id=None), webhook_token)

    assert resp.status_code == 200
    payment = reload(payment)
    assert payment.state == OrderPayment.PAYMENT_STATE_FAILED
    assert payment.info_data["epay_state"] == "EXPIRED"
    assert payment.info_data["session_id"] == "sess-1"


def test_expired_does_not_touch_confirmed_payment(client, webhook_token, payment):
    set_payment_state(payment, OrderPayment.PAYMENT_STATE_CONFIRMED)
    resp = _post(client, _payload(payment, state="EXPIRED"), webhook_token)
    assert resp.status_code == 200
    assert reload(payment).state == OrderPayment.PAYMENT_STATE_CONFIRMED


@pytest.mark.parametrize("state", ["PENDING", "PROCESSING"])
def test_intermediate_states_only_record_info(client, webhook_token, payment, state):
    resp = _post(client, _payload(payment, state=state, transaction_id=None), webhook_token)

    assert resp.status_code == 200
    payment = reload(payment)
    assert payment.state == OrderPayment.PAYMENT_STATE_CREATED
    assert payment.info_data["state"] == state
    assert "transaction_id" not in payment.info_data


def test_transaction_id_is_kept_when_later_webhook_lacks_it(client, webhook_token, payment):
    _post(client, _payload(payment, state="PROCESSING", transaction_id="txn-7"), webhook_token)
    _post(client, _payload(payment, state="COMPLETED", transaction_id=None), webhook_token)
    assert reload(payment).info_data["transaction_id"] == "txn-7"
