from django.utils.translation import gettext_lazy

try:
    from pretix.base.plugins import PluginConfig
except ImportError:
    raise RuntimeError("Please use pretix 2024.1 or above to run this plugin!")

__version__ = "0.1.0"


class PluginApp(PluginConfig):
    default = True
    name = "pretix_epay"
    verbose_name = "epay.eu"

    class PretixPluginMeta:
        # WICHTIG: PretixPluginMeta.name MUSS sich wie ein normaler String
        # verhalten (pretix ruft intern direkt p.name.startswith('.') auf,
        # z.B. in control/views/event.py). gettext_lazy()-Proxys
        # implementieren alle str-Methoden (startswith, Vergleichsoperatoren
        # fuer sorted() etc.) transparent -- LazyI18nString aus
        # django-i18nfield dagegen NICHT. Das hat uns bereits zweimal einen
        # kaputten Adminbereich beschert (AttributeError bei .startswith(),
        # TypeError beim Sortieren der Payment-Provider). Deshalb nutzt
        # dieses Plugin durchgaengig gettext_lazy + eine mitgelieferte,
        # fertig kompilierte locale/de/LC_MESSAGES/django.mo statt
        # LazyI18nString.
        name = gettext_lazy("epay.eu (card payment, Apple Pay, Google Pay)")
        author = "ByteServ"
        description = gettext_lazy(
            "epay.eu payment provider for pretix: Accepts card "
            "payments, Apple Pay, and Google Pay via the epay.eu "
            "Checkout page. Payments are confirmed automatically via "
            "webhook, and refunds can be triggered directly from the "
            "pretix backend without needing the epay.eu portal."
        )
        visible = True
        version = __version__
        category = "PAYMENT"
        compatibility = "pretix>=2024.1.0"

    def ready(self):
        from . import signals  # NOQA
