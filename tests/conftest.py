import inspect
from datetime import timedelta
from decimal import Decimal

import pytest
import responses
from django.utils import translation
from django.utils.timezone import now
from django_scopes import scopes_disabled
from pretix.base.models import Event, Order, OrderPayment, Organizer

from pretix_epay.payment import EpayProvider

WEBHOOK_TOKEN = "Bearer test-webhook-secret-0123456789"


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    # Wie in pretix' eigener Test-Suite: Fixtures (ausser yield-Fixtures)
    # laufen ohne django-scopes, damit nicht jede Fixture einen
    # scopes_disabled()-Block braucht. Die Tests selbst laufen dagegen MIT
    # aktiven Scopes -- so faellt z.B. ein fehlendes @scopes_disabled() am
    # Webhook sofort auf.
    if inspect.isgeneratorfunction(fixturedef.func):
        yield
    else:
        with scopes_disabled():
            yield


@pytest.fixture(autouse=True)
def reset_locale():
    translation.activate("en")


@pytest.fixture
def organizer():
    return Organizer.objects.create(name="Dummy", slug="dummy")


@pytest.fixture
def event(organizer):
    event = Event.objects.create(
        organizer=organizer,
        name="Dummy",
        slug="dummy",
        currency="EUR",
        date_from=now() + timedelta(days=30),
        live=True,
        plugins="pretix_epay",
    )
    event.settings.set("payment_epay__enabled", True)
    event.settings.set("payment_epay_pos_id", "pos-123")
    event.settings.set("payment_epay_api_key", "api-key-xyz")
    return event


def _web_sales_channel(organizer):
    # Ab pretix 2024.x ist der Verkaufskanal ein eigenes Modell, in
    # aelteren Versionen ein einfacher String.
    if hasattr(organizer, "sales_channels"):
        return organizer.sales_channels.get(identifier="web")
    return "web"


@pytest.fixture
def order(event):
    return Order.objects.create(
        code="FOOBAR",
        event=event,
        email="buyer@example.org",
        status=Order.STATUS_PENDING,
        datetime=now(),
        expires=now() + timedelta(days=10),
        total=Decimal("23.00"),
        sales_channel=_web_sales_channel(event.organizer),
    )


@pytest.fixture
def payment(order):
    return order.payments.create(
        provider="epay",
        amount=order.total,
        state=OrderPayment.PAYMENT_STATE_CREATED,
    )


@pytest.fixture
def provider(event):
    return EpayProvider(event)


@pytest.fixture
def webhook_token(monkeypatch):
    monkeypatch.setenv("EPAY_WEBHOOK_TOKEN", WEBHOOK_TOKEN)
    return WEBHOOK_TOKEN


@pytest.fixture
def mocked_responses():
    # Jeder registrierte Request MUSS auch aufgerufen werden, und jeder
    # nicht registrierte Request schlaegt fehl -- es geht garantiert kein
    # echter HTTP-Call an epay.eu raus.
    with responses.RequestsMock() as rsps:
        yield rsps
