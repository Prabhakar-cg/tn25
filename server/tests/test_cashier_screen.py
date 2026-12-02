"""Cashier screens: PIN sign-in and lockout, idle lock, shift, billing, pay, print (T220-T226)."""

import itertools
from datetime import timedelta
from unittest import mock

import pytest
from django.db import IntegrityError, connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tn25.audit.models import AuditEvent
from tn25.billing.models import Bill, Order, OrderLine, Payment, Shift, SoldOutSwitch
from tn25.business.models import Counter, Staff
from tn25.counter import cashier as desks
from tn25.counter.models import CounterConfig
from tn25.menu.models import Category, MenuItem, Variant

from .support.counter import pay

pytestmark = pytest.mark.django_db

counter_mode = override_settings(IS_COUNTER=True, TN25_MODE="counter")


@pytest.fixture(autouse=True)
def _counter_mode():
    with counter_mode:
        yield


@pytest.fixture
def desk(business):
    counter = Counter.objects.get(business=business)
    cashier = Staff(business=business, name="Ravi", role="cashier")
    cashier.set_pin("4321")
    cashier.save()
    food = Category.objects.create(business=business, name="Tiffin")
    drinks = Category.objects.create(business=business, name="Drinks")
    dosa = MenuItem.objects.create(business=business, category=food, name="Dosa", price=5000)
    ghee = Variant.objects.create(business=business, item=dosa, name="Ghee", code="7", price=9000)
    idli = MenuItem.objects.create(
        business=business, category=food, name="Idli", code="1", price=3000, packing_charge=500
    )
    tea = MenuItem.objects.create(
        business=business, category=drinks, name="Tea", code="20", price=1500,
        price_includes_gst=True,
    )  # fmt: skip
    config = CounterConfig.load()
    config.server_url = "https://raspian.local"
    config.device_token = "test-token"
    config.business_id = business.pk
    config.counter_id = counter.pk
    config.first_pull_done = True
    config.save()
    return {
        "business": business, "counter": counter, "cashier": cashier, "dosa": dosa,
        "ghee": ghee, "idli": idli, "tea": tea, "drinks": drinks,
    }  # fmt: skip


def sign_in(client, staff, pin):
    return client.post("/counter/login/", {"staff": str(staff.pk), "pin": pin})


@pytest.fixture
def signed_in(client, desk):
    assert sign_in(client, desk["cashier"], "4321")["Location"] == "/counter/bill/"
    return desk


@pytest.fixture
def on_shift(client, signed_in):
    response = client.post("/counter/shift/open/", {"opening_cash": "1,000.50"})
    assert response["Location"] == "/counter/bill/"
    return signed_in


def hx(client, url, data=None):
    return client.post(url, data or {}, HTTP_HX_REQUEST="true")


def open_order():
    return Order.objects.get(status=Order.Status.OPEN)


# --- sign in -------------------------------------------------------------------------


def test_unpaired_counter_goes_to_pairing(client, db):
    assert client.get("/counter/bill/")["Location"] == "/counter/pair/"
    assert client.get("/counter/login/")["Location"] == "/counter/pair/"


def test_billing_needs_a_cashier(client, desk):
    assert client.get("/counter/bill/")["Location"] == "/counter/login/"
    response = hx(client, "/counter/bill/code/", {"code": "1"})
    assert response.status_code == 204
    assert response["HX-Redirect"] == "/counter/login/"
    assert not Order.objects.exists()


def test_login_page_lists_staff(client, desk):
    body = client.get("/counter/login/").content.decode()
    assert "Ravi" in body
    assert "Owner" in body


def test_wrong_pin_then_lockout_after_five(client, desk):
    for _ in range(4):
        assert "Wrong PIN" in sign_in(client, desk["cashier"], "0000").content.decode()
    body = sign_in(client, desk["cashier"], "0000").content.decode()
    assert "Too many wrong PINs" in body
    # Even the right PIN is refused while locked.
    assert sign_in(client, desk["cashier"], "4321").status_code == 200
    assert AuditEvent.objects.filter(action="pin.locked").count() == 1
    config = CounterConfig.load()
    config.pin_locked_until = timezone.now() - timedelta(seconds=1)
    config.save()
    assert sign_in(client, desk["cashier"], "4321").status_code == 302


def test_the_fifth_wrong_pin_counts_and_locks_in_one_statement(client, desk):
    """No moment exists where five failures are stored but the lock is not, so a right PIN
    typed in another tab at that instant cannot sign in and wipe the lock."""
    CounterConfig.objects.update(pin_failures=4)
    with CaptureQueriesContext(connection) as queries:
        sign_in(client, desk["cashier"], "0000")
    writes = [
        q["sql"] for q in queries.captured_queries
        if q["sql"].startswith("UPDATE") and "counter_counterconfig" in q["sql"]
    ]  # fmt: skip
    assert len(writes) == 1
    config = CounterConfig.load()
    assert config.pin_locked_until is not None and config.pin_failures == 0
    assert AuditEvent.objects.filter(action="pin.locked").count() == 1


def test_pin_lock_follows_five_wrong_in_a_row(desk):
    """Property, checked for every sequence of up to six right or wrong PINs: the counter
    locks exactly when five wrong PINs come in a row (a right PIN resets the count; nothing is
    accepted while locked), and each lock is audited once."""
    config = CounterConfig.load()
    counter = Counter.objects.get(business=desk["cashier"].business_id)
    for length in range(7):
        for attempts in itertools.product((True, False), repeat=length):
            CounterConfig.objects.update(pin_failures=0, pin_locked_until=None)
            audited = AuditEvent.objects.filter(action="pin.locked").count()  # append-only
            config.refresh_from_db()
            run = locks = 0
            for right in attempts:
                pin = "4321" if right else "0000"
                accepted = desks.try_pin(config, counter, desk["cashier"], pin)
                assert accepted == (right and not locks), attempts
                if not locks:
                    run = 0 if right else run + 1
                    if run == 5:
                        locks, run = 1, 0
            config.refresh_from_db()
            assert (config.pin_locked_until is not None) == bool(locks), attempts
            assert config.pin_failures == run, attempts
            locked_now = AuditEvent.objects.filter(action="pin.locked").count() - audited
            assert locked_now == locks, attempts


def test_right_pin_resets_the_failure_count(client, desk):
    for _ in range(4):
        sign_in(client, desk["cashier"], "0000")
    sign_in(client, desk["cashier"], "4321")
    assert CounterConfig.load().pin_failures == 0
    assert AuditEvent.objects.filter(action="cashier.signed_in").count() == 1


def test_login_without_choosing_a_name(client, desk):
    assert "Tap your name" in client.post("/counter/login/", {"pin": "4321"}).content.decode()


def test_idle_lock_and_unlock_by_another_cashier(client, signed_in):
    desk = signed_in
    session = client.session
    session[desks.SESSION_SEEN] = (timezone.now() - timedelta(minutes=6)).timestamp()
    session.save()
    assert client.get("/counter/bill/")["Location"] == "/counter/login/"
    owner = Staff.objects.get(business=desk["business"], role="owner")
    sign_in(client, owner, "1234")
    assert client.session[desks.SESSION_CASHIER] == str(owner.pk)


def test_lock_button_signs_out(client, signed_in):
    assert client.post("/counter/lock/")["Location"] == "/counter/login/"
    assert client.get("/counter/bill/")["Location"] == "/counter/login/"


def test_hidden_staff_cannot_stay_signed_in(client, signed_in):
    Staff.objects.filter(pk=signed_in["cashier"].pk).update(hidden=True)
    assert client.get("/counter/bill/")["Location"] == "/counter/login/"


# --- shift ---------------------------------------------------------------------------


def test_billing_needs_an_open_shift(client, signed_in):
    assert client.get("/counter/bill/")["Location"] == "/counter/shift/open/"


def test_open_shift_records_cash_and_audit(client, on_shift):
    shift = Shift.objects.get()
    assert shift.opening_cash == 100050
    assert shift.opened_by == on_shift["cashier"]
    assert AuditEvent.objects.filter(action="shift.opened").exists()
    # A second visit goes straight to billing.
    assert client.get("/counter/shift/open/")["Location"] == "/counter/bill/"


@pytest.mark.parametrize("amount", ["abc", "-5"])
def test_open_shift_rejects_bad_amounts(client, signed_in, amount):
    response = client.post("/counter/shift/open/", {"opening_cash": amount})
    assert response.status_code == 200
    assert not Shift.objects.exists()


# --- billing screen ------------------------------------------------------------------


def test_billing_screen_shows_menu_and_switches_category(client, on_shift):
    body = client.get("/counter/bill/").content.decode()
    assert "Tea" in body  # Drinks sorts first
    body = client.get("/counter/bill/", {"category": str(on_shift["dosa"].category_id)})
    body = body.content.decode()
    assert "Dosa<em>Ghee</em>" in body
    assert "Idli" in body
    partial = client.get(
        "/counter/bill/", {"category": str(on_shift["drinks"].pk)}, HTTP_HX_REQUEST="true"
    ).content.decode()
    assert "Tea" in partial
    assert "Idli" not in partial
    assert "<html" not in partial


def test_tap_adds_and_repeats_increase_quantity(client, on_shift):
    for _ in range(2):
        response = hx(client, "/counter/bill/add/", {"item": str(on_shift["idli"].pk)})
    assert response.status_code == 200
    line = OrderLine.objects.get()
    assert (line.name, line.quantity, line.unit_price) == ("Idli", 2, 3000)
    assert "₹60.00" in response.content.decode()


def test_tap_variant(client, on_shift):
    s = on_shift
    hx(client, "/counter/bill/add/", {"item": str(s["dosa"].pk), "variant": str(s["ghee"].pk)})
    line = OrderLine.objects.get()
    assert (line.name, line.unit_price, line.variant) == ("Dosa · Ghee", 9000, s["ghee"])


@pytest.mark.parametrize(("text", "quantity"), [("1", 1), ("1*3", 3), (" 1 * 2 ", 2)])
def test_code_box_with_quantity(client, on_shift, text, quantity):
    hx(client, "/counter/bill/code/", {"code": text})
    assert OrderLine.objects.get().quantity == quantity


def test_code_box_variant_code(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "7"})
    assert OrderLine.objects.get().variant == on_shift["ghee"]


def test_code_box_name_search(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "tea"})
    assert OrderLine.objects.get().item == on_shift["tea"]
    body = hx(client, "/counter/bill/code/", {"code": "d"}).content.decode()
    assert "Did you mean" in body  # Dosa · Ghee and Idli both match "d"
    assert OrderLine.objects.count() == 1


def test_code_box_unknown_and_bad_quantity(client, on_shift):
    body = hx(client, "/counter/bill/code/", {"code": "999"}).content.decode()
    assert "No item with code" in body
    assert "1 to 999" in hx(client, "/counter/bill/code/", {"code": "1*0"}).content.decode()
    assert not OrderLine.objects.exists()


def test_line_plus_minus_note_remove(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})
    line = OrderLine.objects.get()
    url = f"/counter/bill/line/{line.pk}/"
    hx(client, url, {"action": "plus"})
    hx(client, url, {"action": "minus"})
    hx(client, url, {"action": "note", "note": "less oil"})
    line.refresh_from_db()
    assert (line.quantity, line.note) == (1, "less oil")
    hx(client, url, {"action": "minus"})
    assert not OrderLine.objects.exists()


def test_clear_discards_the_order(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})
    hx(client, "/counter/bill/clear/", {"order": str(open_order().pk)})
    assert Order.objects.get().status == Order.Status.DISCARDED
    assert "Type an item code" in client.get("/counter/bill/").content.decode()


def test_parcel_shows_packing(client, on_shift):
    hx(client, "/counter/bill/type/", {"type": "parcel"})
    body = hx(client, "/counter/bill/code/", {"code": "1*2"}).content.decode()
    assert "Idli (packing)" in body
    assert open_order().bill_type == "parcel"


# --- pay and print -------------------------------------------------------------------


def test_pay_issues_bill_with_change_and_prints(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1*2"})  # 2 x ₹30 + 5% GST = ₹63
    response = pay(client, {"received": "100"})
    assert response.status_code == 204
    bill = Bill.objects.get()
    assert bill.total == 6300
    assert bill.cashier == on_shift["cashier"]
    assert Payment.objects.get().change == 3700
    assert response["HX-Redirect"] == f"/counter/bill/?print={bill.pk}&change=3700"
    page = client.get(response["HX-Redirect"]).content.decode()
    assert bill.number in page
    assert "₹37.00" in page
    assert f"/counter/bills/{bill.pk}/print/?auto=1" in page
    printed = client.get(f"/counter/bills/{bill.pk}/print/?auto=1").content.decode()
    assert "TAX INVOICE" in printed
    assert "window.print()" in printed
    assert "₹63.00" in printed
    # The next order starts empty.
    assert "Type an item code" in page
    assert 'class="active"' in page and "General" in page  # the next order starts as General


def test_pay_without_cash_typed(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "20"})
    response = pay(client)
    assert response["HX-Redirect"].endswith(f"?print={Bill.objects.get().pk}")
    assert Payment.objects.get().received is None


def test_pay_refuses_short_cash_and_empty_orders(client, on_shift):
    assert "Add at least one item" in pay(client).content.decode()
    hx(client, "/counter/bill/code/", {"code": "1"})
    response = pay(client, {"received": "10"})
    assert response.status_code == 200
    assert not Bill.objects.exists()
    # Look for the echoed input, not bare "abc": line IDs are UUIDs and can contain it.
    assert 'value="abc"' not in pay(client, {"received": "abc"}).content.decode()
    assert not Bill.objects.exists()


def test_clock_block_stops_billing(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})
    config = CounterConfig.load()
    config.clock_drift_seconds = 2 * 60 * 60
    config.save()
    assert "clock" in pay(client).content.decode()
    assert "clock" in hx(client, "/counter/bill/code/", {"code": "1"}).content.decode()
    assert not Bill.objects.exists()


def test_print_58mm_and_composition(client, on_shift):
    business = on_shift["business"]
    business.gst_scheme = "composition"
    business.save()
    config = CounterConfig.load()
    config.paper_width_mm = 58
    config.save()
    hx(client, "/counter/bill/code/", {"code": "1"})
    pay(client)
    printed = client.get(f"/counter/bills/{Bill.objects.get().pk}/print/").content.decode()
    assert "58mm" in printed
    assert "BILL OF SUPPLY" in printed
    assert "window.print()" not in printed


def test_bills_from_an_earlier_shift_need_the_owner_pin(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})
    pay(client)
    bill = Bill.objects.get()
    Shift.objects.update(status=Shift.Status.CLOSED)
    client.post("/counter/shift/open/", {"opening_cash": "0"})
    body = client.get(f"/counter/bills/{bill.pk}/print/").content.decode()
    assert "owner PIN" in body


def test_recent_bills(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})
    pay(client)
    body = client.get("/counter/bills/").content.decode()
    assert Bill.objects.get().number in body


# --- sold out ------------------------------------------------------------------------


def test_sold_out_today_and_back(client, on_shift):
    s = on_shift
    response = client.post("/counter/sold-out/", {"item": str(s["idli"].pk), "state": "today"})
    assert response["Location"] == "/counter/sold-out/"
    assert "sold out" in hx(client, "/counter/bill/code/", {"code": "1"}).content.decode()
    assert not OrderLine.objects.exists()
    assert "Make available" in client.get("/counter/sold-out/").content.decode()
    client.post("/counter/sold-out/", {"item": str(s["idli"].pk), "state": "on"})
    hx(client, "/counter/bill/code/", {"code": "1"})
    assert OrderLine.objects.count() == 1
    assert SoldOutSwitch.objects.count() == 2


def test_sold_out_variant_and_held(client, on_shift):
    s = on_shift
    client.post(
        "/counter/sold-out/",
        {"item": str(s["dosa"].pk), "variant": str(s["ghee"].pk), "state": "held"},
    )
    assert "sold out" in hx(client, "/counter/bill/code/", {"code": "7"}).content.decode()
    body = client.get("/counter/bill/", {"category": str(s["dosa"].category_id)})
    assert "item-btn off" in body.content.decode()


def test_sold_out_today_ends_with_the_business_day(on_shift):
    s = on_shift
    yesterday = timezone.localdate() - timedelta(days=2)
    SoldOutSwitch.objects.create(
        business=s["business"], counter=s["counter"], item=s["idli"], state="today",
        business_day=yesterday, staff=s["cashier"],
    )  # fmt: skip
    from tn25.billing.models import sold_out_keys

    assert sold_out_keys(s["business"].pk, Shift.objects.get().business_day) == set()


def test_bill_print_can_be_framed_by_the_billing_screen(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})
    pay(client)
    response = client.get(f"/counter/bills/{Bill.objects.get().pk}/print/")
    assert response["X-Frame-Options"] == "SAMEORIGIN"


def test_quick_cash_buttons_pay_with_a_note(client, on_shift):
    body = hx(client, "/counter/bill/code/", {"code": "1*2"}).content.decode()  # ₹63
    assert 'value="₹100.00"' in body and 'value="₹200.00"' in body
    pay(client, {"received": "₹100.00"})
    assert Payment.objects.get().change == 3700


# --- review fixes (PR #9) -----------------------------------------------------------


def test_clear_from_a_stale_tab_keeps_the_ticket(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})
    body = hx(client, "/counter/bill/clear/", {"order": "an-older-ticket"}).content.decode()
    assert "changed in another window" in body
    assert open_order().lines.count() == 1


def test_pay_refuses_a_total_the_cashier_did_not_see(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})  # ₹31.50 on screen
    hx(client, "/counter/bill/code/", {"code": "1"})  # another tab adds one more: ₹63
    order = str(open_order().pk)
    body = hx(client, "/counter/bill/pay/", {"total": "3150", "order": order}).content.decode()
    assert "order changed" in body
    assert not Bill.objects.exists()
    assert hx(client, "/counter/bill/pay/", {"total": "6300", "order": order}).status_code == 204


def test_items_in_a_hidden_category_cannot_be_added(client, on_shift):
    on_shift["drinks"].hidden = True
    on_shift["drinks"].save()
    body = hx(client, "/counter/bill/code/", {"code": "20"}).content.decode()
    assert "not on the menu" in body
    assert not OrderLine.objects.exists()


def test_a_huge_typed_quantity_is_a_plain_error(client, on_shift):
    body = hx(client, "/counter/bill/code/", {"code": "1*" + "9" * 5000}).content.decode()
    assert "1 to 999" in body


def test_second_shift_open_redirects_instead_of_failing(client, signed_in):
    with mock.patch(
        "tn25.counter.billing_views.Shift.objects.create", side_effect=IntegrityError("dup")
    ):
        response = client.post("/counter/shift/open/", {"opening_cash": "100"})
    assert response["Location"] == "/counter/bill/"


def test_every_print_after_the_first_is_an_audited_reprint(client, on_shift):
    hx(client, "/counter/bill/code/", {"code": "1"})
    response = pay(client)
    bill = Bill.objects.get()
    client.get(f"/counter/bills/{bill.pk}/print/?auto=1")
    assert AuditEvent.objects.get(action="bill.printed").object_id == str(bill.pk)
    assert not AuditEvent.objects.filter(action="bill.reprinted").exists()
    # Print again, and a refresh of the billing screen that loads the print frame again.
    client.get(f"/counter/bills/{bill.pk}/print/?auto=1&reprint=1")
    client.get(response["HX-Redirect"])  # the page itself prints nothing
    client.get(f"/counter/bills/{bill.pk}/print/?auto=1")  # the frame it loads
    reprints = AuditEvent.objects.filter(action="bill.reprinted")
    assert reprints.count() == 2
    assert {e.staff for e in reprints} == {on_shift["cashier"]}
    assert AuditEvent.objects.filter(action="bill.printed").count() == 1


@pytest.mark.parametrize(
    "shown", [None, "", "abc", "-100", "63.00", "\u00b2", "\u0663", "9" * 13, "9" * 5000]
)
def test_pay_needs_the_total_on_screen(client, on_shift, shown):
    hx(client, "/counter/bill/code/", {"code": "1"})
    data = {"order": str(open_order().pk)}
    if shown is not None:
        data["total"] = shown
    body = hx(client, "/counter/bill/pay/", data).content.decode()
    assert "order changed" in body
    assert not Bill.objects.exists()


@pytest.mark.parametrize("order", [None, "", "an-older-ticket"])
def test_pay_from_a_tab_showing_another_order_is_refused(client, on_shift, order):
    hx(client, "/counter/bill/code/", {"code": "1"})
    data = {"total": "3150"}
    if order is not None:
        data["order"] = order
    body = hx(client, "/counter/bill/pay/", data).content.decode()
    assert "order changed" in body
    assert not Bill.objects.exists()


def test_cashier_pages_are_not_found_on_an_owner_server(client, desk):
    with override_settings(IS_COUNTER=False, TN25_MODE="server"):
        assert client.get("/counter/bill/").status_code == 404


def test_a_later_on_switch_hides_an_older_hold(on_shift):
    s = on_shift
    day = timezone.localdate()
    for state in ("held", "on"):
        SoldOutSwitch.objects.create(
            business=s["business"], counter=s["counter"], item=s["idli"], state=state,
            business_day=day, staff=s["cashier"],
        )  # fmt: skip
    from tn25.billing.models import sold_out_keys

    assert sold_out_keys(s["business"].pk, day) == set()
