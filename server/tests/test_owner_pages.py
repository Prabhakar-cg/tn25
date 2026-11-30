from unittest import mock

import pytest
from django.db import IntegrityError, transaction
from django.test import override_settings

from tn25.audit.models import AuditEvent
from tn25.business.models import Business, Counter, Staff
from tn25.menu.models import Category, MenuItem, Variant
from tn25.seating.models import Area, Table
from tn25.sync.models import DeviceToken, Pairing

pytestmark = pytest.mark.django_db


def test_login_required(client):
    response = client.get("/owner/")
    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"]


def test_signup_closed_by_default(client):
    response = client.get("/accounts/signup/")
    assert b"closed" in response.content.lower() or response.status_code != 200


def test_login_page_renders(client):
    response = client.get("/accounts/login/")
    assert response.status_code == 200
    assert b"Tn25 owner" in response.content


def test_first_login_goes_to_setup_and_creates_business(client, owner_user):
    client.force_login(owner_user)
    assert client.get("/owner/")["Location"] == "/owner/setup/"
    response = client.post(
        "/owner/setup/",
        {
            "name": "Murugan Hotel",
            "address": "Trichy",
            "phone": "",
            "gstin": "27AAPFU0939F1ZV",
            "fssai": "",
            "gst_scheme": "regular",
            "owner_name": "Murugan",
            "pin": "4321",
            "pin_again": "4321",
        },
        follow=True,
    )
    assert response.status_code == 200
    business = Business.objects.get(owner=owner_user)
    assert business.gstin == "27AAPFU0939F1ZV"
    assert b"not from Tamil Nadu" in response.content
    owner = Staff.objects.get(business=business, role="owner")
    assert owner.check_pin("4321")
    assert Counter.objects.filter(business=business, series="A").exists()
    assert client.get("/owner/setup/")["Location"] == "/owner/"


SETUP_POST = {
    "name": "Second Try",
    "address": "Trichy",
    "phone": "",
    "gstin": "",
    "fssai": "",
    "gst_scheme": "regular",
    "owner_name": "Murugan",
    "pin": "4321",
    "pin_again": "4321",
}


def test_one_business_per_owner(owner_user, business):
    with pytest.raises(IntegrityError), transaction.atomic():
        Business.objects.create(owner=owner_user, name="Another", address="Salem")


def test_setup_submitted_twice_keeps_the_first_business(client, owner_user, business):
    # A second tab still showing the setup form: the request looks unset-up, the insert clashes.
    client.force_login(owner_user)
    with mock.patch("tn25.core.rls.owner_business_id", return_value=None):
        response = client.post("/owner/setup/", SETUP_POST)
    assert response["Location"] == "/owner/"
    assert list(Business.objects.values_list("name", flat=True)) == ["Test Hotel"]


def test_setup_rejects_bad_gstin_and_mismatched_pin(client, owner_user):
    client.force_login(owner_user)
    response = client.post(
        "/owner/setup/",
        {
            "name": "X",
            "address": "Y",
            "gstin": "33AABCT1332L1ZM",
            "gst_scheme": "regular",
            "owner_name": "O",
            "pin": "1234",
            "pin_again": "1235",
        },
    )
    assert response.status_code == 200
    assert b"not valid" in response.content
    assert b"do not match" in response.content
    assert not Business.objects.exists()


def test_add_item_with_variants(owner_client, business):
    category = Category.objects.create(business=business, name="Biryani")
    response = owner_client.post(
        "/owner/menu/items/add/",
        {
            "category": category.pk,
            "name": "Chicken Biryani",
            "short_name": "",
            "code": "",
            "price_rupees": "0",
            "gst_percent": "5",
            "packing_rupees": "5",
            "hsn_sac": "996331",
            "position": "0",
            "variants-TOTAL_FORMS": "2",
            "variants-INITIAL_FORMS": "0",
            "variants-MIN_NUM_FORMS": "0",
            "variants-MAX_NUM_FORMS": "1000",
            "variants-0-name": "Half",
            "variants-0-code": "30",
            "variants-0-price_rupees": "140",
            "variants-0-packing_rupees": "5",
            "variants-0-position": "0",
            "variants-1-name": "Full",
            "variants-1-code": "31",
            "variants-1-price_rupees": "240.50",
            "variants-1-packing_rupees": "",
            "variants-1-position": "1",
        },
    )
    assert response.status_code == 302, response.content.decode()[:2000]
    item = MenuItem.objects.get(name="Chicken Biryani")
    assert item.gst_rate_bp == 500
    assert item.packing_charge == 500
    prices = dict(Variant.objects.filter(item=item).values_list("name", "price"))
    assert prices == {"Half": 14000, "Full": 24050}
    assert all(v.business_id == business.id for v in item.variants.all())
    page = owner_client.get("/owner/menu/")
    assert "₹240.50".encode() in page.content


def _item_post(category, **overrides):
    data = {
        "category": category.pk,
        "name": "Idli",
        "short_name": "",
        "code": "1",
        "price_rupees": "30",
        "gst_percent": "5",
        "packing_rupees": "0",
        "hsn_sac": "996331",
        "position": "0",
        "variants-TOTAL_FORMS": "0",
        "variants-INITIAL_FORMS": "0",
        "variants-MIN_NUM_FORMS": "0",
        "variants-MAX_NUM_FORMS": "1000",
    }
    return data | overrides


def test_item_code_must_be_unique(owner_client, business):
    category = Category.objects.create(business=business, name="Tiffin")
    MenuItem.objects.create(business=business, category=category, name="Vada", code="1")
    response = owner_client.post("/owner/menu/items/add/", _item_post(category))
    assert response.status_code == 200
    assert b"already uses this code" in response.content


def test_item_and_variant_cannot_share_a_code_in_one_save(owner_client, business):
    category = Category.objects.create(business=business, name="Tiffin")
    data = _item_post(
        category,
        **{
            "code": "9",
            "variants-TOTAL_FORMS": "2",
            "variants-0-name": "Half",
            "variants-0-code": "9",
            "variants-0-price_rupees": "20",
            "variants-0-position": "0",
            "variants-1-name": "Full",
            "variants-1-code": "10",
            "variants-1-price_rupees": "30",
            "variants-1-position": "1",
        },
    )
    response = owner_client.post("/owner/menu/items/add/", data)
    assert response.status_code == 200
    assert b"already uses this code" in response.content
    assert not MenuItem.objects.filter(name="Idli").exists()


def test_item_in_a_hidden_category_can_still_be_edited(owner_client, business):
    category = Category.objects.create(business=business, name="Old", hidden=True)
    item = MenuItem.objects.create(business=business, category=category, name="Idli", price=3000)
    response = owner_client.post(
        f"/owner/menu/items/{item.pk}/", _item_post(category, price_rupees="35")
    )
    assert response.status_code == 302, response.content.decode()[:2000]
    item.refresh_from_db()
    assert item.price == 3500


def test_price_change_is_audited(owner_client, business):
    category = Category.objects.create(business=business, name="Tiffin")
    item = MenuItem.objects.create(business=business, category=category, name="Idli", price=3000)
    response = owner_client.post(
        f"/owner/menu/items/{item.pk}/", _item_post(category, price_rupees="35")
    )
    assert response.status_code == 302
    event = AuditEvent.objects.get(action="item.changed")
    assert event.before == {"price": 3000} and event.after == {"price": 3500}


def test_rupee_amounts_with_three_decimals_are_rejected(owner_client, business):
    category = Category.objects.create(business=business, name="Tiffin")
    response = owner_client.post(
        "/owner/menu/items/add/", _item_post(category, price_rupees="30.555")
    )
    assert response.status_code == 200
    assert not MenuItem.objects.exists()


def test_tables_and_hide(owner_client, business):
    owner_client.post(
        "/owner/tables/", {"add_area": "1", "area-name": "AC hall", "area-position": "0"}
    )
    area = Area.objects.get()
    owner_client.post(
        "/owner/tables/",
        {"add_table": "1", "table-area": area.pk, "table-name": "T1", "table-position": "0"},
    )
    table = Table.objects.get()
    response = owner_client.post(f"/owner/hide/table/{table.pk}/", {"next": "/owner/tables/"})
    assert response.status_code == 302
    table.refresh_from_db()
    assert table.hidden
    assert AuditEvent.objects.filter(action="table.hidden").exists()


def test_hide_returns_to_its_list_page_never_elsewhere(owner_client, business):
    owner = Staff.objects.get(role="owner")
    response = owner_client.post(
        f"/owner/hide/staff/{owner.pk}/", {"next": "https://evil.example/"}
    )
    assert response.status_code == 302
    assert response["Location"] == "/owner/staff/"


def test_owner_cannot_be_hidden(owner_client, business):
    owner = Staff.objects.get(role="owner")
    owner_client.post(f"/owner/hide/staff/{owner.pk}/")
    owner.refresh_from_db()
    assert not owner.hidden


def test_add_cashier_and_change_pin(owner_client, business):
    response = owner_client.post(
        "/owner/staff/add/", {"name": "Priya", "pin": "1111", "pin_again": "1111"}
    )
    assert response.status_code == 302
    priya = Staff.objects.get(name="Priya")
    assert priya.role == "cashier" and priya.check_pin("1111")
    owner_client.post(f"/owner/staff/{priya.pk}/", {"name": "Priya S", "pin": "", "pin_again": ""})
    priya.refresh_from_db()
    assert priya.name == "Priya S" and priya.check_pin("1111")
    owner_client.post(
        f"/owner/staff/{priya.pk}/", {"name": "Priya S", "pin": "2222", "pin_again": "2222"}
    )
    priya.refresh_from_db()
    assert priya.check_pin("2222")
    assert AuditEvent.objects.filter(action="pin.changed").exists()


def test_pairing_page_shows_code_and_fingerprint(owner_client, business, tmp_path):
    from tests.test_sync_api import PEM
    from tn25.sync.api import ca_fingerprint

    ca = tmp_path / "root.crt"
    ca.write_text(PEM)
    counter = Counter.objects.get()
    with override_settings(TN25_SERVER_CA_FILE=str(ca)):
        response = owner_client.post(f"/owner/counters/{counter.pk}/pair/")
    assert response.status_code == 200
    pairing = Pairing.objects.get()
    assert pairing.counter == counter and pairing.is_usable
    assert b"code-big" in response.content
    assert ca_fingerprint(PEM).encode() in response.content


def test_revoke_token(owner_client, business):
    counter = Counter.objects.get()
    token = DeviceToken.objects.create(business=business, counter=counter, token_hash="x" * 64)
    owner_client.post(f"/owner/counters/tokens/{token.pk}/revoke/")
    token.refresh_from_db()
    assert token.revoked_at is not None


def test_add_counter_validates_series(owner_client, business):
    response = owner_client.post("/owner/counters/", {"name": "Counter 2", "series": "a"})
    assert response.status_code == 200  # clash with A after upper-casing
    owner_client.post("/owner/counters/", {"name": "Counter 2", "series": "b"})
    assert Counter.objects.filter(series="B").exists()


def test_other_business_rows_are_not_found(owner_client, business):
    other = Business.objects.create(name="Other", address="z")
    secret = Category.objects.create(business=other, name="Secret")
    assert owner_client.get(f"/owner/menu/categories/{secret.pk}/").status_code == 404
    assert owner_client.post(f"/owner/hide/category/{secret.pk}/").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/owner/",
        "/owner/business/",
        "/owner/menu/",
        "/owner/menu/items/add/",
        "/owner/tables/",
        "/owner/staff/",
        "/owner/staff/add/",
        "/owner/counters/",
    ],
)
def test_pages_render(owner_client, business, path):
    Category.objects.create(business=business, name="Tiffin")
    assert owner_client.get(path).status_code == 200


def test_business_edit_is_audited(owner_client, business):
    response = owner_client.post(
        "/owner/business/",
        {
            "name": "Test Hotel",
            "address": "Madurai",
            "phone": "",
            "gstin": "",
            "fssai": "",
            "gst_scheme": "composition",
            "bill_header": "",
            "bill_footer": "Thanks",
            "day_cutoff": "03:00",
            "tokens_enabled": "on",
            "idle_lock_minutes": "5",
        },
    )
    assert response.status_code == 302
    business.refresh_from_db()
    assert business.gst_scheme == "composition" and business.tokens_enabled
    event = AuditEvent.objects.get(action="business.changed")
    assert event.after["day_cutoff"] == "03:00"


@override_settings(TN25_MODE="counter", IS_COUNTER=True)
def test_owner_pages_are_not_on_the_counter(owner_client):
    assert owner_client.get("/owner/").status_code == 404
