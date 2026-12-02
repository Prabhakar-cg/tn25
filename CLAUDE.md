# Tn25 — guidance for Claude Code

Billing, stock and analytics platform for Tamil Nadu hotels. Read these first:

- `.specify/memory/constitution.md` — binding rules (offline first, paise money, immutable bills,
  spec first, secure supply chain).
- `docs/architecture.md`, `docs/product.md`, `docs/roadmap.md`.
- The active feature's `specs/NNN-*/spec.md`, `plan.md`, `tasks.md`.

## Working rules

- Spec Kit flow: `/speckit-specify` → `/speckit-clarify` (optional) → `/speckit-plan` →
  `/speckit-tasks` → `/speckit-implement`. Every PR links its spec.
- Money is integer paise. Never use float for money.
- Never edit or delete an issued bill in code paths; use cancellation or credit notes.
- Branches: feature → `develop` → `main`. Conventional Commits for commits and PR titles.
- Pin new GitHub Actions to a full commit SHA with a version comment; workflow default
  permissions are `{}`. A new third-party action must first be added to the repository's
  Actions allowlist by Prabha, or its workflow ends in "startup failure".

## Pull requests: get through CI in one round

Why: see `specs/lessons/ci-2026-12.md`. The short version:

1. **Try it first.** A milestone is tried on the Pi and the Windows laptop before its PR.
2. **Keep it small.** Under 60 reviewable files where possible, never over 100 (CodeRabbit
   skips larger PRs). Split a big milestone into PRs as the plan says.
3. **Check locally**, from the repository root, with the exact title and description:

   ```bash
   python3 .github/scripts/pre_pr_check.py --title "feat(counter): ..." --body-file /tmp/pr.md
   ```

   Add `--label no-spec` when the PR has no spec, and `--run-checks` to also run ruff, mypy,
   migrations, pytest and shellcheck. It needs Python 3.11 or later.

   It checks the Conventional Commit title (types: feat fix docs test refactor perf build ci
   chore revert), a `specs/NNN-*` link or the `no-spec` label, filled-in "What changed" and
   "How it was tested" sections, base `develop`, file count, and `uv.lock`. Add the `no-spec`
   label on GitHub when you open the PR, not after CI fails.
4. **Self-review** the diff against `.coderabbit.yaml` `path_instructions` before opening.
5. **CodeRabbit is advisory and reviews once.** Fix major/critical points and real bugs in
   one push, then comment `@coderabbitai review` once. Carry minor non-bug points to the next
   milestone's `tasks.md` ("Carried over from the PR #N review"). Its free plan allows about
   one review an hour, so do not push repeatedly waiting for it. If its first review was
   skipped with "Review limit reached", the next push starts it; with no push planned,
   comment `@coderabbitai review` once after the limit resets. Copilot's review is treated
   the same way: advisory, one pass, fix real bugs, carry nits forward. It covers PRs that
   CodeRabbit skips, so read it rather than ignoring it.
6. **Merging is Prabha's.** Every merge uses the admin bypass of `read-only-lockdown`.

## Facts about this repository's automation

- `dependabot.yml`, scheduled workflows and release-please config are read from `main`, so
  changes to them work only after the next develop → main merge (PR titled
  `chore: merge develop into main`, with the `no-spec` label).
- Dependabot targets `develop` and stays on Django 5.2 LTS. Merge runtime bumps only after
  `pi-setup` and `test-counter` pass.
- Declare every package imported at runtime directly in `server/pyproject.toml`
  (gunicorn 27 dropping `packaging` broke the Celery worker).
- release-please bumps `server/pyproject.toml`, `server/uv.lock` and
  `server/tn25/__init__.py`; add any new version-bearing file to `release-please-config.json`.
  Release PRs don't start CI: run CI by hand on the `release-please--*` branch
  (`workflow_dispatch`) before merging. If a release PR is stale, close it and re-run Release.
- SonarCloud badges and quality gate are for `main`; `develop` is a short-lived branch there.

## Commands (run from `server/`)

```bash
uv sync                      # install
uv run ruff check . && uv run ruff format --check .
uv run mypy .
uv run pytest                # SQLite by default; set DATABASE_URL for PostgreSQL
TN25_MODE=counter uv run python manage.py runserver   # counter mode locally
```
