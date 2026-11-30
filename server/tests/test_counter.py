"""Counter mode: pairing screen, pulling master data, worker and status (US2)."""

import json
import urllib.error
import uuid
from datetime import timedelta
from email.message import Message
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from tn25.business.models import Business, Counter, Outlet, Staff
from tn25.counter import sync as counter_sync
from tn25.counter import views as counter_views
from tn25.counter.client import ServerClient, SyncError, join
from tn25.counter.management.commands import counter_worker
from tn25.counter.models import CounterConfig
from tn25.menu.models import Category, MenuItem, Variant
from tn25.seating.models import Area, Table
from tn25.sync.models import DeviceToken, Pairing, SyncClock

from .test_sync_api import PEM, make_pairing, pair

pytestmark = pytest.mark.django_db

counter_mode = override_settings(IS_COUNTER=True, TN25_MODE="counter")


class FakeServer:
    """Answers the counter's pull calls from the real pull API through the test client."""

    def __init__(self, client, token, limit=3, fail_after=None, reverse=False):
        self.client, self.token, self.limit = client, token, limit
        self.fail_after, self.reverse, self.calls = fail_after, reverse, 0

    def pull(self, cursor):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise SyncError("Could not reach the server: timed out")
        with override_settings(IS_COUNTER=False, TN25_MODE="server"):
            body = self.client.get(
                "/api/sync/pull",
                {"cursor": cursor, "limit": self.limit},
                HTTP_AUTHORIZATION=f"Device {self.token}",
            ).json()
        if self.reverse:  # children before parents: foreign keys are checked at commit
            body["records"] = list(reversed(body["records"]))
        return body


@pytest.fixture
def menu(business):
    food = Category.objects.create(business=business, name="Tiffin")
    dosa = MenuItem.objects.create(business=business, category=food, name="Dosa", price=5000)
    Variant.objects.create(business=business, item=dosa, name="Ghee", code="7", price=9000)
    MenuItem.objects.create(business=business, category=food, name="Idli", code="1", price=3000)
    area = Area.objects.create(business=business, name="AC hall")
    Table.objects.create(business=business, area=area, name="T1")
    return business


@pytest.fixture
def server_token(client, menu):
    make_pairing(menu)
    return pair(client).json()["token"]


def wipe_master_data():
    """Turn this database into an empty counter (the server rows are already serialised)."""
    for model in (
        Variant, MenuItem, Category, Table, Area, DeviceToken, Pairing, Staff,
        Counter, Outlet, SyncClock, Business,
    ):  # fmt: skip
        model.objects.all().delete()


def paired_config(business_id, counter_id=None):
    config = CounterConfig.load()
    config.server_url = "https://raspian.local"
    config.device_token = "test-token"
    config.business_id = business_id
    config.counter_id = counter_id or uuid.uuid4()
    config.save()
    return config


def snapshot():
    return {
        "businesses": list(Business.objects.values_list("name", flat=True)),
        "staff": sorted(Staff.objects.values_list("name", flat=True)),
        "items": sorted(MenuItem.objects.values_list("name", "price")),
        "variants": list(Variant.objects.values_list("name", "code", "price")),
        "tables": list(Table.objects.values_list("name", flat=True)),
    }


@pytest.mark.parametrize("reverse", [False, True])
def test_first_pull_rebuilds_master_data_on_an_empty_counter(client, server_token, menu, reverse):
    server = FakeServer(client, server_token, limit=3, reverse=reverse)
    business_id = menu.pk
    expected = snapshot()
    # Collect every page now, then empty the database as a new counter would be.
    pages = []
    cursor = 0
    while True:
        page = server.pull(cursor)
        pages.append(page)
        cursor = page["cursor"]
        if not page["more"]:
            break
    assert len(pages) > 1, "the test should cover several pages"
    wipe_master_data()
    replay = mock.Mock()
    replay.pull.side_effect = pages
    with counter_mode:
        config = paired_config(business_id)
        applied = counter_sync.pull(config, replay)
    config.refresh_from_db()
    assert applied == sum(len(p["records"]) for p in pages)
    assert config.first_pull_done
    assert config.cursor == pages[-1]["cursor"]
    assert config.offline_since is None and config.last_error == ""
    assert snapshot() == expected


def test_failed_pull_keeps_the_counter_copy_and_records_offline(client, server_token, menu):
    business_id = menu.pk
    server = FakeServer(client, server_token, limit=2, fail_after=1)
    with counter_mode:
        config = paired_config(business_id)
        before = config.cursor
        with pytest.raises(SyncError):
            counter_sync.pull(config, server)
    config.refresh_from_db()
    assert config.cursor == before
    assert not config.first_pull_done
    assert config.offline_since is not None
    assert "timed out" in config.last_error
    assert not config.sync_requested


def test_later_pull_brings_only_changes(client, server_token, menu):
    server = FakeServer(client, server_token, limit=100)
    with counter_mode:
        config = paired_config(menu.pk)
        counter_sync.pull(config, server)
    cursor = config.cursor
    idli = MenuItem.objects.get(name="Idli")
    idli.price = 3500
    idli.save()  # server mode: takes a new version
    with counter_mode:
        applied = counter_sync.pull(config, server)
    assert applied == 1
    assert config.cursor > cursor
    assert MenuItem.objects.get(name="Idli").price == 3500


def test_complete_pairing_stores_token_and_clock_drift():
    business_id, counter_id = uuid.uuid4(), uuid.uuid4()
    server_time = (timezone.now() + timedelta(minutes=10)).isoformat()
    result = {
        "token": "tok",
        "business_id": str(business_id),
        "counter_id": str(counter_id),
        "counter_name": "Counter 1",
        "server_time": server_time,
    }
    with counter_mode, mock.patch.object(ServerClient, "pair", return_value=result):
        config = counter_sync.complete_pairing("https://raspian.local/", "", "", "ABCD-EFGH")
    assert config.server_url == "https://raspian.local"
    assert config.business_id == business_id and config.counter_id == counter_id
    assert config.is_paired and not config.first_pull_done
    assert config.clock_drift_seconds is not None
    assert 590 <= config.clock_drift_seconds <= 600
    assert config.clock_state == "warn"


def test_pull_needs_pairing():
    with counter_mode, pytest.raises(SyncError):
        counter_sync.pull(CounterConfig.load(), mock.Mock())


@pytest.mark.parametrize(
    ("drift", "state", "can_bill"),
    [(0, "ok", True), (-299, "ok", True), (301, "warn", True), (-3601, "block", False)],
)
def test_clock_state(drift, state, can_bill):
    config = paired_config(uuid.uuid4())
    config.first_pull_done = True
    config.clock_drift_seconds = drift
    assert config.clock_state == state
    assert config.can_bill is can_bill


def test_clock_limits_are_settings():
    config = paired_config(uuid.uuid4())
    config.first_pull_done = True
    config.clock_drift_seconds = 400
    config.clock_warn_seconds = 600
    assert config.clock_state == "ok"


def test_due():
    now = timezone.now()
    config = CounterConfig.load()
    assert not config.due(now), "an unpaired counter never pulls"
    config = paired_config(uuid.uuid4())
    assert config.due(now), "first pull is due at once"
    config.last_attempt_at = now - timedelta(seconds=30)
    assert not config.due(now)
    config.sync_requested = True
    assert config.due(now)
    config.sync_requested = False
    config.last_attempt_at = now - timedelta(seconds=61)
    assert config.due(now)


def test_worker_tick_pulls_when_due_and_survives_errors():
    paired_config(uuid.uuid4())
    with counter_mode, mock.patch.object(counter_worker, "pull") as fake_pull:
        fake_pull.side_effect = SyncError("down")
        assert counter_worker.tick() is True
        fake_pull.reset_mock(side_effect=True)
        config = CounterConfig.load()
        config.last_attempt_at = timezone.now()
        config.save()
        assert counter_worker.tick() is False
        fake_pull.assert_not_called()


def test_worker_refuses_server_mode():
    with pytest.raises(CommandError):
        call_command("counter_worker", "--once")


def test_worker_once_in_counter_mode():
    with counter_mode, mock.patch.object(counter_worker, "tick") as fake_tick:
        call_command("counter_worker", "--once")
    fake_tick.assert_called_once()


def test_join():
    assert join("https://a.local/", "/api/sync/pull", {"cursor": 5}) == (
        "https://a.local/api/sync/pull?cursor=5"
    )


def test_unreadable_certificate_is_a_sync_error():
    with pytest.raises(SyncError, match="certificate"):
        ServerClient("https://raspian.local", PEM)


def _answer(body: bytes) -> mock.MagicMock:
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = body
    return response


def test_client_does_not_follow_redirects():
    from tn25.counter import client as client_module

    assert client_module._NoRedirect().redirect_request() is None  # type: ignore[func-returns-value]
    moved = urllib.error.HTTPError("https://raspian.local", 302, "Found", Message(), None)
    with (
        mock.patch.object(client_module, "_open", side_effect=moved),
        pytest.raises(SyncError, match="somewhere else") as raised,
    ):
        ServerClient("https://raspian.local", token="t").pull(0)
    assert raised.value.status == 302


@pytest.mark.parametrize("body", [b"[1, 2]", b"not json", b'"text"'])
def test_client_rejects_answers_that_are_not_objects(body):
    from tn25.counter import client as client_module

    with (
        mock.patch.object(client_module, "_open", return_value=_answer(body)),
        pytest.raises(SyncError),
    ):
        ServerClient("https://raspian.local", token="t").pull(0)


@pytest.mark.parametrize("pem", [None, 5, "hello"])
def test_fetch_ca_rejects_something_that_is_not_a_certificate(pem):
    from tn25.counter import client as client_module

    body = json.dumps({"pem": pem}).encode()
    with (
        mock.patch.object(client_module, "_open", return_value=_answer(body)),
        pytest.raises(SyncError, match="understand"),
    ):
        client_module.fetch_ca("https://raspian.local")


@pytest.mark.parametrize(
    "page",
    [
        {"cursor": 1, "more": False, "server_time": "x"},
        {"records": [{"model": "nope"}], "cursor": 1, "more": False, "server_time": "x"},
        {"records": [], "cursor": "abc", "more": False, "server_time": "x"},
    ],
)
def test_malformed_page_is_a_sync_error_and_changes_nothing(page, business):
    replay = mock.Mock()
    replay.pull.return_value = page
    with counter_mode:
        config = paired_config(business.pk)
        with pytest.raises(SyncError, match="understand"):
            counter_sync.pull(config, replay)
    config.refresh_from_db()
    assert config.cursor == 0 and not config.first_pull_done
    assert "understand" in config.last_error


def test_client_refuses_plain_http():
    with pytest.raises(SyncError, match="https"):
        ServerClient("http://raspian.local").pull(0)


# --- screens -------------------------------------------------------------------------


def test_counter_pages_hidden_in_server_mode(client):
    assert client.get("/counter/").status_code == 404
    assert client.get("/counter/pair/").status_code == 404


def test_root_redirects_by_mode(client):
    assert client.get("/")["Location"] == "/owner/"
    with counter_mode:
        assert client.get("/")["Location"] == "/counter/"


def test_home_sends_an_unpaired_counter_to_pairing(client):
    with counter_mode:
        response = client.get("/counter/")
    assert response.status_code == 302
    assert response["Location"] == "/counter/pair/"


def test_pairing_screen_flow(client):
    business_id, counter_id = uuid.uuid4(), uuid.uuid4()

    def fake_complete(url, pem, fingerprint, code):
        config = paired_config(business_id, counter_id)
        assert (url, pem, code) == ("https://raspian.local", PEM, "ABCD-EFGH")
        return config

    def fake_pull(config):
        config.first_pull_done = True
        config.save()
        return 0

    with (
        counter_mode,
        mock.patch.object(counter_views, "fetch_ca", return_value={"pem": PEM}),
        mock.patch.object(counter_views, "complete_pairing", side_effect=fake_complete),
        mock.patch.object(counter_views, "pull", side_effect=fake_pull),
    ):
        page = client.get("/counter/pair/")
        assert page.status_code == 200
        response = client.post("/counter/pair/", {"server_url": "raspian.local"})
        assert response.status_code == 302
        page = client.get("/counter/pair/")
        fingerprint = client.session["pairing"]["fingerprint"]
        assert fingerprint in page.content.decode()
        # The cashier must confirm the fingerprint before the code is sent.
        refused = client.post("/counter/pair/", {"code": "ABCD-EFGH"})
        assert refused.status_code == 200
        assert not CounterConfig.load().is_paired
        done = client.post("/counter/pair/", {"code": "ABCD-EFGH", "fingerprint_ok": "on"})
        assert done.status_code == 302 and done["Location"] == "/counter/"
        assert "pairing" not in client.session


def test_pairing_screen_shows_server_errors(client):
    with (
        counter_mode,
        mock.patch.object(counter_views, "fetch_ca", side_effect=SyncError("Could not reach")),
    ):
        response = client.post("/counter/pair/", {"server_url": "https://nowhere.local"})
    assert response.status_code == 200
    assert "Could not reach" in response.content.decode()


def test_pairing_restart(client):
    with counter_mode, mock.patch.object(counter_views, "fetch_ca", return_value=None):
        client.post("/counter/pair/", {"server_url": "https://example.com"})
        assert client.session["pairing"]["fingerprint"] == ""
        client.post("/counter/pair/", {"restart": "1"})
        assert "pairing" not in client.session


def test_unfinished_first_pull_is_retried(client):
    paired_config(uuid.uuid4())
    with (
        counter_mode,
        mock.patch.object(counter_views, "pull", side_effect=SyncError("timed out")),
    ):
        response = client.get("/counter/pair/")
    assert response.status_code == 200
    assert "timed out" in response.content.decode()


def test_home_shows_pulled_menu(client, server_token, menu):
    with counter_mode:
        config = paired_config(menu.pk, Counter.objects.get().pk)
        counter_sync.pull(config, FakeServer(client, server_token, limit=100))
        response = client.get("/counter/")
    body = response.content.decode()
    assert response.status_code == 200
    assert "Dosa · Ghee" in body
    assert "Idli" in body


def test_status_and_sync_now(client):
    paired_config(uuid.uuid4())
    with counter_mode:
        assert client.get("/counter/status/").status_code == 200
        assert client.get("/counter/sync-now/").status_code == 405
        response = client.post("/counter/sync-now/")
    assert response.status_code == 200
    assert CounterConfig.load().sync_requested


def test_worker_sees_an_up_to_date_database():
    assert counter_worker.migrations_pending() is False


def test_repeated_pages_do_not_duplicate_rows(client, server_token, menu):
    page = FakeServer(client, server_token, limit=100).pull(0)
    expected = snapshot()
    wipe_master_data()
    replay = mock.Mock()
    replay.pull.side_effect = [page | {"more": True}, page]  # the same page arrives twice
    with counter_mode:
        counter_sync.pull(paired_config(menu.pk), replay)
    assert snapshot() == expected
