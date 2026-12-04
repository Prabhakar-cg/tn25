"""T400 (carried from the PR #11 review): the outbox always holds parents before children.

Hypothesis plays random sequences of adds, Send to kitchen, removals with the owner PIN, table
bills, cash and cancels on three tables. Whatever the order, every KitchenTicket is queued
before the OrderLines and KitchenTicketLines that point to it, every row is queued after the
rows it points to, and the server accepts the whole outbox when it is sent in batches.
"""

from __future__ import annotations

import contextlib

import pytest
from django.core.cache import cache
from django.db import transaction
from django.test import override_settings
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from tn25.billing import control, kitchen
from tn25.billing.kitchen import KitchenError, live_lines
from tn25.billing.models import Bill, Order, OrderLine, Shift
from tn25.billing.services import BillingError, issue_bill, record_payment
from tn25.business.models import Counter, Staff
from tn25.counter.models import CounterConfig, OutboxEntry
from tn25.menu.models import Category, MenuItem
from tn25.seating.models import Area, Table
from tn25.sync.records import PUSHED_MODELS

from .test_sync_api import make_pairing, pair

pytestmark = pytest.mark.django_db(transaction=False)

counter_mode = override_settings(IS_COUNTER=True, TN25_MODE="counter")

ACTIONS = st.lists(
    st.tuples(
        st.sampled_from(["add", "send", "remove", "bill", "pay", "cancel"]),
        st.integers(min_value=0, max_value=2),  # which table
        st.integers(min_value=1, max_value=3),  # quantity
    ),
    min_size=1,
    max_size=25,
)


def _setup(business):
    """Master data, made on the server and already pulled by the counter."""
    food = Category.objects.create(business=business, name="Tiffin")
    dosa = MenuItem.objects.create(
        business=business, category=food, name="Dosa", price=5000, gst_rate_bp=500
    )
    hall = Area.objects.create(business=business, name="Hall")
    tables = [Table.objects.create(business=business, area=hall, name=f"T{i}") for i in (1, 2, 3)]
    return dosa, tables


def _play(business, dosa, tables, steps):
    counter = Counter.objects.get(business=business)
    owner = Staff.objects.get(business=business, role="owner")
    config = CounterConfig.load()
    config.business_id, config.counter_id = business.pk, counter.pk
    config.first_pull_done = True
    config.save()
    shift = Shift.objects.create(
        business=business, counter=counter, business_day="2026-12-02", opened_by=owner,
        opening_cash=0,
    )  # fmt: skip
    # Every table starts with an item, so the random steps have something to act on.
    for kind, which, quantity in [("add", 0, 1), ("add", 1, 2), ("add", 2, 1), *steps]:
        table = tables[which]
        order = kitchen.taking_order(table)
        if kind == "add":
            if order is None:
                order = Order.objects.create(business=business, counter=counter,
                                             bill_type="table", table=table,
                                             created_by=owner)  # fmt: skip
            if order.status == Order.Status.OPEN:
                OrderLine.objects.create(business=business, order=order, item=dosa, name="Dosa",
                                         unit_price=5000, gst_rate_bp=500, quantity=quantity,
                                         position=order.lines.count() + 1)  # fmt: skip
        elif order is None:
            continue
        elif kind == "send" and order.status == Order.Status.OPEN:
            with contextlib.suppress(KitchenError):  # nothing new to send
                kitchen.send_to_kitchen(order, owner)
        elif kind == "remove" and order.status == Order.Status.OPEN:
            sent = [line for line in live_lines(order) if line.ticket_id]
            if sent:
                line = sent[0]
                kitchen.remove_sent(line, min(quantity, line.quantity), owner, owner, "gone",
                                    counter)  # fmt: skip
        elif kind == "bill" and order.status == Order.Status.OPEN:
            with contextlib.suppress(BillingError):  # no items left
                issue_bill(order, shift, owner, pay=False)
        elif kind in ("pay", "cancel") and order.status == Order.Status.BILLED:
            bill = Bill.objects.get(order=order, cancellation__isnull=True)
            if kind == "pay":
                record_payment(bill)
            else:
                control.cancel_bill(bill, owner, owner, "more items", counter)
    return [entry.as_payload() for entry in OutboxEntry.objects.order_by("seq")]


def _check_parents_first(payloads):
    seen: set[str] = set()
    for payload in payloads:
        fields = payload["fields"]
        if payload["model"] in ("billing.OrderLine", "billing.KitchenTicketLine"):
            ticket = fields.get("ticket_id")
            if ticket:
                assert ticket in seen, "a line was queued before its kitchen ticket"
        for name in ("order_id", "bill_id", "shift_id", "credit_note_id", "order_line_id"):
            parent = fields.get(name)
            if parent:
                assert parent in seen, f"{payload['model']} queued before its {name}"
        seen.add(payload["object_id"])


@settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(steps=ACTIONS)
def test_outbox_keeps_parents_first_and_the_server_takes_it_all(client, business, steps):
    cache.clear()  # the pairing throttle counts every example
    with transaction.atomic():
        dosa, tables = _setup(business)
        with counter_mode, transaction.atomic():
            payloads = _play(business, dosa, tables, steps)
            transaction.set_rollback(True)  # the counter's rows lived only on the laptop
        assert {p["model"] for p in payloads} <= set(PUSHED_MODELS)
        _check_parents_first(payloads)
        make_pairing(business)
        token = pair(client).json()["token"]
        for start in range(0, len(payloads), 7):  # small batches: parents in earlier ones
            batch = payloads[start : start + 7]
            response = client.post(
                "/api/sync/push",
                {"entries": batch},
                content_type="application/json",
                HTTP_AUTHORIZATION=f"Device {token}",
            )
            assert response.status_code == 200, response.content
            results = response.json()["results"]
            assert sorted(r["id"] for r in results) == sorted(p["id"] for p in batch), results
            assert all(r["status"] == "accepted" for r in results), results
        transaction.set_rollback(True)  # the next example starts clean
