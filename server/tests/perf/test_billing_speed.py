"""Billing speed with a year of data (SC-001, Principle VII): each action under 200 ms.

Seeds 500 menu items and 100,000 issued bills (``TN25_PERF_BILLS`` changes the count), then
times the cashier's actions through the Django test client with no network: open the screen,
add by code, change quantity, pay (issue and save the bill), the tables screen and a table's
Send to kitchen (M3). Each action runs 20 times
after a warm-up; the slowest run, not the average, must stay under the limit.
"""

import os
import re
import statistics
import time
from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from tn25.billing.models import Bill, BillLine, NumberSeries, Order, Payment, Shift
from tn25.business.models import Counter, Staff
from tn25.counter.models import CounterConfig
from tn25.menu.models import Category, MenuItem
from tn25.printing import queue as print_queue
from tn25.printing.models import PrinterProfile
from tn25.seating.models import Area, Table

pytestmark = [pytest.mark.django_db, pytest.mark.slow]

LIMIT_MS = float(os.environ.get("TN25_PERF_LIMIT_MS", "200"))
BILLS = int(os.environ.get("TN25_PERF_BILLS", "100000"))
ITEMS = 500
RUNS = 20


def seed(business):
    counter = Counter.objects.get(business=business)
    cashier = Staff(business=business, name="Speedy", role="cashier")
    cashier.set_pin("4321")
    cashier.save()
    categories = [
        Category.objects.create(business=business, name=f"Category {n}", position=n)
        for n in range(10)
    ]
    MenuItem.objects.bulk_create(
        MenuItem(
            business=business,
            category=categories[n % 10],
            name=f"Item {n}",
            code=str(n + 1),
            price=1000 + n,
            position=n,
        )
        for n in range(ITEMS)
    )
    item = MenuItem.objects.get(business=business, code="1")
    start = timezone.now() - timedelta(days=365)
    old_shift = Shift.objects.create(
        business=business,
        counter=counter,
        business_day=start.date(),
        opened_by=cashier,
        opening_cash=0,
        status=Shift.Status.CLOSED,
    )
    chunk = 5000
    for first in range(0, BILLS, chunk):
        numbers = range(first + 1, min(first + chunk, BILLS) + 1)
        orders = Order.objects.bulk_create(
            Order(business=business, counter=counter, created_by=cashier, status="paid")
            for _ in numbers
        )
        bills = Bill.objects.bulk_create(
            Bill(
                business=business,
                counter=counter,
                shift=old_shift,
                order=order,
                cashier=cashier,
                number=f"A/25-26/{n:06d}",
                financial_year=2025,
                sequence=n,
                bill_type="general",
                business_day=(start + timedelta(minutes=5 * n)).date(),
                taxable=3000,
                cgst=75,
                sgst=75,
                total=3150,
            )
            for order, n in zip(orders, numbers, strict=True)
        )
        BillLine.objects.bulk_create(
            BillLine(
                business=business,
                bill=bill,
                position=1,
                item=item,
                name="Item 0",
                quantity=1,
                unit_price=3000,
                gst_rate_bp=500,
                taxable=3000,
                cgst=75,
                sgst=75,
                total=3150,
            )
            for bill in bills
        )
        Payment.objects.bulk_create(Payment(business=business, bill=b, amount=3150) for b in bills)
    Counter.objects.filter(pk=counter.pk).update(kitchen_tickets="print", tokens_enabled=True)
    for a in range(2):
        area = Area.objects.create(business=business, name=f"Area {a}", position=a)
        for t in range(10):
            Table.objects.create(business=business, area=area, name=f"T{a * 10 + t + 1}")
    NumberSeries.objects.create(
        business=business, counter=counter, kind="bill", financial_year=2025, last=BILLS
    )
    config = CounterConfig.load()
    config.server_url = "https://raspian.local"
    config.device_token = "t"
    config.business_id = business.pk
    config.counter_id = counter.pk
    config.first_pull_done = True
    config.save()
    return cashier


def timed(action):
    action()  # warm-up
    runs = []
    for _ in range(RUNS):
        began = time.perf_counter()
        action()
        runs.append((time.perf_counter() - began) * 1000)
    return runs


def test_billing_actions_stay_fast_with_a_year_of_bills(client, business):
    cashier = seed(business)
    with override_settings(IS_COUNTER=True, TN25_MODE="counter"):
        client.post("/counter/login/", {"staff": str(cashier.pk), "pin": "4321"})
        client.post("/counter/shift/open/", {"opening_cash": "0"})

        def screen():
            assert client.get("/counter/bill/").status_code == 200

        def add():
            response = client.post("/counter/bill/code/", {"code": "250"}, HTTP_HX_REQUEST="1")
            assert response.status_code == 200
            page = response.content.decode()
            total = re.search(r'name="total" value="(\d+)"', page)
            order = re.search(r'name="order" value="([0-9a-f-]+)"', page)
            assert total is not None and order is not None
            return {"total": total.group(1), "order": order.group(1)}

        def quantity():
            line = Order.objects.get(status="open").lines.get()
            response = client.post(
                f"/counter/bill/line/{line.pk}/", {"action": "plus"}, HTTP_HX_REQUEST="1"
            )
            assert response.status_code == 200

        def pay():
            response = client.post(
                "/counter/bill/pay/", {"received": "5000", **add()}, HTTP_HX_REQUEST="1"
            )
            assert response.status_code == 204

        add()
        results = {
            "open billing screen": timed(screen),
            "add item by code": timed(add),
            "change quantity": timed(quantity),
            "add and pay (issue bill)": timed(pay),
        }

        def tables():
            assert client.get("/counter/tables/").status_code == 200

        # A busy floor: 12 of the 20 tables taken, 4 of them with the bill printed.
        for number in range(1, 13):
            table = Table.objects.get(name=f"T{number}")
            client.post(f"/counter/tables/{table.pk}/open/")
            for code in ("10", "20", "30"):
                client.post("/counter/bill/code/", {"code": code}, HTTP_HX_REQUEST="1")
            shown = add()
            client.post("/counter/bill/send/", {"order": shown["order"]}, HTTP_HX_REQUEST="1")
            if number > 8:
                response = client.post("/counter/bill/print-table/", shown, HTTP_HX_REQUEST="1")
                assert response.status_code == 204
        table = Table.objects.get(name="T13")
        client.post(f"/counter/tables/{table.pk}/open/")

        def send():
            order = add()["order"]
            response = client.post("/counter/bill/send/", {"order": order}, HTTP_HX_REQUEST="1")
            assert response.status_code == 204

        results["tables screen"] = timed(tables)
        results["add and send to kitchen"] = timed(send)

        # M4: owner-approved actions and the shift pages, with a year of bills behind them.
        client.post("/counter/bill/type/", {"type": "general"}, HTTP_HX_REQUEST="1")

        def discount():
            shown = add()
            response = client.post(
                "/counter/bill/discount/",
                {"order": shown["order"], "kind": "percent", "value": "10",
                 "reason": "Regular", "pin": "1234"},
                HTTP_HX_REQUEST="1",
            )  # fmt: skip
            assert response.status_code == 200 and "Discount approved" in response.content.decode()
            client.post("/counter/bill/discount/clear/", {"order": shown["order"]},
                        HTTP_HX_REQUEST="1")  # fmt: skip

        def cancel():
            bill = Bill.objects.filter(shift__status="open", cancellation__isnull=True,
                                       payments__isnull=False).first()  # fmt: skip
            assert bill is not None
            response = client.post(
                f"/counter/bills/{bill.pk}/cancel/", {"reason": "Test", "pin": "1234"}
            )
            assert response.status_code == 302

        def find():
            response = client.get("/counter/bills/find/", {"number": "54321"})
            assert response.status_code == 302

        def shift_pages():
            assert client.get("/counter/shift/").status_code == 200
            assert client.get("/counter/shift/close/").status_code == 200

        results["discount with owner PIN"] = timed(discount)
        for _ in range(RUNS + 1):
            pay()
        results["cancel bill with owner PIN"] = timed(cancel)
        results["find a bill by number"] = timed(find)
        results["shift and close-shift pages"] = timed(shift_pages)

        # M5: with a thermal printer set up, paying only queues the print (the printer
        # here is off), and Bills this shift shows the print status of each bill.
        PrinterProfile.objects.create(
            role="bill", connection="network", host="127.0.0.1", port=9, drawer=True
        )
        results["add and pay, thermal printer"] = timed(pay)
        print_queue.run()  # every print fails: the printer is off

        def bills_list():
            assert client.get("/counter/bills/").status_code == 200

        results["bills this shift with print status"] = timed(bills_list)
    report = []
    for name, runs in results.items():
        report.append(
            f"{name}: median {statistics.median(runs):.1f} ms, slowest {max(runs):.1f} ms"
        )
    print(f"\nBilling speed with {BILLS:,} bills and {ITEMS} items:\n  " + "\n  ".join(report))
    slow = {name: max(runs) for name, runs in results.items() if max(runs) > LIMIT_MS}
    assert not slow, f"slower than {LIMIT_MS:.0f} ms: {slow}"
