"""The M2 trial guide as one automated scenario (specs/002 M2 trial guide, steps 3 and 4).

A cashier at the demo hotel bills ten orders with the network down, the counter keeps them
waiting, and when the network returns they reach the server, which shows them on the owner's
Bills page with the same numbers and totals.

Counter and server share one test database here, so the counter's part runs inside a savepoint:
what the counter sends is recorded, the savepoint is rolled back (as if the counter's rows lived
only on the laptop), and the recorded entries are then sent to the real push API.

Steps that need real hardware stay in the trial guide: pulling the power is covered by
test_power_cut.py, and printing on paper waits for M5.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.core.management import call_command
from django.db import transaction
from django.test import override_settings

from tn25.billing.models import Bill, Payment
from tn25.business.models import Business, Counter, Staff
from tn25.counter import push
from tn25.counter.client import SyncError
from tn25.counter.models import CounterConfig
from tn25.menu.models import MenuItem

from .support.counter import pay as pay_screen
from .test_sync_api import make_pairing, pair

pytestmark = pytest.mark.django_db

counter_mode = override_settings(IS_COUNTER=True, TN25_MODE="counter")


class Network:
    """The link from the counter to the server: down until switched on, then it records."""

    def __init__(self) -> None:
        self.up = False
        self.sent: list[dict[str, Any]] = []

    def push(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        if not self.up:
            raise SyncError("No route to the server")
        self.sent.extend(entries)
        return {"results": [{"id": e["id"], "status": "accepted"} for e in entries]}


def hx(client, url, data=None):
    return client.post(url, data or {}, HTTP_HX_REQUEST="true")


def code(client, text):
    response = hx(client, "/counter/bill/code/", {"code": text})
    assert response.status_code == 200
    return response


def pay(client, received=None):
    response = pay_screen(client, {"received": received} if received else {})
    assert response.status_code == 204, response.content.decode()
    return response


# The ten bills: (bill type, what the cashier does, cash handed over). Prices from the demo
# menu: Idli ₹30, Vada ₹15, Masala Dosa ₹70, Filter Coffee Small ₹20, Chicken Biryani Half
# ₹140 (packing ₹5 on Parcel), South Indian Meals ₹120 (packing ₹5), Jigarthanda ₹60.
ORDERS: list[tuple[str, list[str], str | None]] = [
    ("general", ["code:1*3"], "100"),  # three Idli by code and quantity
    ("general", ["code:5", "code:52"], "200"),  # Masala Dosa and a small Filter Coffee
    ("general", ["tap:Vada", "tap:Vada"], None),  # tapping twice adds one more
    ("parcel", ["code:30"], "500"),  # Biryani half as Parcel: gets a packing line
    ("general", ["code:kesari"], None),  # part of a name, when only one item matches
    ("parcel", ["code:20*2"], "₹500.00"),  # Meals x2 as Parcel, paid with a quick-cash note
    ("general", ["code:59"], "100"),  # one of the ten new dishes: Jigarthanda
    ("general", ["code:13", "code:14"], None),  # Mini Idli Sambar and Sambar Vada
    ("general", ["code:16"], "100"),  # Appam with Stew
    ("general", ["code:64*2", "code:52"], "200"),  # Kuzhi Paniyaram x2 and a coffee
]


def test_ten_offline_bills_reach_the_owner_pages(client):
    call_command("load_demo_hotel", "--email", "demo@example.com", "--password", "a-long-pass")
    business = Business.objects.get()
    counter = Counter.objects.get(business=business)
    priya = Staff.objects.get(business=business, name="Priya")
    names = dict(MenuItem.objects.filter(business=business).values_list("name", "pk"))
    network = Network()
    totals: dict[str, int] = {}

    # --- On the laptop, Wi-Fi off --------------------------------------------------------
    with counter_mode, transaction.atomic():
        config = CounterConfig.load()
        config.server_url = "https://raspian.local"
        config.device_token = "trial"
        config.business_id = business.pk
        config.counter_id = counter.pk
        config.first_pull_done = True
        config.save()

        login = client.post("/counter/login/", {"staff": str(priya.pk), "pin": "1111"})
        assert login["Location"] == "/counter/bill/"
        assert client.post("/counter/shift/open/", {"opening_cash": "1000"}).status_code == 302

        for bill_type, steps, received in ORDERS:
            hx(client, "/counter/bill/type/", {"type": bill_type})
            for step in steps:
                kind, value = step.split(":", 1)
                if kind == "code":
                    code(client, value)
                else:
                    hx(client, "/counter/bill/add/", {"item": str(names[value])})
            pay(client, received)

        bills = list(Bill.objects.order_by("sequence"))
        assert len(bills) == 10
        # Numbers are consecutive in the counter's own series, starting at 1.
        assert [b.sequence for b in bills] == list(range(1, 11))
        assert all(re.fullmatch(r"A/\d\d-\d\d/0000(0[1-9]|10)", b.number) for b in bills)
        # Spot checks on the maths, in paise (5% GST on top).
        assert bills[0].total == 9450  # 3 x ₹30 = ₹90 + ₹4.50
        assert Payment.objects.get(bill=bills[0]).change == 550
        assert bills[3].bill_type == "parcel"
        assert any("(packing)" in line.name for line in bills[3].lines.all())
        # ₹140 + 5% = ₹147; packing ₹5 + CGST 13p + SGST 13p (each half rounded per line).
        assert bills[3].total == 15226
        assert bills[6].lines.get().name == "Jigarthanda"
        totals = {b.number: b.total for b in bills}

        # The worker tries to send, but the network is down: nothing is lost.
        with pytest.raises(SyncError):
            push.push(config, network)
        config.refresh_from_db()
        assert config.waiting_bills == 10
        assert config.offline_since is not None
        status = client.get("/counter/status/").content.decode()
        assert "Bills waiting to send: 10" in status

        # --- Wi-Fi back on: the worker sends everything and the queue empties ---------
        network.up = True
        while push.push(config, network):
            pass
        config.refresh_from_db()
        assert config.waiting == 0
        assert config.offline_since is None

        transaction.set_rollback(True)  # the counter's rows lived only on the laptop

    assert not Bill.objects.exists()

    # --- On the Pi: the same entries arrive through the real push API -----------------
    make_pairing(business)
    token = pair(client).json()["token"]
    for start in range(0, len(network.sent), 100):
        response = client.post(
            "/api/sync/push",
            {"entries": network.sent[start : start + 100]},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Device {token}",
        )
        assert response.status_code == 200, response.content
        assert {r["status"] for r in response.json()["results"]} == {"accepted"}

    stored = {b.number: b.total for b in Bill.objects.filter(business=business)}
    assert stored == totals

    # Sending the same entries again (an answer lost on the way back) stores nothing twice.
    again = client.post(
        "/api/sync/push",
        {"entries": network.sent[:100]},
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Device {token}",
    )
    assert {r["status"] for r in again.json()["results"]} == {"duplicate"}
    assert Bill.objects.count() == 10

    # The owner sees all ten bills on the Bills page.
    client.force_login(business.owner)
    page = client.get("/owner/bills/").content.decode()
    for number in totals:
        assert number in page
