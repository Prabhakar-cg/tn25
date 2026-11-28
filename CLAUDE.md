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
  permissions are `{}`.

## Commands (run from `server/`)

```bash
uv sync                      # install
uv run ruff check . && uv run ruff format --check .
uv run mypy .
uv run pytest                # SQLite by default; set DATABASE_URL for PostgreSQL
TN25_MODE=counter uv run python manage.py runserver   # counter mode locally
```
