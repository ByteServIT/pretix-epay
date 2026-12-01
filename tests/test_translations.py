import gettext
from pathlib import Path

import pytest
from babel.messages.pofile import read_po

LOCALE_DIR = Path(__file__).resolve().parent.parent / "pretix_epay" / "locale"
LANGUAGES = sorted(p.name for p in LOCALE_DIR.iterdir() if p.is_dir())


def test_locales_exist():
    assert "de" in LANGUAGES


@pytest.mark.parametrize("lang", LANGUAGES)
def test_mo_file_is_up_to_date(lang):
    # Die .mo-Datei wird NICHT beim Build erzeugt, sondern liegt fertig im
    # Repo (siehe pyproject.toml). Wer die .po aendert und das Neu-
    # kompilieren vergisst, liefert sonst stillschweigend alte Texte aus.
    messages_dir = LOCALE_DIR / lang / "LC_MESSAGES"
    with open(messages_dir / "django.po", "rb") as f:
        catalog = read_po(f)
    with open(messages_dir / "django.mo", "rb") as f:
        compiled = gettext.GNUTranslations(f)

    expected = {m.id: m.string for m in catalog if m.id and m.string and not m.fuzzy}
    actual = {k: v for k, v in compiled._catalog.items() if k}
    assert actual == expected, "django.mo is stale, run: msgfmt django.po -o django.mo"


@pytest.mark.parametrize("lang", LANGUAGES)
def test_po_file_is_complete(lang):
    with open(LOCALE_DIR / lang / "LC_MESSAGES" / "django.po", "rb") as f:
        catalog = read_po(f)
    missing = [m.id for m in catalog if m.id and (not m.string or m.fuzzy)]
    assert not missing, f"untranslated or fuzzy entries in {lang}: {missing}"
