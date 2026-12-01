import pytest
from django.utils import translation

import pretix_epay
from pretix_epay.apps import PluginApp
from pretix_epay.payment import EpayProvider

pytestmark = pytest.mark.django_db


def test_version_is_single_sourced():
    assert PluginApp.PretixPluginMeta.version == pretix_epay.__version__


def test_provider_is_registered_for_event(event):
    providers = event.get_payment_providers()
    assert isinstance(providers["epay"], EpayProvider)


def test_provider_not_registered_when_plugin_disabled(event):
    event.plugins = ""
    event.save()
    assert "epay" not in event.get_payment_providers()


def test_provider_names_behave_like_strings(event):
    # Regression: pretix sortiert Provider per verbose_name und ruft
    # .startswith() auf PretixPluginMeta.name auf. LazyI18nString hat beides
    # schon einmal kaputt gemacht (siehe Kommentar in apps.py).
    sorted(event.get_payment_providers().values(), key=lambda p: p.verbose_name)
    assert not PluginApp.PretixPluginMeta.name.startswith(".")


def test_german_translation_is_active():
    with translation.override("de"):
        assert str(EpayProvider.public_name) != "Card payment, Apple Pay, Google Pay (via epay.eu)"
