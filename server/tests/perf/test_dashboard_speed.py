"""Dashboard speed with a year of data (T604): the owner's pages under 300 ms.

Seeds a year of bills (100,000 by default, ``TN25_PERF_BILLS`` changes it) with the billing speed
test's seed, then a busy day of 600 bills of 3 lines each and 2,000 audit events. Each page is
fetched 20 times after a warm-up; the slowest run must stay under the limit.
"""

import os
import time
from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from tn25.audit.models import AuditEvent
from tn25.billing.models import Bill, BillLine, Order, Payment, Shift
from tn25.business.models import Counter
from tn25.core.businessday import business_day

from .test_billing_speed import seed

pytestmark = [pytest.mark.django_db, pytest.mark.slow]

LIMIT_MS = float(os.environ.get("TN25_DASHBOARD_LIMIT_MS", "300"))
TODAY_BILLS = 600
RUNS = 20


def busy_day(business, cashier):
    counter = Counter.objects.get(business=business)
    day = business_day(timezone.now(), business.day_cutoff)
    shift = Shift.objects.create(
        business=business, counter=counter, business_day=day, opened_by=cashier, opening_cash=0
    )
    start = timezone.now() - timedelta(hours=10)
    orders = Order.objects.bulk_create(
        Order(business=business, counter=counter, created_by=cashier, status="paid")
        for _ in range(TODAY_BILLS)
    )
    bills = Bill.objects.bulk_create(
        Bill(
            business=business, counter=counter, shift=shift, order=order, cashier=cashier,
            number=f"A/26-27/{n:06d}", financial_year=2026, sequence=n, bill_type="general",
            business_day=day, taxable=9000, cgst=225, sgst=225, total=9450,
            created_at=start + timedelta(minutes=n),
        )
        for n, order in enumerate(orders, start=1)
    )  # fmt: skip
    BillLine.objects.bulk_create(
        BillLine(
            business=business, bill=bill, position=p, name=f"Item {(bill.sequence + p) % 40}",
            quantity=1, unit_price=3000, gst_rate_bp=500, taxable=3000, cgst=75, sgst=75,
            total=3150,
        )
        for bill in bills
        for p in range(1, 4)
    )  # fmt: skip
    Payment.objects.bulk_create(Payment(business=business, bill=b, amount=9450) for b in bills)
    AuditEvent.objects.bulk_create(
        AuditEvent(business=business, action="bill.printed", object_type="billing.Bill",
                   object_id=str(bills[n % TODAY_BILLS].pk), staff=cashier, counter=counter,
                   after={"number": "x"})
        for n in range(2000)
    )  # fmt: skip
    analyze()


def analyze():
    """Give PostgreSQL row counts for the tables just filled, as autovacuum does on a real server.
    Without them the planner may treat 100,000 bills as a handful and pick a plan that takes
    minutes, depending on whether autovacuum happened to run during the test."""
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE")


def timed(fetch):
    fetch()  # warm-up
    runs = []
    for _ in range(RUNS):
        began = time.perf_counter()
        fetch()
        runs.append((time.perf_counter() - began) * 1000)
    return runs


def test_dashboard_pages_stay_fast_with_a_year_of_bills(client, business):
    cashier = seed(business)
    busy_day(business, cashier)
    client.force_login(business.owner)

    def page(url, **headers):
        def fetch():
            response = client.get(url, **headers)
            assert response.status_code == 200

        return fetch

    results = {
        "dashboard": timed(page("/owner/")),
        "dashboard refresh": timed(page("/owner/", HTTP_HX_REQUEST="true")),
        "audit list": timed(page("/owner/audit/")),
    }
    report = {name: round(max(runs), 1) for name, runs in results.items()}
    print("slowest ms:", report)
    assert all(slowest < LIMIT_MS for slowest in report.values()), report


def test_a_year_of_bills_exports_in_seconds(client, business):
    """T630: a busy hotel's year (about 100,000 bills) streams as CSV in seconds."""
    cashier = seed(business)
    busy_day(business, cashier)
    client.force_login(business.owner)
    today = timezone.localdate()
    query = {"start": (today - timedelta(days=400)).isoformat(), "end": today.isoformat()}
    began = time.perf_counter()
    response = client.get("/owner/export/bills.csv", query)
    lines = sum(chunk.count(b"\n") for chunk in response.streaming_content)
    bills_s = time.perf_counter() - began
    began = time.perf_counter()
    gst = b"".join(client.get("/owner/export/gst.csv", query).streaming_content)
    gst_s = time.perf_counter() - began
    print(f"bills.csv: {lines} lines in {bills_s:.1f} s; gst.csv in {gst_s:.2f} s")
    assert lines > 100_000 and b"Total" in gst
    assert bills_s < 30 and gst_s < 5
