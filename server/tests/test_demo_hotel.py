import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tn25.business import gstin
from tn25.business.models import Business, Staff
from tn25.menu.models import MenuItem, Variant
from tn25.seating.models import Table

pytestmark = pytest.mark.django_db


def test_demo_hotel_is_created_for_a_new_login():
    call_command("load_demo_hotel", "--email", "Demo@Example.com", "--password", "a-long-password")
    business = Business.objects.get()
    assert business.owner is not None
    assert business.owner.email == "demo@example.com"
    assert gstin.is_valid(business.gstin)
    assert MenuItem.objects.filter(business=business).count() >= 35
    assert Variant.objects.filter(business=business, item__name="Chicken Biryani").count() == 2
    assert Table.objects.filter(business=business).count() == 8
    cashier = Staff.objects.get(business=business, name="Priya")
    assert cashier.check_pin("1111")
    assert Staff.objects.get(business=business, role="owner").check_pin("1234")
    codes = [c for c in MenuItem.objects.values_list("code", flat=True) if c]
    codes += list(Variant.objects.values_list("code", flat=True))
    assert len(codes) == len(set(codes))


def test_demo_hotel_never_touches_an_existing_business(business):
    with pytest.raises(CommandError, match="already has a business"):
        call_command("load_demo_hotel", "--email", business.owner.email)
    assert Business.objects.count() == 1


def test_new_login_needs_a_password():
    with pytest.raises(CommandError, match="password"):
        call_command("load_demo_hotel", "--email", "new@example.com")


def test_add_missing_adds_only_new_dishes_to_the_demo_hotel():
    call_command("load_demo_hotel", "--email", "demo@example.com", "--password", "a-long-password")
    business = Business.objects.get()
    MenuItem.objects.filter(business=business, code__in=["13", "59"]).delete()
    before = MenuItem.objects.count()
    call_command("load_demo_hotel", "--email", "demo@example.com", "--add-missing")
    assert MenuItem.objects.count() == before + 2
    assert MenuItem.objects.get(code="59").name == "Jigarthanda"
    call_command("load_demo_hotel", "--email", "demo@example.com", "--add-missing")
    assert MenuItem.objects.count() == before + 2


def test_add_missing_refuses_a_real_hotel(business):
    with pytest.raises(CommandError, match="no demo hotel"):
        call_command("load_demo_hotel", "--email", business.owner.email, "--add-missing")


@pytest.mark.parametrize("field", ["address", "phone", "gstin", "fssai"])
def test_add_missing_refuses_a_real_hotel_that_uses_the_demo_name(field):
    call_command("load_demo_hotel", "--email", "demo@example.com", "--password", "a-long-password")
    business = Business.objects.get()
    # The owner kept the demo name but filled in their own details: it is their hotel now.
    Business.objects.filter(pk=business.pk).update(**{field: "own " + field})
    MenuItem.objects.filter(business=business, code="59").delete()
    before = MenuItem.objects.count()
    with pytest.raises(CommandError, match="no demo hotel"):
        call_command("load_demo_hotel", "--email", "demo@example.com", "--add-missing")
    assert MenuItem.objects.count() == before
