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

- [x] T101 [P] `tn25/core/ids.py`: UUIDv7 generator with tests (ordering, uniqueness,
  version bits)
- [x] T102 [P] `tn25/core/businessday.py`: business day for a timestamp and cutoff (default
  04:00 Asia/Kolkata), with tests around midnight, cutoff and 1 April
- [x] T103 Base model `BusinessOwned` (UUIDv7 pk, `business_id`, `created_at`, `updated_at`,
  `hidden`). Built as explicit `business=` filters in every view plus PostgreSQL row-level
  security as the safety net (T111), instead of a filtering manager, which would hide rows from
  migrations, admin and sync code that must see them
- [x] T104 Add dependencies (django-allauth, django-htmx) with licences noted; vendor
  `htmx.min.js` with its SHA-256 in `static/vendor/README.md`
- [x] T105 Translation setup: `locale/en/`, `{% translate %}` in templates, a test that fails on
  untranslated literal strings in templates

### US1 — Owner sets up the hotel

- [x] T110 [US1] `business` app: Business (name, address, phone, GSTIN, FSSAI, GST scheme,
  header, footer, settings JSON for cutoff and tokens), Outlet, Counter, Staff (role, PIN hash,
  active); migrations; GSTIN format, check digit and state-33 warning with tests
- [x] T111 [US1] PostgreSQL row-level security: policies on every `BusinessOwned` table (plus
  business and sync clock), installed after each migrate, forced on the table owner;
  middleware setting `tn25.business_id` per request; test with two businesses (CI PostgreSQL job)
- [x] T112 [P] [US1] `menu` app: Category, MenuItem (short name, code, price paise, inclusive
  flag, GST rate, HSN/SAC default 996331, packing charge paise), Variant (suffix, price,
  packing charge); validation tests (non-negative paise, rate list editable)
- [x] T113 [P] [US1] `seating` app: Area, Table; tests
- [x] T114 [US1] Owner login with django-allauth (email + password, rate limit, HTTPS-only
  cookies in server mode); first-login setup page for business details
- [x] T115 [US1] Owner pages (HTMX, phone-friendly, minimal): business and GST, categories,
  items with variants, areas and tables, cashiers and owner PIN; hide instead of delete; view
  tests for each page including cross-business access denied
- [x] T116 [US1] `audit` app: append-only AuditEvent (no update/delete at model and database
  level), recorded for price and GST changes; tests
- [x] T117 [US1] Demo hotel loader `manage.py load_demo_hotel` (about 40 TN items with variants,
  2 areas, 8 tables, 2 cashiers, owner PIN); refuses if the login already has a business at
  all (stricter than "has bills"); test

### US2 — Pairing and pull sync

- [x] T120 [US2] `sync` app: Pairing (one-time code, 15-minute expiry, single use), DeviceToken
  (hashed, revocable); owner page "Pair a counter" showing code and CA fingerprint; tests for
  expiry, reuse and revoke
- [x] T121 [US2] `POST /api/sync/pair` and `GET /api/sync/pull?cursor=` (DRF, OpenAPI
  documented, paged, server-owned models only, hidden rows included); API tests
- [x] T122 [US2] Counter pairing screen: enter the server address, fetch the CA (no secret in
  it), show its fingerprint for the owner to compare, and only then send the code over a link
  verified with that CA; store the CA and token; billing blocked until the first full pull
  completes
- [x] T123 [US2] Counter pull client: applies all pages of one run in one transaction (so rows
  may arrive in any order and a failed run changes nothing), stores the cursor, server wins for
  master data; tests with a fake server (several pages, reversed order, failure, repeated pages)
- [x] T124 [US2] `Tn25CounterWorker` service: `manage.py counter_worker` loop (pull every 60 s,
  configurable), `counter/tn25-counter-worker.xml`, install.ps1 installs both services; DryRun
  test in CI
- [x] T125 [US2] Counter status bar on every screen: online/offline since, last sync, items
  waiting; "Sync now" button
- [x] T126 [US2] Clock check on each sync: warn above 5 minutes, block billing above 1 hour
  (configurable); tests

### Trying it

- [x] T130 [P] `deploy/update.sh <branch>`: back up PostgreSQL, fetch and check out the branch,
  re-run `setup.sh`, print `/healthz`; shellcheck clean. `setup.sh` also publishes Caddy's
  local CA for pairing (checked on the arm64 CI job); `update.sh` itself is tried on the Pi
- [x] T131 [P] `counter/update.ps1 -Branch <branch>`: back up SQLite, fetch and check out,
  re-run `install.ps1`, print `/healthz`; PSScriptAnalyzer clean; `-DryRun` in CI
- [x] T132 Try M1 with Prabha on the Pi and laptop (see Done when); fix what comes up. Done
  2026-11-30: pairing, pull sync and the menu worked. Fixes from the trial: the counter runs on
  python.org's signed Python (Smart App Control blocked uv's unsigned build), uv uses the
  Windows certificate store (Norton inspects HTTPS), and empty categories say so
- [x] T133 Open the M1 pull request into `develop` after Prabha's OK (PR #8, merged 2026-11-30)

---

## M2 — First bills (US3, US2 push)

**Goal**: a cashier logs in with a PIN, opens a shift, and issues General and Parcel bills paid
in cash, with the network unplugged. Bills print on the laptop and reach the Pi exactly once
when the network returns.

**Done when**: on the laptop, with Wi-Fi off, a cashier opens a shift and issues 10 General and
Parcel bills (one with a packing charge, one with change given); each prints; numbers run
`A/26-27/000001` upwards with no gaps; Wi-Fi back on, all 10 appear on the owner pages within
2 minutes, once each; the speed test passes on the laptop.

**Not in M2** (later milestones): kitchen tickets and daily tokens (M3), shift close with note
count, owner PIN actions, cancel, discount, reprinting bills from earlier shifts and cash out
(M4; reprints within the current shift are in M2, T226), ESC/POS printers (M5), and the rest of
the dashboard (M6): last-sync time, audit list, CSV bills and GST summary exports and CSV menu
import. M2 already shows today's sales on the owner home page.

### Foundations

- [x] T210 [P] `tn25/billing/calc.py`: pure functions for a bill: per-line GST (inclusive and
  exclusive prices), variants, quantity, packing charge line on Parcel bills taxed at the item
  rate, composition scheme (no GST), CGST/SGST split, totals in paise with no rounding.
  Property tests (Hypothesis): totals equal the sum of lines, CGST + SGST equals line GST,
  inclusive prices never change the amount the guest pays
- [x] T211 [P] `billing` app models (counter-owned, UUIDv7, `business_id`, device
  `created_at`): Shift (opened by, opening cash, status), Order and OrderLine (frozen name,
  variant, price, GST rate, packing charge at the time of adding), Bill and BillLine (frozen
  copies, number, type, cashier, shift, totals), Payment (cash received, change), NumberSeries
  (counter, kind, financial year, last number). Bills have no update or delete path: model and
  database guards, with tests
- [x] T212 Bill issue service: one SQLite `BEGIN IMMEDIATE` transaction takes the next number,
  writes Bill, lines, Payment and the outbox entries, so a bill is either whole with its number
  or absent. Financial year change on 1 April starts a new series. Tests: concurrent issue,
  1 April midnight, clock moved backwards
- [x] T213 Power-cut test (SC-006): a subprocess issues bills in a loop and is killed at random
  points 100 times; afterwards numbers have no gaps or repeats and every bill is complete

### Cashier screen (US3)

- [x] T220 [US3] Cashier PIN login at the counter, offline, against synced PIN hashes; 5 wrong
  tries lock PIN entry for 5 minutes; idle lock after the business's minutes (default 5);
  unlock with any cashier's PIN switches the user. Audited. Tests
- [x] T221 [US3] Open shift: billing blocked until a shift is open with an opening cash amount;
  one open shift per counter; the shift belongs to the business day it opened in. Tests
- [x] T222 [US3] Billing screen (HTMX): General or Parcel; category tabs and item buttons (one
  per variant); always-focused code box with `*n` quantity; search by short name or name;
  tap adds 1 or increases quantity; remove or change quantity before issue without a PIN;
  sold-out and hidden items greyed and refused; kitchen note per line. Keyboard: F-keys for
  General, Parcel, Pay and Clear
- [x] T223 [US3] Sold-out switch at the counter: "sold out today" (resets at the next business
  day) and "off until switched back"; works offline, audited, pushed to the server; the
  server shows it on the owner menu page
- [x] T224 [US3] Pay cash: optional amount received shows change; confirm issues the bill
  (T212), then queues the print; the screen is ready for the next bill without waiting for the
  printer
- [x] T225 [US3] Bill print (page mode for M2): bill layout per FR-032 (business, GSTIN, FSSAI,
  number, date, type, cashier, lines, taxable value, CGST/SGST by rate, total, footer; PARCEL
  marked; packing charge line), 80 mm and 58 mm widths, long names wrapped. Decided
  2026-11-30: in M2 the bill prints from the counter window to the Windows default printer
  (browser print), after the bill is saved; the screen is free for the next bill straight
  away. Background printing by the worker comes with ESC/POS in M5
- [x] T226 [US3] Recent bills list for the current shift on the counter (number, time, type,
  total, print status) with Print again for the current shift only (earlier shifts need the
  owner PIN, M4). Print status arrives with the print queue in M5: the browser print dialog
  does not report whether the page came out
- [x] T223 done: counter switches (an append-only row per press), pushed with T230, shown as
  "sold out" on the owner menu page

### Push sync (US2)

- [x] T230 [US2] Counter outbox: OutboxEntry written in the same transaction as each
  counter-owned row (bills, lines, payments, shifts, sold-out switches, audit events); status
  bar shows items waiting
- [x] T231 [US2] `POST /api/sync/push`: batches of up to 100, each entry accepted or duplicate
  by UUID, validated against the device's business and counter, stored with `received_at`;
  revoked tokens refused except for entries created before the revoke time (spec US2
  scenario 6); RLS keeps businesses apart. API tests: same batch twice, out-of-order entries,
  wrong business, after revoke
- [x] T232 [US2] Worker push loop: a few seconds after each bill, batches of 100, entries
  removed only after the server confirms, back-off capped at 5 minutes; tests with a fake
  server that fails, times out and answers twice
- [x] T233 [US2] Safety copy every 15 minutes while unsent records exist, and the nightly
  SQLite backup keeping the last 7 (FR-041), both by the worker into `C:\ProgramData\Tn25\backups`
- [x] T234 [US2] Owner pages: a simple Bills list (date, number, type, total, cashier, received
  time) and bill detail, so pushed bills can be checked on the Pi. Totals and exports stay in M6

### Speed and trying it

- [x] T240 Speed test `tests/perf/`: seed 100,000 bills and 500 items; time add item, change
  quantity and issue through the test client; fail above 200 ms. Runs in CI on Windows and on
  the laptop (SC-001)
- [x] T241 Demo hotel loader: add a cashier with a known PIN and parcel packing charges on a
  few items (already there from M1: Priya and Karthik, PIN 1111; ₹5 packing on Meals and
  Biryani)
- [x] T242 Try M2 with Prabha on the Pi and laptop (see Done when); fix what comes up. Done 2026-12-01: counter 0002 migration restored (0003 added), demo hotel +10 dishes with --add-missing, trial scenario automated in tests/test_m2_trial.py
- [x] T243 Open the M2 pull request into `develop` after Prabha's OK

### Carried over from the PR #8 review (deferred by Prabha)

- [x] T200 Detect a local clock change while offline (store a monotonic reading with each drift
  measurement) so the clock status and billing block do not wait for the next pull.
- [x] T201 Item codes unique per business across items and variants at the database level, or
  a per-business lock held from the code check to the save. Done as the lock: the business
  row is held from the check to the save.
- [x] T202 One pull at a time on a counter (lock), saving only the fields each pull owns and
  never clearing a "Sync now" request made during a pull. The field saving and "Sync now" parts
  were done with T232; the lock is a flag on the counter's settings row, claimed in one update.
- [x] T203 Pairing throttle shared across gunicorn workers (Redis cache) and per client behind
  Caddy (`NUM_PROXIES`). Done with a file cache in the data folder (no Redis needed) and
  `NUM_PROXIES` 1 on the server.
- [x] T204 System check that warns when the server's database role is a superuser or has
  BYPASSRLS.
- [x] T205 Decide whether counter timings stay as database settings or also read environment
  defaults; record it in plan.md. Decided: database settings only (plan decision 9).
- [x] T206 Translate the `load_demo_hotel` messages if it becomes owner-facing. Decided: it
  stays a tool for Prabha only, so its messages stay in English.

## M3 — Tables and kitchen (US4)

**Goal**: the cashier runs dine-in tables: open a table, send items to the kitchen in rounds,
remove a sent item with the owner PIN (a CANCELLED ticket prints), move the order to another
table, print the bill, record cash and see the table free again. General and Parcel bills get
an optional daily token and a kitchen ticket when the counter prints them.

**Done when**: on the laptop, tables T1 and T3 each get two kitchen rounds (tickets print to
PDF with table, round, time, new items and notes); one sent item is removed with the owner PIN
and a CANCELLED ticket prints; T3 moves to T5; both bills print, cash is recorded and the tables
show free; with tokens on, a General bill prints token 1 and the next one token 2; everything
reaches the Pi once.

**Not in M3**: cancelling a printed bill and adding to it afterwards (M4: owner-PIN cancel and a
new bill), discounts, shift close, a separate kitchen printer (M5: until then tickets print to
the Windows default printer like bills), merging and splitting tables (out of phase 1).

Decided 2026-12-01: Print bill on a table first sends any items not yet sent to the kitchen as a
last round (its ticket prints with the bill). Kitchen tickets and tokens are settings of each
counter, not the whole business, so branches can differ later.

### Data

- [x] T310 [US4] Models: KitchenTicket (round or cancel, round number, table, token, cashier,
  approver and reason for a cancel) and KitchenTicketLine (frozen name, quantity, note), both
  pushed and never changed; OrderLine gets the round it was sent in and a removed flag; Order
  gets a Paid status (billed means bill printed, waiting for cash; earlier bills migrated);
  Bill gets an optional token; Counter gets "kitchen tickets: print or none" (default none) and
  "token numbers" (moved from Business, value copied). Tests
- [x] T301 [US4] (carried from PR #9) Push OrderLine with the kitchen rounds: a line is queued
  when it is sent, removed or billed; edits before that stay on the counter; a sent line is
  never deleted. Server stores OrderLine, KitchenTicket and KitchenTicketLine. Tests

### Services

- [x] T311 [US4] `billing/kitchen.py`: send to kitchen (one ticket with only the unsent lines,
  next round number), remove sent quantity with owner PIN and reason (CANCELLED ticket, audit),
  move an open order to a free table (audit). One order per table at a time. Tests
- [x] T312 [US4] `issue_bill` without payment for tables (unsent items sent first), then
  `record_payment` marks the order paid and frees the table; General and Parcel bills are paid
  on issue as before, get a kitchen ticket when the counter prints them, and a token (restarts
  at 1 each business day, per counter) when tokens are on. Tests
- [x] T313 Owner PIN check at the counter: any owner's PIN, sharing the 5-tries lockout. Tests

### Screens

- [x] T320 [US4] Tables screen (F5): tables by area showing free, ordering or bill printed,
  running total and minutes since opened; tap to open the table on the billing screen
- [x] T321 [US4] Table order on the billing screen: sent lines marked with their round and
  locked, new lines editable; Send to kitchen, Print bill, Move table; after the bill prints,
  Record cash with quick notes and change; adding items to a printed bill is refused
- [x] T322 [US4] Kitchen ticket print page (large table or token, round, time, cashier, lines,
  notes; CANCELLED tickets marked); bill shows the token large; General/Parcel bill and its
  ticket print as one job
- [x] T323 Owner Counters page: kitchen tickets and token settings per counter
- [x] T302 (carried from PR #9) Fix the pay-guard comment in `counter/billing_views.py`:
  ₹100 crore in paise is 12 digits, not 11

### Trying it

- [x] T340 Demo hotel: a new demo hotel's counter prints kitchen tickets. An existing demo
  hotel keeps its settings (`--add-missing` adds dishes only): turn them on on the Counters page
- [x] T341 Trial scenario automated in `tests/test_tables_kitchen.py` (plus
  `tests/test_m3_migrations.py` for M2 data); speed test covers the tables screen and Send to
  kitchen (100,000 bills: slowest 105 ms in the cloud). Same dish from several rounds is one
  bill line unless its kitchen note differs
- [x] T344 From the trial: the billing screen redraws its item buttons by itself when a sync
  brings menu changes (an item hidden on the owner pages stayed on screen until a reload)
- [x] T342 Try M3 with Prabha on the Pi and laptop (see Done when); fix what comes up. Done 2026-12-01: the item grid now redraws itself after a sync (T344)
- [x] T345 PR #11 review: line and clear check and write in one transaction; a failed menu
  redraw is retried; the tables screen loads open tables' lines in one query and the speed
  test times a busy floor (12 of 20 tables taken); property test for a dish split across
  rounds and a test that tokens are kept apart per counter
- [x] T343 Open the M3 pull request into `develop` after Prabha's OK

### Carried over from the PR #9 review

- [x] T300 Clock check across restarts (done in PR #9): the drift is saved with the system's
  boot id (Windows `BootId`, Linux `boot_id`), so any restart shows whatever the new uptime.
  A drift saved without an id counts as another boot. Only on a system that gives no boot id
  at all (not expected on Windows 10/11, which CI confirms has `BootId`) is the worker's
  uptime noted at least once a minute (`clock_seen_mono`) the fallback; there a restart is
  missed if the worker first runs later than the previous boot's last noted uptime, billing
  may then block, and the next sync clears it. After a restart the saved drift is used and the check
  moves onto the new boot; the `clock_block_seconds` billing block is unchanged. Tests:
  `test_a_new_boot_id_is_a_restart_whatever_the_uptime` and the other restart tests.

## M4 — Control (US5, US6)

**Goal**: the owner keeps control of money at the counter. Cancelling a bill, giving a
discount and reprinting an older bill need the owner PIN and a reason; a mistake found after
the shift is closed is put right with a credit note. The cashier records cash taken out,
closes the shift by counting notes, and the owner can close the day early or pause new orders.

**Done when**: on the laptop, a bill is cancelled with the owner PIN (its number kept, a
CANCELLED copy prints, it shows cancelled with who, when and why on the Pi); a printed table
bill is cancelled and the table goes back to ordering so an item can be added and a new bill
printed; a 10% discount is approved and GST is worked out on the discounted value; a bill from
this shift reprints marked DUPLICATE without a PIN and one from an earlier shift needs it;
₹200 is taken out for a supplier; the shift closes ₹50 short with a reason and the shift report
prints; a credit note is issued for part of a bill from the closed shift; the day is closed
early and the next shift starts the next business day; pause stops new orders until resumed;
everything reaches the Pi once.

**Not in M4**: refunds by any method other than cash (phase 2 brings UPI), printing on the real
thermal printer (M5), owner-page reports beyond the bill and shift lists (M6).

**Delivery**: about 45 reviewable files, so one PR into `develop` (constitution: Pull Request
Hygiene). If it grows past 60, it is split into US5 (cancel, discount, reprint, credit notes)
then US6 (cash out, shift close, close day, pause), each merged before the next is opened.

### Data

- [x] T401 [US5] Models: BillCancel (one per bill: shift, cashier, approving owner, reason, cash
  refunded), CreditNote and CreditNoteLine (own number series `ACN/…`, original bill and lines,
  frozen amounts, approver, reason, shift that paid the refund); Order gets a discount (percent
  or flat, approving owner, reason); Bill and BillLine get the discount; a bill's order may
  carry a second bill after a cancel. All new rows pushed, never changed, and guarded by the
  database triggers like bills. Tests
- [x] T402 [US6] Models: CashOut (amount, reason, cashier), CashCount (notes ₹500 to ₹10 and
  coins, counted, expected, difference, reason) and DayEvent (close day, pause, resume, with
  the approving owner). Tests

### Services

- [x] T410 [US5] Discounts before tax: percent or flat on the whole bill, spread over the lines
  in proportion (largest remainder, to the paisa), GST on the discounted value, inclusive and
  exclusive prices, packing lines included. Property tests
- [x] T411 [US5] Cancel a bill of the open shift with the owner PIN and a reason: number kept,
  cash paid back out of the drawer, audit. A printed unpaid table bill goes back to ordering
  on its table (kitchen history kept) so items can be added and a new bill printed. Tests
- [x] T412 [US5] Credit note for a bill of a closed shift, for all or some quantities of its
  lines, never more than was billed; amounts prorated so that crediting everything gives back
  the bill to the paisa; refund paid from the open shift. Tests
- [x] T413 [US6] Cash out with a reason; expected cash = opening + cash paid for this shift's
  bills − cancelled − credit note refunds − cash out. Close shift with the note count: blocked
  while a printed bill is unpaid, reason required for a difference of ₹1 or more, bills locked
  against cancel afterwards, tables still ordering carry over. Tests
- [x] T414 [US6] Close day (owner PIN, no open shift, no unpaid bill): the next shift starts the
  next business day and sold out resets; pause and resume (owner PIN) stop new orders while
  open tables can still be billed and paid. Audit. Tests

### Screens

- [x] T420 [US5] Discount on the order panel (percent or ₹, reason, owner PIN); shown on the
  panel and the printed bill; removable before the bill is issued
- [x] T421 [US5] Bills this shift: Cancel (reason, owner PIN) prints a CANCELLED copy; reprints
  of a bill already printed are marked DUPLICATE; Find a bill from an earlier shift by number,
  reprint it with the owner PIN, or issue a credit note for chosen lines (prints)
- [x] T422 [US6] Cash out page; Close shift page with the note-wise count, expected against
  counted, the difference and its reason, unpaid bills listed; shift report prints
- [x] T423 [US6] Close day (day report prints) and Pause/Resume, with the owner PIN; a paused
  counter shows it on every screen
- [x] T424 [US5][US6] Owner pages: bills show cancelled (who, when, why), discounts and credit
  notes; a Shifts page lists each shift's expected, counted, difference and reason

- [x] T425 From the trial: "Sync now" puts records the server refused back in the queue.
  Two order lines from the M3 trial were refused because the Pi still ran pre-M3 code when
  the laptop sent them, and refused records used to stay aside for good. The banner now
  says to update the server, then press Sync now
- [x] T426 From the trial (2026-12-03): a shift left open since 1 Dec filed the 3 Dec bill
  under 1 Dec, so the owner's Today page showed nothing. Once a shift is past its business
  day the counter refuses new bills and the bill screen asks to close it (spec edge case
  "Shift left open past the end of its business day")

### Carried over from the PR #11 review

- [x] T400 Property test for the outbox: generated sequences of sends, removals and bills on
  several tables always queue KitchenTicket before its OrderLines and KitchenTicketLines,
  and the server accepts every batch in order

Built 2026-12-03, notes:

- The M2 paper width setting stays on the counter settings (page mode reads it); saving the bill
  printer copies its width there, so the two never differ.
- Jobs are queued right after the bill is saved rather than inside its transaction: a job is
  only a request to print, and a bill without a job is still reprinted from Bills this shift.
- A job left "printing" for over 2 minutes (worker stopped mid-print) shows "Not printed".
- 452 tests pass. Speed with 100,000 bills: add and pay with a thermal printer set, median
  27.6 ms (26.7 ms in page mode); Bills this shift with print status, median 28.2 ms.

### Before the pull request

- [x] T430 Trial scenario automated (`tests/test_control.py`, ending with everything pushed
  to the server); T400 in `tests/test_outbox_order.py`; speed test covers discount and cancel
  with the owner PIN, finding a bill and the shift pages with 100,000 bills (slowest 139 ms)
- [x] T431 Try M4 with Prabha on the Pi and laptop (see Done when); fix what comes up
- [x] T432 Local checks (ruff, mypy, makemigrations --check, pytest), self-review against
  `.coderabbit.yaml`, `pre_pr_check.py`; open the PR after Prabha's OK

## M5 — Real printers (US7)

**Goal**: bills, kitchen tickets and reports print on real thermal printers. The owner sets up
the bill printer and an optional kitchen printer at the counter (USB through Windows, a network
printer by IP, or any Windows printer in page mode), with paper width, cutter, cash drawer and
logo, and checks each with a test print. Printing runs in the background: a printer that is off
never stops billing, and a bill that did not print shows "Not printed — Retry".

**Done when** (decided 2026-12-03: no thermal printer yet, so M5 is tried with stand-ins): on
the laptop, a network bill printer and a network kitchen printer are set up by IP pointing at
two fake printers on the Pi (`manage.py fake_printer`), and each test print arrives with the
header, a sample bill and a cut (seen in the PNG preview and the saved ESC/POS bytes); a wrong
IP shows a clear error within 5 seconds; a General bill prints on the bill printer with a
drawer pulse and sends its kitchen ticket to the kitchen printer; with the fake printer stopped
a bill is still saved, shows "Not printed — Retry", and prints after it is started again
without a PIN; with "Kitchen tickets: none" no ticket prints and the order is still marked
sent; a 58 mm profile prints the same bill narrower; Windows raw mode is set up against the
"Generic / Text Only" driver printing to a file; Microsoft Print to PDF still works in page
mode. The check on a real 80 mm USB printer waits until one is bought (a later task).

**Not in M5**: QR codes and UPI on the bill
(phase 2), more than one bill printer or kitchen stations per category (phase 6), owner-page
printer settings (printers belong to the counter PC).

**Delivery**: about 35 reviewable files, so one PR into `develop`. If it grows past 60, it is
split into the encoder, transports and queue (T501–T514) then the screens (T520–T523).

Decided 2026-12-03 (by Claude, from the spec and constitution):

- Printer profiles are kept on the counter, not pulled from the server as the plan first said.
  They describe the printers wired to this PC and the Windows printer names only the PC knows,
  and the spec has the owner set them up at the counter. Each change is an audit event that is
  pushed, so the Pi still shows who changed what.
- A small ESC/POS encoder of our own (initialise, align, bold, double size, cut, drawer pulse,
  raster logo) instead of python-escpos, which pulls in pyusb, qrcode, PyYAML and more for
  features phase 1 does not use (constitution: secure supply chain). Pillow stays, for the logo.
- Page mode keeps printing from the cashier window as in M2, because a Windows service cannot
  drive a page printer's dialog. Raw ESC/POS jobs (USB spooler and TCP 9100) go through the
  worker.

### Data

- [x] T501 [US7] PrinterProfile (counter only): role (bill or kitchen), connection (Windows raw,
  network, Windows page), Windows printer name, host and port (9100), paper width (58 or 80 mm,
  32 or 48 characters), cutter, cash drawer, logo (stored as a 1-bit image sized to the paper).
  One bill printer and zero or one kitchen printer per counter (FR-031). The M2 paper width
  setting moves into the bill profile; a counter with no profile prints in page mode as today.
  Tests
- [x] T502 [US7] PrintJob (counter only, never pushed): what to print (bill, duplicate,
  cancelled bill, kitchen ticket, cancelled kitchen ticket, credit note, shift report, day
  report, test), the record it prints, printer, status (waiting, printing, printed, failed),
  tries, last error, times. Jobs are queued right after the transaction that saves the bill
  (FR-021 covers the bill and its number; see the note below). Tests

### Printing services

- [x] T510 [US7] Receipt layout as text lines for a given width: one builder each for the bill
  (every FR-032 field, CANCELLED and DUPLICATE stamps, discount, token, PARCEL), kitchen ticket,
  credit note, shift and day reports; the same content as the page templates. Golden tests at
  32 and 48 characters, including long item names and ₹1,00,000 totals
- [x] T511 [US7] ESC/POS encoder: initialise, code page, align, bold, double height and width,
  feed, partial cut, drawer pulse, raster logo (GS v 0) from Pillow. Golden byte tests
- [x] T512 [US7] Transports: TCP 9100 with a 5-second connect and write timeout; Windows raw
  spooler through pywin32 (`StartDocPrinter` RAW), Windows only and imported lazily so tests and
  the Pi never need it; a list of installed Windows printers. Clear errors ("No printer at
  192.168.1.50", "Printer is offline or out of paper"). Tests with a local socket and a fake
  spooler
- [x] T513 [US7] Worker print queue: each tick sends waiting jobs oldest first, one at a time
  per printer, with one quick retry; a failure marks the job failed with its error and the
  next jobs still go (a dead kitchen printer never holds up bills). Retry puts a failed job
  back in the queue. Page-mode jobs are left to the window. Tests
- [x] T514 [US7] Cash drawer opens on a paid cash bill when the bill printer has a drawer, never
  on reprints, table bills printed before cash, or cancelled copies. Kitchen tickets go to the
  kitchen printer, or the bill printer when there is none, or nowhere with "Kitchen tickets:
  none" (the order is still marked sent). Tests

- [x] T515 [US7] Tamil printed as an image (decided 2026-11-28): any line the printer's code page
  cannot print (a Tamil item name or business name) is drawn with a bundled Noto Sans Tamil font
  (SIL OFL) into a raster line; everything else stays text. Golden image tests

### Screens

- [x] T520 [US7] Printer setup at the counter (owner PIN): choose connection, pick an installed
  Windows printer or type an IP, paper width, cutter, drawer, logo upload (PNG or JPG, resized
  and dithered); Test print sends the header, a sample bill and a cut and shows the result or
  the error within 5 seconds. Audited and pushed
- [x] T521 [US7] Print status: the billing screen and Bills this shift show "Not printed — Retry"
  for a failed job; Retry needs no PIN, even for an earlier shift's bill whose print failed
  (US7 scenario 3). The bill is never touched; only the job changes
- [x] T522 [US7] All prints (bills, duplicates, cancels, kitchen tickets, credit notes, shift and
  day reports) go through the queue when a raw printer is set; page mode keeps the hidden-frame
  print from the window
- [x] T523 [US7] `manage.py fake_printer`: listens on port 9100, saves each job and writes a PNG
  preview of the text, so the network path can be tried on the Pi with no hardware. Install:
  pywin32 as a Windows-only dependency (`sys_platform == 'win32'`), the worker service can reach
  local printers, `update.ps1` unchanged otherwise

### Carried over from the PR #25 review

- [x] T540 The live note-count preview on Close shift reads coins the same way as the server
  (today "50." shows nothing in the preview but is saved as ₹50)

### Before the pull request

- [x] T530 Trial scenario automated (bill and kitchen ticket on two fake network printers, the
  printer off then Retry, drawer pulse, 58 mm); speed test: issuing a bill with a raw printer
  set stays as fast as M4 (the screen never waits for the printer)
- [x] T531 Try M5 with Prabha on the laptop and the Pi with the fake printers and Print to PDF
  (see Done when); fix what comes up. Real 80 mm USB printer: tried when bought
- [x] T532 Local checks, self-review against `.coderabbit.yaml`, `pre_pr_check.py`; open the PR
  after Prabha's OK (trial guide sent 2026-12-03; Prabha said to proceed the same day)

## M6 — Dashboard (US8)

**Goal**: the owner opens the owner pages on a phone or laptop and sees today's sales as the
counters sync them, knows how fresh the figures are, checks every sensitive action in one
audit list, and downloads bills and a GST summary for the accountant. Owner setup gets a CSV
menu import and a polish pass, ready for a first real hotel.

**Done when**: on the Pi, after 20 bills on the laptop (with a discount, a cancel, a credit note,
a cash out and a shift closed ₹50 short), the dashboard on Prabha's phone shows today's total,
bill count, average bill, sales by hour, top 10 items, cancellations and discounts with who
approved them, and shift cash differences, and the total matches the counter's shift and day
reports to the paisa (SC-003). With the laptop's network off, the dashboard says when each
counter last synced; when it is back, the figures catch up within about 30 s of the next push (the page refreshes every 30 s).
A CSV of bills and a GST summary by rate for a date range open correctly in Excel and agree with
the dashboard. A 50-item menu is imported from a CSV in one go.

**Not in M6**: the morning insight, charts beyond today and comparisons with past weeks
(phase 4), predictions (phase 5), several outlets side by side (phase 6), Tally or GSTR-1 JSON
export (later, on request), accountant logins (phase 4).

**Delivery**: two PRs into `develop` to stay well under 60 files. PR A is the dashboard and the
audit list (T601–T622). PR B is the exports, CSV menu import and polish (T630–T652).

Decided 2026-12-03 (by Claude, from the spec and plan; Prabha can change any of these):

- One report function for everything: the dashboard, the CSV GST summary and the counter's
  shift and day reports all add up bills the same way (`billing.shifts` report rows, run over
  synced rows on the server), so the figures cannot drift apart (SC-003).
- "Today" is the business day (the day cut-off from M4), not the calendar day, so a bill at
  12:30 am counts in the right day, as on the counter.
- CSV exports stream straight from the request instead of going through Celery. A year of a
  busy hotel (about 100,000 bills) streams in seconds, and the owner gets the file at once.
  Celery stays for heavier work in phase 4.
- Exports are UTF-8 with a byte-order mark, so Excel on Windows shows ₹ and Tamil item names
  correctly. Money columns are rupees with two decimals, worked out from paise with integer
  arithmetic.
- The dashboard refreshes itself every 30 s while it is open (HTMX polling), with no websockets.

### Dashboard (US8)

- [x] T601 [US8] Today's sales for the business, from synced bills: total, bills, average
  bill, sales by hour, top 10 items by quantity and amount, payment by method (cash only in
  phase 1), cancelled bills and credit notes with amounts, discounts with who approved them,
  shift cash differences with reasons. Built on the shared report function. Tests that it
  matches the counter's day report to the paisa, including a cancel, a credit note and a bill
  after midnight before the cut-off
- [x] T602 [US8] Pick another day (yesterday, or a date), and pick one counter or all, so the
  owner can look back without an export. Branch-ready: figures group by outlet and counter
- [x] T603 [US8] Freshness: each counter's last sync time ("Counter 1: synced 2 min ago"),
  shown in amber after 10 minutes and red after an hour, with a note that figures may be behind
  (US8 scenario 2). Revoked counters are left out
- [x] T604 [US8] The dashboard page: phone first (one column, large figures), refreshing every
  30 s while open; the M2 "first look" on the owner home is replaced by it. Speed test with
  100,000 bills: the page under 300 ms

### Audit list (FR-037)

- [x] T610 [US8] Audit events with filters by date range, type (cancels, discounts, reprints,
  removed sent items, cash differences, cash outs, price and printer changes, logins) and
  counter: when, who did it, who approved it, the bill number, the reason, before and after in
  words. Paged, newest first. Tests for each filter and for another business's events never
  showing (RLS)
- [x] T611 [US8] Links between the audit list, the bill detail and the shift list, both ways

### Before PR A

- [x] T620 Trial scenario automated (20 bills with every kind of event pushed, dashboard
  figures equal the day report); speed test
- [ ] T621 Try with Prabha on the Pi, laptop and phone (see Done when); fix what comes up
- [ ] T622 Local checks, self-review against `.coderabbit.yaml`, `pre_pr_check.py`; open PR A
  after Prabha's OK

### Exports (FR-036)

- [x] T630 [US8] Bills CSV for a date range (and counter): one row per bill with number, date
  and time, counter, type, table, items value, discount, taxable value, CGST, SGST, total,
  payment, status (issued, cancelled), and one row per credit note as a negative. Streams;
  UTF-8 with BOM. Tests including 31 March and 1 April (two financial years in one file)
- [x] T631 [US8] GST summary CSV for a date range by rate: taxable value, CGST, SGST, total tax,
  with credit notes taken off and a totals row; agrees with the bills CSV and the dashboard
  (SC-003). Composition-scheme businesses get turnover only. Tests
- [x] T632 [US8] Export page with quick ranges (today, yesterday, this month, last month, this
  financial year) and an audit event for each download

### Owner setup polish

- [x] T640 Menu import from CSV (category, name, code, price, GST rate, variants, parcel
  charge): a preview of what will be added or changed with errors per row, then one save; the
  owner's existing items are matched by code. A sample CSV to download. Tests with bad rows,
  Tamil names and a 500-item file
- [x] T641 Owner pages polish from the M1–M5 trials: navigation on a phone, empty states, and
  every list paged or searchable once it passes 50 rows

### Before PR B

- [x] T650 Trial scenario automated (export a range that crosses 1 April and check the totals
  against the dashboard; import a 50-item menu and see it on the counter after a sync)
- [x] T651 Try with Prabha: open both CSVs in Excel on the laptop, import a menu (see Done
  when); fix what comes up. Done 2026-12-04: exports opened fine in Excel; the trial found the
  counter billing screen pushed to the bottom half (an empty M5 "Not printed" row), fixed. The
  menu import was not tried on the Pi; Prabha asked to go ahead
- [x] T652 Local checks, self-review, `pre_pr_check.py`; open PR B after Prabha's OK (PR #29,
  merged 2026-12-04). SC-001 to SC-006 are recorded below and the M7 tasks are written

---

## Phase 1 success criteria (checked 2026-12-04, after M6)

| | Criterion | Status | Evidence, and what is left |
|---|---|---|---|
| SC-001 | 5-item bill in at most 8 taps; every action under 200 ms with 100,000 bills | Speed met; taps not measured | `tests/perf/test_billing_speed.py` passes on the Windows CI runner (median 10–120 ms per action). The tap count for a 5-item cash bill has not been counted by a test or on the laptop: T760 |
| SC-002 | 300 offline bills sync within 2 minutes of the network returning, none lost or doubled | Partly | Exactly-once push is tested (`tests/test_push.py`: resends, lost answers, races) and the M2 trial synced 10 offline bills. A 300-bill day against the 2-minute limit is not yet tested: T761 |
| SC-003 | Dashboard, shift reports and GST CSV agree to the paisa | Met | One report function behind all three; `tests/test_dashboard.py` and `tests/test_exports.py` run the 20-bill trial day through sync and compare to the paisa |
| SC-004 | First-time owner sets up 50 items, 10 tables, 2 cashiers in under 30 minutes | Not measured | The demo hotel was set up in M1; the CSV menu import (M6) makes 50 items one upload. A timed run by someone new: T762 |
| SC-005 | Test print on a 58 mm and an 80 mm ESC/POS printer (USB and network) and a Windows-driver printer | Partly | Windows-driver printing works (Microsoft Print to PDF on the laptop); ESC/POS output and network printing are tested against fake printers. Waits on a real thermal printer: T763 |
| SC-006 | Pulling the power during 100 bill issues never skips, repeats or half-saves a number | Met | `tests/test_power_cut.py` with `TN25_POWER_CUTS=100` (100 kills of the counter mid-issue) passed on 2026-12-04 in 65 s: no skipped, repeated or half-saved numbers. CI runs it with 20 kills |

---

## M7 — Single-PC mode (US9)

**Goal**: a small hotel with one Windows PC and no Pi, server or cloud installs Tn25 once. The
same PC runs the counter and the owner pages, the counter is paired to the local server
without a code, and everything works with the network unplugged. If the hotel grows, its data
moves to a Pi, its own server or the cloud.

**Done when**: on the Windows laptop (with the M2 counter removed first), with Wi-Fi
off, `install.ps1 -SinglePc` sets up both roles; the owner signs in at the owner pages on that
PC, imports a 10-item menu and adds a cashier; the counter shows them within a minute with no
pairing code; the cashier issues 20 bills and closes the shift; the owner pages show the day.
After a restart nothing is lost. The owner pages cannot be opened from Prabha's phone on the
same Wi-Fi until local-network access is turned on. One nightly backup holds both databases and
a second copy lands in a chosen folder. The single-PC data then moves to the Pi with bill
numbers continuing.

**Not in M7**: a second counter or waiter phones in single-PC mode (they need a Pi, a server or
the cloud), an installer `.exe` or MSI (PowerShell as in M2), automatic updates (phase 3).

Decided 2026-12-04 (by Claude, from the spec and plan; Prabha can change any of these):

- Two Django services on the one PC, not one merged program: the counter (counter mode,
  `counter.sqlite3`, port 8765) as today, and a server (server mode, `server.sqlite3`, port
  8766). The counter syncs to `http://127.0.0.1:8766` with the same push and pull code as on
  the Pi, so single-PC mode adds no second billing path and moving to a Pi later is a re-pair.
- Server mode without PostgreSQL, Redis or Celery: SQLite, no broker, waitress on 127.0.0.1.
  Row-level security is replaced by "one business only" (FR-038, FR-042): creating a second
  business is refused in this mode.
- `TN25_SINGLE_PC=true` in both services' settings, so code can ask `settings.SINGLE_PC`.
- Owner pages answer on 127.0.0.1 only. "Allow other devices on this network" is an owner
  setting, off by default; turning it on makes the server service listen on the PC's LAN
  address as well as 127.0.0.1 (the counter keeps syncing over loopback) and adds a Windows Firewall rule for private networks only, both undone when it is turned off.
- Moving out (FR-046) is two management commands: `export_business` writes one versioned
  archive (JSON per table plus a SHA-256 of each part, to catch a damaged copy) on the PC, and
  `import_business` loads it into an empty business on the Pi or cloud inside one transaction.
  The archive is not signed: the signing key would sit on the same PC, so a signature would
  prove nothing. Only a server admin signed in on the target can run the import, and it shows
  the business name and row counts before loading. The counter then re-pairs to the new server
  and keeps its own number series, so numbers continue.

### Server role on SQLite

- [ ] T701 Server mode on SQLite without Redis: `TN25_SINGLE_PC` setting, Celery off (nothing on
  the request path needs it since M6), waitress on 127.0.0.1:8766, `ALLOWED_HOSTS` and CSRF
  trusted origins for loopback. Tests: settings load in both roles with `TN25_SINGLE_PC`
- [ ] T702 One business only: in single-PC mode the owner sign-up and business setup refuse a
  second business; owner and device requests are scoped to that one business with the same
  explicit `business=` filters as today. Tests
- [ ] T703 Plain-HTTP pairing on loopback: the counter accepts `http://127.0.0.1:<port>` as a
  server address only in single-PC mode (no CA download or fingerprint step), and refuses
  plain HTTP for any other host. Tests for both

### Install and pairing (FR-042, FR-043)

- [ ] T710 `install.ps1 -SinglePc`: installs a third WinSW service `Tn25Server` from a new
  `tn25-server.xml`, creates `server.sqlite3` under the same locked-down data folder, runs
  migrations, and asks once for the owner's email, password and business name. It creates the
  owner and the business from those answers with the same code as the first-login setup (T114),
  so the owner can sign in straight away and the setup page is not shown again
- [ ] T711 Automatic pairing: after the server starts and T710 has created the business, the
  installer runs a new management command, `pair_local_counter`, on the server to register the
  counter as a device and pairs the counter with it at once (no code shown), then starts the
  worker. Safe to run again: an already paired counter is left alone
- [ ] T712 Desktop shortcuts: "Tn25 Billing" (as today) and "Tn25 Owner" opening
  `http://127.0.0.1:8766/owner/` in the normal browser. `update.ps1` knows about the third
  service. Installer dry run in the `test-counter` CI job covers `-SinglePc`

### Owner pages on this PC only (FR-044)

- [ ] T720 Owner setting "Allow other devices on this network" (off by default, audited). Off:
  the server refuses requests whose client address is not loopback, even if the bind address is
  changed by hand. Tests
- [ ] T721 Turning it on or off re-writes the server service's bind addresses (127.0.0.1 always,
  plus the LAN address when on) and the firewall
  rule (private profile, port 8766 only) through a small privileged helper run by the worker
  service, and restarts the server service. Tests for the helper's commands; tried on the laptop

### Backups (FR-045)

- [ ] T730 One nightly backup holds both databases (SQLite online backup of each, then one zip
  with a manifest), keeping the last 7 as today. The server is backed up first and the counter
  second, so the counter's copy always holds every number the server's copy holds. On restore
  the counter does not issue bills until its next number is above the highest number on the
  server. Test: sync a bill between the two backups, restore, and the next bill number is not
  already used
- [ ] T731 Owner setting "Second copy folder" (a USB drive or a OneDrive folder): each nightly
  zip is also copied there; a missing folder (USB drive taken out) shows a warning on the owner
  pages instead of failing the backup. Tests

### Moving to a Pi, a server or the cloud (FR-046)

- [ ] T740 `export_business`: one archive with every row of the business (menu, staff, tables,
  settings, orders, bills, credit notes, shifts, audit events, number series), a format version
  and a SHA-256 of each part (not signed; see the decision above). Tests: round trip on SQLite and PostgreSQL
- [ ] T741 `import_business` on the target server: refuses a non-empty target, checks versions
  and checksums, loads in one transaction keeping every UUID, `created_at` and audit row
  unchanged (issued bills are copied, never edited). Tests including RLS on the target
- [ ] T742 Re-pair after the move: the counter's next number continues its series on the new
  server; the old single-PC server service is stopped and marked "moved". Test: bills before and
  after the move have no gap or repeat

### Phase 1 criteria still open

- [ ] T760 SC-001: a test that counts the taps (clicks and key presses) for a 5-item General bill
  paid in cash on the cashier screen and fails above 8
- [ ] T761 SC-002: a test that queues a 300-bill offline day (with lines, payments and audit
  rows) and pushes it to a real server process. The clock starts when the test brings the
  network back (so any wait before the worker starts pushing counts) and stops when all 300
  bills have arrived; it must be under 2 minutes, with every bill arriving once; then a 300-bill try on the laptop and Pi
- [ ] T762 SC-004: a timed setup by someone who has not seen Tn25 (50 items through the CSV
  import, 10 tables, 2 cashiers), noting where they got stuck
- [ ] T763 SC-005: test print on a real 58 mm and 80 mm ESC/POS printer over USB and the
  network, when one is bought

### Carried over from the PR #28 and #29 reviews

- [ ] T770 Dashboard freshness uses `DeviceToken.last_seen_at`, which any authenticated contact
  sets; consider a separate time of the last accepted push
- [ ] T771 Dashboard top-items test: include a cancelled bill with a payment to show it is left
  out
- [ ] T772 Menu import: a PostgreSQL test with two overlapping "Save all" confirmations, showing
  the second sees the first's items as No change

### Trying it

- [ ] T780 Trial scenario automated where it can be (single-PC settings, one-business rule,
  loopback refusal, backup zip, export and import round trip)
- [ ] T781 Try with Prabha on the laptop (see Done when); fix what comes up
- [ ] T782 Local checks, self-review, `pre_pr_check.py`; open the M7 pull request after
  Prabha's OK
