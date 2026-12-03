"""Tables, kitchen rounds, removing sent items, moving tables, table bills and tokens (M3, US4)."""

from datetime import date, datetime, time, timedelta

import pytest
from django.test import override_settings
from django.utils import timezone
from hypothesis import given
from hypothesis import strategies as st

from tn25.audit.models import AuditEvent
from tn25.billing import calc
from tn25.billing.kitchen import bill_inputs
from tn25.billing.models import (
    Bill,
    KitchenTicket,
    KitchenTicketLine,
    Order,
    OrderLine,
    Payment,
    Shift,
)
from tn25.billing.services import issue_bill
from tn25.business.models import Counter, Staff
from tn25.core.businessday import INDIA
from tn25.core.ids import uuid7
from tn25.counter.models import CounterConfig, OutboxEntry
from tn25.menu.models import Category, MenuItem
from tn25.seating.models import Area, Table

from .test_push import entry, send, statuses
from .test_push import token as token  # the push API fixture

pytestmark = pytest.mark.django_db

counter_mode = override_settings(IS_COUNTER=True, TN25_MODE="counter")


@pytest.fixture
def desk(business):
    counter = Counter.objects.get(business=business)
    cashier = Staff(business=business, name="Ravi", role="cashier")
    cashier.set_pin("4321")
    cashier.save()
    food = Category.objects.create(business=business, name="Tiffin")
    dosa = MenuItem.objects.create(
        business=business, category=food, name="Dosa", code="5", price=5000
    )
    idli = MenuItem.objects.create(
        business=business, category=food, name="Idli", code="1", price=3000
    )
    hall = Area.objects.create(business=business, name="AC hall")
    t1 = Table.objects.create(business=business, area=hall, name="T1", position=1)
    t3 = Table.objects.create(business=business, area=hall, name="T3", position=3)
    t5 = Table.objects.create(business=business, area=hall, name="T5", position=5)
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
        "idli": idli, "t1": t1, "t3": t3, "t5": t5,
    }  # fmt: skip


@pytest.fixture
def on_shift(client, desk):
    with counter_mode:
        response = client.post("/counter/login/", {"staff": str(desk["cashier"].pk), "pin": "4321"})
        assert response.status_code == 302
        client.post("/counter/shift/open/", {"opening_cash": "500"})
        assert Shift.objects.filter(status="open").exists()
        yield desk


def hx(client, url, data=None):
    return client.post(url, data or {}, HTTP_HX_REQUEST="true")


def open_table(client, table):
    response = client.post(f"/counter/tables/{table.pk}/open/")
    assert response["Location"] == "/counter/bill/"


def add(client, code):
    response = hx(client, "/counter/bill/code/", {"code": code})
    assert response.status_code == 200
    assert 'class="alert bad"' not in response.content.decode(), response.content.decode()
    return response


def table_order(table):
    return Order.objects.get(table=table, status__in=Order.TAKEN)


def shown_total(order):
    from tn25.billing import calc
    from tn25.billing.kitchen import bill_inputs, live_lines

    inputs = [given for _, given in bill_inputs(live_lines(order))]
    return calc.bill_amounts(inputs, "table", False).total


def send_kitchen(client, order):
    response = hx(client, "/counter/bill/send/", {"order": str(order.pk)})
    assert response.status_code == 204, response.content.decode()
    return response


# --- kitchen rounds --------------------------------------------------------------------


def test_two_rounds_each_hold_only_new_items(client, on_shift):
    d = on_shift
    open_table(client, d["t3"])
    add(client, "5*2")
    order = table_order(d["t3"])
    line = order.lines.get()
    hx(client, f"/counter/bill/line/{line.pk}/", {"action": "note", "note": "less spicy"})
    response = send_kitchen(client, order)
    first = KitchenTicket.objects.get()
    assert response["HX-Redirect"] == f"/counter/tables/?kot={first.pk}"
    assert (first.round, first.table_name, first.kind) == (1, "T3", "round")
    assert [(x.name, x.quantity, x.note) for x in first.lines.all()] == [("Dosa", 2, "less spicy")]

    # Plus on a sent line starts a new line for the next round; the sent one stays as sent.
    add(client, "5")
    add(client, "1")
    send_kitchen(client, order)
    second = KitchenTicket.objects.get(round=2)
    assert sorted((x.name, x.quantity) for x in second.lines.all()) == [("Dosa", 1), ("Idli", 1)]
    assert order.lines.filter(ticket=first).get().quantity == 2

    # Nothing new: refused.
    body = hx(client, "/counter/bill/send/", {"order": str(order.pk)}).content.decode()
    assert "Nothing new to send" in body

    # On the bill the same dish from both rounds is one line.
    total = shown_total(order)
    hx(client, "/counter/bill/print-table/", {"order": str(order.pk), "total": str(total)})
    bill = Bill.objects.get()
    # (The first Dosa has a kitchen note, so it stays its own line.)
    expected = [("Dosa", 1, ""), ("Dosa", 2, "less spicy"), ("Idli", 1, "")]
    assert sorted((x.name, x.quantity, x.note) for x in bill.lines.all()) == expected
    assert bill.total == total


def test_sent_lines_cannot_be_changed_or_cleared_without_the_owner(client, on_shift):
    d = on_shift
    open_table(client, d["t1"])
    add(client, "5")
    order = table_order(d["t1"])
    send_kitchen(client, order)
    line = order.lines.get()
    for action in ("minus", "remove", "note"):
        body = hx(client, f"/counter/bill/line/{line.pk}/", {"action": action}).content.decode()
        assert "Removing it needs the owner PIN" in body
    body = hx(client, "/counter/bill/clear/", {"order": str(order.pk)}).content.decode()
    assert "Remove them with the owner PIN first" in body
    line.refresh_from_db()
    assert line.quantity == 1 and not line.removed
    with pytest.raises(TypeError):
        line.delete()


def test_order_lines_are_pushed_once_sent_not_while_editing(client, on_shift):
    d = on_shift
    open_table(client, d["t1"])
    add(client, "5")
    add(client, "5")
    order = table_order(d["t1"])
    assert not OutboxEntry.objects.filter(model="billing.OrderLine").exists()
    send_kitchen(client, order)
    labels = list(
        OutboxEntry.objects.filter(
            model__in=["billing.KitchenTicket", "billing.OrderLine", "billing.KitchenTicketLine"]
        )
        .order_by("seq")
        .values_list("model", flat=True)
    )
    # Parents before children, so the server can check each one as it arrives.
    assert labels == ["billing.KitchenTicket", "billing.OrderLine", "billing.KitchenTicketLine"]
    sent = OutboxEntry.objects.get(model="billing.OrderLine")
    assert sent.fields["quantity"] == 2 and sent.fields["ticket_id"]


# --- removing a sent item ----------------------------------------------------------------


def remove(client, line, **data):
    return hx(client, f"/counter/bill/line/{line.pk}/remove-sent/", data).content.decode()


def test_removing_a_sent_item_needs_owner_pin_and_reason(client, on_shift):
    d = on_shift
    open_table(client, d["t1"])
    add(client, "5*3")
    order = table_order(d["t1"])
    send_kitchen(client, order)
    line = order.lines.get()
    assert "Write the reason" in remove(client, line, quantity="1", reason=" ", pin="1234")
    assert "Wrong owner PIN" in remove(client, line, quantity="1", reason="spilt", pin="4321")
    body = remove(client, line, quantity="1", reason="guest changed mind", pin="1234")
    cancel = KitchenTicket.objects.get(kind="cancel")
    assert f"/counter/kitchen/{cancel.pk}/print/" not in body  # this counter prints no tickets
    assert cancel.reason == "guest changed mind"
    assert cancel.approved_by is not None and cancel.approved_by.role == "owner"
    assert [(x.name, x.quantity) for x in cancel.lines.all()] == [("Dosa", 1)]
    line.refresh_from_db()
    assert line.quantity == 2 and not line.removed
    event = AuditEvent.objects.get(action="kitchen.item_removed")
    assert event.reason == "guest changed mind"
    assert event.before["quantity"] == 3 and event.after["quantity"] == 2

    # Removing the rest marks the line removed; it leaves the bill but keeps its history.
    remove(client, line, quantity="2", reason="wrong table", pin="1234")
    line.refresh_from_db()
    assert line.removed
    assert KitchenTicket.objects.filter(kind="cancel").count() == 2
    assert "is free. Type an item code" in client.get("/counter/bill/").content.decode()


def test_cancelled_ticket_prints_when_the_counter_prints_kitchen_tickets(client, on_shift):
    d = on_shift
    Counter.objects.filter(pk=d["counter"].pk).update(kitchen_tickets="print")
    open_table(client, d["t1"])
    add(client, "1")
    order = table_order(d["t1"])
    send_kitchen(client, order)
    body = remove(client, order.lines.get(), quantity="1", reason="burnt", pin="1234")
    cancel = KitchenTicket.objects.get(kind="cancel")
    assert f"/counter/kitchen/{cancel.pk}/print/?auto=1" in body
    page = client.get(f"/counter/kitchen/{cancel.pk}/print/?auto=1").content.decode()
    assert "CANCELLED" in page and "Idli" in page and "T1" in page


# --- moving -----------------------------------------------------------------------------


def test_move_to_a_free_table_keeps_the_kitchen_history(client, on_shift):
    d = on_shift
    open_table(client, d["t1"])
    add(client, "1")
    open_table(client, d["t3"])
    add(client, "5")
    order = table_order(d["t3"])
    send_kitchen(client, order)
    body = hx(client, "/counter/bill/move/", {"order": str(order.pk), "table": str(d["t1"].pk)})
    assert "T1 is not free" in body.content.decode()
    body = hx(client, "/counter/bill/move/", {"order": str(order.pk), "table": str(d["t5"].pk)})
    assert "Moved to T5" in body.content.decode()
    order.refresh_from_db()
    assert order.table == d["t5"] and order.tickets.count() == 1
    event = AuditEvent.objects.get(action="order.moved")
    assert (event.before, event.after) == ({"table": "T3"}, {"table": "T5"})


# --- printing the bill and taking cash --------------------------------------------------


def test_print_bill_sends_unsent_items_then_cash_frees_the_table(client, on_shift):
    d = on_shift
    Counter.objects.filter(pk=d["counter"].pk).update(kitchen_tickets="print")
    open_table(client, d["t3"])
    add(client, "5*2")
    order = table_order(d["t3"])
    send_kitchen(client, order)
    add(client, "1")  # never sent: goes as the last round with the bill
    total = shown_total(order)
    response = hx(
        client, "/counter/bill/print-table/", {"order": str(order.pk), "total": str(total)}
    )
    assert response.status_code == 204
    bill = Bill.objects.get()
    last = KitchenTicket.objects.get(round=2)
    assert response["HX-Redirect"] == f"/counter/tables/?print={bill.pk}&kot={last.pk}"
    assert [x.name for x in last.lines.all()] == ["Idli"]
    assert (bill.bill_type, bill.table_name, bill.total) == ("table", "T3", total)
    assert [(x.name, x.quantity) for x in bill.lines.all()] == [("Dosa", 2), ("Idli", 1)]
    assert not Payment.objects.exists()
    order.refresh_from_db()
    assert order.status == Order.Status.BILLED
    assert all(line.ticket_id for line in order.lines.all())

    page = client.get(f"/counter/tables/?print={bill.pk}&kot={last.pk}").content.decode()
    assert "Bill printed" in page and f"kot={last.pk}" in page
    printed = client.get(f"/counter/bills/{bill.pk}/print/?auto=1&kot={last.pk}").content.decode()
    assert "KITCHEN" in printed and "Round 2" in printed and bill.number in printed

    # The bill is printed: adding more is refused (cancel and re-bill come in M4).
    body = hx(client, "/counter/bill/code/", {"code": "1"}).content.decode()
    assert "This table&#x27;s bill is printed" in body
    assert "Cash paid · Free the table" in client.get("/counter/bill/").content.decode()

    response = hx(client, "/counter/bill/table-cash/", {"bill": str(bill.pk), "received": "500"})
    assert response.status_code == 204
    assert response["HX-Redirect"] == f"/counter/tables/?paid={bill.pk}&change={50000 - total}"
    payment = Payment.objects.get()
    assert (payment.amount, payment.change) == (total, 50000 - total)
    order.refresh_from_db()
    assert order.status == Order.Status.PAID
    page = client.get("/counter/tables/").content.decode()
    assert "Ordering" not in page and "Bill printed" not in page
    # Paying twice is refused.
    body = hx(client, "/counter/bill/table-cash/", {"bill": str(bill.pk)}).content.decode()
    assert "already paid" in body


def test_tables_screen_shows_state_total_and_minutes(client, on_shift):
    d = on_shift
    open_table(client, d["t1"])
    add(client, "5*2")
    Order.objects.filter(table=d["t1"]).update(created_at=timezone.now() - timedelta(minutes=12))
    page = client.get("/counter/tables/").content.decode()
    assert "Ordering" in page and "12 min" in page and "₹105.00" in page, page[
        page.find("table-grid") :
    ][:1500]
    assert page.count("Free") >= 2


def test_walk_in_order_survives_a_visit_to_a_table(client, on_shift):
    d = on_shift
    add(client, "1")
    walk_in = Order.objects.get(table__isnull=True)
    open_table(client, d["t1"])
    add(client, "5")
    hx(client, "/counter/bill/type/", {"type": "general"})
    page = client.get("/counter/bill/").content.decode()
    assert f'name="order" value="{walk_in.pk}"' in page
    assert table_order(d["t1"]).lines.get().name == "Dosa"


def test_pay_refuses_a_table_order(client, on_shift):
    d = on_shift
    open_table(client, d["t1"])
    add(client, "1")
    order = table_order(d["t1"])
    body = hx(
        client, "/counter/bill/pay/", {"order": str(order.pk), "total": str(shown_total(order))}
    )
    assert "Print the table" in body.content.decode()
    assert not Bill.objects.exists()


# --- walk-in kitchen tickets and tokens ------------------------------------------------


def test_walk_in_bill_gets_a_kitchen_ticket_and_token_when_the_counter_wants_them(client, on_shift):
    from .support.counter import pay

    d = on_shift
    Counter.objects.filter(pk=d["counter"].pk).update(kitchen_tickets="print", tokens_enabled=True)
    add(client, "5")
    response = pay(client)
    bill = Bill.objects.get()
    ticket = KitchenTicket.objects.get()
    assert response["HX-Redirect"] == f"/counter/bill/?print={bill.pk}&kot={ticket.pk}"
    assert bill.token == 1 and ticket.token == 1 and ticket.round == 1
    printed = client.get(f"/counter/bills/{bill.pk}/print/?auto=1&kot={ticket.pk}").content
    assert b"Token 1" in printed and b"KITCHEN" in printed
    add(client, "1")
    pay(client)
    assert sorted(t or 0 for t in Bill.objects.values_list("token", flat=True)) == [1, 2]
    assert Order.objects.filter(status=Order.Status.PAID).count() == 2


def test_no_ticket_or_token_by_default(client, on_shift):
    from .support.counter import pay

    add(client, "5")
    pay(client)
    assert Bill.objects.get().token is None
    assert not KitchenTicket.objects.exists()
    line = OrderLine.objects.get()
    queued = OutboxEntry.objects.filter(model="billing.OrderLine", object_id=line.pk)
    assert queued.count() == 1  # pushed with the bill


def test_tokens_restart_each_business_day(desk):
    d = desk
    Counter.objects.filter(pk=d["counter"].pk).update(tokens_enabled=True)
    tokens = []
    for day in (date(2026, 12, 1), date(2026, 12, 1), date(2026, 12, 2)):
        shift = Shift.objects.create(
            business=d["business"], counter=d["counter"], business_day=day,
            opened_by=d["cashier"], opening_cash=0,
        )  # fmt: skip
        order = Order.objects.create(business=d["business"], counter=d["counter"],
                                     created_by=d["cashier"])  # fmt: skip
        OrderLine.objects.create(business=d["business"], order=order, item=d["idli"], name="Idli",
                                 unit_price=3000, gst_rate_bp=500)  # fmt: skip
        noon = datetime.combine(day, time(12), tzinfo=INDIA)
        tokens.append(issue_bill(order, shift, d["cashier"], now=noon).bill.token)
        Shift.objects.filter(pk=shift.pk).update(status="closed")
    assert tokens == [1, 2, 1]


# --- owner settings and server push ------------------------------------------------------


def test_owner_sets_kitchen_tickets_and_tokens_per_counter(owner_client, business):
    counter = Counter.objects.get(business=business)
    page = owner_client.get("/owner/counters/").content.decode()
    assert "Kitchen tickets" in page or "kitchen tickets" in page
    response = owner_client.post(
        f"/owner/counters/{counter.pk}/settings/",
        {f"{counter.pk}-kitchen_tickets": "print", f"{counter.pk}-tokens_enabled": "on"},
    )
    assert response.status_code == 302
    counter.refresh_from_db()
    assert counter.prints_kitchen and counter.tokens_enabled
    event = AuditEvent.objects.get(action="counter.changed")
    assert event.after == {"kitchen_tickets": "print", "tokens_enabled": True}


def test_server_stores_kitchen_rounds_and_order_lines(client, token, business):
    counter = Counter.objects.get(business=business)
    cashier = Staff.objects.get(business=business)
    food = Category.objects.create(business=business, name="Tiffin")
    idli = MenuItem.objects.create(business=business, category=food, name="Idli", price=3000)
    hall = Area.objects.create(business=business, name="Hall")
    t1 = Table.objects.create(business=business, area=hall, name="T1")
    order = Order(business=business, counter=counter, created_by=cashier, bill_type="table",
                  table=t1)  # fmt: skip
    ticket = KitchenTicket(business=business, counter=counter, order=order, round=1,
                           bill_type="table", table_name="T1", staff=cashier)  # fmt: skip
    line = OrderLine(business=business, order=order, item=idli, name="Idli", unit_price=3000,
                     gst_rate_bp=500, ticket=ticket)  # fmt: skip
    ticket_line = KitchenTicketLine(business=business, ticket=ticket, order_line=line,
                                    position=1, name="Idli", quantity=1)  # fmt: skip
    rows = [order, ticket, line, ticket_line]
    assert statuses(send(client, token, [entry(row) for row in rows])) == ["accepted"] * 4
    assert OrderLine.objects.get().ticket == KitchenTicket.objects.get()
    # A later copy of the line (removed with the owner PIN) updates it.
    response = send(client, token, [entry(line, seq=999_999, removed=True)])
    assert statuses(response) == ["accepted"]
    assert OrderLine.objects.get().removed


def test_screen_redraws_the_menu_after_a_sync_brings_changes(client, on_shift):
    """The status bar and the item grid both carry the sync cursor; the page compares them."""
    d = on_shift
    config = CounterConfig.load()
    config.cursor = 41
    config.save()
    page = client.get("/counter/bill/").content.decode()
    assert 'id="status" data-cursor="41"' in page and 'data-cursor="41" data-category=' in page
    MenuItem.objects.filter(pk=d["dosa"].pk).update(hidden=True)
    CounterConfig.objects.update(cursor=42)
    assert 'data-cursor="42"' in client.get("/counter/status/").content.decode()
    category = d["dosa"].category_id
    grid = client.get(f"/counter/bill/?category={category}", HTTP_HX_REQUEST="true")
    body = grid.content.decode()
    assert body.startswith('<div id="menu"') or 'id="menu"' in body[:200]
    assert "Dosa" not in body and "Idli" in body


# --- properties (CodeRabbit review of PR #11) --------------------------------------------


@given(
    splits=st.lists(st.integers(min_value=1, max_value=50), min_size=1, max_size=6),
    price=st.integers(min_value=1, max_value=500_000),
    rate=st.sampled_from([0, 500, 1200, 1800, 2800]),
    inclusive=st.booleans(),
    packing=st.integers(min_value=0, max_value=5_000),
    bill_type=st.sampled_from(["table", "general", "parcel"]),
)
def test_a_dish_split_across_rounds_bills_like_one_line(
    splits, price, rate, inclusive, packing, bill_type
):
    """However the same dish is spread over rounds, the bill equals one line of the total."""
    item_id = uuid7()

    def line(quantity):
        return OrderLine(
            item_id=item_id, name="Dosa", unit_price=price, price_includes_gst=inclusive,
            gst_rate_bp=rate, packing_charge=packing, quantity=quantity,
        )  # fmt: skip

    grouped = bill_inputs([line(q) for q in splits])
    assert len(grouped) == 1
    single = calc.bill_amounts([line(sum(splits)).as_input()], bill_type, False)
    merged = calc.bill_amounts([given for _, given in grouped], bill_type, False)
    assert (merged.total, merged.cgst, merged.sgst) == (single.total, single.cgst, single.sgst)


def test_tokens_are_kept_apart_per_counter(desk):
    d = desk
    other = Counter.objects.create(
        business=d["business"], outlet=d["counter"].outlet, name="Counter 2", series="B",
        tokens_enabled=True,
    )  # fmt: skip
    Counter.objects.filter(pk=d["counter"].pk).update(tokens_enabled=True)
    tokens = []
    for counter in (d["counter"], other, d["counter"], other, other):
        shift, _ = Shift.objects.get_or_create(
            business=d["business"], counter=counter, status="open",
            defaults={"business_day": date(2026, 12, 1), "opened_by": d["cashier"],
                      "opening_cash": 0},
        )  # fmt: skip
        order = Order.objects.create(business=d["business"], counter=counter,
                                     created_by=d["cashier"])  # fmt: skip
        OrderLine.objects.create(business=d["business"], order=order, item=d["idli"],
                                 name="Idli", unit_price=3000, gst_rate_bp=500)  # fmt: skip
        noon = datetime.combine(date(2026, 12, 1), time(12), tzinfo=INDIA)
        tokens.append(issue_bill(order, shift, d["cashier"], now=noon).bill.token)
    assert tokens == [1, 1, 2, 2, 3]
