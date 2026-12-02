#!/usr/bin/env python3
"""Pre-PR check: run before opening or updating a pull request.

Catches, in seconds and on your own machine, the problems that cost whole CI and
review rounds in December 2026 (see specs/lessons/ci-2026-12.md):

- PR title is not a Conventional Commit with an allowed type
- PR description has no spec link (and no no-spec label) or skips the template
- the PR is too big for CodeRabbit (it skips PRs over its file limit)
- uv.lock is out of date, or its tn25 version differs from pyproject.toml
- the branch targets main instead of develop

Usage (from the repository root):

    python3 .github/scripts/pre_pr_check.py --title "feat(counter): ..." --body-file pr.md
    python3 .github/scripts/pre_pr_check.py --title "ci: ..." --body-file pr.md --label no-spec
    python3 .github/scripts/pre_pr_check.py ... --run-checks   # also ruff, mypy, pytest

Exit code 0 means ready to open; 1 means fix the listed problems first.
Only the standard library is used, so it runs on Python 3.11+ (tomllib); the project uses 3.12.
"""

# Runs fixed git, uv and shellcheck commands on the developer's own checkout.
# ruff: noqa: S603, S607

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Keep in step with .github/workflows/pr-checks.yml (pr-title job).
ALLOWED_TYPES = (
    "feat",
    "fix",
    "docs",
    "test",
    "refactor",
    "perf",
    "build",
    "ci",
    "chore",
    "revert",
)
TITLE_RE = re.compile(r"^(?P<type>[a-z]+)(\([a-z0-9][a-z0-9._/-]*\))?!?: \S.*$")

SPEC_RE = re.compile(r"specs/[0-9]{3}-[a-z0-9-]+")
# Keep in step with the spec-link job in .github/workflows/pr-checks.yml.
REQUIRED_SECTIONS = ("What changed", "How it was tested")

# CodeRabbit skips a review when a PR has more reviewable files than this.
CODERABBIT_FILE_LIMIT = 100
WARN_FILES = 60

GREEN, RED, YELLOW, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[0m"


class Report:
    def __init__(self) -> None:
        self.failed = False

    def ok(self, msg: str) -> None:
        print(f"{GREEN}ok{RESET}    {msg}")

    def warn(self, msg: str) -> None:
        print(f"{YELLOW}warn{RESET}  {msg}")

    def fail(self, msg: str) -> None:
        self.failed = True
        print(f"{RED}FAIL{RESET}  {msg}")


def strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def check_title(r: Report, title: str) -> None:
    m = TITLE_RE.match(title)
    if not m:
        r.fail(f"title is not a Conventional Commit: {title!r} (want 'type(scope): summary')")
    elif m.group("type") not in ALLOWED_TYPES:
        r.fail(f"title type {m.group('type')!r} is not one of {', '.join(ALLOWED_TYPES)}")
    elif title.rstrip().endswith("."):
        r.warn("title ends with a full stop")
    else:
        r.ok(f"title: {title}")


def section_body(body: str, heading: str) -> str:
    m = re.search(rf"^##\s+{re.escape(heading)}\s*$(.*?)(?=^##\s|\Z)", body, flags=re.M | re.S)
    return m.group(1) if m else ""


def check_body(r: Report, body: str, labels: list[str]) -> None:
    clean = strip_comments(body)
    if SPEC_RE.search(clean):
        r.ok("description links a spec")
    elif "no-spec" in labels:
        r.ok("no-spec label given (add it on GitHub when you open the PR)")
    else:
        r.fail("description links no specs/NNN-* path and the no-spec label was not given")
    for heading in REQUIRED_SECTIONS:
        content = section_body(clean, heading)
        # A bare "-" bullet left from the template does not count as content.
        if not re.search(r"[A-Za-z0-9]", content):
            r.fail(f"description section '## {heading}' is missing or empty")
        else:
            r.ok(f"description has '## {heading}'")
    if "## Constitution check" not in clean:
        r.warn("description has no '## Constitution check' list (copy it from the PR template)")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def coderabbit_excludes() -> list[str]:
    """Read the negated path_filters from .coderabbit.yaml without a YAML library."""
    cfg = ROOT / ".coderabbit.yaml"
    if not cfg.exists():
        return []
    return re.findall(r'^\s*-\s*"!([^"]+)"', cfg.read_text(encoding="utf-8"), flags=re.M)


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a CodeRabbit (minimatch) path glob; "**/" also matches zero folders."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def check_size(r: Report, base: str) -> None:
    try:
        git("fetch", "--quiet", "origin", base)
        files = [f for f in git("diff", "--name-only", f"origin/{base}...HEAD").splitlines() if f]
    except subprocess.CalledProcessError as exc:
        r.warn(f"could not diff against origin/{base}: {exc.stderr.strip()}")
        return
    excludes = [glob_to_regex(p) for p in coderabbit_excludes()]
    reviewable = [f for f in files if not any(p.match(f) for p in excludes)]
    n = len(reviewable)
    msg = f"{n} reviewable files ({len(files)} changed) against {base}"
    if n >= CODERABBIT_FILE_LIMIT:
        r.fail(f"{msg}: must stay under {CODERABBIT_FILE_LIMIT} (CodeRabbit's limit), split the PR")
    elif n > WARN_FILES:
        r.warn(f"{msg}: large; review rounds grow with size, consider splitting")
    else:
        r.ok(msg)


def check_base(r: Report, base: str, title: str) -> None:
    if base == "develop":
        r.ok("base branch: develop")
    elif base == "main" and title.startswith("chore: merge develop into main"):
        r.ok("base branch: main (develop → main merge)")
    else:
        r.fail(f"base branch is {base!r}; feature work goes into develop")


def check_lock(r: Report) -> None:
    server = ROOT / "server"
    project = tomllib.loads((server / "pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((server / "uv.lock").read_text(encoding="utf-8"))
    want = project["project"]["version"]
    got = next((p.get("version") for p in lock.get("package", []) if p.get("name") == "tn25"), None)
    if got != want:
        r.fail(f"uv.lock has tn25 {got}, pyproject.toml has {want}; run 'uv lock' in server/")
    else:
        r.ok(f"uv.lock and pyproject.toml agree on version {want}")
    if not shutil.which("uv"):
        r.warn("uv not found; skipped 'uv lock --check'")
        return
    res = subprocess.run(["uv", "lock", "--check"], cwd=server, capture_output=True, text=True)
    if res.returncode:
        r.fail("uv.lock is out of date; run 'uv lock' in server/ and commit it")
    else:
        r.ok("uv lock --check")


def run_checks(r: Report) -> None:
    server = ROOT / "server"
    commands = [
        ["uv", "run", "ruff", "check", "."],
        ["uv", "run", "ruff", "format", "--check", "."],
        ["uv", "run", "mypy", "."],
        ["uv", "run", "python", "manage.py", "makemigrations", "--check", "--dry-run"],
        ["uv", "run", "pytest", "-q", "-x"],
    ]
    if shutil.which("shellcheck"):
        commands.append(["shellcheck", *sorted(str(p) for p in (ROOT / "deploy").glob("*.sh"))])
    else:
        r.warn("shellcheck not found; skipped deploy/*.sh lint")
    for cmd in commands:
        cwd = ROOT if cmd[0] == "shellcheck" else server
        label = " ".join(cmd[:5])
        res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        if res.returncode:
            r.fail(f"{label}\n{(res.stdout + res.stderr)[-2000:]}")
        else:
            r.ok(label)


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--title", required=True, help="the PR title")
    ap.add_argument("--body-file", required=True, type=Path, help="file holding the PR description")
    ap.add_argument(
        "--label", action="append", default=[], help="a label you will add (repeatable)"
    )
    ap.add_argument("--base", default="develop", help="target branch (default: develop)")
    ap.add_argument(
        "--run-checks", action="store_true", help="also run ruff, mypy, migrations, pytest"
    )
    args = ap.parse_args()

    r = Report()
    check_title(r, args.title)
    check_body(r, args.body_file.read_text(encoding="utf-8"), args.label)
    check_base(r, args.base, args.title)
    check_size(r, args.base)
    check_lock(r)
    if args.run_checks:
        run_checks(r)
    print()
    if r.failed:
        print(f"{RED}Not ready: fix the FAIL lines, then run this again.{RESET}")
        return 1
    print(f"{GREEN}Ready to open the PR.{RESET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
