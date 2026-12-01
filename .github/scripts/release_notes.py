"""Print the CHANGELOG.rst section for a given version.

Used by the release workflow, and handy locally to check a release is ready:

    python .github/scripts/release_notes.py 0.2.0

Fails if the section is missing or still marked "(unreleased)", so a tag can
never be published without a dated changelog entry.
"""

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parents[2] / "CHANGELOG.rst"
HEADING = re.compile(r"^(?P<version>\S+) \((?P<date>[^)]*)\)\s*$")


def section(version: str) -> str:
    lines = CHANGELOG.read_text(encoding="utf-8").splitlines()
    headings = [
        i
        for i in range(len(lines) - 1)
        if HEADING.match(lines[i]) and re.fullmatch(r"-{3,}", lines[i + 1].strip())
    ]
    for n, start in enumerate(headings):
        match = HEADING.match(lines[start])
        if match["version"] != version:
            continue
        if match["date"].lower() == "unreleased":
            sys.exit(f"CHANGELOG.rst: {version} is still marked as unreleased, add the date")
        end = headings[n + 1] if n + 1 < len(headings) else len(lines)
        body = "\n".join(lines[start + 2 : end]).strip()
        if not body:
            sys.exit(f"CHANGELOG.rst: section for {version} is empty")
        return body
    sys.exit(f"CHANGELOG.rst: no section for version {version}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} VERSION")
    print(section(sys.argv[1]))
