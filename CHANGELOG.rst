Changelog
=========

0.1.0 (2026-12-04)
-------------------

* Initial release.
* Accept payments via card, Apple Pay, and Google Pay through the
  epay.eu Checkout API.
* Automatic payment confirmation via a single, instance-wide webhook
  (no per-event webhook registration required).
* Refunds can be triggered directly from the pretix backend
  (uses the epay.eu transaction refund endpoint).
* German and English translations included.
* Requires pretix 2024.5.0 or newer.
