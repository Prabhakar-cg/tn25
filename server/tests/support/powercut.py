"""Helper for test_power_cut: run in a separate process with counter settings.

``setup`` makes a business, counter, cashier, shift and item. ``issue`` issues bills forever,
so the test can kill it at any moment.
"""

import os
import sys

import django
from django.utils import timezone

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tn25.settings")
django.setup()

from tn25.billing.models import Order, OrderLine, Shift  # noqa: E402
from tn25.billing.services import issue_bill  # noqa: E402
from tn25.business.models import Business, Counter, Outlet, Staff  # noqa: E402
from tn25.core.businessday import business_day  # noqa: E402
from tn25.menu.models import Category, MenuItem  # noqa: E402


def setup() -> None:
    business = Business.objects.create(name="Power Cut Hotel", address="Trichy")
    outlet = Outlet.objects.create(business=business, name="Main")
    counter = Counter.objects.create(business=business, outlet=outlet, name="Counter 1")
    cashier = Staff.objects.create(business=business, name="Cashier", pin_hash="x")
    food = Category.objects.create(business=business, name="Tiffin")
    MenuItem.objects.create(business=business, category=food, name="Idli", price=3000)
    Shift.objects.create(
        business=business, counter=counter, business_day=business_day(timezone.now()),
        opened_by=cashier,
        opening_cash=0,
    )  # fmt: skip


def issue() -> None:
    shift = Shift.objects.get(status="open")
    item = MenuItem.objects.get()
    cashier = Staff.objects.get()
    while True:
        order = Order.objects.create(
            business_id=shift.business_id, counter_id=shift.counter_id, created_by=cashier
        )
        for position in range(3):
            OrderLine.objects.create(
                business_id=shift.business_id, order=order, item=item, name=item.name,
                unit_price=item.price, gst_rate_bp=item.gst_rate_bp, quantity=position + 1,
                position=position, note=f"note {position}",
            )  # fmt: skip
        issue_bill(order, shift, cashier)


if __name__ == "__main__":
    {"setup": setup, "issue": issue}[sys.argv[1]]()
