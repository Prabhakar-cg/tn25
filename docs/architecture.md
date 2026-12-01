# Tn25 architecture

Agreed on 28 Nov 2026. Binding rules are in the constitution; this file describes how the parts fit.

```mermaid
flowchart LR
  subgraph Hotel["Hotel (Windows counter PC)"]
    UI["Cashier screen<br/>browser, full screen"] --> SVC["Tn25 counter service<br/>Django, counter mode"]
    SVC --> SQ[(SQLite)]
    SVC --> BP["Bill printer"]
    SVC --> KP["Kitchen printer (optional)"]
  end
  subgraph Server["Tn25 server (Pi for MVP, cloud later)"]
    API["Django + DRF<br/>server mode"] --> PG[(PostgreSQL)]
    API --> Q["Redis + Celery"]
    Q --> PG
  end
  SVC -- "outbox push / cursor pull (HTTPS)" --> API
  OWNER["Owner dashboard<br/>(browser)"] --> API
```

## One code base, two modes

The Django project in `server/` runs as:

- **Server mode** (`TN25_MODE=server`): PostgreSQL with row-level security per business, Django
  REST Framework API, owner dashboard (templates + HTMX, Apache ECharts), back office (Django
  admin), Celery workers and scheduler with Redis. Served by Gunicorn behind Caddy.
- **Counter mode** (`TN25_MODE=counter`): SQLite, served by Waitress on localhost, run as a
  Windows service (WinSW) with the Python embeddable runtime. The cashier uses HTMX screens in
  Edge or Chrome full-screen app mode. Printing through python-escpos.

GST, money and bill-numbering logic lives in shared Django apps used by both modes, so it is
written and tested once.

## Data ownership and sync

| Owned by | Data |
| --- | --- |
| Counter | Orders, kitchen tickets, bills (lines, taxes, payments), shifts, cash counts, cancellations, credit notes, audit events |
| Server | Business, outlets, counters, staff and PINs, menu categories and items, prices, GST settings, tables and areas, printer profiles |

- IDs: UUIDv7 generated where the record is created.
- Push: counter outbox → server in batches; cleared only after confirmation; idempotent.
- Pull: counter fetches server-owned changes since its last cursor.
- Clocks: bills store device time and server receive time; warn at 5 minutes drift, block billing
  at 1 hour.
- No deletes for bills; master data is hidden, not deleted.
- Money: integer paise everywhere (database, API, sync).

## Security

- Counters pair with a one-time code from the owner dashboard and get a revocable device token.
- Cashiers log in with an offline PIN; owner PIN for cancel, discount and old-bill reprint.
- Owner web login via django-allauth (email + password, rate limiting, HTTPS only). MFA in phase 5.

## Deployment

| Stage | Server | Counter |
| --- | --- | --- |
| MVP | Raspberry Pi (8 GB), Raspberry Pi OS 64-bit, native install by `deploy/setup.sh`: PostgreSQL, Redis, Caddy, Python; Gunicorn, Celery worker and beat as systemd services; database on SSD; nightly backup to USB | Owner's Windows laptop via `counter/install.ps1` |
| Single-PC (M7) | Server role on the counter PC itself: same Django code on SQLite, one business, owner pages on 127.0.0.1 | Same PC, paired to the local server at install |
| Pilot and later | Docker Compose in an Indian cloud region or on the owner's server | Signed bundle installed by script; native apps in phase 6 |

## Repository layout

```text
.specify/        Spec Kit memory (constitution), templates, scripts
.claude/skills/  Spec Kit skills for Claude Code
specs/           One folder per feature: spec, plan, tasks
server/          Django project (both modes) and tests
counter/         Counter-mode packaging: Windows service config, install.ps1
deploy/          setup.sh for the Pi; Docker Compose later
docs/            Product, architecture, roadmap
.github/         Workflows, Dependabot, PR template
```

## CI/CD

All automation runs on GitHub Actions (public repo, free runners). See
`specs/001-phase-0-foundations/plan.md` for the workflow list and required checks.
