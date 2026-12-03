# Implementation Plan: Phase 1 — Counter Billing

**Branch**: one branch per milestone (`claude/m1-setup`, `claude/m2-first-bills`, …) | **Date**:
2026-11-30 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/002-phase-1-counter-billing/spec.md`, plus eight plan
topics agreed with the owner one at a time on 2026-11-30 (recorded under Plan decisions).

## Summary

Turn the phase 0 skeleton into a working single-counter hotel billing system. The owner sets up
the business, menu (with variants), GST, tables and cashiers on minimal HTMX owner pages on the
server (the Pi for the MVP). The Windows counter pairs once and then bills offline: General,
Parcel and Table orders, kitchen tickets, cash payment, owner-PIN approvals, shifts with a cash
count, close day and pause. Bills reach the server through an idempotent outbox. Delivery is six
milestones (M1–M6); each is tried on the Pi and laptop before its pull request is opened.

## Technical Context

**Language/Version**: Python 3.12 (uv), Django 5.2 LTS

**Primary Dependencies**: existing phase 0 stack, plus:

| Package | Licence | Mode | Why |
| --- | --- | --- | --- |
| django-allauth | MIT | server | Owner email and password login with rate limiting (FR-034) |
| django-htmx | MIT | both | HTMX request helpers for owner pages and the cashier screen |
| Pillow | MIT-CMU (HPND) | counter | Logo and Tamil lines as raster images for ESC/POS printers (FR-030); the ESC/POS commands themselves are a small module of our own (decided 2026-12-03, M5) |
| pywin32 | PSF | counter (Windows only) | Raw printing through the Windows spooler (USB printers) |
| htmx (JS) | 0BSD | both | Vendored into `static/`, never loaded from a CDN, so the counter works offline |

UUIDv7 IDs come from a small helper in `tn25/core/ids.py` (Python 3.12 has no `uuid.uuid7`).

**Storage**: PostgreSQL 15+ on the server with row-level security per business; SQLite (WAL
mode) on the counter.

**Testing**: pytest, pytest-django, hypothesis (GST, discount, variant and packing-charge
properties), sync idempotency and power-cut tests, and a billing speed test (see Testing).

**Target Platform**: server on Raspberry Pi OS 64-bit (MVP) and Ubuntu 24.04; counter on
Windows 10/11 x64 with Edge in app mode.

**Project Type**: one Django code base, two modes (server and counter).

**Performance Goals**: billing actions under 200 ms on the reference counter PC with 100,000 bills
and 500 items, network unplugged (Principle VII); dashboard figures within about 10 s of a bill
when online.

**Constraints**: no network on the billing path; money in integer paise; issued bills
immutable; all user-facing text in translation files; no GPL/AGPL dependencies.

**Scale/Scope**: one outlet and one counter per business in phase 1 (model allows more); up to
500 menu items and about 300 bills a day.

## Constitution Check

| Principle | How phase 1 complies |
| --- | --- |
| I. Offline first | Counter has its own SQLite copy of master data; bills, numbers, PINs and printing work with no network; outbox push and cursor pull run in a separate worker service |
| II. Exact money and tax | All amounts in paise; GST per line via `tn25.core.money`; no rupee rounding (owner decision); bill lines freeze name, price and rate; bill and credit-note series per counter and financial year |
| III. Immutable bills | No update or delete paths for issued bills; cancel and credit note only; owner PIN for cancel, discount, removing sent items, old reprints; append-only audit table; closed shifts lock bills |
| IV. Configure, don't hardcode | Printers, kitchen tickets, tokens, service charge, packing charges, business-day cutoff, idle lock and all sync timings are settings |
| V. Tea stall to chain | Business → outlet → counter from M1; every business table has `business_id` with PostgreSQL RLS |
| VI. Printing | Bill saved before printing; print jobs persisted and retried; ESC/POS USB and TCP 9100 plus Windows page mode; test print in setup |
| VII. Fast at the counter | Keyboard codes, F-keys and a clickable grid; speed test in CI and on the laptop at each milestone; printing and sync off the request path |
| VIII. Owners own data | Counter nightly backup (last 7) plus a 15-minute safety copy while unsent records exist; CSV exports; no customer personal data |
| IX. Built for Tamil Nadu | Indian digit grouping, Asia/Kolkata, financial-year series, translation files for all text, GSTIN state code 33 check |
| X. Spec first, tested | This plan and spec; tests written with each task; property tests for money paths |
| XI. Secure supply chain | New dependencies listed above with licences; htmx vendored with a recorded SHA-256; existing SBOM and scans cover them |

No violations; Complexity Tracking empty.

## Plan decisions (agreed with the owner, 2026-11-30)

1. **Build order**: milestones M1–M6 below; each is tried on the Pi and laptop before its PR.
2. **Owner setup screens**: our own minimal HTMX pages in M1; CSV menu import and polish in M6;
   Django admin only as Prabha's back office.
3. **Server trust**: pairing pins the Pi's Caddy root CA. The dashboard shows a short fingerprint
   with the pairing code; the counter shows what it received and the owner confirms. The counter
   trusts only that CA, in its own bundle; the Windows store is untouched. No plain HTTP.
4. **Sync defaults** (all configurable): push a few seconds after each bill in batches of up to
   100 with back-off capped at 5 minutes; pull every 60 s plus "Sync now"; dashboard wins for
   master data, last switch wins for sold out; numbers allocated only on the counter; clock warn
   5 min, block 1 h; safety copy every 15 min while unsent records exist; dashboard about 10 s.
5. **Input**: keyboard and mouse first (always-focused item-code box, `*n` quantity, F-keys,
   clickable grid). Touch layout in a later milestone.
6. **Cashier session**: PIN once per shift; idle lock after 5 minutes (configurable); unlock with
   the same or another cashier's PIN (switches user).
7. **Trying milestones**: `deploy/update.sh <branch>` and `counter\update.ps1 -Branch <branch>`
   (back up, fetch, re-run install, health check) and a demo hotel loader.
8. **Technical design**: as in the sections below.
9. **Counter timings** (T205, decided 2026-11-30): pull interval, push delay, batch size,
   back-off cap, clock limits, safety-copy interval and backup hour stay as fields on the
   counter's settings row, with the defaults in the model. No environment variables: one place
   to look, kept across updates, and later editable from the owner pages.

## Milestones

| Milestone | Stories | Delivers | Owner tries |
| --- | --- | --- | --- |
| M1 Menu and setup | US1, US2 (pairing and pull) | Owner login and setup pages; business, outlet, counter, staff, menu with variants, areas and tables; pairing with CA pinning; pull sync; update scripts; demo hotel | Set up the demo hotel, pair the laptop, see the menu arrive offline |
| M2 First bills | US3, US2 (push) | Cashier PIN and idle lock, shift open, General and Parcel bills, GST maths, bill numbers, packing charge, cash and change, outbox push, worker service, PDF/page printing, safety copy | Bill with the network unplugged, plug in, see bills on the Pi |
| M3 Tables and kitchen | US4 | Tables screen, kitchen rounds and tickets, cancelled kitchen ticket, move table, daily tokens | Run two tables with kitchen tickets to PDF |
| M4 Control | US5, US6 | Owner PIN with lockout, cancel, discount, reprint, credit notes, cash out, shift close with note count, close day, pause/resume | Cancel, discount, close a shift short by ₹50 |
| M5 Real printers | US7 | ESC/POS over USB spooler and TCP 9100, 58/80 mm layouts, logo, cutter, drawer, test print, retry | Print to the purchased 80 mm printer |
| M6 Dashboard | US8 | Today's sales, last-sync time, audit list, CSV bills and GST summary exports, CSV menu import, owner page polish | Check figures match the shift report |

## Design

### Django apps (`server/tn25/`)

| App | Owns | Modes |
| --- | --- | --- |
| `core` (exists) | money, bill numbers, `ids.uuid7()`, business-day helper, base model with `business_id` | both |
| `business` | Business, Outlet, Counter, Staff (owner/cashier, PIN hash), Settings | both |
| `menu` | Category, MenuItem, Variant, SoldOutState | both |
| `seating` | Area, Table | both |
| `billing` | Order, OrderLine, KitchenTicket, Bill, BillLine, Payment, CreditNote, Shift, CashOut, CashCount, BusinessDay, DayEvent (close, pause, resume) | both |
| `sync` | Pairing, DeviceToken, OutboxEntry, PullCursor, push/pull API and client | both |
| `printing` | PrinterProfile, PrintJob, renderers (ESC/POS, page) | counter only (profiles are set up at the counter and never synced; each change writes an AuditEvent, which is pushed; decided 2026-12-03) |
| `audit` | AuditEvent (append-only) | both |
| `dashboard` | owner pages, today's sales, exports | server |

### Data ownership and IDs

- Server-owned (edited on the dashboard, pulled by the counter): Business, Outlet, Counter,
  Staff, Category, MenuItem, Variant, Area, Table, Settings.
- Counter-owned (created at the counter, pushed): Order, OrderLine, KitchenTicket, Bill, BillLine,
  Payment, CreditNote, Shift, CashOut, CashCount, DayEvent, SoldOutState changes, AuditEvent.
- Counter-local (never pushed or pulled, so no `business_id` or row-level security; only the
  counter's own SQLite holds them): PrinterProfile, PrintJob. Who changed a printer is in the
  pushed AuditEvent.
- Every synced row has a UUIDv7 primary key generated where it is created, `business_id`, and
  `created_at` (device time); the server adds `received_at`.
- Hidden, never deleted, for master data. No delete or update paths for issued bills.

### Bill numbering and power-cut safety

- A `NumberSeries` row per counter, kind (bill or credit note) and financial year holds the last
  number. Issuing a bill increments it and inserts the Bill and its lines in one SQLite
  transaction (`BEGIN IMMEDIATE`), so a power cut leaves either a complete bill or none.
- Daily tokens use a separate per-business-day counter and never touch the GST series.

### Sync protocol (HTTPS, DRF)

- `POST /api/sync/pair` with the one-time code → device token (stored hashed on the server) and
  the server CA fingerprint check described in Plan decision 3.
- `GET /api/sync/pull?cursor=…` → changed server-owned rows since the cursor, in pages.
- `POST /api/sync/push` with a batch of outbox entries → per-entry accepted or duplicate (by
  UUID); entries leave the outbox only when acknowledged.
- Device token in the `Authorization` header; revoked tokens get 401, but bills already queued
  before revocation are accepted once (spec US2 scenario 6).

### Counter processes

- `Tn25Counter` (exists): Waitress serving the cashier screen on localhost.
- `Tn25CounterWorker` (new WinSW service, `manage.py counter_worker`): outbox push, pull, print
  job queue, safety copy and nightly backup. The screen only writes rows; the worker does the
  slow work, so a hung printer or network never blocks billing.

### Server background work

Celery handles CSV exports and dashboard aggregates. Nothing on the billing path depends on it.

### Security

- PostgreSQL RLS policies keyed on `business_id`, set per request from the logged-in owner or
  device token; tested with two businesses from M1.
- PINs: salted hashes (Django password hashers), synced to the counter as hashes; 5 wrong tries
  lock PIN entry for 5 minutes, audited.
- Device tokens hashed on the server and revocable from the dashboard.
- Owner login via django-allauth, HTTPS only, rate limited.
- Single-PC mode (FR-038, FR-044): one business on SQLite, owner pages bound to 127.0.0.1
  unless the owner turns on local-network access, and the data folder's Windows ACL limited
  to the service account and Administrators.

### Testing

- Unit and property tests for GST per line, discounts before tax, variants, packing charges,
  inclusive and exclusive prices, composition scheme.
- Sync tests: same batch pushed twice; push after token revoke; pull with cursor gaps.
- Power-cut test: kill the process during bill issue in a loop; assert no skipped or repeated
  numbers (SC-006).
- Speed test (`tests/perf/`): seed 100,000 bills and 500 items, time each billing action through
  the Django test client; fail above 200 ms. Runs on the Windows CI runner and on the laptop at
  each milestone (SC-001).
- RLS test: two businesses, each sees only its own rows.

## Project Structure

### Documentation (this feature)

```text
specs/002-phase-1-counter-billing/
├── spec.md
├── plan.md
└── tasks.md        # M1 now; later milestones appended when each starts
```

### Source Code additions

```text
server/tn25/
├── core/ids.py, core/businessday.py
├── business/  menu/  seating/  billing/  sync/  printing/  audit/  dashboard/
├── templates/     # owner pages and cashier screen
├── static/vendor/htmx.min.js
└── locale/en/     # translation files
server/tests/      # per-app tests, tests/perf/
counter/
├── tn25-counter-worker.xml
└── update.ps1
deploy/
└── update.sh
```

## Complexity Tracking

None.
