<!--
Sync Impact Report
- Version change: 1.0.1 → 1.1.0 (MINOR: "Pull Request Hygiene" added under Development Workflow;
  CodeRabbit changed from a passing review to an advisory review whose major findings are fixed;
  Copilot review treated the same way)
- Reason: lessons from the first week of CI, see specs/lessons/ci-2026-12.md
- Templates updated: plan-template.md (Delivery and PR plan) ✅, tasks-template.md (Before the
  pull request phase) ✅, spec-template.md (no change) ✅, .github/pull_request_template.md ✅
- Deferred items: project licence (decide before the first paying customer)
-->

# Tn25 Constitution

Tn25 is a billing, stock, analytics and suggestions platform for hotels and stores,
starting with hotels and restaurants in Tamil Nadu, India. It must serve a single tea
stall and a multi-outlet chain with the same product. Every feature, plan and pull
request MUST comply with this constitution.

## Core Principles

### I. Offline First (NON-NEGOTIABLE)

Billing MUST never wait for the internet.

- Every counter keeps its own local database and keeps taking orders, printing tickets
  and issuing bills with no network.
- Records created at a counter carry an ID generated on the device (UUIDv7) so the
  server accepts each record exactly once, however many times it is sent.
- Bills wait in a local outbox until the server confirms them. Nothing is removed from
  the outbox before confirmation.
- No feature may add a network call to the billing path.

**Rationale**: local hotels have patchy connections; a counter that stops billing loses
sales and trust immediately.

### II. Exact Money and Tax (NON-NEGOTIABLE)

- Money is stored and exchanged as integer paise (₹262.00 = 26200). Floating point is
  forbidden for money. `Decimal` is allowed only inside calculations, with rounding
  rules stated explicitly in code and tests.
- GST is fully configurable: rate per item, tax-inclusive or tax-exclusive prices,
  CGST/SGST or IGST split, composition scheme (no tax on bill), and the business GSTIN
  printed on bills.
- Bill numbers are unique, consecutive and reset each financial year, one series per
  counter (format `A/26-27/000142`, at most 16 characters).
- Each bill line stores the price and tax in force when it was billed; later price
  changes never alter past bills.

**Rationale**: tax errors expose owners to penalties; rounding drift destroys trust in
reports.

### III. Issued Bills Are Immutable and Audited

- An issued bill is never edited or deleted. Corrections happen only by cancellation
  or credit note, each referencing the original.
- Cancelling a bill, giving a discount and reprinting an old bill require the owner's
  PIN at the counter.
- Every sensitive action (cancel, discount, reprint, price change, shift close, cash
  difference) writes an append-only audit record: who, what, when, from which device.
- A closed shift locks its bills.

**Rationale**: protects owners from cashier fraud and keeps GST records defensible.

### IV. Configure, Don't Hardcode

Hardware and business rules are settings, never assumptions: printers (direct thermal
or Windows driver, 58 mm or 80 mm, cutter, cash drawer), kitchen tickets (printer,
screen or none), waiter devices, taxes, tips and service charge (customer-optional, off
by default), bill layout and logo. Code MUST work when an optional device is absent.

**Rationale**: no two hotels are set up alike.

### V. One Product, Tea Stall to Chain

- Business → outlet → counter exists in the data model from day one.
- Every table that holds business data carries its business ID, and PostgreSQL
  row-level security enforces separation between businesses.
- A small shop sees only the basics; larger features appear through settings, not a
  different product.

**Rationale**: customers must grow without migrating.

### VI. Printing Works With Common Hardware

- Support ESC/POS thermal printers over USB (raw through the Windows spooler) and
  network (TCP 9100), plus a page mode for any printer with a Windows driver.
- A failed print never loses a bill: the bill is saved first, printed second, and can
  always be reprinted (subject to Principle III).
- Printer setup ends with a test print.

### VII. Fast at the Counter

- A walk-in bill of 5 different items, paid in cash, takes at most 8 taps from an empty
  screen to a printed bill (new bill, 5 items, pay cash, confirm).
- Billing actions respond within 200 ms, measured from tap to updated screen: open a
  bill or table, add or remove an item, change a quantity, apply a saved discount, and
  save a bill. Printing is excluded; the printer works in the background (Principle VI).
- The 200 ms limit holds on the reference counter PC (dual-core x64 CPU from 2018 or
  later, 4 GB RAM, SSD, Windows 10/11) with 100,000 bills and 500 menu items in the local
  database, and with the network unplugged.
- A change that breaks these limits on the billing path is a defect.

### VIII. Owners Own Their Data

Each business's data is separated, backed up (server daily, kept 30 days; counter
nightly, last 7 kept) and exportable by the owner. Processing follows India's Digital
Personal Data Protection Act 2023. Personal data is collected only when a feature needs
it.

### IX. Built for Tamil Nadu

Rupees with Indian digit grouping (₹1,00,000), Asia/Kolkata time, Indian financial year
(April–March), and the Tamil calendar and festivals as first-class inputs for analytics
and predictions. Text is written so Tamil can be added without rework (no hard-coded
user-facing strings outside translation files).

### X. Spec First, Always Tested

- Every change starts from a spec in `specs/` and every pull request links it. Trivial
  fixes may use the `no-spec` label instead.
- Money, tax, bill numbering and sync logic MUST have automated tests, including
  property-based tests for GST rounding, before merge.
- Tests for a behaviour are written before or with the code, never after merge.

### XI. Secure Supply Chain

- Every release ships a CycloneDX SBOM for the server and counter bundles, scanned for
  known vulnerabilities.
- Pull requests are scanned for vulnerable dependencies, leaked secrets and licences.
  GPL and AGPL dependencies are not allowed.
- From the first release delivered to a real hotel, releases are signed keyless
  (Sigstore) with build provenance, and installers refuse unsigned or altered bundles.
- GitHub Actions are pinned to commit SHAs, run with minimum permissions, and never use
  `pull_request_target`. Long-lived secrets are avoided; any that exist live only in a
  protected release environment.

## Technology Constraints

- **Server and counter**: one Python 3.12 / Django 5.2 LTS code base running in two
  modes. Server mode uses PostgreSQL; counter mode uses SQLite and runs as a Windows
  service with a full-screen browser screen.
- **API**: Django REST Framework with an OpenAPI description.
- **Screens**: Django templates with HTMX; Apache ECharts for charts.
- **Background work**: Celery with Redis.
- **Native apps** (Flutter for Windows and Android) are phase 7 only.
- **MVP hosting**: native install on a Raspberry Pi (no Docker); Docker Compose arrives
  with cloud or hosted deployment.
- **Tooling**: uv, ruff, mypy, pytest. New runtime dependencies need a stated reason in
  the plan and a compatible licence.

## Development Workflow and Quality Gates

- Branches: feature branch → pull request into `develop` → release pull request into
  `main`, tagged `vX.Y.Z`. Commit messages and PR titles follow Conventional Commits.
- Required before merge into `develop` or `main`: CI (lint, types, tests), security
  checks, PR checks (title, spec link, description), and the SonarCloud quality gate.
- CodeRabbit and Copilot review pull requests and are advisory: their major and critical
  findings and any real bug they find are fixed before merge; minor points may be carried
  to the next milestone's tasks with the PR number.
- Each plan's Constitution Check lists every principle above and states how the feature
  complies or why an exception is justified (recorded under Complexity Tracking).

### Pull Request Hygiene

- The author runs `.github/scripts/pre_pr_check.py` (title, description, spec link or
  `no-spec`, base branch, size, lock file) and the local lint, type and test commands before
  opening a pull request, and again before each push to an open one.
- Milestones are tried on the Pi server and the Windows counter before their pull request
  is opened.
- A pull request stays under 100 reviewable files, and should stay under 60. A larger
  milestone is opened as a planned series of smaller pull requests.
- Review fixes are pushed in one batch per review round; a third round is avoided by
  carrying non-bug minor points forward.
- Every package imported at runtime is a direct dependency, and every file that records the
  version is listed in `release-please-config.json`.

## Governance

- This constitution overrides other practices and documents in this repository.
- Amendments require a pull request that explains the change, updates dependent
  templates and docs, and is approved by the project owner (Prabha).
- Versioning: MAJOR for removing or redefining a principle, MINOR for adding a
  principle or section, PATCH for wording fixes.
- Reviewers (human and CodeRabbit) check compliance on every pull request. Runtime
  development guidance lives in `CLAUDE.md` and `docs/`.

**Version**: 1.1.0 | **Ratified**: 2026-11-28 | **Last Amended**: 2026-12-02
