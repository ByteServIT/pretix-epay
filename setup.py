import os

from setuptools import find_packages, setup

try:
    with open(
        os.path.join(os.path.dirname(__file__), "README.rst"), encoding="utf-8"
    ) as f:
        long_description = f.read()
except Exception:
    long_description = ""


# Hinweis: Kein Custom-Build-Schritt fuer "compilemessages" noetig. Die
# .mo-Uebersetzungsdatei liegt bereits fertig kompiliert im Repo
# (pretix_epay/locale/de/LC_MESSAGES/django.mo). Ein Custom-Build, der
# django.core.management importiert (wie es der aeltere pretix-Plugin-
# Cookiecutter tut), wuerde ausserdem "distutils" benoetigen, das ab
# Python 3.12 nicht mehr in der Standardbibliothek enthalten ist und den
# Build zum Absturz bringen wuerde.

setup(
    name="pretix-epay",
    version="0.1.0",
    description="pretix payment provider plugin for epay.eu "
                 "(card payment, Apple Pay, Google Pay)",
    long_description=long_description,
    long_description_content_type="text/x-rst",
    url="https://github.com/byteserv/pretix-epay",
    author="ByteServ",
    author_email="dev@byteserv.example",
    license="Apache Software License",
    classifiers=[
        "Development Status :: 4 - Beta",
        "Framework :: Django",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: Apache Software License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Topic :: Office/Business :: Financial :: Point-Of-Sale",
    ],
    install_requires=[
        "requests",
    ],
    packages=find_packages(exclude=["tests", "tests.*"]),
    include_package_data=True,
    package_data={
        "pretix_epay": ["locale/*/LC_MESSAGES/*.mo", "locale/*/LC_MESSAGES/*.po"],
    },
    entry_points="""
[pretix.plugin]
pretix_epay=pretix_epay:PretixPluginMeta
""",
)
