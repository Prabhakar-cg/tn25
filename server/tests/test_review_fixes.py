"""Points deferred from the M1 review (T200-T204)."""

import time
import uuid
from datetime import timedelta
from unittest import mock

import pytest
from django.conf import settings
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from hypothesis import HealthCheck, given
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st

from tn25.core import checks
from tn25.counter import sync as counter_sync
from tn25.counter.client import SyncError
from tn25.counter.models import CounterConfig
from tn25.dashboard import views as owner_views

pytestmark = pytest.mark.django_db


def paired():
    config = CounterConfig.load()
    config.server_url = "https://raspian.local"
    config.device_token = "t"
    config.business_id = config.counter_id = uuid.uuid4()
    config.save()
    return config


# T200: a clock moved while offline shows at once.


def test_clock_moved_forward_while_offline_is_seen_without_a_pull():
    config = CounterConfig.load()
    config.record_drift(timezone.now())
    assert config.clock_state == "ok"
    later = timezone.now() + timedelta(hours=2)  # someone moves the PC clock 2 hours on
    with mock.patch("tn25.counter.models.timezone.now", return_value=later):
        assert abs(config.current_drift() + 7200) <= 2
        assert config.clock_state == "block"


def test_time_passing_normally_keeps_the_drift():
    config = CounterConfig.load()
    config.record_drift(timezone.now() + timedelta(seconds=30))
    assert config.clock_checked_mono is not None
    assert config.clock_checked_at is not None
    config.clock_checked_mono -= 600  # ten minutes ago, by both clocks
    config.clock_checked_at -= timedelta(seconds=600)
    assert abs(config.current_drift() - 30) <= 1


@mock.patch("tn25.counter.models.boot_id", return_value="")  # a system with no boot id
def test_after_a_restart_the_measured_drift_is_used(_boot_id):
    config = CounterConfig.load()
    config.record_drift(timezone.now() + timedelta(seconds=400))
    config.clock_checked_mono = time.monotonic() + 10_000  # monotonic clock started again
    assert abs(config.current_drift() - 400) <= 1
    assert config.clock_state == "warn"


# T300: a restart is seen even when the new uptime is higher than the saved reading.


def _old_boot(config, drift=30):
    """Drift measured an hour into yesterday's boot; the worker last noted 14 hours of uptime."""
    config.clock_drift_seconds = drift
    config.clock_checked_at = timezone.now() - timedelta(hours=24)
    config.clock_checked_mono = 3_600.0
    config.clock_seen_mono = 14 * 3_600.0
    config.clock_boot_id = ""
    config.save()
    return config


@mock.patch("tn25.counter.models.boot_id", return_value="")  # no boot id here
def test_a_restart_with_a_longer_uptime_keeps_the_measured_drift(_boot_id):
    config = _old_boot(CounterConfig.load())
    # Restarted offline this morning; up 2 hours, more than the reading taken with the drift.
    with mock.patch("tn25.counter.models.time.monotonic", return_value=2 * 3_600.0):
        assert config.current_drift() == 30
        assert config.clock_state == "ok"
        assert config.note_uptime() is True
    config.refresh_from_db()
    assert config.clock_checked_mono == config.clock_seen_mono == 2 * 3_600.0
    assert abs((timezone.now() - config.clock_checked_at).total_seconds()) < 5
    # On the new boot a clock change is seen again.
    later = timezone.now() + timedelta(hours=2)
    with (
        mock.patch("tn25.counter.models.time.monotonic", return_value=2 * 3_600.0 + 60),
        mock.patch("tn25.counter.models.timezone.now", return_value=later),
    ):
        assert config.note_uptime() is False
        assert config.clock_state == "block"


@given(uptime=st.floats(min_value=0, max_value=14 * 3_600 - 1))
@hyp_settings(
    max_examples=50, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
def test_any_restart_before_the_last_noted_uptime_keeps_the_drift(uptime):
    config = _old_boot(CounterConfig.load(), drift=-45)
    with (
        mock.patch("tn25.counter.models.boot_id", return_value=""),  # a system with no boot id
        mock.patch("tn25.counter.models.time.monotonic", return_value=uptime),
    ):
        assert config.current_drift() == -45
        assert config.note_uptime() is True
        assert abs(config.current_drift() + 45) <= 1


@given(uptime=st.floats(min_value=0, max_value=10 * 24 * 3_600))
@hyp_settings(
    max_examples=50, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
def test_a_new_boot_id_is_a_restart_whatever_the_uptime(uptime):
    config = _old_boot(CounterConfig.load(), drift=20)
    config.clock_boot_id = "windows:41"
    config.save()
    # Even a worker that starts late, with an uptime above every saved reading.
    with (
        mock.patch("tn25.counter.models.boot_id", return_value="windows:42"),
        mock.patch("tn25.counter.models.time.monotonic", return_value=uptime),
    ):
        assert config.current_drift() == 20
        assert config.clock_state == "ok"
        assert config.note_uptime() is True
        assert abs(config.current_drift() - 20) <= 1
    config.refresh_from_db()
    assert config.clock_boot_id == "windows:42"


def test_the_same_boot_id_still_catches_a_clock_change():
    with mock.patch("tn25.counter.models.boot_id", return_value="windows:42"):
        config = CounterConfig.load()
        config.record_drift(timezone.now())
        assert config.clock_boot_id == "windows:42"
        later = timezone.now() + timedelta(hours=2)
        with mock.patch("tn25.counter.models.timezone.now", return_value=later):
            assert config.note_uptime() is False
            assert config.clock_state == "block"


@given(uptime=st.floats(min_value=0, max_value=10 * 24 * 3_600))
@hyp_settings(
    max_examples=50, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
def test_a_drift_saved_before_boot_ids_counts_as_another_boot(uptime):
    """After the update that adds boot ids, an older measurement is never compared across
    boots, whatever the uptime: the measured drift is used and the check moves to this boot."""
    config = _old_boot(CounterConfig.load(), drift=15)  # saved with no boot id
    with (
        mock.patch("tn25.counter.models.boot_id", return_value="windows:7"),
        mock.patch("tn25.counter.models.time.monotonic", return_value=uptime),
    ):
        assert config.current_drift() == 15
        assert config.note_uptime() is True
        assert abs(config.current_drift() - 15) <= 1
    config.refresh_from_db()
    assert config.clock_boot_id == "windows:7"


@pytest.fixture
def fresh_boot_id():
    from tn25.counter import boot

    boot.boot_id.cache_clear()
    yield boot
    boot.boot_id.cache_clear()


def test_boot_id_reads_the_linux_id(fresh_boot_id, tmp_path):
    boot = fresh_boot_id
    id_file = tmp_path / "boot_id"
    id_file.write_text("abc\n")
    with mock.patch.object(boot.sys, "platform", "linux"):
        with mock.patch.object(boot, "LINUX_FILE", id_file):
            assert boot.boot_id() == "linux:abc"
        boot.boot_id.cache_clear()
        with mock.patch.object(boot, "LINUX_FILE", tmp_path / "missing"):
            assert boot.boot_id() == ""


def test_boot_id_reads_the_windows_boot_counter(fresh_boot_id):
    boot = fresh_boot_id
    winreg = mock.MagicMock()
    winreg.QueryValueEx.return_value = (42, 4)
    with (
        mock.patch.object(boot.sys, "platform", "win32"),
        mock.patch.dict("sys.modules", {"winreg": winreg}),
    ):
        assert boot.boot_id() == "windows:42"
        winreg.OpenKey.assert_called_once_with(winreg.HKEY_LOCAL_MACHINE, boot.WINDOWS_KEY)
        boot.boot_id.cache_clear()
        winreg.OpenKey.side_effect = OSError("no such key")
        assert boot.boot_id() == ""


@mock.patch("tn25.counter.models.boot_id", return_value="")  # no boot id here
def test_the_worker_notes_uptime_once_a_minute(_boot_id):
    config = CounterConfig.load()
    with mock.patch("tn25.counter.models.time.monotonic", return_value=1_000.0):
        assert config.note_uptime() is False
    with mock.patch("tn25.counter.models.time.monotonic", return_value=1_030.0):
        config.note_uptime()
    config.refresh_from_db()
    assert config.clock_seen_mono == 1_000.0
    with mock.patch("tn25.counter.models.time.monotonic", return_value=1_061.0):
        config.note_uptime()
    config.refresh_from_db()
    assert config.clock_seen_mono == 1_061.0


# T202: one pull at a time.


def test_a_second_pull_is_refused_while_one_runs(db):
    config = paired()
    CounterConfig.objects.update(pulling_since=timezone.now())
    with pytest.raises(SyncError, match="already running"):
        counter_sync.pull(config, mock.Mock())


def test_a_pull_cut_off_long_ago_does_not_block(db):
    config = paired()
    CounterConfig.objects.update(pulling_since=timezone.now() - timedelta(minutes=11))
    client = mock.Mock()
    client.pull.return_value = {
        "records": [],
        "cursor": 0,
        "more": False,
        "server_time": timezone.now().isoformat(),
    }
    assert counter_sync.pull(config, client) == 0
    assert CounterConfig.load().pulling_since is None


def test_the_flag_is_cleared_when_a_pull_fails(db):
    config = paired()
    client = mock.Mock()
    client.pull.side_effect = SyncError("down")
    with pytest.raises(SyncError):
        counter_sync.pull(config, client)
    assert CounterConfig.load().pulling_since is None


@hyp_settings(suppress_health_check=[HealthCheck.function_scoped_fixture], deadline=None)
@given(takeover=st.one_of(st.none(), st.integers(min_value=1, max_value=24 * 60)))
def test_a_finished_pull_releases_only_its_own_claim(db, takeover):
    """A pull that ran long and lost its claim to a later pull leaves that pull's claim alone."""
    config = paired()
    CounterConfig.objects.update(pulling_since=None)
    later = None

    def slow_page(cursor):
        nonlocal later
        if takeover is not None:
            # Another pull (pairing screen or worker) took over the stale claim meanwhile.
            later = timezone.now() + timedelta(minutes=takeover)
            CounterConfig.objects.update(pulling_since=later)
        return {"records": [], "cursor": 0, "more": False,
                "server_time": timezone.now().isoformat()}  # fmt: skip

    client = mock.Mock()
    client.pull.side_effect = slow_page
    counter_sync.pull(config, client)
    assert CounterConfig.load().pulling_since == later


@hyp_settings(suppress_health_check=[HealthCheck.function_scoped_fixture], deadline=None)
@given(
    mine=st.integers(min_value=0, max_value=10**9), theirs=st.integers(min_value=0, max_value=10**9)
)
def test_the_stored_cursor_never_moves_back(db, mine, theirs):
    """A pull overtaken by a newer one keeps whichever cursor is further on."""
    config = paired()
    CounterConfig.objects.update(cursor=0, pulling_since=None)

    def overtaken(cursor):
        CounterConfig.objects.update(cursor=theirs)  # the newer pull saved its cursor first
        return {"records": [], "cursor": mine, "more": False,
                "server_time": timezone.now().isoformat()}  # fmt: skip

    client = mock.Mock()
    client.pull.side_effect = overtaken
    counter_sync.pull(config, client)
    assert CounterConfig.load().cursor == max(mine, theirs)


def test_sync_now_pressed_during_a_pull_is_kept(db):
    config = paired()
    config.sync_requested = True
    config.save()

    def press_again(cursor):
        CounterConfig.objects.update(sync_requested=True)
        return {"records": [], "cursor": 0, "more": False,
                "server_time": timezone.now().isoformat()}  # fmt: skip

    client = mock.Mock()
    client.pull.side_effect = press_again
    counter_sync.pull(config, client)
    assert CounterConfig.load().sync_requested


# T201: the business row is locked while item codes are checked and saved.


def test_item_save_locks_the_business(owner_client, business):
    from tn25.menu.models import Category

    category = Category.objects.create(business=business, name="Tiffin")
    with mock.patch.object(owner_views, "lock_business", wraps=owner_views.lock_business) as lock:
        response = owner_client.post(
            "/owner/menu/items/add/",
            {
                "category": category.pk, "name": "Idli", "code": "1", "price": "30",
                "gst_rate": "5", "hsn_sac": "996331",
                "variants-TOTAL_FORMS": "0", "variants-INITIAL_FORMS": "0",
            },
        )  # fmt: skip
    lock.assert_called_once()
    assert response.status_code in (200, 302)


# T203: throttles are shared and see the real client.


def test_server_cache_is_shared_between_workers():
    if settings.IS_COUNTER:
        pytest.skip("server setting")
    assert "FileBasedCache" in settings.CACHES["default"]["BACKEND"]
    assert settings.REST_FRAMEWORK["NUM_PROXIES"] == 1


def test_pairing_throttle_counts_each_client_behind_the_proxy(client):
    def attempt(ip):
        return client.post(
            "/api/sync/pair", {"code": "WRONG-CODE"}, content_type="application/json",
            HTTP_X_FORWARDED_FOR=ip, REMOTE_ADDR="127.0.0.1",
        )  # fmt: skip

    for _ in range(10):
        assert attempt("203.0.113.5").status_code == 400
    assert attempt("203.0.113.5").status_code == 429
    assert attempt("203.0.113.9").status_code == 400  # another client is not blocked


# T204: warn when the database role skips row-level security.


def test_rls_check_quiet_on_sqlite_and_counter():
    with override_settings(IS_COUNTER=True):
        assert checks.database_role_respects_rls() == []
    if connection.vendor != "postgresql":
        assert checks.database_role_respects_rls() == []


@pytest.mark.skipif(connection.vendor != "postgresql", reason="PostgreSQL only")
def test_rls_check_matches_the_role():
    with connection.cursor() as cursor:
        cursor.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
        privileged = cursor.fetchone()[0]
    found = checks.database_role_respects_rls()
    assert bool(found) == privileged
