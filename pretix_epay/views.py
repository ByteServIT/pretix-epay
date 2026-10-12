import hmac
import json
import logging
import os

from django.http import (
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    HttpResponseServerError,
)
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_scopes import scopes_disabled
from pretix.base.models import Order, OrderPayment, Quota
from pretix.multidomain.urlreverse import eventreverse

logger = logging.getLogger("pretix_epay")


def _expected_authorization_header():
    # EIN globales Secret fuer die gesamte Instanz, gesetzt per
    # Umgebungsvariable (siehe README, "Configuration"). So muss der Webhook nur
    # einmal im epay.eu-Portal angelegt werden, nicht pro Event.
    #
    # WICHTIG (laut docs.epay.eu/build-and-go-live/handle-payment-results):
    # "Treat the full header value as the secret, including the auth scheme
    # such as Bearer or Basic. Do not assume the scheme is always Bearer."
    # D.h. hier muss der KOMPLETTE Header-Wert stehen, inkl. Schema, exakt
    # so wie im epay.eu-Portal unter Webhooks/Authorization eingetragen,
    # z.B. "Bearer a3f9c2e8b1d4..." oder "Basic dXNlcjpwYXNz".
    return os.environ.get("EPAY_WEBHOOK_TOKEN")


def _fingerprint(value: str) -> str:
    # Zeigt nur Laenge + erste/letzte 3 Zeichen, damit man beim Debuggen
    # zwei Werte vergleichen kann, ohne das Secret komplett ins Log zu
    # schreiben. Bei kurzen Werten wuerden Anfang + Ende schon fast den
    # ganzen Wert verraten, deshalb dort nur die Laenge.
    if not value:
        return "(leer)"
    if len(value) <= 8:
        return f"len={len(value)}"
    return f"len={len(value)} start={value[:3]!r} end={value[-3:]!r}"


def _lookup_payment(reference: str):
    # Die reference ist einfach payment.pk (siehe payment.py:_global_reference),
    # eine reine Ganzzahl -- Djangos automatischer, instanzweit eindeutiger
    # Primary Key. Kein Parsing von Organizer/Event-Slugs noetig.
    try:
        payment_id = int(reference)
    except (TypeError, ValueError):
        return None

    # Nur Zahlungen dieses Providers -- sonst koennte ein Webhook ueber die
    # pk z.B. eine Vorkasse-Zahlung eines ganz anderen Events bestaetigen.
    return (
        OrderPayment.objects.filter(pk=payment_id, provider="epay")
        .select_related("order", "order__event")
        .first()
    )


@csrf_exempt
@require_POST
@scopes_disabled()
def webhook(request, *args, **kwargs):
    # WICHTIG: pretix nutzt django-scopes, das alle Queries auf Modellen wie
    # OrderPayment standardmaessig auf einen aktiven Organizer-Scope
    # beschraenkt (schuetzt Multi-Tenant-Daten vor versehentlichem
    # Cross-Organizer-Zugriff). Unser Webhook ist aber bewusst global und
    # kennt den Organizer vorab nicht. Der Decorator muss die GESAMTE View
    # abdecken, nicht nur den Lookup -- sonst schlagen spaetere Aufrufe wie
    # payment.confirm()/payment.fail() (die intern ebenfalls Scope-pflichtige
    # Queries ausfuehren) mit demselben ScopeError fehl. Exakt so macht es
    # auch pretix' eigener PayPal2-Webhook (@scopes_disabled() auf der
    # kompletten View-Funktion).
    expected = _expected_authorization_header()
    auth_header = request.headers.get("Authorization", "")

    # Kompletter, direkter Vergleich des rohen Header-Werts -- kein Raten
    # von Bearer-Praefixen, wie von epay.eu empfohlen.
    if not expected or not hmac.compare_digest(auth_header, expected):
        logger.warning(
            "epay.eu webhook: invalid or missing Authorization header. "
            "Empfangen: %s. Erwartet (EPAY_WEBHOOK_TOKEN): %s.",
            _fingerprint(auth_header),
            _fingerprint(expected),
        )
        return HttpResponseForbidden("invalid token")

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return HttpResponseBadRequest("invalid payload")
    if not isinstance(payload, dict):
        return HttpResponseBadRequest("invalid payload")

    # Laut docs.epay.eu/build-and-go-live/handle-payment-results enthaelt
    # der Webhook-Payload die Top-Level-Objekte "session" und "transaction".
    # session.state kennt nur PENDING | PROCESSING | COMPLETED | EXPIRED.
    # "or {}" statt Default-Wert: ein vorhandener Key mit Wert null (z.B.
    # "transaction": null, solange noch kein Zahlungsversuch stattfand)
    # wuerde sonst None liefern und weiter unten crashen.
    session = payload.get("session") or {}
    if not isinstance(session, dict):
        return HttpResponseBadRequest("invalid payload")
    reference = session.get("reference")
    state = session.get("state")

    if not reference:
        return HttpResponseBadRequest("missing reference")

    payment = _lookup_payment(reference)
    if not payment:
        logger.error("epay.eu webhook: unknown payment reference %s", reference)
        # Non-200 zurueckgeben, damit epay.eu automatisch mit Backoff
        # erneut zustellt (siehe offizielles Beispiel in der epay-Doku).
        # Eine legitime Zahlung sollte NIE "unbekannt" sein, da die
        # OrderPayment immer VOR der Session-Erstellung angelegt wird --
        # falls doch, ist ein Retry die richtige Reaktion (z.B. bei
        # kurzzeitiger DB-Replikationsverzoegerung).
        return HttpResponseServerError("unknown payment reference")

    # Laut docs.epay.eu/api/refund-payment ("Transactions" -> "Refund
    # Payment") wird fuer Refunds die TRANSACTION-ID benoetigt
    # (POST /transactions/:transactionId/refund), NICHT die Session-ID!
    # Die Transaction-ID existiert erst, sobald tatsaechlich ein
    # Zahlungsversuch stattgefunden hat -- deshalb speichern wir sie hier
    # aus dem Webhook-Payload, sobald sie verfuegbar ist.
    transaction = payload.get("transaction") or {}
    if not isinstance(transaction, dict):
        transaction = {}

    info = payment.info_data or {}
    info["state"] = state
    info["session_id"] = session.get("id", info.get("session_id"))
    if transaction.get("id"):
        info["transaction_id"] = transaction["id"]
    payment.info_data = info
    payment.save(update_fields=["info"])

    if state == "COMPLETED":
        if payment.state not in (
            OrderPayment.PAYMENT_STATE_CONFIRMED,
            OrderPayment.PAYMENT_STATE_REFUNDED,
        ):
            try:
                payment.confirm()
            except Quota.QuotaExceededException:
                # confirm() hat die Zahlung zu diesem Zeitpunkt bereits als
                # bestaetigt gespeichert, nur die Bestellung konnte mangels
                # Kontingent nicht auf "bezahlt" gesetzt werden. Das muss ein
                # Mensch im Backend loesen -- ein Retry durch epay.eu wuerde
                # daran nichts aendern, deshalb trotzdem 200. Alle anderen
                # Exceptions fuehren bewusst zu einem 500, damit epay.eu den
                # Webhook erneut zustellt und keine Zahlung still verloren geht.
                logger.warning(
                    "epay.eu webhook: payment %s confirmed, but order could not be "
                    "marked as paid (quota exceeded)",
                    payment.full_id,
                )
    elif state == "EXPIRED":
        # Das ist der einzige dokumentierte "endgueltig gescheitert"-Status
        # auf Session-Ebene. Feingranularere Infos zu einzelnen
        # fehlgeschlagenen Versuchen liefert payload["transaction"], wird
        # hier aber bewusst nicht als Grund zum Fail-Markieren genutzt, da
        # die Session bei erlaubten weiteren Versuchen (maxAttempts) noch
        # aktiv bleiben kann.
        #
        # Zahlungen dieses Plugins stehen waehrend des Checkouts auf
        # "created" (execute_payment setzt nie "pending") -- beide Zustaende
        # muessen hier abgedeckt sein, sonst bleibt eine abgelaufene Zahlung
        # fuer immer offen.
        if payment.state in (
            OrderPayment.PAYMENT_STATE_CREATED,
            OrderPayment.PAYMENT_STATE_PENDING,
        ):
            payment.fail(info={**info, "epay_state": state})

    return HttpResponse(status=200)


def return_view(request, order, payment, hash, *args, **kwargs):
    event = request.event
    order_obj = get_object_or_404(Order, event=event, code=order)

    if not hmac.compare_digest(hash, order_obj.tagged_secret("plugins:pretix_epay")):
        return HttpResponseForbidden("invalid hash")

    # Wichtig: Hier NICHTS bestätigen! Das übernimmt ausschließlich der
    # Webhook oben. Dieser View dient nur dazu, den Nutzer wieder freundlich
    # auf die Bestellseite zu leiten, unabhängig vom tatsächlichen Ergebnis.
    return redirect(
        eventreverse(
            event,
            "presale:event.order",
            kwargs={"order": order_obj.code, "secret": order_obj.secret},
        )
    )
