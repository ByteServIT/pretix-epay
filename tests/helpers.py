from django_scopes import scopes_disabled
from pretix.base.models import OrderPayment


def reload(obj):
    """refresh_from_db() ausserhalb eines Organizer-Scopes."""
    with scopes_disabled():
        obj.refresh_from_db()
    return obj


def set_payment_state(payment, state):
    """Setzt den Zustand direkt in der DB, ohne pretix-Logik auszuloesen."""
    with scopes_disabled():
        OrderPayment.objects.filter(pk=payment.pk).update(state=state)
