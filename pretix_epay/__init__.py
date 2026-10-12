# WICHTIG: Die AppConfig-Klasse MUSS in apps.py liegen, nicht hier in
# __init__.py! Seit Django 4.x (default_app_config wurde entfernt) sucht
# Django ausschliesslich in einem Submodul "apps.py" nach einer
# AppConfig-Unterklasse. Liegt die Klasse stattdessen in __init__.py, findet
# Django sie nicht und faellt still auf eine leere Standard-AppConfig ohne
# PretixPluginMeta zurueck -- das Plugin taucht dann nirgendwo in der
# Plugin-Liste auf, ganz ohne Fehlermeldung.

# Einzige Quelle der Versionsnummer: pyproject.toml liest sie von hier
# (tool.setuptools.dynamic), apps.py ebenso. Der Release-Workflow prueft,
# dass das Git-Tag (vX.Y.Z) exakt dazu passt.
__version__ = "0.1.0"
