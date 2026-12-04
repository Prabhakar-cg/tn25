"""CSV exports for the accountant (M6 PR B: FR-036, T630-T632)."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone
from hypothesis import given
from hypothesis import strategies as st

from tn25.audit.models import AuditEvent
from tn25.business.models import Business, Counter, Staff
from tn25.dashboard import exports, sales

from .test_control import desk  # noqa: F401
from .test_dashboard import _bill, run_trial, two_counters  # noqa: F401
from .test_rls import as_plain_role  # noqa: F401

pytestmark = pytest.mark.django_db

IST = ZoneInfo("Asia/Kolkata")


def read(response):
    body = b"".join(response.streaming_content).decode("utf-8")
    assert body.startswith(exports.BOM)  # Excel on Windows needs it for ₹ and Tamil
    return list(csv.reader(io.StringIO(body[1:])))


def paise(text):
    sign = -1 if text.startswith("-") else 1
    whole, part = text.lstrip("-").split(".")
    return sign * (int(whole) * 100 + int(part))


def test_rupees_is_integer_arithmetic():
    assert exports.rupees(0) == "0.00"
    assert exports.rupees(5) == "0.05"
    assert exports.rupees(-123456) == "-1234.56"
    assert exports.rupees(10_000_000_00) == "10000000.00"
    assert [exports.percent(bp) for bp in (0, 500, 250, 1800)] == ["0%", "5%", "2.5%", "18%"]


@given(st.integers(min_value=-(10**13), max_value=10**13))
def test_rupees_reads_back_to_the_same_paise(value):
    text = exports.rupees(value)
    assert re.fullmatch(r"-?\d+\.\d{2}", text) and paise(text) == value


@given(st.integers(min_value=0, max_value=10_000))
def test_percent_reads_back_to_the_same_basis_points(bp):
    assert Decimal(exports.percent(bp).rstrip("%")) * 100 == bp


def test_m6_trial_exports_agree_with_the_dashboard(client, desk):  # noqa: F811
    business = desk["business"]
    day, on_counter = run_trial(client, desk)
    client.force_login(business.owner)
    query = {"start": day.isoformat(), "end": day.isoformat()}

    gst = read(client.get("/owner/export/gst.csv", query))
    assert gst[0][0] == "GST rate" and gst[-1][0] == "Total"
    by_rate = {row[0]: row for row in gst[1:-1]}
    assert set(by_rate) == {exports.percent(r.rate_bp) for r in on_counter.by_rate}
    total = gst[-1]
    # The summary's value with tax is the dashboard's sales less refunds, to the paisa (SC-003).
    seen = sales.day_sales(business, day)
    assert paise(total[5]) == seen.net == on_counter.total - on_counter.refunds
    assert paise(total[4]) == paise(total[2]) + paise(total[3])

    bills = read(client.get("/owner/export/bills.csv", query))
    header, rows = bills[0], bills[1:]
    assert header[:3] == ["Number", "Date", "Time"] and header[-1] == "Status"
    assert len(rows) == 21  # 20 bills and one credit note
    statuses = [row[-1] for row in rows]
    assert statuses.count("Cancelled") == 1 and statuses.count("Refund") == 1
    credit = next(row for row in rows if row[-1] == "Refund")
    assert paise(credit[11]) == -on_counter.refunds
    # Issued bills less the credit note give the same total as the GST summary.
    counted = sum(paise(row[11]) for row in rows if row[-1] != "Cancelled")
    assert counted == paise(total[5])
    discounted = [row for row in rows if paise(row[7])]
    assert len(discounted) == 1 and paise(discounted[0][6]) - paise(discounted[0][7]) == paise(
        discounted[0][8]
    )

    event = AuditEvent.objects.filter(action="export.downloaded").order_by("created_at").last()
    assert event is not None
    assert event.after == {"file": "bills", "from": day.isoformat(), "to": day.isoformat()}
    assert "Export downloaded" in client.get("/owner/audit/?type=changes").content.decode()


def test_a_range_across_1_april_holds_two_financial_years(owner_client, business):
    counter = Counter.objects.get(business=business)
    cashier = Staff.objects.create(business=business, name="Ravi", role="cashier")
    from tn25.billing.models import Shift

    rows = []
    for n, day in enumerate((date(2026, 3, 31), date(2026, 4, 1)), start=1):
        shift = Shift.objects.create(
            business=business, counter=counter, business_day=day, opened_by=cashier,
            opening_cash=0, status=Shift.Status.CLOSED,
        )  # fmt: skip
        made = datetime.combine(day, datetime.min.time(), tzinfo=IST) + timedelta(hours=20)
        bill = _bill(business, counter, cashier, shift, n, made, day, name="இட்லி")
        rows.append(bill)
    query = {"start": "2026-03-31", "end": "2026-04-01"}
    bills = read(owner_client.get("/owner/export/bills.csv", query))
    assert [row[1] for row in bills[1:]] == ["2026-03-31", "2026-04-01"]
    assert [row[2] for row in bills[1:]] == ["20:00", "20:00"]
    gst = read(owner_client.get("/owner/export/gst.csv", query))
    assert gst[1] == ["5%", "200.00", "5.00", "5.00", "10.00", "210.00"]
    one = read(
        owner_client.get("/owner/export/gst.csv", {"start": "2026-04-01", "end": "2026-04-01"})
    )
    assert one[1][1] == "100.00"


def test_quick_ranges_and_the_financial_year():
    names = [str(name) for name, _s, _e in exports.quick_ranges(date(2027, 1, 15))]
    assert names == ["Today", "Yesterday", "This month", "Last month", "This financial year"]
    ranges = {str(name): (s, e) for name, s, e in exports.quick_ranges(date(2027, 1, 15))}
    assert ranges["Last month"] == (date(2026, 12, 1), date(2026, 12, 31))
    assert ranges["This financial year"] == (date(2026, 4, 1), date(2027, 1, 15))
    assert exports.financial_year_start(date(2026, 4, 1)) == date(2026, 4, 1)
    assert exports.financial_year_start(date(2026, 3, 31)) == date(2025, 4, 1)


def test_a_composition_business_gets_turnover_only(owner_client, business, two_counters):  # noqa: F811
    Business.objects.filter(pk=business.pk).update(gst_scheme=Business.GstScheme.COMPOSITION)
    t = two_counters
    _bill(business, t["a"], t["cashier"], t["sa"], 1, timezone.now(), t["day"])
    day = t["day"].isoformat()
    rows = read(owner_client.get("/owner/export/gst.csv", {"start": day, "end": day}))
    assert rows == [["From", "To", "Turnover"], [day, day, "105.00"]]
    assert "Download turnover" in owner_client.get("/owner/export/").content.decode()


def test_one_counter_only(owner_client, business, two_counters):  # noqa: F811
    t = two_counters
    _bill(business, t["a"], t["cashier"], t["sa"], 1, timezone.now(), t["day"])
    _bill(business, t["b"], t["cashier"], t["sb"], 1, timezone.now(), t["day"])
    day = t["day"].isoformat()
    query = {"start": day, "end": day, "counter": str(t["b"].pk)}
    rows = read(owner_client.get("/owner/export/bills.csv", query))
    assert [row[3] for row in rows[1:]] == ["Counter 2"]


def test_bad_requests(owner_client):
    page = owner_client.get("/owner/export/")
    assert page.status_code == 200 and "This financial year" in page.content.decode()
    assert (
        owner_client.get(
            "/owner/export/other.csv", {"start": "2026-01-01", "end": "2026-01-02"}
        ).status_code
        == 404
    )
    backwards = owner_client.get(
        "/owner/export/bills.csv", {"start": "2026-02-01", "end": "2026-01-01"}
    )
    assert backwards.status_code == 302
    assert owner_client.get("/owner/export/gst.csv", {"start": "x"}).status_code == 302
    assert not AuditEvent.objects.filter(action="export.downloaded").exists()


@pytest.mark.rls
def test_exports_see_only_their_own_business(as_plain_role):  # noqa: F811
    from tn25.core import rls

    with rls.bypass():
        other = Business.objects.create(name="Other", address="x")
        mine = Business.objects.create(name="Mine", address="y")
    with rls.business_scope(mine.id):
        chosen = exports.Range(date(2026, 1, 1), date(2026, 12, 31))
        assert list(exports.bill_rows(other, chosen))[1:] == []
        assert exports.gst_by_rate(other, chosen) == []


@pytest.mark.rls
def test_a_download_streams_inside_the_owners_business_scope(
    owner_client,
    business,
    two_counters,  # noqa: F811
    as_plain_role,  # noqa: F811
):
    """The file is written after the request's scope has ended, so the stream takes its own."""
    from tn25.core import rls

    t = two_counters
    with rls.bypass():
        _bill(business, t["a"], t["cashier"], t["sa"], 1, timezone.now(), t["day"])
    day = t["day"].isoformat()
    rows = read(owner_client.get("/owner/export/bills.csv", {"start": day, "end": day}))
    assert len(rows) == 2
    gst = read(owner_client.get("/owner/export/gst.csv", {"start": day, "end": day}))
    assert gst[-1][5] == "105.00"


def test_free_text_never_opens_as_a_formula():
    assert exports.text('=HYPERLINK("x")') == '\'=HYPERLINK("x")'
    assert [exports.text(v) for v in ("+1", "-2", "@a", "T1", "")] == [
        "'+1",
        "'-2",
        "'@a",
        "T1",
        "",
    ]
