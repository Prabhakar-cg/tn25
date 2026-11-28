"""Fail if any installed package is GPL or AGPL licensed (Constitution Principle XI).

LGPL is allowed (for example psycopg). Usage: check_licences.py licences.json
(output of ``pip-licenses --format=json``).
"""

import json
import re
import sys

BLOCKED = re.compile(r"(?<!L)\bA?GPL|GNU (Affero )?General Public", re.IGNORECASE)
LESSER = re.compile(r"\bLGPL|Lesser General Public|Library General Public", re.IGNORECASE)
# Splits "GPL-3.0-only AND LGPL-3.0-only" or "MIT; GPLv2" into separate obligations.
PARTS = re.compile(r"\s+(?:AND|OR|WITH)\s+|[;,/()]", re.IGNORECASE)


def blocked(licence: str) -> bool:
    """True if any single obligation in the licence text is GPL or AGPL (LGPL parts are fine)."""
    for part in PARTS.split(licence):
        if BLOCKED.search(part) and not LESSER.search(part):
            return True
    return False


def main(path: str) -> int:
    with open(path, encoding="utf-8") as handle:
        packages = json.load(handle)
    bad = []
    for package in packages:
        licence = package.get("License", "")
        if blocked(licence):
            bad.append(f"{package['Name']} {package['Version']}: {licence}")
    for line in bad:
        print(f"::error::Blocked licence: {line}")
    print(f"Checked {len(packages)} packages, {len(bad)} blocked.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
