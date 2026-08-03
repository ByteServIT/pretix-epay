from django.urls import path

from . import views

# Event-bezogene URLs (unter /<organizer>/<event>/...): nur noch die
# Rueckleitung nach der Zahlung, rein fuer die Nutzerfuehrung.
event_patterns = [
    path(
        "epay/return/<str:order>/<int:payment>/<str:hash>/",
        views.return_view,
        name="return",
    ),
]

# Globale, event-unabhaengige URL (unter der Domain-Root): EIN einziger
# Webhook-Endpunkt fuer die gesamte pretix-Instanz. Das Event wird anhand
# der "reference" im Webhook-Payload ermittelt (siehe views.py), daher
# muss dieser Endpunkt nicht pro Event neu bei epay.eu angelegt werden.
urlpatterns = [
    path("_epay/webhook/", views.webhook, name="webhook"),
]
