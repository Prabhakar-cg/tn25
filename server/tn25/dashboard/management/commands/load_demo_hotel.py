"""Load a demo Tamil Nadu hotel for trying milestones (plan decision 7).

Off by default: it only runs when called, and only for an owner login that has no business
yet, so it can never touch a real hotel's data.

    python manage.py load_demo_hotel --email demo@example.com --password 'something long'

Run it again with --add-missing to add dishes that a newer version of this file lists to a demo
hotel made earlier. Only the demo hotel is changed (found by all of its demo details, not the
name alone), and only codes it does not have yet are added.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from tn25.business.models import Business, Counter, Outlet, Staff
from tn25.core import rls
from tn25.menu.models import Category, MenuItem, Variant
from tn25.seating.models import Area, Table

# (category, [(code, name, price in rupees, variants as [(name, code, price)] or None)])
MENU: list[tuple[str, list[tuple[str, str, int, list[tuple[str, str, int]] | None]]]] = [
    (
        "Tiffin",
        [
            ("1", "Idli (2)", 30, None),
            ("2", "Vada", 15, None),
            ("3", "Pongal", 50, None),
            ("4", "Plain Dosa", 50, None),
            ("5", "Masala Dosa", 70, None),
            ("6", "Ghee Roast", 90, None),
            ("7", "Onion Uthappam", 70, None),
            ("8", "Rava Dosa", 75, None),
            ("9", "Poori Masala", 60, None),
            ("10", "Parotta (2)", 50, None),
            ("11", "Idiyappam", 40, None),
            ("12", "Kesari", 35, None),
            ("13", "Mini Idli Sambar", 45, None),
            ("14", "Sambar Vada", 30, None),
            ("15", "Set Dosa (3)", 60, None),
            ("16", "Appam with Stew", 80, None),
            ("17", "Adai Avial", 75, None),
        ],
    ),
    (
        "Meals",
        [
            ("20", "South Indian Meals", 120, None),
            ("21", "Mini Meals", 90, None),
            ("22", "Curd Rice", 60, None),
            ("23", "Sambar Rice", 60, None),
            ("24", "Lemon Rice", 55, None),
            ("25", "Bisibelebath", 70, None),
            ("26", "Puliyodharai", 55, None),
        ],
    ),
    (
        "Biryani",
        [
            ("", "Chicken Biryani", 0, [("Half", "30", 140), ("Full", "31", 240)]),
            ("", "Mutton Biryani", 0, [("Half", "32", 200), ("Full", "33", 340)]),
            ("", "Veg Biryani", 0, [("Half", "34", 100), ("Full", "35", 170)]),
            ("36", "Egg Biryani", 160, None),
        ],
    ),
    (
        "Non-veg",
        [
            ("40", "Chicken 65", 160, None),
            ("41", "Chicken Chettinad", 190, None),
            ("42", "Fish Fry", 150, None),
            ("43", "Mutton Sukka", 260, None),
            ("44", "Egg Curry", 90, None),
            ("45", "Kothu Parotta", 130, None),
            ("46", "Pepper Chicken Chukka", 180, None),
        ],
    ),
    (
        "Drinks",
        [
            ("", "Tea", 0, [("Small", "50", 15), ("Large", "51", 25)]),
            ("", "Filter Coffee", 0, [("Small", "52", 20), ("Large", "53", 30)]),
            ("54", "Badam Milk", 40, None),
            ("55", "Lime Juice", 35, None),
            ("56", "Buttermilk", 25, None),
            ("57", "Rose Milk", 40, None),
            ("58", "Water Bottle", 20, None),
            ("59", "Jigarthanda", 60, None),
        ],
    ),
    (
        "Snacks",
        [
            ("60", "Samosa", 15, None),
            ("61", "Bajji", 20, None),
            ("62", "Bonda", 15, None),
            ("63", "Murukku", 10, None),
            ("64", "Kuzhi Paniyaram", 40, None),
        ],
    ),
]
DEMO_NAME = "Demo Saravana Hotel"
# What _create stores. --add-missing changes only a business that still carries all of it, so a
# real hotel that happens to use the demo name is never touched.
DEMO_DETAILS = {
    "name": DEMO_NAME,
    "address": "12 Gandhi Road, Madurai 625001, Tamil Nadu",
    "phone": "0452 2345678",
    "gstin": "33AABCT1332L1ZL",
    "fssai": "12423000000123",
}
AREAS = [("AC hall", ["T1", "T2", "T3", "T4"]), ("Outside", ["T5", "T6", "T7", "T8"])]
PARCEL_CHARGE_PAISE = 500  # ₹5 box charge on meals and biryani only


class Command(BaseCommand):
    help = "Create a demo hotel with a Tamil Nadu menu, tables and two cashiers."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--email", required=True, help="Owner login for the demo hotel")
        parser.add_argument("--password", help="Needed only when the login does not exist yet")
        parser.add_argument("--owner-pin", default="1234")
        parser.add_argument("--cashier-pin", default="1111")
        parser.add_argument(
            "--add-missing",
            action="store_true",
            help="Add menu items this file lists to an existing demo hotel, by code",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        user_model = get_user_model()
        email = options["email"].strip().lower()
        user = user_model.objects.filter(email__iexact=email).first()
        if options["add_missing"] and user is None:
            raise CommandError("--add-missing needs the demo hotel's existing login.")
        if user is None:
            if not options["password"]:
                raise CommandError("This login does not exist yet; pass --password to create it.")
            user = user_model.objects.create_user(
                username=email, email=email, password=options["password"]
            )
        if options["add_missing"]:
            with rls.bypass(), transaction.atomic():
                demo = Business.objects.filter(owner=user, **DEMO_DETAILS).first()
                if demo is None:
                    raise CommandError(
                        f"This login has no demo hotel made by this command ({DEMO_NAME!r} with "
                        "its demo address, phone, GSTIN and FSSAI)."
                    )
                added = _add_menu(demo, only_missing=True)
            self.stdout.write(self.style.SUCCESS(f"Added {added} menu items to {demo.name}."))
            return
        with rls.bypass(), transaction.atomic():
            if Business.objects.filter(owner=user).exists():
                raise CommandError(
                    "This login already has a business. The demo hotel is only made for a new "
                    "login, so it can never change a real hotel's data."
                )
            business = self._create(user, options)
        self.stdout.write(self.style.SUCCESS(f"Demo hotel created: {business.name}"))
        self.stdout.write(
            f"Owner PIN {options['owner_pin']}; cashiers Priya and Karthik use "
            f"{options['cashier_pin']} (change them on the Staff page)."
        )

    def _create(self, user: Any, options: dict[str, Any]) -> Business:
        business = Business.objects.create(owner=user, **DEMO_DETAILS)
        outlet = Outlet.objects.create(business=business, name="Main")
        Counter.objects.create(
            business=business,
            outlet=outlet,
            name="Counter 1",
            series="A",
            kitchen_tickets=Counter.KitchenTickets.PRINT,
        )
        for name, role, pin in (
            ("Owner", Staff.Role.OWNER, options["owner_pin"]),
            ("Priya", Staff.Role.CASHIER, options["cashier_pin"]),
            ("Karthik", Staff.Role.CASHIER, options["cashier_pin"]),
        ):
            person = Staff(business=business, name=name, role=role)
            person.set_pin(pin)
            person.save()
        _add_menu(business, only_missing=False)
        for a_pos, (area_name, tables) in enumerate(AREAS):
            area = Area.objects.create(business=business, name=area_name, position=a_pos)
            for t_pos, table_name in enumerate(tables):
                Table.objects.create(business=business, area=area, name=table_name, position=t_pos)
        return business


def _add_menu(business: Business, *, only_missing: bool) -> int:
    """Create the MENU items; with only_missing, skip any whose code the business already uses."""
    used: set[str] = set()
    if only_missing:
        used = set(MenuItem.objects.filter(business=business).values_list("code", flat=True))
        used |= set(Variant.objects.filter(business=business).values_list("code", flat=True))
        used.discard("")
    added = 0
    for c_pos, (category_name, items) in enumerate(MENU):
        category = Category.objects.filter(business=business, name=category_name).first()
        if category is None:
            category = Category.objects.create(
                business=business, name=category_name, position=c_pos
            )
        packing = PARCEL_CHARGE_PAISE if category_name in ("Meals", "Biryani") else 0
        for i_pos, (code, name, rupees, variants) in enumerate(items):
            codes = {code} if code else {v_code for _, v_code, _ in variants or []}
            if codes & used:
                continue
            item = MenuItem.objects.create(
                business=business,
                category=category,
                name=name,
                code=code,
                price=rupees * 100,
                packing_charge=packing,
                position=i_pos,
            )
            added += 1
            for v_pos, (v_name, v_code, v_rupees) in enumerate(variants or []):
                Variant.objects.create(
                    business=business,
                    item=item,
                    name=v_name,
                    code=v_code,
                    price=v_rupees * 100,
                    packing_charge=packing,
                    position=v_pos,
                )
    return added
