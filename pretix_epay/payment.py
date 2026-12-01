import logging
from collections import OrderedDict
from decimal import Decimal

import requests
from django import forms
from django.conf import settings
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from pretix.base.forms import SecretKeySettingsField
from pretix.base.models import OrderPayment, OrderRefund
from pretix.base.payment import BasePaymentProvider, PaymentException

try:
    # Neuere pretix-Versionen haben die beiden build_absolute_uri()-Varianten
    # umbenannt und markieren die alten Namen als deprecated.
    from pretix.helpers.urls import mainreverse_absolute
    from pretix.multidomain.urlreverse import eventreverse_absolute
except ImportError:  # pretix < 2025
    from pretix.helpers.urls import build_absolute_uri as mainreverse_absolute
    from pretix.multidomain.urlreverse import build_absolute_uri as eventreverse_absolute

logger = logging.getLogger("pretix_epay")

API_BASE = "https://payments.epay.eu/public/api/v1"


def _error_response_text(exc: requests.RequestException) -> str:
    # Ohne Antwort (Timeout, DNS, ...) gibt es keinen Body zum Loggen.
    response = getattr(exc, "response", None)
    return response.text if response is not None else "(keine Antwort erhalten)"


class EpayProvider(BasePaymentProvider):
    identifier = "epay"
    # verbose_name: nur im Backend/Adminbereich sichtbar (Plugin-Liste,
    # Auswahl in den Zahlungseinstellungen).
    #
    # WICHTIG: verbose_name/public_name MUESSEN sich wie normale Strings
    # verhalten -- pretix sortiert Payment-Provider intern per
    # sorted(..., key=lambda s: s.verbose_name), was Vergleichsoperatoren
    # (<, >) auf dem Wert braucht. gettext_lazy()-Proxys unterstuetzen das
    # transparent (wie ein echter String), LazyI18nString aus
    # django-i18nfield dagegen NICHT -- das fuehrt zu
    # "TypeError: '<' not supported between instances of 'str' and
    # 'LazyI18nString'". Deshalb hier bewusst gettext_lazy + eine
    # mitgelieferte, fertig kompilierte locale/de/LC_MESSAGES/django.mo
    # statt LazyI18nString.
    verbose_name = _("epay.eu (card payment, Apple Pay, Google Pay)")
    # public_name: das ist der Name, den Kaeufer im Checkout tatsaechlich
    # sehen -- deshalb hier bewusst die konkreten Zahlarten nennen statt
    # nur "epay.eu", das kennt kaum ein Endkunde.
    public_name = _("Card payment, Apple Pay, Google Pay (via epay.eu)")
    execute_payment_needs_user = True

    @property
    def settings_form_fields(self):
        return OrderedDict(
            list(super().settings_form_fields.items())
            + [
                (
                    "pos_id",
                    forms.CharField(
                        label=_("Point of Sale ID"),
                        required=True,
                        help_text=_(
                            "You can find this in your epay.eu backoffice under "
                            "Settings > Points of Sale."
                        ),
                    ),
                ),
                (
                    "api_key",
                    SecretKeySettingsField(
                        label=_("API key"),
                        required=True,
                    ),
                ),
            ]
        )

    def is_implicit(self, request) -> bool:
        return False

    def payment_form_render(self, request, total, order=None) -> str:
        return _(
            "After placing your order, you will be redirected securely "
            "to epay.eu to complete your payment via card, Apple Pay, "
            "or Google Pay."
        )

    def checkout_confirm_render(self, request, order=None, info_data=None) -> str:
        return _(
            "You will be redirected to epay.eu to complete your "
            "payment after confirming your order."
        )

    def payment_is_valid_session(self, request) -> bool:
        # BasePaymentProvider.payment_is_valid_session ist in der
        # Basisklasse abstrakt (raise NotImplementedError) und MUSS
        # ueberschrieben werden, auch wenn kein eigenes Formular waehrend
        # des Checkouts abgefragt wird. Da wir keine Nutzereingaben vor der
        # Weiterleitung zu epay.eu benoetigen, ist die Session immer gueltig.
        return True

    def _amount_to_minor_units(self, amount: Decimal) -> int:
        # epay.eu erwartet Betraege in der kleinsten Waehrungseinheit. Die
        # Anzahl der Nachkommastellen (z.B. 0 fuer JPY, sonst 2) kennt pretix
        # bereits -- genauso rechnet pretix' eigenes Stripe-Plugin.
        # Achtung: pretix fuehrt keine Waehrungen mit 3 Nachkommastellen
        # (BHD, KWD, ...) und behandelt sie wie 2 -- siehe README,
        # "Known limitations".
        places = settings.CURRENCY_PLACES.get(self.event.currency, 2)
        return int((amount * 10**places).to_integral_value())

    def _global_reference(self, payment: OrderPayment) -> str:
        # epay.eu validiert "reference" gegen die Regex ^[a-zA-Z0-9\-]{1,36}$
        # (Unterstriche, Doppelpunkte etc. sind NICHT erlaubt, siehe
        # Fehlermeldung "[regex]: Must be a string matching regex...").
        # payment.pk ist Djangos automatischer, instanzweit eindeutiger
        # Primary Key (nicht zu verwechseln mit payment.local_id, das nur
        # pro Order zaehlt) -- eine reine Ganzzahl, die diese Regex trivial
        # erfuellt und uns trotzdem erlaubt, im globalen Webhook (siehe
        # urls.py) ohne Event-Kontext direkt auf die Payment zuzugreifen.
        return str(payment.pk)

    def execute_payment(self, request, payment: OrderPayment) -> str:
        event = self.event
        return_kwargs = {
            "order": payment.order.code,
            "payment": payment.pk,
            "hash": payment.order.tagged_secret("plugins:pretix_epay"),
        }

        body = {
            "pointOfSaleId": self.settings.get("pos_id"),
            "amount": self._amount_to_minor_units(payment.amount),
            "currency": event.currency,
            "reference": self._global_reference(payment),
            "successUrl": eventreverse_absolute(
                event, "plugins:pretix_epay:return", kwargs=return_kwargs
            ),
            "failureUrl": eventreverse_absolute(
                event, "plugins:pretix_epay:return", kwargs=return_kwargs
            ),
            # Globale, event-unabhaengige URL -- ein einziger Webhook fuer
            # die gesamte Instanz, muss bei epay.eu nur EINMAL angelegt
            # werden, nicht pro Event.
            "notificationUrl": mainreverse_absolute("plugins:pretix_epay:webhook"),
        }

        try:
            resp = requests.post(
                f"{API_BASE}/cit",
                json=body,
                headers={
                    "Authorization": f"Bearer {self.settings.get('api_key')}",
                    "Idempotency-Key": self._global_reference(payment),
                },
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as e:
            # Bei HTTP-Fehlern (4xx/5xx) enthaelt die Antwort von epay.eu
            # meist ein JSON mit genauem Grund (z.B. welches Feld ungueltig
            # war). Das loggen wir mit, sonst sieht man in den Logs nur
            # "422 Client Error" ohne jeden Hinweis auf die Ursache.
            body_text = _error_response_text(e)
            logger.exception(
                "epay.eu: could not create payment session. Sent body: %r. Response body: %s",
                body,
                body_text,
            )
            raise PaymentException(
                _("We could not reach epay.eu to start your payment. Please try again in a moment.")
            ) from e

        # Laut ePay-Doku (docs.epay.eu/js) liegt die Session-ID verschachtelt
        # unter "session.id", NICHT auf oberster Ebene als "id" oder
        # "sessionId". Beispiel-Response:
        # {"paymentWindowUrl": "...", "session": {"id": "...", ...}, ...}
        session_id = (data.get("session") or {}).get("id")
        if not session_id or "paymentWindowUrl" not in data:
            logger.error("epay.eu: unexpected response %r", data)
            raise PaymentException(_("epay.eu returned an unexpected response. Please try again."))

        payment.info_data = {"session_id": session_id, "state": "CREATED"}
        payment.save(update_fields=["info"])

        return data["paymentWindowUrl"]

    def payment_pending_render(self, request, payment: OrderPayment) -> str:
        return _("We are waiting for confirmation from epay.eu. This can take a few moments.")

    def payment_control_render(self, request, payment: OrderPayment) -> str:
        info = payment.info_data or {}
        # format_html escaped alle Werte -- session_id und state stammen aus
        # dem Webhook-Payload und duerfen nicht ungeprueft als HTML im
        # Backend landen.
        return format_html(
            "<dl class='dl-horizontal'><dt>{}</dt><dd>{}</dd><dt>{}</dt><dd>{}</dd></dl>",
            _("epay.eu session"),
            info.get("session_id", "–"),
            _("Status"),
            info.get("state", "–"),
        )

    def matching_id(self, payment: OrderPayment):
        return (payment.info_data or {}).get("session_id")

    def payment_refund_supported(self, payment: OrderPayment) -> bool:
        return True

    def payment_partial_refund_supported(self, payment: OrderPayment) -> bool:
        return True

    def execute_refund(self, refund: OrderRefund):
        info = refund.payment.info_data or {}
        # WICHTIG: Refunds laufen bei epay.eu ueber die TRANSACTION-ID
        # (POST /transactions/:transactionId/refund), NICHT ueber die
        # Session-ID. Die Transaction-ID wird erst im Webhook bekannt
        # (siehe views.py), sobald tatsaechlich eine Zahlung stattfand.
        transaction_id = info.get("transaction_id")
        if not transaction_id:
            raise PaymentException(
                _(
                    "This payment cannot be refunded automatically because no "
                    "epay.eu transaction ID was recorded for it yet."
                )
            )

        try:
            resp = requests.post(
                f"{API_BASE}/transactions/{transaction_id}/refund",
                json={"amount": self._amount_to_minor_units(refund.amount)},
                headers={
                    "Authorization": f"Bearer {self.settings.get('api_key')}",
                    "Idempotency-Key": str(refund.pk),
                },
                timeout=60,
            )
            resp.raise_for_status()
        except requests.RequestException as e:
            body_text = _error_response_text(e)
            logger.exception(
                "epay.eu: refund failed for transaction_id=%s. Response body: %s",
                transaction_id,
                body_text,
            )
            raise PaymentException(_("The refund could not be processed by epay.eu.")) from e

        # Ab hier hat epay.eu den Refund bereits akzeptiert. Eine leere oder
        # nicht-JSON-Antwort darf deshalb auf keinen Fall mehr zu einer
        # Exception fuehren -- sonst bliebe der Refund in pretix offen,
        # obwohl das Geld schon zurueckgebucht ist.
        try:
            refund.info_data = resp.json()
        except ValueError:
            refund.info_data = {"response": resp.text}
        refund.done()
