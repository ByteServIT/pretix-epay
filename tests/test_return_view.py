import pytest
from pretix.base.models import OrderPayment

from .helpers import reload

pytestmark = pytest.mark.django_db


def _url(order, payment, hash_):
    return f"/dummy/dummy/epay/return/{order.code}/{payment.pk}/{hash_}/"


def test_valid_hash_redirects_to_order_page(client, order, payment):
    resp = client.get(_url(order, payment, order.tagged_secret("plugins:pretix_epay")))

    assert resp.status_code == 302
    assert resp["Location"].endswith(f"/dummy/dummy/order/{order.code}/{order.secret}/")
    # Der Ruecksprung darf NIE eine Zahlung bestaetigen -- das macht nur
    # der Webhook.
    assert reload(payment).state == OrderPayment.PAYMENT_STATE_CREATED


def test_invalid_hash_is_rejected(client, order, payment):
    assert client.get(_url(order, payment, "invalid")).status_code == 403


def test_hash_of_other_order_is_rejected(client, event, order, payment):
    other = order.__class__.objects.create(
        code="OTHER",
        event=event,
        email="other@example.org",
        status=order.status,
        datetime=order.datetime,
        expires=order.expires,
        total=order.total,
        sales_channel=order.sales_channel,
    )
    hash_ = other.tagged_secret("plugins:pretix_epay")
    assert client.get(_url(order, payment, hash_)).status_code == 403


def test_unknown_order_returns_404(client, order, payment):
    order.code = "NOPE1"
    assert client.get(_url(order, payment, "whatever")).status_code == 404


def test_disabled_plugin_hides_return_url(client, event, order, payment):
    event.plugins = ""
    event.save()
    hash_ = order.tagged_secret("plugins:pretix_epay")
    assert client.get(_url(order, payment, hash_)).status_code == 404
