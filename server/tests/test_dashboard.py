"""The owner's dashboard and audit list (M6 PR A: US8, FR-035, FR-037).

The first test runs the M6 trial on the counter screens: 20 bills with a discount, a cancel, a
credit note, a cash out and a shift closed ₹50 short. It sends what the counter queued to the
server through the real push API and checks the dashboard shows the counter's own day report to
the paisa (SC-003).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.db import transaction
from django.utils import timezone

from tn25.audit import log as audit
from tn25.audit.models import AuditEvent
from tn25.billing import shifts
from tn25.billing.models import Bill, BillLine, Order, OrderLine, Shift
from tn25.business.models import Business, Counter, Outlet, Staff
from tn25.core import rls
from tn25.core.businessday import business_day
from tn25.core.money import format_inr
from tn25.counter.models import OutboxEntry
from tn25.dashboard import audit_list, sales
from tn25.menu.models import Category, MenuItem
from tn25.sync.models import DeviceToken, digest

from .test_control import OWNER_PIN, add, counter_mode, desk, discount, on_shift, pay  # noqa: F401
from .test_rls import as_plain_role  # noqa: F401
from .test_sync_api import make_pairing, pair

pytestmark = pytest.mark.django_db

IST = ZoneInfo("Asia/Kolkata")


def push(client, business, sent):
    make_pairing(business)
    token = pair(client).json()["token"]
    for start in range(0, len(sent), 100):
        response = client.post(
            "/api/sync/push",
            {"entries": sent[start : start + 100]},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Device {token}",
        )
        assert response.status_code == 200, response.content
        assert {r["status"] for r in response.json()["results"]} == {"accepted"}


def run_trial(client, kit):
    """The M6 trial on the counter, pushed to the server. Returns the counter's day report."""
    business, counter = kit["business"], kit["counter"]
    with counter_mode, transaction.atomic():
        client.post("/counter/login/", {"staff": str(kit["cashier"].pk), "pin": "4321"})
        client.post("/counter/shift/open/", {"opening_cash": "1000"})
        add(client, "5*2")
        discount(client, "10")
        first = pay(client)
        add(client, "1")
        wrong = pay(client)
        client.post(f"/counter/bills/{wrong.pk}/cancel/", {"reason": "Wrong", "pin": OWNER_PIN})
        for n in range(18):  # 20 bills in all
            add(client, "1" if n % 2 else "5")
            pay(client)
        client.post("/counter/shift/cash-out/", {"amount": "200", "reason": "Supplier"})
        expected = shifts.cash(Shift.objects.get(status="open")).expected
        counted = expected - 5000  # ₹50 short
        client.post(
            "/counter/shift/close/",
            {"coins": f"{counted // 100}.{counted % 100:02d}", "reason": "Short"},
        )
        client.post("/counter/shift/open/", {"opening_cash": "500"})
        dosa = first.lines.get()
        client.post(f"/counter/bills/{first.pk}/credit/",
                    {f"q-{dosa.pk}": "1", "reason": "Cold", "pin": OWNER_PIN})  # fmt: skip
        day = first.business_day
        on_counter = shifts.day_report(counter, day)
        assert on_counter.bills == 19 and on_counter.refunds == 4726
        sent = [entry.as_payload() for entry in OutboxEntry.objects.order_by("seq")]
        transaction.set_rollback(True)  # the counter's rows lived only on the laptop

    push(client, business, sent)
    return day, on_counter


def test_m6_trial_dashboard_equals_the_counters_day_report(client, desk):  # noqa: F811
    business = desk["business"]
    day, on_counter = run_trial(client, desk)
    figures = (on_counter.bills, on_counter.total, on_counter.discounts, on_counter.refunds)
    seen = sales.day_sales(business, day)
    assert (seen.report.bills, seen.report.total, seen.report.discounts, seen.report.refunds) == (
        figures
    )
    assert seen.cash_difference == -5000

    client.force_login(business.owner)
    page = client.get(f"/owner/?day={day.isoformat()}").content.decode()
    for text in (
        format_inr(figures[1]),  # sales
        format_inr(figures[1] - figures[3]),  # after refunds
        "19 bills",
        "Wrong",  # the cancel's reason
        "Cold",  # the credit note's reason
        "Regular guest",  # the discount's reason
        "approved by Owner",
        "Short",
        "Counter 1: synced",
    ):
        assert text in page, text


def _bill(business, counter, cashier, shift, n, made, day, total=10500, name="Dosa"):
    order = Order.objects.create(business=business, counter=counter, created_by=cashier)
    bill = Bill.objects.create(
        business=business, counter=counter, shift=shift, order=order, cashier=cashier,
        number=f"{counter.series}/26-27/{n:04d}", financial_year=2026, sequence=n,
        bill_type="general", business_day=day, taxable=10000, cgst=250, sgst=250, total=total,
        created_at=made,
    )  # fmt: skip
    BillLine.objects.create(
        business=business, bill=bill, position=1, name=name, quantity=2, unit_price=5000,
        gst_rate_bp=500, taxable=10000, cgst=250, sgst=250, total=total,
    )  # fmt: skip
    return bill


@pytest.fixture
def two_counters(business):
    counter = Counter.objects.get(business=business)
    second = Counter.objects.create(
        business=business, outlet=counter.outlet, name="Counter 2", series="B"
    )
    cashier = Staff.objects.create(business=business, name="Ravi", role="cashier")
    day = business_day(timezone.now(), business.day_cutoff)
    shift_a = Shift.objects.create(
        business=business, counter=counter, business_day=day, opened_by=cashier, opening_cash=0
    )
    shift_b = Shift.objects.create(
        business=business, counter=second, business_day=day, opened_by=cashier, opening_cash=0
    )
    return {"a": counter, "b": second, "cashier": cashier, "day": day, "sa": shift_a, "sb": shift_b}


def test_a_bill_after_midnight_before_the_cutoff_counts_in_its_business_day(business):
    counter = Counter.objects.get(business=business)
    cashier = Staff.objects.create(business=business, name="Ravi", role="cashier")
    day = timezone.localdate() - timedelta(days=2)
    shift = Shift.objects.create(
        business=business, counter=counter, business_day=day, opened_by=cashier, opening_cash=0
    )
    evening = datetime.combine(day, datetime.min.time(), tzinfo=IST) + timedelta(hours=21)
    _bill(business, counter, cashier, shift, 1, evening, day)
    _bill(business, counter, cashier, shift, 2, evening + timedelta(hours=3, minutes=30), day)
    seen = sales.day_sales(business, day)
    assert seen.report.bills == 2 == shifts.day_report(counter, day).bills
    assert seen.hours[0]["hour"] == 0  # the chart starts at midnight to show the 12:30 am bill
    assert {slot["hour"]: slot["bills"] for slot in seen.hours}[0] == 1
    assert sales.day_sales(business, day + timedelta(days=1)).report.bills == 0


def test_pick_a_day_and_a_counter(owner_client, two_counters):
    t = two_counters
    now = timezone.now()
    _bill(t["a"].business, t["a"], t["cashier"], t["sa"], 1, now, t["day"], total=10000)
    _bill(t["b"].business, t["b"], t["cashier"], t["sb"], 1, now, t["day"], total=20000)
    page = owner_client.get("/owner/").content.decode()
    assert "₹300.00" in page and "By counter" in page and "Counter 2" in page
    one = owner_client.get(f"/owner/?counter={t['b'].pk}").content.decode()
    assert "₹200.00" in one and "₹300.00" not in one and "By counter" not in one
    yesterday = (t["day"] - timedelta(days=1)).isoformat()
    past = owner_client.get(f"/owner/?day={yesterday}").content.decode()
    assert "Yesterday" in past and "₹300.00" not in past and "Back to today" in past
    future = owner_client.get("/owner/?day=2099-01-01").content.decode()
    assert "₹300.00" in future  # a day after today shows today
    assert owner_client.get("/owner/?day=junk&counter=junk").status_code == 200


def test_the_dashboard_refreshes_itself_every_30_seconds(owner_client):
    page = owner_client.get("/owner/?day=2026-12-01").content.decode()
    assert 'hx-trigger="every 30s"' in page and 'hx-get="/owner/?day=2026-12-01"' in page
    part = owner_client.get("/owner/", HTTP_HX_REQUEST="true").content.decode()
    assert part.lstrip().startswith('<div id="sales"') and "Setup" not in part


def test_top_items_payments_and_counts_leave_cancelled_bills_out(business):
    counter = Counter.objects.get(business=business)
    cashier = Staff.objects.create(business=business, name="Ravi", role="cashier")
    day = business_day(timezone.now(), business.day_cutoff)
    shift = Shift.objects.create(
        business=business, counter=counter, business_day=day, opened_by=cashier, opening_cash=0
    )
    now = timezone.now()
    for n in range(12):
        _bill(business, counter, cashier, shift, n + 1, now, day, name=f"Item {n:02d}")
    seen = sales.day_sales(business, day)
    assert len(seen.top) == sales.TOP_ITEMS
    assert seen.average == 10500
    assert seen.gst == 12 * 500


def test_freshness_levels_and_revoked_counters_left_out(business):
    first = Counter.objects.get(business=business)
    outlet = Outlet.objects.get(business=business)
    names = ["Counter 2", "Counter 3", "Counter 4", "Counter 5"]
    others = [
        Counter.objects.create(business=business, outlet=outlet, name=name, series=name[-1])
        for name in names
    ]
    now = timezone.now()
    seen = [now - timedelta(minutes=2), now - timedelta(minutes=30), now - timedelta(hours=2)]
    for n, (counter, last) in enumerate(zip([first, *others[:2]], seen, strict=True)):
        DeviceToken.objects.create(
            business=business, counter=counter, token_hash=digest(f"t{n}"), last_seen_at=last
        )
    DeviceToken.objects.create(business=business, counter=others[2], token_hash=digest("never"))
    DeviceToken.objects.create(
        business=business, counter=others[3], token_hash=digest("gone"), revoked_at=now
    )
    rows = {row.counter.name: row.level for row in sales.freshness(business, now)}
    assert rows == {
        "Counter 1": "ok",
        "Counter 2": "stale",
        "Counter 3": "offline",
        "Counter 4": "offline",
    }


def test_the_dashboard_says_when_figures_may_be_behind(owner_client, business):
    counter = Counter.objects.get(business=business)
    DeviceToken.objects.create(
        business=business,
        counter=counter,
        token_hash=digest("x"),
        last_seen_at=timezone.now() - timedelta(minutes=20),
    )
    page = owner_client.get("/owner/").content.decode()
    assert "fresh-stale" in page and "Figures may be behind" in page
    assert "synced 20\xa0minutes ago" in page


# --- audit list (T610, T611) ----------------------------------------------------------------


@pytest.fixture
def events(business, two_counters):
    t = two_counters
    owner = Staff.objects.get(business=business, role="owner")
    now = timezone.now()
    bill = _bill(business, t["a"], t["cashier"], t["sa"], 1, now, t["day"])
    cashier = {"cashier": str(t["cashier"].pk)}
    audit.record(business.pk, "bill.cancelled", bill, staff=owner, counter=t["a"],
                 before={"number": bill.number, "total": bill.total},
                 after={"refund": 10500, **cashier}, reason="Wrong item")  # fmt: skip
    audit.record(business.pk, "order.discount", bill.order, staff=owner, counter=t["b"],
                 after={"kind": "percent", "value": 1000, **cashier}, reason="Regular")  # fmt: skip
    audit.record(business.pk, "price.changed", None, user=business.owner,
                 before={"price": 5000}, after={"price": 5500})  # fmt: skip
    audit.record(business.pk, "cashier.signed_in", t["cashier"], staff=t["cashier"],
                 counter=t["b"])  # fmt: skip
    AuditEvent.objects.create(business=business, action="shift.cash_out", staff=t["cashier"],
                              counter=t["a"], after={"amount": 20000}, reason="Supplier",
                              created_at=now - timedelta(days=10))  # fmt: skip
    other = Business.objects.create(name="Other", address="x")
    audit.record(other.pk, "bill.cancelled", None, reason="Not ours")
    return {**t, "bill": bill, "owner": owner}


def test_audit_list_shows_who_did_it_who_approved_and_the_change_in_words(owner_client, events):
    page = owner_client.get("/owner/audit/").content.decode()
    assert "Bill cancelled" in page and "Wrong item" in page and events["bill"].number in page
    assert "Ravi" in page and "Owner" in page
    assert "price: ₹50.00 → ₹55.00" in page
    assert "value: 10%" in page
    assert "Not ours" not in page  # another business's events never show
    assert "Supplier" not in page  # older than the last 7 days


@pytest.mark.parametrize(
    ("kind", "shown", "hidden"),
    [
        ("cancels", "Wrong item", "Regular"),
        ("discounts", "Regular", "Wrong item"),
        ("changes", "Price changed", "Wrong item"),
        ("logins", "Signed in", "Wrong item"),
        ("cash", "Nothing for these dates", "Wrong item"),
    ],
)
def test_audit_type_filter(owner_client, events, kind, shown, hidden):
    page = owner_client.get(f"/owner/audit/?type={kind}").content.decode()
    assert shown in page and hidden not in page


def test_audit_counter_date_and_bill_filters(owner_client, events):
    by_counter = owner_client.get(f"/owner/audit/?counter={events['b'].pk}").content.decode()
    assert "Regular" in by_counter and "Wrong item" not in by_counter
    start = (timezone.localdate() - timedelta(days=30)).isoformat()
    older = owner_client.get(f"/owner/audit/?start={start}").content.decode()
    assert "Supplier" in older
    bill = events["bill"]
    page = owner_client.get(f"/owner/audit/?object={bill.pk}&start={start}").content.decode()
    assert "Wrong item" in page and "Regular" in page  # the bill's and its order's events
    assert "Price changed" not in page and "Show every bill" in page
    detail = owner_client.get(f"/owner/bills/{bill.pk}/").content.decode()
    assert f"/owner/audit/?object={bill.pk}" in detail and f"#shift-{bill.shift_id}" in detail
    assert owner_client.get("/owner/audit/?counter=x&start=y&type=z&object=1").status_code == 200


def test_audit_list_is_paged_newest_first(owner_client, business):
    for n in range(audit_list.PAGE_SIZE + 5):
        audit.record(business.pk, "pin.changed", None, user=business.owner, reason=f"r{n:03d}")
    first = owner_client.get("/owner/audit/").content.decode()
    assert "r054" in first and "r000" not in first and "Page 1 of 2" in first
    second = owner_client.get("/owner/audit/?page=2").content.decode()
    assert "r000" in second and "r054" not in second


def test_describe_writes_changes_in_words():
    assert audit_list.describe({"price": 1000}, {"price": 1200}) == ["price: ₹10.00 → ₹12.00"]
    assert audit_list.describe({}, {"kind": "flat", "value": 5000, "cashier": "x"}) == [
        "kind: flat",
        "value: ₹50.00",
    ]
    assert audit_list.describe({"reopened": False}, {"reopened": True}) == ["reopened: no → yes"]
    assert audit_list.describe({"a": 1}, {"a": 1}) == []


@pytest.mark.rls
def test_audit_events_of_another_business_are_hidden_by_the_database(as_plain_role):  # noqa: F811
    """Even a query that forgot its business filter sees only its own events (RLS)."""
    with rls.bypass():
        a = Business.objects.create(name="A", address="x")
        b = Business.objects.create(name="B", address="y")
        audit.record(a.pk, "pin.changed", None, reason="ours")
        audit.record(b.pk, "pin.changed", None, reason="theirs")
    with rls.business_scope(a.id):
        assert list(AuditEvent.objects.values_list("reason", flat=True)) == ["ours"]
        filters = audit_list.Filters(start=timezone.localdate(), end=timezone.localdate())
        assert [e.reason for e in audit_list.events(a, filters)] == ["ours"]
        assert sales.day_sales(a, timezone.localdate()).report.bills == 0


def test_a_removed_kitchen_item_links_to_its_bill(owner_client, business, two_counters):
    t = two_counters
    bill = _bill(business, t["a"], t["cashier"], t["sa"], 1, timezone.now(), t["day"])
    food = Category.objects.create(business=business, name="Tiffin")
    dosa = MenuItem.objects.create(business=business, category=food, name="Dosa", price=5000)
    line = OrderLine.objects.create(business=business, order=bill.order, item=dosa, name="Dosa",
                                    unit_price=5000, gst_rate_bp=500)  # fmt: skip
    audit.record(business.pk, "kitchen.item_removed", line, counter=t["a"], reason="Burnt")
    page = owner_client.get("/owner/audit/?type=removed").content.decode()
    assert "Burnt" in page and f"/owner/bills/{bill.pk}/" in page


def test_the_refresh_keeps_the_day_on_screen(owner_client, business):
    day = business_day(timezone.now(), business.day_cutoff).isoformat()
    page = owner_client.get("/owner/").content.decode()
    assert f'hx-get="/owner/?day={day}"' in page  # a page left open past midnight keeps its day


def test_an_open_shifts_audit_link_runs_to_today(owner_client, two_counters):
    page = owner_client.get("/owner/shifts/").content.decode()
    assert f"counter={two_counters['a'].pk}" in page and "&amp;end=" not in page


def test_audit_field_names_are_translatable():
    assert audit_list.describe({"opening_cash": 100}, {"opening_cash": 200}) == [
        "opening cash: ₹1.00 → ₹2.00"
    ]
