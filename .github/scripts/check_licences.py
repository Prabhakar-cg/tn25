"""Fail if any installed package is GPL or AGPL licensed (Constitution Principle XI).

LGPL is allowed (for example psycopg). Usage: check_licences.py licences.json
(output of ``pip-licenses --format=json``).
"""

import json
import re
import sys

BLOCKED = re.compile(r"(?<!L)\bA?GPL|GNU (Affero )?General Public", re.IGNORECASE)
LESSER = re.compile(r"\bLGPL|Lesser General Public|Library General Public", re.IGNORECASE)


def main(path: str) -> int:
    with open(path, encoding="utf-8") as handle:
        packages = json.load(handle)
    bad = []
    for package in packages:
        licence = package.get("License", "")
        if BLOCKED.search(licence) and not LESSER.search(licence):
            bad.append(f"{package['Name']} {package['Version']}: {licence}")
    for line in bad:
        print(f"::error::Blocked licence: {line}")
    print(f"Checked {len(packages)} packages, {len(bad)} blocked.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
