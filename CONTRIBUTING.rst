Contributing & development workflow
===================================

How work flows
--------------

* ``main`` is always releasable. Nobody pushes to it directly.
* Every change goes through a short-lived branch and a pull request
  (``fix/expired-sessions``, ``feat/per-pos-webhook-token``, ...).
* CI (lint, tests against oldest and latest supported pretix, package
  build) must be green before merging. PRs are squash-merged.
* Commit messages / PR titles follow `Conventional Commits
  <https://www.conventionalcommits.org/>`_: ``feat:``, ``fix:``,
  ``docs:``, ``test:``, ``refactor:``, ``ci:``, ``chore:``.
* User-visible changes get a line in ``CHANGELOG.rst`` under the
  ``(unreleased)`` section, in the same PR.

Local setup
-----------

The test suite needs a full pretix installation. Pick one of the two
options below; CI runs the equivalent of the native setup on Linux.

Option A: Docker (works everywhere, incl. Windows)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Only Docker is required on the host. The repository is mounted into the
container, so edits show up immediately.

.. code-block:: bash

   docker compose -f compose.dev.yaml build                 # once, and after dependency changes
   docker compose -f compose.dev.yaml run --rm dev pytest
   docker compose -f compose.dev.yaml run --rm dev pre-commit run --all-files

To test against the oldest supported pretix (as the first CI matrix leg
does), build a separate image:

.. code-block:: bash

   PRETIX_VERSION="2024.5.*" PYTHON_VERSION=3.10 docker compose -f compose.dev.yaml build
   docker compose -f compose.dev.yaml run --rm dev pytest

(Rebuild without the variables to go back to the latest pretix.)

IntelliJ IDEA / PyCharm can use the ``dev`` service as a *Docker Compose*
Python interpreter, which gives you code completion against pretix and
lets you run tests from the IDE.

Option B: native virtualenv (Linux, macOS, WSL)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: bash

   python3 -m venv .venv
   source .venv/bin/activate
   pip install pretix              # or: pip install "pretix==2024.5.*"
   pip install -e ".[dev]"
   pre-commit install              # lint automatically on every commit

   pytest
   pytest --cov                    # with coverage report

``pretix`` is intentionally not a dependency of this package (installing
the plugin must never up- or downgrade a production pretix), so it is
installed separately.

Tests
-----

* Tests live in ``tests/`` and use ``pytest-django`` with pretix's own test
  settings (``pretix.testutils.settings``, SQLite, no Redis/Celery).
* Outgoing HTTP calls to epay.eu are mocked with `responses
  <https://github.com/getsentry/responses>`_ via the ``mocked_responses``
  fixture. Unregistered URLs fail the test, so no test can ever reach the
  real API.
* Test bodies run with django-scopes **active** (fixtures don't). Use
  ``tests.helpers.reload()`` / ``scopes_disabled()`` for direct DB access
  in a test. This is deliberate: it makes the webhook tests fail if the
  view ever loses its ``@scopes_disabled()``.

Code style
----------

`ruff <https://docs.astral.sh/ruff/>`_ handles linting, import sorting
and formatting, configured in ``pyproject.toml`` and run via pre-commit
(``.pre-commit-config.yaml`` is the single source of truth; CI runs the
same hooks). Bump hook versions with ``pre-commit autoupdate``.

Translations
------------

The compiled ``django.mo`` is committed and shipped as-is (no build-time
compile step). ``tests/test_translations.py`` fails if ``django.mo`` is
out of date with ``django.po`` or if entries are untranslated.

.. code-block:: bash

   # inside the dev container (or anywhere with GNU gettext installed)
   cd pretix_epay && django-admin makemessages -l de && cd ..   # collect new strings
   # ... translate the new entries in pretix_epay/locale/de/LC_MESSAGES/django.po ...
   msgfmt pretix_epay/locale/de/LC_MESSAGES/django.po -o pretix_epay/locale/de/LC_MESSAGES/django.mo

Releasing
---------

Releases are fully automated by ``.github/workflows/release.yml`` and
triggered by pushing a version tag.

1. Make sure ``main`` is green.
2. In a PR (``chore: release X.Y.Z``):

   * set ``__version__`` in ``pretix_epay/__init__.py`` to ``X.Y.Z``,
   * rename the ``(unreleased)`` heading in ``CHANGELOG.rst`` to
     ``X.Y.Z (YYYY-MM-DD)``.

   Check the notes render as expected with
   ``python .github/scripts/release_notes.py X.Y.Z``.
3. After merging, tag the merge commit and push the tag:

   .. code-block:: bash

      git switch main && git pull
      git tag -a vX.Y.Z -m "pretix-epay X.Y.Z"
      git push origin vX.Y.Z

4. The workflow then:

   * verifies the tag matches ``__version__`` and that ``CHANGELOG.rst``
     has a dated entry for it,
   * runs the complete CI pipeline on the tagged commit,
   * publishes the exact wheel + sdist CI built to PyPI (trusted
     publishing, no token stored anywhere),
   * creates a GitHub release with those files and the changelog section
     as release notes.

   Tags ending in ``aN``/``bN``/``rcN`` (e.g. ``v0.2.0rc1``) are published as
   pre-releases, which is a safe way to try the pipeline end to end.

5. Open the next ``X.Y.(Z+1) (unreleased)`` section in ``CHANGELOG.rst``
   with the first change that needs it.

Versioning follows `Semantic Versioning <https://semver.org/>`_. Raising
the minimum supported pretix or Python version is a minor release at least
and must be called out in the changelog.

One-time repository setup
^^^^^^^^^^^^^^^^^^^^^^^^^

These settings live outside the repository and must be configured once by
a maintainer:

* **PyPI trusted publisher**: on https://pypi.org/manage/account/publishing/
  add a *pending publisher* for project ``pretix-epay`` with owner
  ``ByteServIT``, repository ``pretix-epay``, workflow ``release.yml`` and
  environment ``pypi``.
* **GitHub environment** ``pypi`` (*Settings → Environments*). Optionally
  add required reviewers so every PyPI upload needs a manual approval.
* **Branch protection / ruleset for** ``main``: require pull requests and
  the status checks ``Lint``, ``Build package`` and the three ``Test (...)``
  jobs.
* **Tag ruleset for** ``v*``: restrict creation to maintainers, so only
  they can trigger a release.
