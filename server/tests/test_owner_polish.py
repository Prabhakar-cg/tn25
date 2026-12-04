"""Owner pages polish (M6 PR B: T641): long lists are paged or searchable, empty states help."""

from __future__ import annotations

import pytest
from django.utils import timezone

from tn25.billing.models import Shift
from tn25.business.models import Staff
from tn25.menu.models import Category, MenuItem, Variant

from .test_dashboard import _bill, two_counters  # noqa: F401

pytestmark = pytest.mark.django_db


def test_an_empty_menu_points_to_the_import(owner_client):
    page = owner_client.get("/owner/menu/").content.decode()
    assert "Your menu is empty" in page and "/owner/menu/import/" in page
    assert 'name="q"' not in page  # nothing to search yet


def test_a_long_menu_can_be_searched_by_name_or_code(owner_client, business):
    food = Category.objects.create(business=business, name="Tiffin")
    MenuItem.objects.bulk_create(
        MenuItem(business=business, category=food, name=f"Item {n}", code=str(n), price=100)
        for n in range(60)
    )
    biryani = MenuItem.objects.create(business=business, category=food, name="Biryani")
    Variant.objects.create(business=business, item=biryani, name="Half", code="B1", price=1)
    page = owner_client.get("/owner/menu/").content.decode()
    assert 'name="q"' in page and "Item 59" in page
    found = owner_client.get("/owner/menu/?q=b1").content.decode()
    assert "Biryani" in found and "Item 5" not in found
    by_code = owner_client.get("/owner/menu/?q=42").content.decode()
    assert "Item 42" in by_code and "Item 41" not in by_code
    none = owner_client.get("/owner/menu/?q=pizza").content.decode()
    assert "No items match" in none


def test_bills_and_shifts_are_paged(owner_client, business, two_counters):  # noqa: F811
    t = two_counters
    for n in range(1, 56):
        _bill(business, t["a"], t["cashier"], t["sa"], n, timezone.now(), t["day"])
    first = owner_client.get("/owner/bills/").content.decode()
    assert "Page 1 of 2" in first and f"day={t['day'].isoformat()}&amp;page=2" in first
    second = owner_client.get(f"/owner/bills/?day={t['day'].isoformat()}&page=2").content.decode()
    assert "Page 2 of 2" in second and "A/26-27/0055" in second
    cashier = Staff.objects.get(name="Ravi")
    Shift.objects.bulk_create(
        Shift(business=business, counter=t["b"], business_day=t["day"], opened_by=cashier,
              opening_cash=0, status=Shift.Status.CLOSED)
        for _ in range(60)
    )  # fmt: skip
    shifts = owner_client.get("/owner/shifts/").content.decode()
    assert "Page 1 of 2" in shifts
