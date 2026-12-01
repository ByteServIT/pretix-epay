import json
import re
from decimal import Decimal

import pytest
import responses
from django_scopes import scope
from pretix.base.models import OrderRefund
from pretix.base.payment import PaymentException

from pretix_epay.payment import API_BASE

from .helpers import reload

pytestmark = pytest.mark.django_db

SESSION_URL = f"{API_BASE}/cit"


def _session_response(**overrides):
    data = {
        "paymentWindowUrl": "https://payments.epay.eu/window/abc",
        "session": {"id": "sess-abc"},
    }
    data.update(overrides)
    return data


# --- Einstellungen & Darstellung -------------------------------------------


def test_settings_form_has_credentials(provider):
    with scope(organizer=provider.event.organizer):
        fields = provider.settings_form_fields
    assert fields["pos_id"].required
    assert fields["api_key"].required
    # Die Basisfelder von pretix (aktiviert, Gebuehren, ...) bleiben erhalten.
    assert "_enabled" in fields


def test_payment_control_render_escapes_webhook_data(provider, payment):
    payment.info_data = {"session_id": "<script>alert(1)</script>", "state": "<b>x</b>"}
    html = provider.payment_control_render(None, payment)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "&lt;b&gt;" in html


def test_matching_id_is_session_id(provider, payment):
    payment.info_data = {"session_id": "sess-abc"}
    assert provider.matching_id(payment) == "sess-abc"


@pytest.mark.parametrize(
    "currency,amount,expected",
    [
        ("EUR", Decimal("23.00"), 2300),
        ("EUR", Decimal("0.10"), 10),
        ("DKK", Decimal("1234.56"), 123456),
        ("JPY", Decimal("2300"), 2300),
        ("KRW", Decimal("15000"), 15000),
    ],
)
def test_amount_to_minor_units(provider, currency, amount, expected):
    provider.event.currency = currency
    assert provider._amount_to_minor_units(amount) == expected


# --- Zahlungsstart ---------------------------------------------------------


def test_execute_payment_creates_session(provider, payment, mocked_responses, rf):
    mocked_responses.post(SESSION_URL, json=_session_response())

    with scope(organizer=provider.event.organizer):
        url = provider.execute_payment(rf.get("/"), payment)

    assert url == "https://payments.epay.eu/window/abc"
    assert reload(payment).info_data == {"session_id": "sess-abc", "state": "CREATED"}

    request = mocked_responses.calls[0].request
    assert request.headers["Authorization"] == "Bearer api-key-xyz"
    assert request.headers["Idempotency-Key"] == str(payment.pk)

    body = json.loads(request.body)
    assert body["pointOfSaleId"] == "pos-123"
    assert body["amount"] == 2300
    assert body["currency"] == "EUR"
    assert body["reference"] == str(payment.pk)
    assert body["notificationUrl"].endswith("/_epay/webhook/")
    assert body["successUrl"] == body["failureUrl"]
    secret = payment.order.tagged_secret("plugins:pretix_epay")
    assert body["successUrl"].endswith(f"/dummy/dummy/epay/return/FOOBAR/{payment.pk}/{secret}/")


def test_reference_matches_epay_format(provider, payment):
    # epay.eu: ^[a-zA-Z0-9\-]{1,36}$
    assert re.fullmatch(r"[a-zA-Z0-9\-]{1,36}", provider._global_reference(payment))


@pytest.mark.parametrize(
    "mock_kwargs",
    [
        {"status": 422, "json": {"error": "invalid pointOfSaleId"}},
        {"status": 500, "body": "oops"},
        {"body": responses.ConnectionError("no route to host")},
        {"status": 200, "body": "not json"},
    ],
    ids=["client-error", "server-error", "connection-error", "invalid-json"],
)
def test_execute_payment_api_errors(provider, payment, mocked_responses, rf, mock_kwargs):
    mocked_responses.post(SESSION_URL, **mock_kwargs)

    with scope(organizer=provider.event.organizer), pytest.raises(PaymentException):
        provider.execute_payment(rf.get("/"), payment)

    assert not reload(payment).info_data


@pytest.mark.parametrize(
    "data",
    [
        {"session": {"id": "sess-abc"}},
        {"paymentWindowUrl": "https://x", "session": None},
        {"paymentWindowUrl": "https://x", "id": "top-level-id"},
    ],
    ids=["no-window-url", "null-session", "id-not-nested"],
)
def test_execute_payment_unexpected_response(provider, payment, mocked_responses, rf, data):
    mocked_responses.post(SESSION_URL, json=data)

    with scope(organizer=provider.event.organizer), pytest.raises(PaymentException):
        provider.execute_payment(rf.get("/"), payment)


def test_execute_payment_error_log_contains_response_body(
    provider, payment, mocked_responses, rf, caplog
):
    mocked_responses.post(SESSION_URL, status=422, json={"error": "amount too small"})

    with scope(organizer=provider.event.organizer), pytest.raises(PaymentException):
        provider.execute_payment(rf.get("/"), payment)

    assert "amount too small" in caplog.text
    assert "api-key-xyz" not in caplog.text


# --- Refunds ---------------------------------------------------------------


@pytest.fixture
def refund(payment):
    payment.info_data = {"session_id": "sess-abc", "transaction_id": "txn-42"}
    payment.save(update_fields=["info"])
    return payment.order.refunds.create(
        payment=payment,
        provider="epay",
        source=OrderRefund.REFUND_SOURCE_ADMIN,
        state=OrderRefund.REFUND_STATE_CREATED,
        amount=Decimal("10.50"),
    )


REFUND_URL = f"{API_BASE}/transactions/txn-42/refund"


def test_refund_supported(provider, payment):
    assert provider.payment_refund_supported(payment)
    assert provider.payment_partial_refund_supported(payment)


def test_execute_refund(provider, refund, mocked_responses):
    mocked_responses.post(REFUND_URL, json={"id": "refund-1", "state": "SUCCESS"})

    with scope(organizer=provider.event.organizer):
        provider.execute_refund(refund)

    refund = reload(refund)
    assert refund.state == OrderRefund.REFUND_STATE_DONE
    assert refund.info_data == {"id": "refund-1", "state": "SUCCESS"}

    request = mocked_responses.calls[0].request
    assert json.loads(request.body) == {"amount": 1050}
    assert request.headers["Authorization"] == "Bearer api-key-xyz"
    assert request.headers["Idempotency-Key"] == str(refund.pk)


@pytest.mark.parametrize("body", ["", "OK"], ids=["empty", "plain-text"])
def test_execute_refund_non_json_response_still_completes(provider, refund, mocked_responses, body):
    # epay.eu hat den Refund akzeptiert -- pretix muss ihn als erledigt
    # markieren, auch wenn die Antwort kein JSON ist.
    mocked_responses.post(REFUND_URL, body=body)

    with scope(organizer=provider.event.organizer):
        provider.execute_refund(refund)

    refund = reload(refund)
    assert refund.state == OrderRefund.REFUND_STATE_DONE
    assert refund.info_data == {"response": body}


def test_execute_refund_api_error(provider, refund, mocked_responses):
    mocked_responses.post(REFUND_URL, status=400, json={"error": "already refunded"})

    with scope(organizer=provider.event.organizer), pytest.raises(PaymentException):
        provider.execute_refund(refund)

    assert reload(refund).state == OrderRefund.REFUND_STATE_CREATED


def test_execute_refund_without_transaction_id(provider, refund, mocked_responses):
    payment = refund.payment
    payment.info_data = {"session_id": "sess-abc"}
    payment.save(update_fields=["info"])

    with scope(organizer=provider.event.organizer), pytest.raises(PaymentException):
        provider.execute_refund(refund)

    # mocked_responses ohne registrierte URLs: es darf kein Request rausgehen.
    assert len(mocked_responses.calls) == 0
