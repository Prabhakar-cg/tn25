# Tasks: Phase 1 — Counter Billing

**Input**: [spec.md](./spec.md), [plan.md](./plan.md)

**Organisation**: one section per milestone. Tasks for M2–M6 are written when each milestone
starts, so they reflect what was learned in the one before. Tests are written with (or before)
the code in every task (Principle X).

Format: `[ID] [P?] [Story] Description`. `[P]` = can be done in parallel with other `[P]` tasks.

---

## M1 — Menu and setup (US1, US2 pairing and pull)

**Goal**: the owner sets up a hotel on the Pi, pairs the laptop, and the counter holds a full
offline copy of the menu, tables, staff and settings.

**Done when**: on the Pi, the demo hotel loads; the owner edits it on the owner pages; the
laptop pairs with code and fingerprint check; with the network unplugged the counter still
shows the menu; a price change on the dashboard reaches the counter within 60 seconds of
reconnecting.

### Foundations

- [ ] T101 [P] `tn25/core/ids.py`: UUIDv7 generator with tests (ordering, uniqueness,
  version bits)
- [ ] T102 [P] `tn25/core/businessday.py`: business day for a timestamp and cutoff (default
  04:00 Asia/Kolkata), with tests around midnight, cutoff and 1 April
- [ ] T103 Base model `BusinessOwned` (UUIDv7 pk, `business_id`, `created_at`, `updated_at`,
  `hidden`) and a manager that always filters by the current business
- [ ] T104 Add dependencies (django-allauth, django-htmx) with licences noted; vendor
  `htmx.min.js` with its SHA-256 in `static/vendor/README.md`
- [ ] T105 Translation setup: `locale/en/`, `{% translate %}` in templates, a test that fails on
  untranslated literal strings in templates

### US1 — Owner sets up the hotel

- [ ] T110 [US1] `business` app: Business (name, address, phone, GSTIN, FSSAI, GST scheme,
  header, footer, settings JSON for cutoff and tokens), Outlet, Counter, Staff (role, PIN hash,
  active); migrations; GSTIN format, check digit and state-33 warning with tests
- [ ] T111 [US1] PostgreSQL row-level security: migration creating policies on every
  `BusinessOwned` table, middleware setting `app.business_id` per request; test with two
  businesses (CI PostgreSQL job)
- [ ] T112 [P] [US1] `menu` app: Category, MenuItem (short name, code, price paise, inclusive
  flag, GST rate, HSN/SAC default 996331, packing charge paise), Variant (suffix, price,
  packing charge); validation tests (non-negative paise, rate list editable)
- [ ] T113 [P] [US1] `seating` app: Area, Table; tests
- [ ] T114 [US1] Owner login with django-allauth (email + password, rate limit, HTTPS-only
  cookies in server mode); first-login setup page for business details
- [ ] T115 [US1] Owner pages (HTMX, phone-friendly, minimal): business and GST, categories,
  items with variants, areas and tables, cashiers and owner PIN; hide instead of delete; view
  tests for each page including cross-business access denied
- [ ] T116 [US1] `audit` app: append-only AuditEvent (no update/delete at model and database
  level), recorded for price and GST changes; tests
- [ ] T117 [US1] Demo hotel loader `manage.py load_demo_hotel` (about 40 TN items with variants,
  2 areas, 8 tables, 2 cashiers, owner PIN); refuses if the business has any bills; test

### US2 — Pairing and pull sync

- [ ] T120 [US2] `sync` app: Pairing (one-time code, 15-minute expiry, single use), DeviceToken
  (hashed, revocable); owner page "Pair a counter" showing code and CA fingerprint; tests for
  expiry, reuse and revoke
- [ ] T121 [US2] `POST /api/sync/pair` and `GET /api/sync/pull?cursor=` (DRF, OpenAPI
  documented, paged, server-owned models only, hidden rows included); API tests
- [ ] T122 [US2] Counter pairing screen: enter server address and code, fetch the CA over the
  pairing call, show its fingerprint for the owner to confirm, store the CA bundle and token;
  billing blocked until the first full pull completes
- [ ] T123 [US2] Counter pull client: applies pages in one transaction per page, stores the
  cursor, server wins for master data; tests with a fake server (cursor gaps, repeated pages)
- [ ] T124 [US2] `Tn25CounterWorker` service: `manage.py counter_worker` loop (pull every 60 s,
  configurable), `counter/tn25-counter-worker.xml`, install.ps1 installs both services; DryRun
  test in CI
- [ ] T125 [US2] Counter status bar on every screen: online/offline since, last sync, items
  waiting; "Sync now" button
- [ ] T126 [US2] Clock check on each sync: warn above 5 minutes, block billing above 1 hour
  (configurable); tests

### Trying it

- [ ] T130 [P] `deploy/update.sh <branch>`: back up PostgreSQL, fetch and check out the branch,
  re-run `setup.sh`, print `/healthz`; shellcheck clean; CI run on the arm64 job
- [ ] T131 [P] `counter/update.ps1 -Branch <branch>`: back up SQLite, fetch and check out,
  re-run `install.ps1`, print `/healthz`; PSScriptAnalyzer clean; `-DryRun` in CI
- [ ] T132 Try M1 with Prabha on the Pi and laptop (see Done when); fix what comes up
- [ ] T133 Open the M1 pull request into `develop` after Prabha's OK

---

## M2 — First bills (US3, US2 push)

Tasks written when M1 is merged.

## M3 — Tables and kitchen (US4)

Tasks written when M2 is merged.

## M4 — Control (US5, US6)

Tasks written when M3 is merged.

## M5 — Real printers (US7)

Tasks written when M4 is merged.

## M6 — Dashboard (US8)

Tasks written when M5 is merged.
