# Feature Specification: Phase 1 — Counter Billing

**Feature Branch**: `claude/project-thread-3uio8p` (feature `002-phase-1-counter-billing`)

**Created**: 2026-11-29

**Status**: Clarified — all ten owner questions answered on 2026-11-29 and 2026-11-30 (see
Clarifications); ready for `/speckit-plan`

**Input**: Project owner: "yes, go ahead" with phase 1 planning. Scope from `docs/roadmap.md`:
one counter, cash, offline. Menu and categories with sold-out switch; GST settings and GSTIN;
tables, general pool, parcel; kitchen tickets (printer or none); thermal bill printing and
reprint; cancel and credit note; shifts and cash close; sync to server; owner web login with
today's sales.

## Who uses phase 1

- **Owner**: sets up the hotel on the web dashboard (served by the Tn25 server, the Pi for
  the MVP), pairs the counter, approves sensitive actions at the counter with a PIN, and checks
  today's sales from anywhere the server is reachable.
- **Cashier**: takes orders and issues bills at the single Windows counter, prints kitchen
  tickets and bills, takes cash, and opens and closes shifts.

## Clarifications

### Session 2026-11-29

- Q: Where are menu, prices, taxes, tables and staff edited in phase 1? → A: On the web
  dashboard only. The counter receives them by sync and changes only the sold-out switch.
- Q: When does a table bill get its number? → A: When the bill is printed for the guests.
  Adding items afterwards needs an owner-PIN cancel and a new bill, both audited.
- Q: Round the bill total to the nearest rupee? → A: No rounding. Bills show the exact total
  in paise. Shift cash differences under ₹1 are treated as normal (no reason asked).
- Q: How do parcel packing charges work? → A: Optional packing charge per item, off by
  default, added automatically on Parcel bills as its own line, taxed at the item's GST rate.
- Q: Can a shift close while tables are open? → A: Tables still ordering (no bill yet) carry
  over to the next shift. Printed but unpaid bills block the close until paid or cancelled.
- Q: Does sold out reset each morning? → A: Yes, every item becomes available at the start of
  each business day. The cashier can also manually disable or enable an item at any time,
  including keeping it disabled across days until switched back.
- Q: How do half/full plates and sizes work? → A: Variants on one menu item in the data model
  (each with its own price and sold-out state), shown at the counter as one button per variant
  ("Biryani · Half", "Biryani · Full"), so each is still one tap.
- Q: When does the business day end? → A: An owner setting, default 4 AM. Bills keep their
  real date and time, and GST reports use the real date. The owner can also close the day
  early with a button, and pause the business (stop new orders) and resume it.
- Q: Which printers are used for testing? → A: None owned yet. Phase 1 tests start with the
  Windows "Microsoft Print to PDF" driver (page mode) and one widely sold 80 mm USB ESC/POS
  printer with auto cutter (suggested: TVS Electronics RP 3230); network and 58 mm printers
  are tested when available.
- Q: Should General and Parcel bills get a short token number? → A: Yes, as an owner setting,
  off by default. The token restarts at 1 each business day and is separate from the GST
  bill number.

### Session 2026-12-01

- Q: Can a small hotel with one Windows PC and no Pi or cloud use Tn25? → A: Yes, as a
  "single-PC mode" (User Story 9): the server and the counter run on the same Windows PC,
  and the owner pages open locally. It is built after M6 as milestone M7.

## User Scenarios & Testing *(mandatory)*

Each story is a slice that can be built, tested and shown on its own, in this order.

### User Story 1 - Owner sets up the hotel and its menu (Priority: P1)

The owner logs in to the web dashboard, enters the business details (name, address, GSTIN,
GST scheme), creates categories and menu items with prices and GST rates, creates seating
areas and tables, and adds cashiers with their PINs.

**Why this priority**: nothing can be billed without a menu, taxes and staff.

**Independent Test**: on the Pi, log in as owner, create a business with 2 categories,
10 items, 1 area with 6 tables and 1 cashier, then see them all in the dashboard lists.

**Acceptance Scenarios**:

1. **Given** a new owner account, **When** the owner first logs in, **Then** a setup page asks
   for business name, address, phone, GSTIN (optional) and GST scheme (regular or composition)
   before anything else.
2. **Given** a GSTIN is entered, **When** it is saved, **Then** its format and check digit are
   validated and the state code must be 33 (Tamil Nadu) or a warning is shown.
3. **Given** a menu item, **When** the owner sets its price, **Then** the owner also chooses
   whether that price includes GST and which GST rate applies (default 5% for restaurant
   service, editable).
4. **Given** the composition scheme, **When** bills are printed, **Then** no tax lines appear
   and the bill carries the words "composition taxable person, not eligible to collect tax on
   supplies".
5. **Given** an item is no longer sold, **When** the owner hides it, **Then** it disappears
   from the counter but stays on past bills and reports (never deleted).

---

### User Story 2 - Counter is paired and works offline (Priority: P1)

The owner creates a pairing code on the dashboard; on the counter the owner types the code
once. The counter downloads the business, menu, taxes, tables, staff PINs and printer
profiles, and from then on bills without the server.

**Why this priority**: offline billing is a non-negotiable principle; every other counter
story depends on the counter holding its own data.

**Independent Test**: pair the laptop, unplug the network, and bill for a full shift; plug
it back in and see every bill on the dashboard exactly once.

**Acceptance Scenarios**:

1. **Given** a fresh counter install, **When** the owner enters a valid pairing code within
   15 minutes of creating it, **Then** the counter receives a device token and a full copy of
   the server-owned data.
2. **Given** a paired counter with no network, **When** the cashier bills, **Then** every
   billing action works and bills wait in the outbox.
3. **Given** bills in the outbox, **When** the network returns, **Then** they are sent in
   batches, each accepted exactly once, and removed from the outbox only after the server
   confirms.
4. **Given** the owner changes a price on the dashboard, **When** the counter next syncs,
   **Then** the new price applies to new bills only; open (unbilled) orders keep the price at
   the time each item was added.
5. **Given** the counter clock differs from the server by more than 5 minutes, **When** it
   syncs, **Then** the cashier sees a warning; above 1 hour billing is blocked until the clock
   is fixed.
6. **Given** the owner revokes a counter on the dashboard, **When** it next syncs, **Then** its
   token stops working; bills already in its outbox are still accepted.

---

### User Story 3 - Cashier bills a walk-in or parcel order fast (Priority: P1)

The cashier logs in with a PIN, starts a General (no table) or Parcel bill, taps items, taps
Pay cash, optionally types the amount received to see the change, confirms, and the bill
prints.

**Why this priority**: this is the core job of the product and the speed limit in
Principle VII.

**Independent Test**: on the reference counter PC with 100,000 bills and 500 items, a 5-item
General bill paid in cash takes at most 8 taps and each tap responds within 200 ms.

**Acceptance Scenarios**:

1. **Given** the billing screen, **When** the cashier taps an item, **Then** it is added with
   quantity 1, or its quantity goes up by 1 if already on the bill.
2. **Given** an item marked sold out, **When** the cashier views the menu, **Then** it is
   greyed out and cannot be added.
3. **Given** a bill with items, **When** the cashier confirms cash payment, **Then** the bill
   gets the next number in the counter's series (`A/26-27/000142`), is saved, and then
   printed; if printing fails, the bill is still saved and can be printed again.
4. **Given** a bill total of ₹262.40, **When** it is issued, **Then** the bill shows and
   records ₹262.40 exactly, with no round-off line.
5. **Given** a kitchen printer is configured, **When** a General or Parcel bill is issued,
   **Then** a kitchen ticket listing its items prints on the kitchen printer.
6. **Given** a Parcel bill, **When** it is printed, **Then** it is marked PARCEL and any
   packing charge configured on its items is added as its own line.

---

### User Story 4 - Cashier runs table orders with kitchen tickets (Priority: P1)

The cashier opens a table, adds items, and sends them to the kitchen (a kitchen ticket prints
for just the new items). More items can be added in later rounds. When the guests ask for the
bill, the cashier prints it, then records cash when paid, and the table becomes free.

**Why this priority**: dine-in tables are the main flow in hotels.

**Independent Test**: open table T3, send two rounds of items to the kitchen, print the bill,
take cash, and see T3 free again with one bill containing both rounds.

**Acceptance Scenarios**:

1. **Given** the tables screen, **When** the cashier looks at it, **Then** each table shows
   free, ordering, or bill printed, with the running total and the time since it was opened.
2. **Given** an open table with unsent items, **When** the cashier taps Send to kitchen,
   **Then** one kitchen ticket prints with the table, round number, time and only the new
   items, including any free-text note such as "less spicy".
3. **Given** an item already sent to the kitchen, **When** the cashier removes it, **Then**
   the owner's PIN is required, a reason is recorded, and a "CANCELLED" kitchen ticket prints.
4. **Given** an open table, **When** the cashier taps Print bill, **Then** the bill is issued
   with the next number and printed, and the table shows bill printed; adding more items now
   requires cancelling that bill (owner PIN) and issuing a new one.
5. **Given** a printed table bill, **When** the cashier records cash, **Then** the table
   becomes free.
6. **Given** guests move, **When** the cashier moves an order to another free table, **Then**
   the order moves with its kitchen history and an audit record is written.

---

### User Story 5 - Owner approves cancels, discounts and reprints (Priority: P2)

Cancelling an issued bill, giving a discount, and reprinting a bill from an earlier shift need
the owner's PIN at the counter. A cancelled bill keeps its number and prints as CANCELLED. A
mistake found after the shift is closed is corrected with a credit note.

**Why this priority**: protects the owner from cashier fraud and keeps GST records clean;
needed before a real hotel uses it, but the billing flow comes first.

**Independent Test**: issue a bill, cancel it with the owner PIN, and see it marked cancelled
on the counter and the dashboard with who, when and why; close the shift, then issue a credit
note against a bill from that shift.

**Acceptance Scenarios**:

1. **Given** an issued bill in the open shift, **When** the owner's PIN and a reason are
   entered, **Then** the bill is marked cancelled, its number is kept, its cash is removed from
   the expected shift cash, and an audit record is written.
2. **Given** a wrong PIN is entered 5 times in a row, **When** a sixth attempt is made,
   **Then** PIN entry is locked for 5 minutes and the attempts are audited.
3. **Given** a bill being prepared, **When** the cashier applies a discount (percent or flat
   amount) and the owner enters the PIN, **Then** the discount is shown on the bill and GST is
   calculated on the discounted value.
4. **Given** a bill from a closed shift, **When** a refund is needed, **Then** the owner
   issues a credit note from the counter with its own number series, referencing the
   original bill, for all or some of its lines.
5. **Given** a bill from the open shift, **When** the cashier reprints it, **Then** no PIN is
   needed and the copy is marked DUPLICATE; for an older bill, the owner's PIN is needed.

---

### User Story 6 - Cashier opens and closes shifts with a cash count (Priority: P2)

The cashier opens a shift with the opening cash, bills during it, and closes it by counting
notes and coins. The counter shows expected against counted cash, asks for a reason if they
differ, prints a shift report, and locks the shift's bills.

**Why this priority**: cash is the only payment in phase 1, so cash control is the owner's
main safety check.

**Independent Test**: open a shift with ₹1,000, issue 10 bills and cancel 1, close with a
note count ₹50 short, give a reason, and check the printed report and the dashboard.

**Acceptance Scenarios**:

1. **Given** no open shift, **When** a cashier logs in, **Then** billing is blocked until a
   shift is opened with an opening cash amount.
2. **Given** an open shift, **When** the cashier closes it, **Then** a note-wise count screen
   (₹500, ₹200, ₹100, ₹50, ₹20, ₹10, coins) shows the counted total against the expected
   total (opening + cash bills − cancelled − credit note refunds − cash taken out).
3. **Given** counted and expected differ by ₹1 or more, **When** the cashier closes the
   shift, **Then** a reason is required and the difference is audited. Differences under ₹1
   are recorded without a reason.
4. **Given** printed but unpaid bills, **When** the cashier tries to close the shift,
   **Then** closing is blocked and those bills are listed until each is paid or cancelled.
   Tables still ordering without a bill do not block the close; they carry over to the next
   shift and are listed on the shift report.
5. **Given** a closed shift, **When** it closes, **Then** a shift report prints (bills,
   totals by GST rate, cancellations, discounts, cash expected, counted, difference), and the
   shift's bills can no longer be cancelled, only credited.
6. **Given** money taken from the drawer during a shift (cash out, for example to pay a
   supplier), **When** the cashier records it with a reason, **Then** it reduces the expected
   cash and is audited.

---

### User Story 7 - Printers are set up and tested (Priority: P2)

The owner sets up the bill printer and an optional kitchen printer at the counter: connection
(USB through Windows, network IP, or a Windows driver printer), paper width (58 or 80 mm),
cutter, cash drawer and logo, and finishes with a test print.

**Why this priority**: needed for any real bill, but billing can be tested on screen and with
a page printer before thermal printers are wired up.

**Independent Test**: set up an 80 mm USB thermal printer and a network kitchen printer, run
both test prints, and issue a bill that prints on one and a kitchen ticket on the other.

**Acceptance Scenarios**:

1. **Given** the printer setup screen, **When** the owner picks an installed Windows printer
   and ESC/POS raw mode, **Then** a test print with the business header, a sample bill and a
   cut command prints.
2. **Given** a network printer, **When** the owner enters its IP address, **Then** the counter
   connects on port 9100 and prints the test page, or shows a clear error within 5 seconds.
3. **Given** a printer that is off, **When** a bill is issued, **Then** the bill is saved, the
   cashier sees "Not printed — Retry", and the bill can be printed later without a PIN.
4. **Given** a cash drawer connected to the printer, **When** a cash bill is issued, **Then**
   the drawer opens.
5. **Given** "Kitchen tickets: none", **When** items are sent to the kitchen, **Then** no
   ticket prints and the order is still marked sent.

---

### User Story 8 - Owner sees today's sales on the dashboard (Priority: P3)

The owner logs in to the web dashboard and sees today's sales as they sync: total, number of
bills, average bill, sales by hour, top 10 items, cancellations and discounts with who
approved them, and shift cash differences.

**Why this priority**: valuable, but billing must work first; the full morning insight comes
in phase 4.

**Independent Test**: issue 20 bills at the counter, then open the dashboard on a phone and
see figures that match the counter's shift report.

**Acceptance Scenarios**:

1. **Given** synced bills, **When** the owner opens the dashboard, **Then** today's totals
   match the counter's figures to the paisa.
2. **Given** the counter has been offline, **When** the owner opens the dashboard, **Then** it
   shows the time of the last sync so the owner knows figures may be behind.
3. **Given** the owner, **When** they export a date range, **Then** a CSV of bills and a GST
   summary by rate (taxable value, CGST, SGST) downloads for their accountant.

---

### User Story 9 - Small hotel runs Tn25 on one Windows PC (Priority: P3)

A small hotel has one Windows PC at the counter and no Pi, no other server and no cloud
account. The owner installs Tn25 once in single-PC mode. The same PC then runs the counter
and the owner pages, and the counter is paired to the local server automatically. The owner
sets up the menu, staff and tables in the owner pages on that PC, and the cashier bills as in
Stories 3 to 6. If the hotel later moves to a Pi, its own server or the cloud, its data moves
with it.

**Why this priority**: it opens Tn25 to the smallest hotels, which have only one PC, but
the normal Pi or cloud setup must work first.

**Independent Test**: on a Windows PC with the network unplugged, install in single-PC mode,
set up a business with 10 items and 1 cashier, issue 20 bills, close the shift and see the
day on the owner pages. Restart the PC and check that nothing is lost.

**Acceptance Scenarios**:

1. **Given** a fresh Windows PC with no network, **When** the owner installs in single-PC
   mode, **Then** the counter and the owner pages both work, and no pairing code is asked
   for.
2. **Given** single-PC mode, **When** the owner opens the owner pages in a browser on that
   PC, **Then** they sign in with their email and password and see the same pages as on the
   Pi.
3. **Given** single-PC mode, **When** the owner changes a price, **Then** the counter uses
   the new price within a minute, with no network.
4. **Given** single-PC mode, **When** the nightly backup runs, **Then** one backup holds
   both the counter's and the owner pages' data, and the owner can choose a USB drive or
   another folder (such as OneDrive) for a second copy.
5. **Given** a single-PC hotel, **When** it moves to a Pi, its own server or the cloud,
   **Then** its menu, staff, tables, bills and audit history move across, and bill numbers
   continue without gaps or repeats.
6. **Given** single-PC mode, **When** another device on the hotel's network tries to open
   the owner pages, **Then** it is refused unless the owner has turned on access from the
   local network.

### Edge Cases

- Power cut in the middle of issuing a bill: on restart the bill is either fully issued (with
  its number) or not issued at all; numbers never skip or repeat.
- Counter PC clock moved backwards: bill numbers still increase; the clock rule in Story 2
  applies.
- Financial year changes on 1 April at midnight during an open shift: bills after midnight
  start the new series (`A/27-28/000001`).
- Shift runs past midnight: the shift belongs to the day it opened; each bill keeps its own
  date and time.
- Shift left open past the end of its business day (the cutoff time), for example forgotten
  overnight: the counter issues no new bills until that shift is closed, and says so on the
  bill screen with a link to close it. Printed table bills can still be paid so the shift can
  close. The next shift starts on today's business day, so today's sales are not filed under
  the old day (found in the M4 trial, 2026-12-03).
- An item's price or GST rate changes while it sits on an open table: the open order keeps the
  price at the time it was added.
- Item hidden on the dashboard while on an open table: the table can still be billed.
- Same bill sent twice by the outbox: the server accepts it once.
- Sold-out set at the counter while offline: applies at once at the counter and syncs later.
- Quantity 0 or negative: not allowed; removing an item before it is sent needs no PIN.
- Very long item names: wrapped on 58 mm paper, never cut off.
- Counter has never synced (pairing interrupted): billing stays blocked until pairing
  completes.

## Requirements *(mandatory)*

### Functional Requirements

**Business, menu and taxes (server-owned, edited on the dashboard)**

- **FR-001**: The data model MUST have business → outlet → counter from day one; phase 1
  screens show one outlet and one counter.
- **FR-002**: The owner MUST be able to set business name, address, phone, GSTIN (validated),
  FSSAI licence number (optional, printed on bills), GST scheme (regular or composition), and
  bill header and footer text.
- **FR-003**: The owner MUST be able to manage categories (name, display order, hidden) and
  menu items (name, short name for bills, category, price in paise, price includes GST yes or
  no, GST rate, HSN/SAC code with default 996331, packing charge for parcels (optional, in
  paise), hidden, display order). An item MAY have variants (for example Half and Full), each
  with its own name suffix, price and packing charge, sharing the item's GST rate and HSN/SAC.
  Each variant appears at the counter as its own button and has its own sold-out switch.
- **FR-004**: GST rates MUST be editable values, not a fixed list; the defaults offered are 0%,
  5%, 12% and 18%.
- **FR-005**: Intra-state bills MUST split GST equally into CGST and SGST using the phase 0
  money module; IGST is stored in the model but not offered on screens in phase 1.
- **FR-006**: The owner MUST be able to manage seating areas and tables (name, area, hidden).
  General and Parcel need no setup.
- **FR-007**: The owner MUST be able to add cashiers (name, 4–6 digit PIN, active) and set an
  owner PIN; PINs are stored only as salted hashes, on the server and the counter.
- **FR-008**: Tips and service charge MUST be off by default. If the owner turns a service
  charge on, it is shown as optional and the cashier can remove it from any bill without a PIN.
- **FR-009**: Hidden master data MUST never be deleted; past bills keep their own copies of
  names, prices and tax rates.

**Counter pairing and sync**

- **FR-010**: Pairing MUST use a one-time code shown on the dashboard, valid for 15 minutes,
  that gives the counter a revocable device token.
- **FR-011**: The counter MUST pull server-owned changes since its last cursor at least every
  60 seconds when online, and on demand.
- **FR-012**: The counter MUST push counter-owned records (orders, kitchen tickets, bills,
  payments, cancellations, credit notes, shifts, cash counts, cash outs, audit events) through
  a local outbox, in batches, idempotently by UUIDv7, removing them only after confirmation.
- **FR-013**: The sold-out switch MUST work at the counter while offline and sync to the
  server. A normal sold out resets automatically at the start of the next business day. The
  cashier MAY instead disable an item "until switched back", which survives the daily reset,
  and MAY enable any disabled item manually at any time. Each switch is audited.
- **FR-013a**: The business day MUST end at an owner-set cutoff time (default 04:00
  Asia/Kolkata). Today's sales, day reports and the sold-out reset use the business day; GST
  reports and bill dates use the real date and time.
- **FR-013b**: The owner MUST be able to close the day early at the counter with the owner
  PIN, once no shift is open and no printed bill is unpaid. Closing the day prints a day
  report, resets sold out, and makes the next shift start a new business day.
- **FR-013c**: The owner MUST be able to pause the business at the counter with the owner PIN
  (for example an afternoon break). While paused, no new orders can start; open tables can
  still be billed and paid. Resuming needs the owner PIN. Pause, resume and close day are
  audited.
- **FR-014**: The counter MUST show sync status (online, offline since, items waiting) on
  every screen.

**Billing**

- **FR-015**: Cashiers MUST log in at the counter with their PIN, offline.
- **FR-016**: A bill MUST be one of three types: Table, General or Parcel.
- **FR-017**: Items MUST be addable by tap from category tabs, and by search on short name or
  name.
- **FR-018**: Each line MAY carry a free-text kitchen note.
- **FR-019**: A bill number MUST be assigned only when the bill is issued, from the counter's
  series, consecutive, never reused, resetting each financial year (phase 0 formatter).
- **FR-020**: Bill totals MUST be calculated in integer paise with GST per line, discounts
  applied before tax. The total is not rounded to the rupee; it is shown and stored exactly.
- **FR-021**: Issuing a bill MUST save it before any printing starts, in one local
  transaction with its number.
- **FR-022a**: When the owner turns tokens on, each General and Parcel bill MUST get a token
  number that starts at 1 each business day, printed large on the bill and the kitchen ticket.
  Tokens are not tax records and never replace the bill number.
- **FR-022**: The cashier MAY enter the cash received; the screen then shows the change to
  give back. It is not required.
- **FR-023**: Kitchen tickets MUST print per Send to kitchen for Table orders and on issue for
  General and Parcel bills, when a kitchen printer is configured.
- **FR-024**: Removing a sent item, cancelling an issued bill, applying a discount and
  reprinting a bill from an earlier shift MUST require the owner PIN and a reason, and write
  an audit record.
- **FR-025**: Credit notes MUST have their own number series per counter and financial year
  (for example `ACN/26-27/0001`) and reference the original bill.
- **FR-026**: Moving an order between tables MUST be supported and audited. Merging and
  splitting tables are out of scope for phase 1.

**Shifts and cash**

- **FR-027**: Billing MUST require an open shift; one shift is open at a time on the counter.
  Unbilled open orders carry over between shifts; a bill belongs to the shift that issued it.
- **FR-028**: A shift MUST record opening cash, cash outs with reasons, note-wise closing
  count, expected cash, difference and reason, and who opened and closed it.
- **FR-029**: Closing a shift MUST print a shift report and lock its bills against
  cancellation.

**Printing**

- **FR-030**: The counter MUST support printer profiles: ESC/POS raw through the Windows
  spooler (USB), ESC/POS over TCP 9100 (network), and page mode on any Windows-driver
  printer; 58 or 80 mm; cutter on or off; cash drawer on or off; logo image.
- **FR-031**: Each counter MUST have one bill printer and zero or one kitchen printer in
  phase 1.
- **FR-032**: The bill layout MUST show business name, address, GSTIN, FSSAI number (if
  set), bill number, date and time, bill type and table, cashier, lines (name, quantity,
  rate, amount), taxable value, CGST and SGST by rate, discount, total, and footer.
- **FR-033**: Printing MUST run in the background and never block the billing screen; failed
  prints are retried on request.

**Owner dashboard**

- **FR-034**: The owner MUST log in to the dashboard with email and password (django-allauth,
  rate limited, HTTPS only).
- **FR-035**: The dashboard MUST show today's sales as described in Story 8, with last sync
  time.
- **FR-036**: The owner MUST be able to download bills and a GST summary by rate for any date
  range as CSV.
- **FR-037**: The dashboard MUST list audit events (cancels, discounts, reprints, removed
  sent items, cash differences, cash outs) with filters by date and type.

**Cross-cutting**

- **FR-038**: Every business table on the server MUST carry the business ID and be protected
  by PostgreSQL row-level security. The one exception is single-PC mode (FR-042), which holds
  exactly one business: there, isolation MUST come from that single business, the owner pages
  answering only on the same PC unless the owner allows the local network (FR-044), and the
  data folder being readable only by the counter service and administrators.
- **FR-039**: All user-facing text MUST come from translation files (English only in
  phase 1).
- **FR-040**: Amounts MUST display with Indian digit grouping (₹1,00,000.00) and times in
  Asia/Kolkata.
- **FR-041**: The counter MUST back up its SQLite database nightly, keeping the last 7.

**Single-PC mode (User Story 9, milestone M7)**

- **FR-042**: The Windows installer MUST offer a single-PC mode that runs the server role and
  the counter on the same PC, without PostgreSQL, Redis, Caddy or Docker. It holds one
  business only and refuses a second, which is why FR-038's row-level security is not needed
  there.
- **FR-043**: In single-PC mode the counter MUST be paired to the local server during
  install, with no pairing code, and sync over the PC itself, with no network needed.
- **FR-044**: In single-PC mode the owner pages MUST be reachable only from the same PC by
  default. Access from the local network is an owner setting, off by default.
- **FR-045**: Single-PC mode MUST keep the same rules as the normal setup: immutable bills,
  paise money, owner login, audit, nightly backups (with an optional second folder), and
  bills saved before printing.
- **FR-046**: A single-PC hotel MUST be able to export its data and import it into a Pi, its
  own server or the cloud, keeping bill numbers and audit history.

### Key Entities

- **Business**: legal and trade name, address, GSTIN, FSSAI number, GST scheme, bill header
  and footer, owner. Owns everything below.
- **Outlet**: a location of the business. One in phase 1.
- **Counter**: a paired device at an outlet, with bill series prefix, device token, last sync.
- **Staff**: owner or cashier, PIN hash, active.
- **Category**, **Menu item** and **Variant**: as in FR-003; bills store the variant chosen. Sold-out state kept per counter for the
  business day.
- **Area** and **Table**: seating, hidden flag.
- **Printer profile**: connection, width, cutter, drawer, logo, role (bill or kitchen).
- **Order**: an open ticket of type Table, General or Parcel, with lines and kitchen rounds,
  before it becomes a bill.
- **Kitchen ticket**: one round of lines sent to the kitchen, or a cancellation of sent lines.
- **Bill**: issued from an order; number, type, table, cashier, shift, lines with frozen
  name, price, GST rate and amounts, discount, totals, status (issued, paid,
  cancelled). Never edited after issue.
- **Payment**: cash amount received and change, linked to a bill (more methods in phase 2).
- **Credit note**: own number, original bill, lines and amounts refunded, reason, approver.
- **Shift**: opened and closed by, opening cash, cash outs, note count, expected, difference,
  reason, status.
- **Audit event**: who, what, when, device, before and after values, reason. Append-only.
- **Sync cursor and outbox entry**: what the counter has pulled and what it still has to push.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A 5-item General bill paid in cash takes at most 8 taps, and every billing
  action responds within 200 ms on the reference counter PC with 100,000 bills and 500 items
  and the network unplugged.
- **SC-002**: A full day of billing (300 bills) done offline syncs to the server within
  2 minutes of the network returning, with zero lost or duplicated bills.
- **SC-003**: Dashboard totals, the counter's shift reports and the GST CSV agree to the
  paisa for every test day.
- **SC-004**: A first-time owner sets up a business with 50 items, 10 tables and 2 cashiers in
  under 30 minutes.
- **SC-005**: A test print succeeds on at least one 58 mm and one 80 mm ESC/POS printer
  (USB and network) and one Windows-driver printer.
- **SC-006**: Pulling the power during 100 bill issues never produces a skipped, repeated or
  half-saved bill number.

## Assumptions

- One outlet and one counter per business in phase 1; the model allows more.
- Single-PC mode (Story 9) is for one counter only. A hotel that needs a second counter or
  waiter phones moves to a Pi, its own server or the cloud.
- The counter reaches the server over the hotel's internet or LAN; for the MVP the Pi and the
  laptop sit on Prabha's home network.
- Menu, taxes, tables and staff are edited only on the dashboard, so editing needs the server
  to be reachable; only the sold-out switch changes at the counter (decided 2026-11-29).
- Phase 1 bills are B2C. A customer's GSTIN on the bill (B2B) is not collected in phase 1.
- No customer personal data (name, phone) is collected in phase 1.
- Bills print in English; Tamil bills come in phase 6.
- Kitchen screens and waiter phones are phase 6; the setting exists with "printer" or "none".
- UPI, card, split bills and credit (khata) are phase 2.

## Open questions for the owner

None. All ten questions were asked one at a time and their answers are recorded under
Clarifications.
