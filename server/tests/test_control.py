"""Owner control and shifts (M4: US5, US6): discount, cancel, reprint, credit notes, cash out,
close shift, close day and pause.

The last test runs the M4 trial scenario on the counter screens, then sends what the counter
queued to the server through the real push API, as test_m2_trial.py does for M2.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from django.db import DatabaseError, transaction
from django.test import override_settings
from hypothesis import given
from hypothesis import strategies as st

from tn25.audit.models import AuditEvent
from tn25.billing import calc, control, shifts
from tn25.billing.models import (
    Bill,
    BillCancel,
    CashCount,
    CashOut,
    CreditNote,
    CreditNoteLine,
    DayEvent,
    Order,
    Payment,
    Shift,
)
from tn25.business.models import Counter, Staff
from tn25.counter.models import CounterConfig, OutboxEntry
from tn25.menu.models import Category, MenuItem
from tn25.seating.models import Area, Table

from .support.counter import pay as pay_screen
from .support.counter import shown
from .test_sync_api import make_pairing, pair

pytestmark = pytest.mark.django_db

counter_mode = override_settings(IS_COUNTER=True, TN25_MODE="counter")
OWNER_PIN = "1234"  # conftest's owner
MINUS = "\N{MINUS SIGN}"  # as the screens print it


@pytest.fixture
def desk(business):
    counter = Counter.objects.get(business=business)
    cashier = Staff(business=business, name="Ravi", role="cashier")
    cashier.set_pin("4321")
    cashier.save()
    food = Category.objects.create(business=business, name="Tiffin")
    dosa = MenuItem.objects.create(
        business=business, category=food, name="Dosa", code="5", price=5000, gst_rate_bp=500
    )
    idli = MenuItem.objects.create(
        business=business, category=food, name="Idli", code="1", price=3000, gst_rate_bp=500
    )
    hall = Area.objects.create(business=business, name="AC hall")
    t1 = Table.objects.create(business=business, area=hall, name="T1", position=1)
    with counter_mode:
        config = CounterConfig.load()
        config.server_url = "https://raspian.local"
        config.device_token = "test-token"
        config.business_id = business.pk
        config.counter_id = counter.pk
        config.first_pull_done = True
        config.save()
    return {
        "business": business, "counter": counter, "cashier": cashier, "dosa": dosa,
        "idli": idli, "t1": t1, "owner": Staff.objects.get(business=business, role="owner"),
    }  # fmt: skip


@pytest.fixture
def on_shift(client, desk):
    with counter_mode:
        response = client.post("/counter/login/", {"staff": str(desk["cashier"].pk), "pin": "4321"})
        assert response.status_code == 302
        client.post("/counter/shift/open/", {"opening_cash": "1000"})
        desk["shift"] = Shift.objects.get(status="open")
        yield desk


def hx(client, url, data=None):
    return client.post(url, data or {}, HTTP_HX_REQUEST="true")


def add(client, code):
    response = hx(client, "/counter/bill/code/", {"code": code})
    body = response.content.decode()
    assert 'class="alert bad"' not in body, body
    return response


def pay(client, received=None):
    response = pay_screen(client, {"received": received} if received else {})
    assert response.status_code == 204, response.content.decode()
    return Bill.objects.order_by("-sequence").first()


def discount(client, value, kind="percent", pin=OWNER_PIN, reason="Regular guest"):
    order = shown(client)["order"]
    data = {"order": order, "kind": kind, "value": value, "reason": reason, "pin": pin}
    return hx(client, "/counter/bill/discount/", data).content.decode()


# --- discount maths (T410) -----------------------------------------------------------------


def test_percent_discount_is_taken_before_tax():
    items = [calc.LineInput("Dosa", 5000, 2, 500), calc.LineInput("Juice", 4000, 1, 1200)]
    amounts = calc.bill_amounts(items, discount=calc.Discount(percent_bp=1000))
    assert amounts.subtotal == 14000 and amounts.discount == 1400
    dosa, juice = amounts.lines
    assert (dosa.discount, juice.discount) == (1000, 400)
    assert (dosa.taxable, dosa.cgst, dosa.sgst) == (9000, 225, 225)
    assert (juice.taxable, juice.cgst, juice.sgst) == (3600, 216, 216)
    assert amounts.total == 9000 + 450 + 3600 + 432


def test_flat_discount_is_capped_and_spread_to_the_paisa():
    items = [calc.LineInput("A", 100, 1, 500), calc.LineInput("B", 100, 1, 500),
             calc.LineInput("C", 100, 1, 500)]  # fmt: skip
    amounts = calc.bill_amounts(items, discount=calc.Discount(flat=100))
    assert [line.discount for line in amounts.lines] == [34, 33, 33]
    capped = calc.bill_amounts(items, discount=calc.Discount(flat=10_000))
    assert capped.discount == 300 and capped.total == 0


def test_discount_on_an_inclusive_price_lowers_what_the_guest_pays():
    item = calc.LineInput("Meals", 10500, 1, 500, price_includes_gst=True)
    amounts = calc.bill_amounts([item], discount=calc.Discount(flat=1050))
    assert amounts.total == 9450
    assert amounts.lines[0].taxable + amounts.lines[0].tax == 9450


def test_discount_rejects_bad_values():
    with pytest.raises(ValueError):
        calc.Discount(percent_bp=10_001)
    with pytest.raises(ValueError):
        calc.Discount(percent_bp=100, flat=100)
    with pytest.raises(ValueError):
        calc.Discount(flat=-1)


@given(
    lines=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=500_000),
            st.integers(min_value=1, max_value=40),
            st.sampled_from([0, 500, 1200, 1800, 2800]),
            st.booleans(),
            st.integers(min_value=0, max_value=5_000),
        ),
        min_size=1,
        max_size=8,
    ),
    percent=st.integers(min_value=0, max_value=10_000),
    flat=st.integers(min_value=0, max_value=5_000_000),
    use_flat=st.booleans(),
    bill_type=st.sampled_from(["general", "parcel", "table"]),
    composition=st.booleans(),
)
def test_discount_shares_add_up_and_never_exceed_a_line(
    lines, percent, flat, use_flat, bill_type, composition
):
    items = [
        calc.LineInput(f"Item {i}", price, qty, rate, inclusive, packing)
        for i, (price, qty, rate, inclusive, packing) in enumerate(lines)
    ]
    given_discount = calc.Discount(flat=flat) if use_flat else calc.Discount(percent_bp=percent)
    plain = calc.bill_amounts(items, bill_type, composition)
    amounts = calc.bill_amounts(items, bill_type, composition, given_discount)
    assert amounts.subtotal == sum(line.unit_price * line.quantity for line in plain.lines)
    assert sum(line.discount for line in amounts.lines) == amounts.discount
    assert 0 <= amounts.discount <= amounts.subtotal
    for line in amounts.lines:
        assert 0 <= line.discount <= line.unit_price * line.quantity
        assert line.taxable >= 0 and line.cgst >= 0 and line.sgst >= 0
    assert amounts.total == amounts.taxable + amounts.cgst + amounts.sgst
    assert amounts.total <= plain.total


# --- discount on the screen (T420) ---------------------------------------------------------


def test_discount_needs_the_owner_pin_and_is_issued_on_the_bill(client, on_shift):
    add(client, "5*2")  # 2 Dosa, ₹100 + 5%
    body = discount(client, "10", pin="0000")
    assert "Wrong owner PIN" in body
    assert not Order.objects.get(status="open").discount_kind
    body = discount(client, "10")
    assert "Discount approved" in body and f"{MINUS}₹10.00" in body
    bill = pay(client)
    assert (bill.discount, bill.taxable, bill.total) == (1000, 9000, 9450)
    assert bill.lines.get().discount == 1000
    event = AuditEvent.objects.get(action="order.discount")
    assert event.staff == on_shift["owner"] and event.reason == "Regular guest"
    page = client.get(f"/counter/bills/{bill.pk}/print/").content.decode()
    assert "Discount" in page and f"{MINUS}₹10.00" in page


def test_an_owner_pin_is_hashed_once_per_owner(client, on_shift, monkeypatch):
    """The PIN hash is slow on purpose; hashing it twice pushed cancel past 200 ms in CI."""
    from tn25.business import pins

    calls: list[str] = []
    real = pins.check_pin

    def counted(pin: str, encoded: str) -> bool:
        calls.append(pin)
        return real(pin, encoded)

    monkeypatch.setattr(pins, "check_pin", counted)
    add(client, "5")
    assert "Discount approved" in discount(client, "10")
    assert len(calls) == 1
    calls.clear()
    assert "Wrong owner PIN" in discount(client, "10", pin="0000")
    assert len(calls) == Staff.objects.filter(role="owner", hidden=False).count()


def test_a_discount_can_be_taken_off_without_a_pin(client, on_shift):
    add(client, "1")
    discount(client, "5", kind="flat")
    order = Order.objects.get(status="open")
    assert order.discount_value == 500
    hx(client, "/counter/bill/discount/clear/", {"order": str(order.pk)})
    order.refresh_from_db()
    assert order.discount_kind == "" and order.discount_by is None
    assert AuditEvent.objects.filter(action="order.discount_removed").exists()


def test_a_discount_that_rounds_to_nothing_can_still_be_taken_off(client, on_shift):
    add(client, "1")
    body = discount(client, "0.01")  # 0.01% of a small bill is less than a paisa
    assert "Take the discount off" in body


# --- cancel (T411) -------------------------------------------------------------------------


def test_cancel_keeps_the_number_and_gives_the_cash_back(client, on_shift):
    add(client, "5")
    bill = pay(client, "100")
    assert shifts.cash(on_shift["shift"]).expected == 100000 + 5250
    page = client.post(
        f"/counter/bills/{bill.pk}/cancel/", {"reason": "Wrong item", "pin": "9999"}
    ).content.decode()
    assert "Wrong owner PIN" in page and not BillCancel.objects.exists()
    response = client.post(
        f"/counter/bills/{bill.pk}/cancel/", {"reason": "Wrong item", "pin": OWNER_PIN}
    )
    assert response.status_code == 302 and "cancelled=1" in response["Location"]
    cancel = BillCancel.objects.get()
    assert (cancel.refund, cancel.approved_by, cancel.reason) == (5250, on_shift["owner"],
                                                                  "Wrong item")  # fmt: skip
    bill.refresh_from_db()
    assert bill.cancelled and bill.number.endswith("000001")
    assert Order.objects.get(pk=bill.order_id).status == "cancelled"
    assert shifts.cash(on_shift["shift"]).expected == 100000
    copy = client.get(f"/counter/bills/{bill.pk}/print/").content.decode()
    assert "CANCELLED" in copy and "Wrong item" in copy
    assert AuditEvent.objects.get(action="bill.cancelled").staff == on_shift["owner"]
    # Twice is refused.
    with pytest.raises(control.ControlError):
        control.cancel_bill(bill, on_shift["cashier"], on_shift["owner"], "again",
                            on_shift["counter"])  # fmt: skip
    # The next bill takes the next number: nothing is reused.
    add(client, "1")
    assert pay(client).sequence == 2


def test_a_cancelled_table_bill_goes_back_to_ordering(client, on_shift):
    client.post(f"/counter/tables/{on_shift['t1'].pk}/open/")
    add(client, "5")
    order = Order.objects.get(table=on_shift["t1"])
    data = shown(client)
    hx(client, "/counter/bill/print-table/", data)
    first = Bill.objects.get()
    assert Order.objects.get(pk=order.pk).status == "billed"
    page = hx(client, "/counter/bill/code/", {"code": "1"}).content.decode()
    assert "must be cancelled" in page

    response = client.post(
        f"/counter/bills/{first.pk}/cancel/", {"reason": "Guest wants more", "pin": OWNER_PIN}
    )
    assert "reopened=1" in response["Location"]
    assert BillCancel.objects.get().refund == 0
    assert Order.objects.get(pk=order.pk).status == "open"
    client.post(f"/counter/tables/{on_shift['t1'].pk}/open/")
    add(client, "1")
    hx(client, "/counter/bill/print-table/", shown(client))
    second = Bill.objects.exclude(pk=first.pk).get()
    assert second.order_id == order.pk and second.sequence == 2
    assert second.total == 5250 + 3150
    # The tables screen and the cash step use the new bill.
    assert "₹84.00" in client.get("/counter/tables/").content.decode()
    response = hx(client, "/counter/bill/table-cash/", {"bill": str(second.pk)})
    assert response.status_code == 204
    assert Order.objects.get(pk=order.pk).status == "paid"


def test_a_closed_shifts_bill_cannot_be_cancelled(client, on_shift):
    add(client, "5")
    bill = pay(client)
    shifts.close_shift(on_shift["shift"], on_shift["cashier"], {500: 2, 50: 1}, 250, "")
    with pytest.raises(control.ControlError, match="credit note"):
        control.cancel_bill(bill, on_shift["cashier"], on_shift["owner"], "late",
                            on_shift["counter"])  # fmt: skip


# --- reprint (T421) ------------------------------------------------------------------------


def test_reprint_marks_duplicate_and_an_older_bill_needs_the_pin(client, on_shift):
    add(client, "5")
    bill = pay(client)
    first = client.get(f"/counter/bills/{bill.pk}/print/").content.decode()
    assert "DUPLICATE" not in first
    again = client.get(f"/counter/bills/{bill.pk}/print/").content.decode()
    assert "DUPLICATE" in again

    count = {500: 2, 50: 1}
    shifts.close_shift(on_shift["shift"], on_shift["cashier"], count, 250, "")
    client.post("/counter/shift/open/", {"opening_cash": "0"})
    refused = client.get(f"/counter/bills/{bill.pk}/print/").content.decode()
    assert "owner PIN" in refused
    page = client.post(
        f"/counter/bills/{bill.pk}/reprint/", {"reason": "Guest lost it", "pin": "0000"}
    ).content.decode()
    assert "Wrong owner PIN" in page
    response = client.post(
        f"/counter/bills/{bill.pk}/reprint/", {"reason": "Guest lost it", "pin": OWNER_PIN}
    )
    assert response.status_code == 302
    allowed = client.get(f"/counter/bills/{bill.pk}/print/").content.decode()
    assert "DUPLICATE" in allowed and bill.number in allowed
    # Once only: another copy needs the PIN again.
    assert "owner PIN" in client.get(f"/counter/bills/{bill.pk}/print/").content.decode()
    assert AuditEvent.objects.get(action="bill.reprint_approved").reason == "Guest lost it"


def test_find_a_bill_by_its_last_digits(client, on_shift):
    add(client, "5")
    bill = pay(client)
    response = client.get("/counter/bills/find/", {"number": "1"})
    assert response["Location"] == f"/counter/bills/{bill.pk}/"
    response = client.get("/counter/bills/find/", {"number": bill.number.lower()})
    assert response["Location"] == f"/counter/bills/{bill.pk}/"
    assert "No bill 99" in client.get("/counter/bills/find/", {"number": "99"}).content.decode()


# --- credit notes (T412) -------------------------------------------------------------------


def test_credit_note_for_part_of_a_bill_from_a_closed_shift(client, on_shift):
    add(client, "5*3")
    add(client, "1")
    bill = pay(client)
    assert "Cancel bill" in client.get(f"/counter/bills/{bill.pk}/").content.decode()
    shifts.close_shift(on_shift["shift"], on_shift["cashier"], {500: 2}, 0, "Short")
    client.post("/counter/shift/open/", {"opening_cash": "500"})
    page = client.get(f"/counter/bills/{bill.pk}/").content.decode()
    assert "Credit note (refund)" in page and "Cancel bill" not in page
    dosa = bill.lines.get(name="Dosa")
    response = client.post(
        f"/counter/bills/{bill.pk}/credit/",
        {f"q-{dosa.pk}": "2", "reason": "Cold", "pin": OWNER_PIN},
    )
    assert response.status_code == 302, response.content.decode()
    note = CreditNote.objects.get()
    assert re.fullmatch(r"ACN/\d\d-\d\d/000001", note.number)
    assert note.bill == bill and note.approved_by == on_shift["owner"]
    assert (note.taxable, note.cgst, note.sgst, note.total) == (10000, 250, 250, 10500)
    new_shift = Shift.objects.get(status="open")
    assert note.shift == new_shift
    assert shifts.cash(new_shift).expected == 50000 - 10500
    printed = client.get(f"/counter/credit-notes/{note.pk}/print/").content.decode()
    assert "CREDIT NOTE" in printed and bill.number in printed
    # More than is left is refused.
    with pytest.raises(control.ControlError):
        control.credit_note(bill, {dosa.pk: 2}, new_shift, on_shift["cashier"],
                            on_shift["owner"], "again", on_shift["counter"])  # fmt: skip


@given(splits=st.lists(st.integers(min_value=1, max_value=5), min_size=1, max_size=5))
def test_crediting_a_line_in_parts_adds_up_to_the_line(splits):
    from tn25.billing.models import BillLine

    quantity = sum(splits)
    line = BillLine(quantity=quantity, taxable=12345 * quantity // 3 + 7, cgst=309, sgst=310)
    done, parts = 0, []
    for q in splits:
        parts.append(control.credit_amounts(line, done, q))
        done += q
    assert sum(p.taxable for p in parts) == line.taxable
    assert sum(p.cgst for p in parts) == line.cgst
    assert sum(p.sgst for p in parts) == line.sgst


def test_an_open_shifts_bill_is_cancelled_not_credited(client, on_shift):
    add(client, "5")
    bill = pay(client)
    with pytest.raises(control.ControlError, match="Cancel the bill"):
        control.credit_note(bill, {bill.lines.get().pk: 1}, on_shift["shift"],
                            on_shift["cashier"], on_shift["owner"], "x",
                            on_shift["counter"])  # fmt: skip


# --- cash out and close shift (T413) -------------------------------------------------------


def test_cash_out_lowers_the_expected_cash(client, on_shift):
    response = client.post("/counter/shift/cash-out/", {"amount": "200", "reason": "Milk"})
    assert response.status_code == 302
    out = CashOut.objects.get()
    assert (out.amount, out.reason, out.staff) == (20000, "Milk", on_shift["cashier"])
    assert shifts.cash(on_shift["shift"]).expected == 80000
    page = client.get("/counter/shift/").content.decode()
    assert "Milk" in page and "₹800.00" in page
    body = client.post("/counter/shift/cash-out/", {"amount": "5000", "reason": "Rent"})
    assert "should not hold that much" in body.content.decode()
    assert AuditEvent.objects.filter(action="shift.cash_out").count() == 1


def test_close_shift_short_needs_a_reason_and_prints_the_report(client, on_shift):
    for _ in range(3):
        add(client, "5")
        pay(client)
    expected = 100000 + 3 * 5250  # ₹1,157.50
    # Counted ₹1,107.50: ₹50 short.
    count = {"n500": "2", "n100": "1", "coins": "7.50"}
    page = client.post("/counter/shift/close/", {**count, "n500": "²"}).content.decode()
    assert "Enter how many of each note" in page
    page = client.post("/counter/shift/close/", count).content.decode()
    assert "Write the reason" in page
    assert Shift.objects.get(pk=on_shift["shift"].pk).status == "open"
    response = client.post("/counter/shift/close/", {**count, "reason": "Change given wrong"})
    assert response["Location"] == f"/counter/shift/open/?report={on_shift['shift'].pk}"
    counted = CashCount.objects.get()
    assert (counted.expected, counted.counted, counted.difference) == (expected, 110750, -5000)
    assert counted.notes == {"500": 2, "100": 1}
    assert Shift.objects.get(pk=on_shift["shift"].pk).status == "closed"
    report = client.get(f"/counter/shift/{on_shift['shift'].pk}/report/").content.decode()
    assert "SHIFT REPORT" in report and "Change given wrong" in report and "₹157.50" in report
    landing = client.get(response["Location"]).content.decode()
    assert "Short" in landing and "₹50.00" in landing


def test_a_difference_under_one_rupee_needs_no_reason(client, on_shift):
    shifts.close_shift(on_shift["shift"], on_shift["cashier"], {500: 2}, -0 + 99, "")
    assert CashCount.objects.get().difference == 99


def test_unpaid_table_bills_block_the_close_and_open_tables_carry_over(client, on_shift):
    client.post(f"/counter/tables/{on_shift['t1'].pk}/open/")
    add(client, "5")
    hx(client, "/counter/bill/print-table/", shown(client))
    page = client.get("/counter/shift/close/").content.decode()
    assert "printed but not paid" in page
    with pytest.raises(shifts.ShiftError):
        shifts.close_shift(on_shift["shift"], on_shift["cashier"], {}, 0, "x")
    bill = Bill.objects.get()
    hx(client, "/counter/bill/table-cash/", {"bill": str(bill.pk)})
    # A table still ordering does not block the close; the report lists it.
    client.post(f"/counter/tables/{on_shift['t1'].pk}/open/")
    add(client, "1")
    shifts.close_shift(on_shift["shift"], on_shift["cashier"], {500: 2}, 5250, "")
    report = shifts.shift_report(on_shift["shift"])
    assert [order.table_id for order in report.carried] == [on_shift["t1"].pk]


# --- close day and pause (T414) ------------------------------------------------------------


def test_close_day_moves_the_next_shift_to_the_next_business_day(client, on_shift):
    day = on_shift["shift"].business_day
    add(client, "5")
    pay(client)
    with pytest.raises(shifts.ShiftError, match="Close the shift first"):
        shifts.close_day(on_shift["counter"], on_shift["cashier"], on_shift["owner"],
                         on_shift["business"].day_cutoff)  # fmt: skip
    shifts.close_shift(on_shift["shift"], on_shift["cashier"], {500: 2, 50: 1}, 250, "")
    assert client.post("/counter/day/close/", {"pin": "0000"})["Location"].endswith("pin_error=1")
    response = client.post("/counter/day/close/", {"pin": OWNER_PIN})
    event = DayEvent.objects.get(kind="close")
    assert event.business_day == day and response["Location"].endswith(f"?day={event.pk}")
    report = client.get(f"/counter/day/{event.pk}/report/").content.decode()
    assert "DAY REPORT" in report and "₹52.50" in report
    # Closing again at once: the new day has no shift yet, so there is nothing to close.
    with pytest.raises(shifts.ShiftError, match="nothing to close"):
        shifts.close_day(on_shift["counter"], on_shift["cashier"], on_shift["owner"],
                         on_shift["business"].day_cutoff)  # fmt: skip
    client.post("/counter/shift/open/", {"opening_cash": "0"})
    assert Shift.objects.get(status="open").business_day == day + timedelta(days=1)


def test_close_day_resets_sold_out(client, on_shift):
    from tn25.billing.models import sold_out_keys

    client.post("/counter/sold-out/", {"item": str(on_shift["dosa"].pk), "state": "today"})
    day = on_shift["shift"].business_day
    assert (on_shift["dosa"].pk, None) in sold_out_keys(on_shift["business"].pk, day)
    shifts.close_shift(on_shift["shift"], on_shift["cashier"], {500: 2}, 0, "")
    client.post("/counter/day/close/", {"pin": OWNER_PIN})
    client.post("/counter/shift/open/", {"opening_cash": "0"})
    add(client, "5")  # Dosa is available again


def test_pause_stops_new_orders_but_open_tables_go_on(client, on_shift):
    client.post(f"/counter/tables/{on_shift['t1'].pk}/open/")
    add(client, "5")
    client.post("/counter/bill/type/", {"type": "general"}, HTTP_HX_REQUEST="true")
    assert client.post("/counter/pause/", {"state": "pause", "pin": "0000"})["Location"].endswith(
        "pin_error=1"
    )
    client.post("/counter/pause/", {"state": "pause", "pin": OWNER_PIN})
    assert shifts.paused(on_shift["counter"])
    body = hx(client, "/counter/bill/code/", {"code": "1"}).content.decode()
    assert "New orders are paused" in body
    assert "Paused" in client.get("/counter/bill/").content.decode()
    # The open table can still get items, a bill and cash.
    client.post(f"/counter/tables/{on_shift['t1'].pk}/open/")
    add(client, "1")
    hx(client, "/counter/bill/print-table/", shown(client))
    bill = Bill.objects.get()
    assert hx(client, "/counter/bill/table-cash/", {"bill": str(bill.pk)}).status_code == 204
    client.post("/counter/pause/", {"state": "resume", "pin": OWNER_PIN})
    assert not shifts.paused(on_shift["counter"])
    client.post("/counter/bill/type/", {"type": "general"}, HTTP_HX_REQUEST="true")
    add(client, "1")
    events = AuditEvent.objects.filter(action__startswith="day.").order_by("created_at", "id")
    actions = list(events.values_list("action", flat=True))
    assert actions == ["day.pause", "day.resume"]


# --- rows are tax records and reach the server ---------------------------------------------


def test_cancels_and_cash_records_are_never_changed(client, on_shift):
    add(client, "5")
    bill = pay(client)
    control.cancel_bill(bill, on_shift["cashier"], on_shift["owner"], "x", on_shift["counter"])
    cancel = BillCancel.objects.get()
    cancel.reason = "changed"
    with pytest.raises(TypeError):
        cancel.save()
    with pytest.raises(DatabaseError), transaction.atomic():  # the database trigger
        BillCancel.objects.filter(pk=cancel.pk).update(reason="changed")


def test_m4_trial_reaches_the_server(client, desk):
    """Trial guide steps: discount, cancel, cash out, close short, credit note, close day."""
    sent: list[dict[str, object]] = []
    with counter_mode, transaction.atomic():
        client.post("/counter/login/", {"staff": str(desk["cashier"].pk), "pin": "4321"})
        client.post("/counter/shift/open/", {"opening_cash": "1000"})
        shift = Shift.objects.get(status="open")
        add(client, "5*2")
        discount(client, "10")
        first = pay(client)
        add(client, "1")
        wrong = pay(client)
        client.post(f"/counter/bills/{wrong.pk}/cancel/", {"reason": "Wrong", "pin": OWNER_PIN})
        client.post("/counter/shift/cash-out/", {"amount": "200", "reason": "Supplier"})
        expected = shifts.cash(shift).expected
        assert expected == 100000 + 9450 - 20000
        # ₹50 short: ₹844.50 counted.
        count = {"n500": "1", "n200": "1", "n100": "1", "n20": "2", "coins": "4.50"}
        client.post("/counter/shift/close/", {**count, "reason": "Short"})
        assert CashCount.objects.get().difference == -5000
        client.post("/counter/shift/open/", {"opening_cash": "500"})
        dosa = first.lines.get()
        client.post(f"/counter/bills/{first.pk}/credit/",
                    {f"q-{dosa.pk}": "1", "reason": "Cold", "pin": OWNER_PIN})  # fmt: skip
        # One of two discounted Dosa: half of ₹90 + ₹2.25 + ₹2.25, each part rounded half up.
        assert CreditNote.objects.get().total == 4726
        shifts.close_shift(Shift.objects.get(status="open"), desk["cashier"], {}, 0, "x" * 5)
        client.post("/counter/day/close/", {"pin": OWNER_PIN})
        assert DayEvent.objects.filter(kind="close").count() == 1
        sent = [entry.as_payload() for entry in OutboxEntry.objects.order_by("seq")]
        transaction.set_rollback(True)  # the counter's rows lived only on the laptop

    assert not Bill.objects.exists()
    make_pairing(desk["business"])
    token = pair(client).json()["token"]
    for start in range(0, len(sent), 100):
        response = client.post(
            "/api/sync/push",
            {"entries": sent[start : start + 100]},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Device {token}",
        )
        assert response.status_code == 200, response.content
        results = response.json()["results"]
        assert {r["status"] for r in results} == {"accepted"}, results
    assert BillCancel.objects.get().reason == "Wrong"
    assert CashOut.objects.get().amount == 20000
    assert CashCount.objects.get(reason="Short").difference == -5000
    assert CreditNoteLine.objects.get().quantity == 1
    assert Bill.objects.get(discount=1000).total == 9450
    assert Shift.objects.filter(status="closed").count() == 2
    assert DayEvent.objects.get().kind == "close"
    assert Payment.objects.count() == 2

    client.force_login(desk["business"].owner)
    bills = client.get("/owner/bills/").content.decode()
    assert "Cancelled" in bills
    detail = client.get(f"/owner/bills/{BillCancel.objects.get().bill_id}/").content.decode()
    assert "Wrong" in detail and "Owner" in detail
    page = client.get("/owner/shifts/").content.decode()
    assert "Short" in page and "₹50.00" in page


def test_outbox_sends_cancels_after_their_bills(client, on_shift):
    add(client, "5")
    bill = pay(client)
    control.cancel_bill(bill, on_shift["cashier"], on_shift["owner"], "x", on_shift["counter"])
    order = [e.model for e in OutboxEntry.objects.order_by("seq")]
    assert order.index("billing.Bill") < order.index("billing.BillCancel")


# --- a shift left open past its day (found in the trial, 2026-12-03) ----------------------


def test_a_shift_from_an_earlier_day_must_be_closed_before_billing(client, on_shift):
    old_day = on_shift["shift"].business_day - timedelta(days=2)
    Shift.objects.filter(pk=on_shift["shift"].pk).update(business_day=old_day)
    add(client, "5")
    screen = client.get("/counter/bill/").content.decode()
    assert "is still open. Close it to start today" in screen
    assert 'href="/counter/shift/close/"' in screen
    response = pay_screen(client, {})
    assert "is still open" in response.content.decode()
    assert not Bill.objects.exists()
    # Closing the old shift and opening a new one bills on today's business day again.
    shifts.close_shift(Shift.objects.get(status="open"), on_shift["cashier"], {500: 2}, 0, "")
    client.post("/counter/shift/open/", {"opening_cash": "0"})
    bill = pay(client)
    assert bill.business_day > old_day
    assert "is still open" not in client.get("/counter/bill/").content.decode()
