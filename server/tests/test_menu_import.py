"""Menu import from a CSV file (M6 PR B: T640)."""

from __future__ import annotations

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from hypothesis import given
from hypothesis import strategies as st

from tn25.audit.models import AuditEvent
from tn25.dashboard import menu_import
from tn25.menu.models import Category, MenuItem, Variant

pytestmark = pytest.mark.django_db

HEADER = "category,name,code,price,gst_rate,variants,parcel_charge\n"


def upload(client, text, encoding="utf-8-sig"):
    data = text.encode(encoding)
    return client.post(
        "/owner/menu/import/", {"file": SimpleUploadedFile("menu.csv", data, "text/csv")}
    )


def test_sample_file_imports_with_tamil_names_and_variants(owner_client, business):
    sample = owner_client.get("/owner/menu/import/sample.csv")
    data = sample.content
    assert data.startswith("﻿".encode())
    page = owner_client.post(
        "/owner/menu/import/", {"file": SimpleUploadedFile("s.csv", data, "text/csv")}
    ).content.decode()
    assert "இட்லி வடை" in page and "Save all" in page and "Add 6" in page
    assert not MenuItem.objects.exists()  # the preview saves nothing
    done = owner_client.post("/owner/menu/import/", {"confirm": "1"})
    assert done.status_code == 302
    assert MenuItem.objects.filter(business=business).count() == 6
    biryani = MenuItem.objects.get(code="20")
    assert biryani.packing_charge == 1500
    assert sorted(biryani.variants.values_list("name", "price", "packing_charge")) == [
        ("Full", 20000, 1500), ("Half", 12000, 1500),
    ]  # fmt: skip
    assert MenuItem.objects.get(code="6").name == "இட்லி வடை"
    assert Category.objects.filter(business=business).count() == 4
    event = AuditEvent.objects.get(action="menu.imported")
    assert event.after == {"added": 6, "changed": 0, "rows": 6}

    # The same file again changes nothing.
    upload(owner_client, data.decode("utf-8-sig"))
    owner_client.post("/owner/menu/import/", {"confirm": "1"})
    assert MenuItem.objects.count() == 6 and Variant.objects.count() == 2


def test_existing_items_are_matched_by_code_and_changes_audited(owner_client, business):
    food = Category.objects.create(business=business, name="Tiffin")
    idli = MenuItem.objects.create(
        business=business, category=food, name="Idli", code="1", price=3000
    )
    page = upload(owner_client, HEADER + "Tiffin,Idli (2 pcs),1,35,5,,\n").content.decode()
    assert "Change 1" in page and "price" in page and "name" in page
    owner_client.post("/owner/menu/import/", {"confirm": "1"})
    idli.refresh_from_db()
    assert (idli.name, idli.price) == ("Idli (2 pcs)", 3500)
    change = AuditEvent.objects.get(action="price.changed")
    assert change.before["price"] == 3000 and change.after["price"] == 3500


def test_bad_rows_are_listed_and_nothing_is_saved(owner_client, business):
    food = Category.objects.create(business=business, name="Tiffin")
    vada = MenuItem.objects.create(business=business, category=food, name="Vada", price=0)
    Variant.objects.create(business=business, item=vada, name="Big", code="V9", price=1500)
    text = HEADER + (
        "Tiffin,Idli,1,abc,5,,\n"  # bad price
        ",Dosa,2,50,5,,\n"  # no category
        "Tiffin,Pongal,1,40,5,,\n"  # code used on row 2
        "Tiffin,Upma,V9,40,5,,\n"  # code of a variant
        "Tiffin,Poori,3,40,150,,\n"  # bad rate
        "Tiffin,Kesari,4,,5,,\n"  # no price
        "Meals,Thali,5,,5,Half 60,\n"  # bad variants
        "Tiffin,Coffee,TOOLONGCODE,20,5,,\n"
        "Meals,Mini,8,,5,Half:; Full:90,\n"  # a variant with no price
        f"Tiffin,{'A' * 81},9,10,5,,\n"  # name too long
        "Tiffin,Tea,7,15,5,,\n"  # fine
    )
    page = upload(owner_client, text).content.decode()
    for message in (
        "Price is not an amount",
        "Category is empty",
        "Code 1 is also on row 2",
        "Another item already uses code V9",
        "GST rate must be between 0 and 100",
        "Give a price, or variants with prices",
        "Write variants as Half:60; Full:100",
        "Code is longer than 8 characters",
        "Give a price for variant Half",
        "Name is longer than 80 characters",
        "Nothing has been saved",
    ):
        assert message in page, message
    assert "Save all" not in page
    owner_client.post("/owner/menu/import/", {"confirm": "1"})  # refused: the plan has errors
    assert MenuItem.objects.count() == 1


def test_file_problems(owner_client):
    assert "Choose a CSV file" in owner_client.post("/owner/menu/import/").content.decode()
    tamil = HEADER + "Tiffin,இட்லி,1,30,5,,\n"
    page = upload(owner_client, tamil, encoding="utf-16").content.decode()
    assert "CSV UTF-8" in page
    page = upload(owner_client, "a,b\n1,2\n").content.decode()
    assert "The first row must name the columns" in page
    page = upload(owner_client, HEADER).content.decode()
    assert "The file has no items" in page
    page = owner_client.post("/owner/menu/import/", {"confirm": "1"}).content.decode()
    assert "Save all" not in page and not MenuItem.objects.exists()


def test_rates_amounts_and_variants_are_read_carefully(business):
    text = HEADER + (
        'Drinks,Juice,,"₹1,250.50",2.5%,,\n'
        "Drinks,Lassi,,40,,,\n"
        "Drinks,Shake,,,18,Small:60|Large:90,5\n"
    )
    plan = menu_import.plan(text, business)
    assert plan.ok, [row.errors for row in plan.rows]
    juice, lassi, shake = plan.rows
    assert (juice.price, juice.gst_rate_bp) == (125050, 250)
    assert lassi.gst_rate_bp == 500  # the default
    assert shake.variants == [("Small", 6000), ("Large", 9000)] and shake.packing_charge == 500
    free = menu_import.plan(HEADER + "Drinks,Water,,,0,Small:0,\n", business)
    assert free.ok and free.rows[0].variants == [("Small", 0)]  # an explicit zero is a price


def test_a_500_item_file(owner_client, business):
    rows = [f"Category {n % 10},Item {n},{n + 1},{100 + n},5,,\n" for n in range(500)]
    page = upload(owner_client, HEADER + "".join(rows)).content.decode()
    assert "Add 500" in page
    owner_client.post("/owner/menu/import/", {"confirm": "1"})
    assert MenuItem.objects.filter(business=business).count() == 500


def test_m6_trial_a_50_item_menu_reaches_the_counter(client, business):
    """T650: import 50 items, then the counter's next pull brings every one of them."""
    from .test_sync_api import make_pairing, pair, pull

    make_pairing(business)
    token = pair(client).json()["token"]
    cursor = pull(client, token).json()["cursor"]
    client.force_login(business.owner)
    rows = [f"Category {n % 5},Dish {n},{n + 1},{50 + n},5,,\n" for n in range(49)]
    rows.append("Biryani,பிரியாணி,99,,5,Half:120; Full:200,15\n")
    assert "Add 50" in upload(client, HEADER + "".join(rows)).content.decode()
    client.post("/owner/menu/import/", {"confirm": "1"})
    records = pull(client, token, cursor=cursor).json()["records"]
    items = {r["fields"]["name"] for r in records if r["model"] == "menu.MenuItem"}
    assert len(items) == 50 and "பிரியாணி" in items
    assert sum(r["model"] == "menu.Variant" for r in records) == 2
    assert sum(r["model"] == "menu.Category" for r in records) == 6


def test_a_row_with_no_code_keeps_the_items_code(owner_client, business):
    food = Category.objects.create(business=business, name="Tiffin")
    idli = MenuItem.objects.create(
        business=business, category=food, name="Idli", code="1", price=3000
    )
    page = upload(owner_client, HEADER + "Tiffin,Idli,,30,5,,\n").content.decode()
    assert "No change 1" in page
    owner_client.post("/owner/menu/import/", {"confirm": "1"})
    idli.refresh_from_db()
    assert idli.code == "1"


def test_two_rows_cannot_change_the_same_item(owner_client, business):
    food = Category.objects.create(business=business, name="Tiffin")
    MenuItem.objects.create(business=business, category=food, name="Idli", code="1", price=3000)
    text = HEADER + "Tiffin,Idli (2 pcs),1,35,5,,\nTiffin,Idli,,30,5,,\n"
    page = upload(owner_client, text).content.decode()
    assert "Row 2 already changes the same item" in page and "Save all" not in page


def test_variant_price_and_parcel_changes_are_saved_and_audited(owner_client, business):
    meals = Category.objects.create(business=business, name="Biryani")
    biryani = MenuItem.objects.create(
        business=business, category=meals, name="Biryani", code="20", price=0, packing_charge=1000
    )
    half = Variant.objects.create(
        business=business, item=biryani, name="Half", price=12000, packing_charge=1000
    )
    page = upload(owner_client, HEADER + "Biryani,Biryani,20,,5,Half:130,15\n").content.decode()
    assert "Change 1" in page and "₹15.00" in page  # the parcel charge is in the preview
    owner_client.post("/owner/menu/import/", {"confirm": "1"})
    half.refresh_from_db()
    assert (half.price, half.packing_charge) == (13000, 1500)
    event = AuditEvent.objects.get(action="price.changed", object_type="menu.Variant")
    assert event.before == {"variant": "Half", "price": 12000, "packing_charge": 1000}
    assert event.after == {"variant": "Half", "price": 13000, "packing_charge": 1500}
    page = owner_client.get("/owner/audit/?type=changes").content.decode()
    assert "variant: Half" in page and "price: ₹120.00 → ₹130.00" in page
    # Only the parcel charge changes next time: the variant still follows.
    upload(owner_client, HEADER + "Biryani,Biryani,20,,5,Half:130,20\n")
    owner_client.post("/owner/menu/import/", {"confirm": "1"})
    half.refresh_from_db()
    assert half.packing_charge == 2000


@given(st.integers(min_value=0, max_value=10**11), st.booleans(), st.booleans())
def test_money_text_reads_back_to_the_same_paise(paise, symbol, commas):
    whole = f"{paise // 100:,}" if commas else str(paise // 100)
    text = f"{'₹' if symbol else ''}{whole}.{paise % 100:02d}"
    errors: list[str] = []
    assert menu_import._money(text, "Price", errors) == paise and errors == []


@given(st.integers(min_value=1, max_value=10**9), st.integers(min_value=1, max_value=9))
def test_negative_or_too_precise_amounts_are_errors(rupees, extra):
    for text in (f"-{rupees}", f"{rupees}.12{extra}"):
        errors: list[str] = []
        menu_import._money(text, "Price", errors)
        assert errors, text
