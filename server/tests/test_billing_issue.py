"""Issuing bills: numbers, frozen copies, payments and immutability (FR-019, FR-021)."""

from datetime import UTC, datetime, timedelta
from unittest import mock

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone
from hypothesis import given
from hypothesis import strategies as st

from tn25.billing.models import Bill, BillLine, Order, OrderLine, Payment, Shift
from tn25.billing.services import NAME_LIMIT, BillingError, issue_bill, packing_name
from tn25.business.models import Business, Counter, Staff
from tn25.menu.models import Category, MenuItem, Variant

pytestmark = pytest.mark.django_db

NOV = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)


@pytest.fixture
def setup(business):
    counter = Counter.objects.get(business=business)
    cashier = Staff.objects.get(business=business, role="owner")
    food = Category.objects.create(business=business, name="Tiffin")
    dosa = MenuItem.objects.create(
        business=business, category=food, name="Ghee Dosa", price=12000, packing_charge=500
    )
    coffee = MenuItem.objects.create(
        business=business, category=food, name="Coffee", price=2200, price_includes_gst=True
    )
    half = Variant.objects.create(business=business, item=dosa, name="Half", price=7000)
    shift = Shift.objects.create(
        business=business, counter=counter, business_day=NOV.date(), opened_by=cashier,
        opening_cash=100000,
    )  # fmt: skip
    return {
        "business": business, "counter": counter, "cashier": cashier, "shift": shift,
        "dosa": dosa, "coffee": coffee, "half": half,
    }  # fmt: skip


def order_with(s, *items, bill_type="general"):
    order = Order.objects.create(
        business=s["business"], counter=s["counter"], bill_type=bill_type, created_by=s["cashier"]
    )
    for position, (item, quantity, variant) in enumerate(items):
        OrderLine.objects.create(
            business=s["business"], order=order, item=item, variant=variant,
            name=f"{item.name} · {variant.name}" if variant else item.name,
            unit_price=variant.price if variant else item.price,
            price_includes_gst=item.price_includes_gst, gst_rate_bp=item.gst_rate_bp,
            hsn_sac=item.hsn_sac,
            packing_charge=(variant.packing_charge if variant else item.packing_charge),
            quantity=quantity, position=position,
        )  # fmt: skip
    return order


def test_issue_numbers_totals_and_payment(setup):
    s = setup
    order = order_with(s, (s["dosa"], 2, None), (s["coffee"], 1, None))
    issued = issue_bill(order, s["shift"], s["cashier"], received=30000, now=NOV)
    bill = issued.bill
    assert bill.number == "A/26-27/000001"
    assert bill.total == 24000 + 1200 + 2200
    assert issued.change == 30000 - bill.total
    assert [line.name for line in bill.lines.all()] == ["Ghee Dosa", "Coffee"]
    payment = Payment.objects.get(bill=bill)
    assert (payment.amount, payment.received, payment.change) == (bill.total, 30000, 2600)
    order.refresh_from_db()
    assert order.status == Order.Status.PAID


def test_numbers_are_consecutive_and_never_reused(setup):
    s = setup
    numbers = []
    for minute in range(3):
        order = order_with(s, (s["coffee"], 1, None))
        bill = issue_bill(order, s["shift"], s["cashier"], now=NOV + timedelta(minutes=minute))
        numbers.append(bill.bill.number)
    assert numbers == ["A/26-27/000001", "A/26-27/000002", "A/26-27/000003"]


def test_clock_moved_back_still_increases(setup):
    s = setup
    first = issue_bill(order_with(s, (s["coffee"], 1, None)), s["shift"], s["cashier"], now=NOV)
    second = issue_bill(
        order_with(s, (s["coffee"], 1, None)),
        s["shift"],
        s["cashier"],
        now=NOV - timedelta(hours=3),
    )
    assert second.bill.sequence == first.bill.sequence + 1


def test_new_financial_year_starts_a_new_series(setup):
    s = setup
    before = datetime(2027, 3, 31, 18, 29, tzinfo=UTC)  # 23:59 IST
    after = datetime(2027, 3, 31, 18, 31, tzinfo=UTC)  # 00:01 IST on 1 April
    s["shift"].business_day = before.date()  # a shift opened on 31 March, running past midnight
    s["shift"].save(update_fields=["business_day"])
    a = issue_bill(order_with(s, (s["coffee"], 1, None)), s["shift"], s["cashier"], now=before)
    b = issue_bill(order_with(s, (s["coffee"], 1, None)), s["shift"], s["cashier"], now=after)
    assert a.bill.number == "A/26-27/000001"
    assert b.bill.number == "A/27-28/000001"


def test_parcel_adds_packing_lines_and_variants_keep_their_price(setup):
    s = setup
    order = order_with(s, (s["dosa"], 1, s["half"]), (s["dosa"], 1, None), bill_type="parcel")
    bill = issue_bill(order, s["shift"], s["cashier"], now=NOV).bill
    names = [(line.name, line.is_packing, line.unit_price) for line in bill.lines.all()]
    assert names == [
        ("Ghee Dosa · Half", False, 7000),
        ("Ghee Dosa", False, 12000),
        ("Ghee Dosa (packing)", True, 500),
    ]


def test_price_change_after_adding_keeps_the_added_price(setup):
    s = setup
    order = order_with(s, (s["dosa"], 1, None))
    s["dosa"].price = 99900
    s["dosa"].save()
    bill = issue_bill(order, s["shift"], s["cashier"], now=NOV).bill
    assert bill.lines.get().unit_price == 12000


def test_composition_bill_has_no_gst(setup):
    s = setup
    Business.objects.filter(pk=s["business"].pk).update(gst_scheme="composition")
    bill = issue_bill(order_with(s, (s["dosa"], 1, None)), s["shift"], s["cashier"], now=NOV).bill
    assert bill.composition and bill.cgst == bill.sgst == 0 and bill.total == 12000


@pytest.mark.parametrize("problem", ["empty", "billed", "closed", "short"])
def test_refusals(setup, problem):
    s = setup
    order = order_with(s, (s["coffee"], 1, None))
    received = None
    if problem == "empty":
        order.lines.all().delete()
    elif problem == "billed":
        issue_bill(order, s["shift"], s["cashier"], now=NOV)
    elif problem == "closed":
        Shift.objects.filter(pk=s["shift"].pk).update(status="closed")
        s["shift"].refresh_from_db()
    elif problem == "short":
        received = 100
    count = Bill.objects.count()
    with pytest.raises(BillingError):
        issue_bill(order, s["shift"], s["cashier"], received=received, now=NOV)
    assert Bill.objects.count() == count


def test_bills_cannot_be_changed_or_deleted(setup):
    s = setup
    bill = issue_bill(order_with(s, (s["coffee"], 1, None)), s["shift"], s["cashier"], now=NOV).bill
    with pytest.raises(TypeError):
        bill.save()
    with pytest.raises(TypeError):
        bill.delete()
    line = bill.lines.get()
    with pytest.raises(TypeError):
        line.save()
    # The database refuses it too, even through a queryset.
    for queryset in (Bill.objects.all(), BillLine.objects.all(), Payment.objects.all()):
        with pytest.raises(DatabaseError), transaction.atomic():
            queryset.update(created_at=timezone.now())
        with pytest.raises(DatabaseError), transaction.atomic():
            queryset._raw_delete(connection.alias)


def test_one_open_shift_per_counter(setup):
    s = setup
    with pytest.raises(IntegrityError), transaction.atomic():
        Shift.objects.create(
            business=s["business"], counter=s["counter"], business_day=NOV.date(),
            opened_by=s["cashier"], opening_cash=0,
        )  # fmt: skip


LONGER_SUFFIX = "%(name)s (பார்சல் பேக்கிங் கட்டணம் - parcel box charge)"


@given(
    name=st.text(min_size=1, max_size=115),
    template=st.sampled_from(["%(name)s (packing)", LONGER_SUFFIX]),
)
def test_a_packing_name_always_fits_a_bill_line(name, template):
    """Property: in any language, the packing line name fits BillLine.name and keeps its
    suffix, so the bill can always be saved and pushed."""
    with mock.patch("tn25.billing.services._", lambda text: template):
        packed = packing_name(name)
    assert len(packed) <= NAME_LIMIT == BillLine._meta.get_field("name").max_length
    assert packed.endswith(template.replace("%(name)s", ""))


def test_a_long_parcel_line_is_saved_with_a_translated_suffix(setup):
    s = setup
    s["dosa"].name = ("Special " + "Ghee Roast Masala Dosa " * 4)[:80]  # the longest allowed
    s["dosa"].save()
    s["half"].name = "Half plate with extra chutney 32"
    s["half"].packing_charge = 500
    s["half"].save()
    assert len(s["dosa"].name) == 80 and len(s["half"].name) == 32
    order = order_with(s, (s["dosa"], 1, s["half"]), bill_type="parcel")
    with mock.patch("tn25.billing.services._", lambda text: LONGER_SUFFIX):
        bill = issue_bill(order, s["shift"], s["cashier"], now=NOV).bill
    packing = bill.lines.get(is_packing=True)
    assert len(packing.name) <= NAME_LIMIT
    assert packing.name.endswith("parcel box charge)")


def test_a_shift_left_open_past_its_day_blocks_new_bills(setup):
    """A forgotten shift must not file today's bills under the day it opened (2026-12-03)."""
    s = setup
    order = order_with(s, (s["coffee"], 1, None))
    # 3:59 AM India on 1 Dec is still the business day of 30 Nov (cutoff 04:00).
    late = datetime(2026, 11, 30, 22, 29, tzinfo=UTC)
    assert issue_bill(order, s["shift"], s["cashier"], now=late).bill.business_day == NOV.date()
    order = order_with(s, (s["coffee"], 1, None))
    next_morning = datetime(2026, 11, 30, 22, 31, tzinfo=UTC)  # 4:01 AM India, 1 Dec
    with pytest.raises(BillingError, match="shift of 30 Nov is still open"):
        issue_bill(order, s["shift"], s["cashier"], now=next_morning)
    order.refresh_from_db()
    assert order.status == Order.Status.OPEN
