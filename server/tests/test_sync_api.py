import base64
from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from tn25.business.models import Business, Counter
from tn25.menu.models import Category, MenuItem, Variant
from tn25.sync.api import ca_fingerprint
from tn25.sync.models import DeviceToken, Pairing, digest, normalise_code

pytestmark = pytest.mark.django_db

PEM = (
    "-----BEGIN CERTIFICATE-----\n"
    + base64.b64encode(b"fake certificate body for tests").decode()
    + "\n-----END CERTIFICATE-----\n"
)


def make_pairing(business, code="ABCD-EFGH", **kwargs):
    counter = Counter.objects.get(business=business)
    return Pairing.objects.create(
        business=business,
        counter=counter,
        code_hash=digest(normalise_code(code)),
        expires_at=kwargs.pop("expires_at", timezone.now() + timedelta(minutes=15)),
        **kwargs,
    )


def pair(client, code="abcd efgh"):
    return client.post("/api/sync/pair", {"code": code}, content_type="application/json")


@pytest.fixture
def token(client, business):
    make_pairing(business)
    response = pair(client)
    assert response.status_code == 201
    return response.json()["token"]


def pull(client, token, cursor=0, limit=None):
    params = {"cursor": cursor} | ({"limit": limit} if limit else {})
    return client.get("/api/sync/pull", params, HTTP_AUTHORIZATION=f"Device {token}")


def test_ca_endpoint_serves_pem_and_fingerprint(client, tmp_path):
    ca_file = tmp_path / "root.crt"
    ca_file.write_text(PEM)
    with override_settings(TN25_SERVER_CA_FILE=str(ca_file)):
        body = client.get("/api/sync/ca").json()
    assert body["pem"] == PEM
    assert body["fingerprint"] == ca_fingerprint(PEM)
    assert len(body["fingerprint"]) == 14


def test_ca_endpoint_404_when_public_certificate(client):
    with override_settings(TN25_SERVER_CA_FILE=""):
        assert client.get("/api/sync/ca").status_code == 404
    with override_settings(TN25_SERVER_CA_FILE="/does/not/exist"):
        assert client.get("/api/sync/ca").status_code == 404


def test_pairing_gives_a_token_once(client, business):
    pairing = make_pairing(business)
    response = pair(client)
    body = response.json()
    assert response.status_code == 201
    assert body["business_id"] == str(business.id)
    assert body["counter_id"] == str(pairing.counter_id)
    stored = DeviceToken.objects.get()
    assert stored.token_hash == digest(body["token"])
    assert body["token"] not in stored.token_hash
    assert pair(client).status_code == 400  # used


def test_pairing_rejects_expired_and_wrong_codes(client, business):
    make_pairing(business, expires_at=timezone.now() - timedelta(seconds=1))
    assert pair(client).status_code == 400
    assert pair(client, "WRONG-CODE").status_code == 400


def test_pull_requires_a_device_token(client):
    assert client.get("/api/sync/pull").status_code in (401, 403)
    response = client.get("/api/sync/pull", HTTP_AUTHORIZATION="Device nope")
    assert response.status_code == 401


def test_pull_returns_master_data_in_version_order(client, business, token):
    category = Category.objects.create(business=business, name="Biryani")
    item = MenuItem.objects.create(business=business, category=category, name="Chicken Biryani")
    Variant.objects.create(business=business, item=item, name="Half", price=14000)
    body = pull(client, token).json()
    versions = [r["version"] for r in body["records"]]
    assert versions == sorted(versions)
    models = {r["model"] for r in body["records"]}
    assert {"business.Business", "business.Counter", "business.Staff", "menu.Variant"} <= models
    business_record = next(r for r in body["records"] if r["model"] == "business.Business")
    assert "owner_id" not in business_record["fields"]
    staff = next(r for r in body["records"] if r["model"] == "business.Staff")
    assert staff["fields"]["pin_hash"].startswith("pbkdf2_sha256$")
    assert body["cursor"] == versions[-1]
    assert not body["more"]
    assert pull(client, token, cursor=body["cursor"]).json()["records"] == []


def test_pull_pages(client, business, token):
    category = Category.objects.create(business=business, name="Snacks")
    for i in range(5):
        MenuItem.objects.create(business=business, category=category, name=f"Item {i}")
    first = pull(client, token, limit=3).json()
    assert len(first["records"]) == 3 and first["more"]
    seen = [r["id"] for r in first["records"]]
    cursor = first["cursor"]
    while True:
        page = pull(client, token, cursor=cursor, limit=3).json()
        seen += [r["id"] for r in page["records"]]
        cursor = page["cursor"]
        if not page["more"]:
            break
    assert len(seen) == len(set(seen))
    assert {str(pk) for pk in MenuItem.objects.values_list("pk", flat=True)} <= set(seen)


def test_pull_never_leaks_another_business(client, business, token, django_user_model):
    other = Business.objects.create(name="Other", address="z")
    Category.objects.create(business=other, name="Secret menu")
    body = pull(client, token).json()
    assert all(
        r["fields"].get("business_id", str(business.id)) == str(business.id)
        for r in body["records"]
    )
    assert "Secret menu" not in str(body)


def test_revoked_token_is_refused(client, business, token):
    DeviceToken.objects.update(revoked_at=timezone.now())
    assert pull(client, token).status_code == 401


def test_bad_cursor(client, token):
    assert pull(client, token, cursor="x").status_code == 400
    assert pull(client, token, cursor=-1).status_code == 400


def test_pairing_is_rate_limited(client, business):
    codes = [pair(client, "WRON-GXXX").status_code for _ in range(11)]
    assert codes[:10] == [400] * 10
    assert codes[10] == 429


@pytest.mark.django_db(transaction=True)
def test_pull_outside_a_test_transaction_reads_one_snapshot(client, business, token):
    # Not wrapped in the test's own transaction, so on PostgreSQL the pull runs its
    # REPEATABLE READ READ ONLY snapshot exactly as in production.
    category = Category.objects.create(business=business, name="Tiffin")
    MenuItem.objects.create(business=business, category=category, name="Idli")
    body = pull(client, token).json()
    names = {r["fields"].get("name") for r in body["records"]}
    assert {"Tiffin", "Idli"} <= names
    versions = [r["version"] for r in body["records"]]
    assert versions == sorted(versions)
