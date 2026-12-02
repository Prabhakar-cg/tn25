"""Push sync: counter outbox, server push API, worker push loop and backups (T230-T233)."""

import sqlite3
from contextlib import closing
from datetime import timedelta
from unittest import mock

import pytest
from django.db import connection
from django.db.models import QuerySet
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from hypothesis import HealthCheck, given
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st

from tn25.audit.models import AuditEvent
from tn25.billing.models import Bill, BillLine, Order, Payment, Shift, SoldOutSwitch
from tn25.business.models import Business, Counter, Outlet, Staff
from tn25.core.ids import uuid7
from tn25.counter import backup, push
from tn25.counter.client import SyncError
from tn25.counter.management.commands import counter_worker
from tn25.counter.models import CounterConfig, OutboxEntry
from tn25.menu.models import Category, MenuItem
from tn25.sync.models import DeviceToken, ReceivedEntry
from tn25.sync.records import to_push_fields

from .test_sync_api import make_pairing, pair

pytestmark = pytest.mark.django_db

counter_mode = override_settings(IS_COUNTER=True, TN25_MODE="counter")
NOW = timezone.now()


# --- helpers -------------------------------------------------------------------------


@pytest.fixture
def token(client, business):
    make_pairing(business)
    return pair(client).json()["token"]


def send(client, token, entries):
    return client.post(
        "/api/sync/push",
        {"entries": entries},
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Device {token}",
    )


_seq = iter(range(1, 1_000_000))


def entry(obj, seq=None, created_at=None, **changes):
    fields = to_push_fields(obj) | changes
    return {
        "id": str(uuid7()),
        "seq": seq or next(_seq),
        "model": obj._meta.label,
        "object_id": str(obj.pk),
        "created_at": (created_at or timezone.now()).isoformat(),
        "fields": fields,
    }


def statuses(response):
    assert response.status_code == 200, response.content
    return [result["status"] for result in response.json()["results"]]


@pytest.fixture
def rows(business):
    """A bill and its parents, made in memory as a counter would send them (not saved)."""
    counter = Counter.objects.get(business=business)
    cashier = Staff.objects.get(business=business)
    food = Category.objects.create(business=business, name="Tiffin")
    idli = MenuItem.objects.create(business=business, category=food, name="Idli", price=3000)
    day = timezone.localdate()
    shift = Shift(business=business, counter=counter, business_day=day, opened_by=cashier,
                  opening_cash=100000)  # fmt: skip
    order = Order(business=business, counter=counter, created_by=cashier, status="billed")
    bill = Bill(
        business=business, counter=counter, shift=shift, order=order, cashier=cashier,
        number="A/26-27/000001", financial_year=2026, sequence=1, bill_type="general",
        business_day=day, taxable=3000, cgst=75, sgst=75, total=3150,
    )  # fmt: skip
    line = BillLine(
        business=business, bill=bill, position=1, item=idli, name="Idli", quantity=1,
        unit_price=3000, gst_rate_bp=500, taxable=3000, cgst=75, sgst=75, total=3150,
    )  # fmt: skip
    payment = Payment(business=business, bill=bill, amount=3150)
    switch = SoldOutSwitch(business=business, counter=counter, item=idli, state="today",
                           business_day=day, staff=cashier)  # fmt: skip
    event = AuditEvent(business=business, action="shift.opened", staff=cashier, counter=counter)
    return [shift, order, bill, line, payment, switch, event]


# --- server: push API ----------------------------------------------------------------


def test_push_stores_a_bill_and_its_parents(client, token, rows):
    response = send(client, token, [entry(row) for row in rows])
    assert statuses(response) == ["accepted"] * len(rows)
    bill = Bill.objects.get()
    assert bill.total == 3150
    assert bill.received_at is not None
    assert BillLine.objects.get().bill == bill
    assert Payment.objects.count() == SoldOutSwitch.objects.count() == 1
    assert AuditEvent.objects.filter(action="shift.opened").exists()
    assert ReceivedEntry.objects.count() == len(rows)


def test_same_batch_twice_is_stored_once(client, token, rows):
    batch = [entry(row) for row in rows]
    statuses(send(client, token, batch))
    assert statuses(send(client, token, batch)) == ["duplicate"] * len(rows)
    assert Bill.objects.count() == 1


def test_a_bill_resent_under_a_new_entry_id_is_a_duplicate(client, token, rows):
    statuses(send(client, token, [entry(row) for row in rows]))
    assert statuses(send(client, token, [entry(rows[2])])) == ["duplicate"]


def test_older_copy_of_a_row_does_not_overwrite_a_newer_one(client, token, rows):
    shift, order = rows[0], rows[1]
    order.status = "open"
    statuses(send(client, token, [entry(shift), entry(order, seq=10, status="billed")]))
    assert statuses(send(client, token, [entry(order, seq=5, status="open")])) == ["stale"]
    assert Order.objects.get().status == "billed"
    response = send(client, token, [entry(order, seq=11, status="discarded")])
    assert statuses(response) == ["accepted"], response.json()
    assert Order.objects.get().status == "discarded"


def test_child_before_parent_is_rejected(client, token, rows):
    shift, order, bill = rows[:3]
    assert statuses(send(client, token, [entry(bill), entry(shift), entry(order)])) == [
        "rejected", "accepted", "accepted",
    ]  # fmt: skip
    assert not Bill.objects.exists()


def test_wrong_business_counter_and_foreign_rows_are_rejected(client, token, rows, business):
    other = Business.objects.create(name="Other", address="Trichy")
    outlet = Outlet.objects.create(business=other, name="Main")
    other_counter = Counter.objects.create(business=other, outlet=outlet, name="C", series="B")
    other_staff = Staff.objects.create(business=other, name="Mani", role="cashier")
    shift = rows[0]
    results = statuses(
        send(
            client,
            token,
            [
                entry(shift, business_id=str(other.pk)),
                entry(shift, counter_id=str(other_counter.pk)),
                entry(shift, opened_by_id=str(other_staff.pk)),
            ],
        )
    )
    assert results == ["rejected"] * 3
    assert not Shift.objects.exists()


def test_bad_entries_are_rejected_one_by_one(client, token, rows):
    good = entry(rows[0])
    results = statuses(
        send(
            client,
            token,
            [
                {"id": "x"},
                entry(rows[0]) | {"model": "business.Staff"},
                entry(rows[0], opening_cash="lots"),
                good,
            ],
        )
    )
    assert results == ["rejected", "rejected", "rejected", "accepted"]
    detail = send(client, token, [{"id": "x"}]).json()["results"][0]["detail"]
    assert "not complete" in detail


def test_audit_entries_cannot_name_an_owner_login(client, token, rows, owner_user):
    event = rows[-1]
    event.counter = None
    assert statuses(send(client, token, [entry(event, user_id=owner_user.pk)])) == ["rejected"]


def test_batch_limits_and_auth(client, token):
    assert send(client, token, "nope").status_code == 400
    assert send(client, token, [{}] * 101).status_code == 400
    assert send(client, "wrong", []).status_code == 401


def test_after_revoke_only_entries_made_before_it_are_accepted(client, token, rows):
    shift, order = rows[0], rows[1]
    before = entry(shift, created_at=timezone.now() - timedelta(minutes=1))
    DeviceToken.objects.update(revoked_at=timezone.now())
    after = entry(order, created_at=timezone.now() + timedelta(seconds=1))
    assert statuses(send(client, token, [before, after])) == ["accepted", "refused"]
    # The pull API stays closed to a revoked counter.
    assert client.get("/api/sync/pull", HTTP_AUTHORIZATION=f"Device {token}").status_code == 401


# --- counter: outbox -----------------------------------------------------------------


def test_counter_rows_queue_an_outbox_entry_in_the_same_save(business):
    counter = Counter.objects.get(business=business)
    staff = Staff.objects.get(business=business)
    with counter_mode:
        shift = Shift.objects.create(business=business, counter=counter, opened_by=staff,
                                     business_day=timezone.localdate(), opening_cash=0)  # fmt: skip
        shift.status = Shift.Status.CLOSED
        shift.save()
        assert CounterConfig.load().waiting == 2
    entries = list(OutboxEntry.objects.all())
    assert [e.fields["status"] for e in entries] == ["open", "closed"]
    assert entries[0].seq < entries[1].seq
    assert entries[0].as_payload()["object_id"] == str(shift.pk)


def test_server_saves_do_not_queue(business):
    counter = Counter.objects.get(business=business)
    staff = Staff.objects.get(business=business)
    Shift.objects.create(business=business, counter=counter, opened_by=staff,
                         business_day=timezone.localdate(), opening_cash=0)  # fmt: skip
    assert not OutboxEntry.objects.exists()


def test_outbox_rolls_back_with_its_row(business):
    counter = Counter.objects.get(business=business)
    staff = Staff.objects.get(business=business)
    with counter_mode, mock.patch("tn25.counter.outbox.OutboxEntry.objects.create") as create:
        create.side_effect = RuntimeError("disk full")
        with pytest.raises(RuntimeError):
            Shift.objects.create(business=business, counter=counter, opened_by=staff,
                                 business_day=timezone.localdate(), opening_cash=0)  # fmt: skip
    assert not Shift.objects.exists()


# --- counter: push loop --------------------------------------------------------------


class FakeServer:
    def __init__(self, answer=None, fail=None):
        self.calls, self.answer, self.fail = [], answer, fail

    def push(self, entries):
        self.calls.append(entries)
        if self.fail:
            raise self.fail
        if self.answer:
            return self.answer(entries)
        return {"results": [{"id": e["id"], "status": "accepted"} for e in entries]}


def queue(count, business):
    for _ in range(count):
        OutboxEntry.objects.create(model="billing.Shift", object_id=uuid7(),
                                   fields={"business_id": str(business.pk)})  # fmt: skip


@pytest.fixture
def config(business):
    config = CounterConfig.load()
    config.server_url = "https://raspian.local"
    config.device_token = "t"
    config.business_id = business.pk
    config.counter_id = Counter.objects.get(business=business).pk
    config.first_pull_done = True
    config.save()
    return config


def test_push_sends_in_order_in_batches_and_clears_confirmed(config, business):
    queue(5, business)
    config.push_batch_size = 2
    server = FakeServer()
    assert push.push(config, server) == 2
    assert push.push(config, server) == 2
    assert push.push(config, server) == 1
    assert push.push(config, server) == 0
    sent = [e["seq"] for call in server.calls for e in call]
    assert sent == sorted(sent)
    assert config.waiting == 0


def test_push_keeps_entries_when_the_answer_is_lost_and_resends(config, business):
    queue(2, business)
    with pytest.raises(SyncError):
        push.push(config, FakeServer(fail=SyncError("timed out")))
    assert config.waiting == 2
    assert config.push_failures == 1
    assert config.offline_since is not None
    twice = FakeServer(
        answer=lambda es: {"results": [{"id": e["id"], "status": "duplicate"} for e in es]}
    )
    assert push.push(config, twice) == 2
    assert config.waiting == 0
    assert config.push_failures == 0
    assert config.offline_since is None


def test_push_sets_rejected_aside_and_carries_on(config, business):
    queue(2, business)
    first = OutboxEntry.objects.order_by("seq")[0]

    def answer(entries):
        return {
            "results": [
                {"id": e["id"], "status": "rejected" if e["seq"] == first.seq else "accepted",
                 "detail": "bad"}
                for e in entries
            ]
        }  # fmt: skip

    push.push(config, FakeServer(answer=answer))
    assert config.waiting == 0
    assert config.not_sendable == 1
    assert OutboxEntry.objects.get().error == "bad"


def test_push_after_unpairing_keeps_refused_entries(config, business):
    queue(1, business)
    refused = FakeServer(
        answer=lambda es: {"results": [{"id": e["id"], "status": "refused"} for e in es]}
    )
    push.push(config, refused)
    assert config.waiting == 1
    assert "unpaired" in config.last_error


def test_push_rejects_a_garbled_answer(config, business):
    queue(1, business)
    with pytest.raises(SyncError):
        push.push(config, FakeServer(answer=lambda es: {"results": []}))
    assert config.waiting == 1


def _wrong_ids(es):
    return {"results": [{"id": str(uuid7()), "status": "accepted"} for _ in es]}


def _repeated_id(es):
    return {"results": [{"id": es[0]["id"], "status": "accepted"} for _ in es]}


def _no_status(es):
    return {"results": [{"id": e["id"]} for e in es]}


def _odd_status(es):
    return {"results": [{"id": e["id"], "status": "maybe"} for e in es]}


@pytest.mark.parametrize("answer", [_wrong_ids, _repeated_id, _no_status, _odd_status])
def test_an_answer_that_does_not_match_the_batch_is_a_failure(config, business, answer):
    queue(2, business)
    with pytest.raises(SyncError):
        push.push(config, FakeServer(answer=answer))
    config.refresh_from_db()
    assert config.waiting == 2
    assert config.push_failures == 1
    assert config.next_push_at is not None  # backs off instead of retrying every tick
    assert config.last_sync_at is None
    assert not OutboxEntry.objects.filter(rejected_at__isnull=False).exists()


def test_backoff_doubles_and_is_capped(config):
    seen = []
    for failures in range(1, 10):
        config.push_failures = failures
        seen.append(push.backoff(config).total_seconds())
    assert seen[:4] == [5, 10, 20, 40]
    assert max(seen) == 300


def test_push_due(config, business):
    assert not push.push_due(config, timezone.now())
    queue(1, business)
    now = timezone.now()
    assert not push.push_due(config, now)  # a few seconds first, so a whole bill goes at once
    assert push.push_due(config, now + timedelta(seconds=3))
    config.next_push_at = now + timedelta(minutes=1)
    assert not push.push_due(config, now + timedelta(seconds=3))
    assert push.push_due(config, now, requested=True)  # "Sync now" skips the wait


def test_push_needs_pairing(db):
    with pytest.raises(SyncError):
        push.push(CounterConfig.load(), FakeServer())


def test_worker_pushes_and_survives_failures(config, business):
    queue(1, business)
    OutboxEntry.objects.update(created_at=timezone.now() - timedelta(seconds=10))
    config.last_attempt_at = timezone.now()
    config.save()
    with counter_mode, mock.patch.object(counter_worker, "push") as fake_push:
        fake_push.side_effect = SyncError("down")
        ran = counter_worker.tick()
    assert ran["push"] and not ran["pull"]
    assert ran["safety_copy"]


def test_status_bar_shows_waiting_and_stuck(client, config, business):
    queue(3, business)
    OutboxEntry.objects.filter(pk=OutboxEntry.objects.order_by("seq")[0].pk).update(rejected_at=NOW)
    with counter_mode:
        body = client.get("/counter/status/").content.decode()
    assert "Records waiting: 2" in body
    assert "Bills waiting to send: 0" in body
    assert "1 record was refused by the server" in body


def test_sync_now_puts_refused_records_back_in_the_queue(client, config, business):
    """A server on older code refused records (M4 trial); after updating it, Sync now
    sends them again. Refused again, they are set aside again by the next push."""
    queue(2, business)
    first = OutboxEntry.objects.order_by("seq")[0]
    OutboxEntry.objects.filter(pk=first.pk).update(rejected_at=NOW, error="not sent by counters")
    with counter_mode:
        response = client.post("/counter/sync-now/")
    assert response.status_code == 200
    assert "refused" not in response.content.decode()
    first.refresh_from_db()
    assert first.rejected_at is None and first.error == ""
    assert OutboxEntry.objects.count() == 2


# --- counter: backups ----------------------------------------------------------------


@pytest.fixture
def database_file(tmp_path):
    path = tmp_path / "counter.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:  # close the file, and commit
        db.execute("create table bills (n integer)")
        db.execute("insert into bills values (1)")
    with mock.patch.object(backup, "database_path", return_value=path):
        yield path


def count_bills(path):
    # closing(): sqlite3's own "with" only commits, and an open file cannot be pruned on Windows.
    with closing(sqlite3.connect(path)) as db:
        return db.execute("select count(*) from bills").fetchone()[0]


def test_safety_copies_while_unsent_records_exist(config, database_file):
    now = timezone.now()
    assert not backup.safety_copy_due(config, now, unsent=False)
    assert backup.safety_copy_due(config, now, unsent=True)
    for minute in range(6):
        copied = backup.safety_copy(config, now + timedelta(minutes=15 * minute))
        assert count_bills(copied) == 1
    assert not backup.safety_copy_due(config, now + timedelta(minutes=80), unsent=True)
    assert backup.safety_copy_due(config, now + timedelta(minutes=90), unsent=True)
    assert len(list(backup.backup_dir().glob("safety-*.sqlite3"))) == backup.SAFETY_KEPT
    assert not list(backup.backup_dir().glob("*.part"))


def test_nightly_backup_once_a_day_keeps_seven(config, database_file):
    day = timezone.localtime(timezone.now()).replace(hour=2, minute=0)
    assert not backup.nightly_due(config, day)  # before 3 AM
    for offset in range(9):
        moment = day.replace(hour=3) + timedelta(days=offset)
        assert backup.nightly_due(config, moment)
        backup.nightly_backup(config, moment)
        assert not backup.nightly_due(config, moment + timedelta(hours=5))
    assert len(list(backup.backup_dir().glob("nightly-*.sqlite3"))) == 7


def test_no_copy_without_a_database_file(config):
    assert backup.copy_database(backup.backup_dir() / "x.sqlite3") is None


# --- owner pages ---------------------------------------------------------------------


def test_owner_sees_pushed_bills_and_detail(client, token, rows, owner_client):
    statuses(send(client, token, [entry(row) for row in rows]))
    bill = Bill.objects.get()
    body = owner_client.get("/owner/bills/").content.decode()
    assert bill.number in body
    assert "₹31.50" in body
    detail = owner_client.get(f"/owner/bills/{bill.pk}/").content.decode()
    assert "Idli" in detail
    assert "Received here" in detail
    earlier = owner_client.get("/owner/bills/", {"day": "2020-01-01"}).content.decode()
    assert bill.number not in earlier
    assert owner_client.get("/owner/bills/", {"day": "junk"}).status_code == 200


def test_owner_menu_shows_sold_out_from_the_counter(client, token, rows, owner_client):
    statuses(send(client, token, [entry(rows[0]), entry(rows[5])]))
    assert "sold out" in owner_client.get("/owner/menu/").content.decode()


def test_owner_cannot_open_another_business_bill(owner_client, business):
    assert owner_client.get(f"/owner/bills/{uuid7()}/").status_code == 404


def test_database_errors_are_logged_not_sent_to_the_counter(client, token, rows, caplog):
    from django.db import DatabaseError

    from tn25.sync import push as server_push

    with mock.patch.object(
        server_push.Batch, "_store", side_effect=DatabaseError('relation "secret" missing')
    ):
        response = send(client, token, [entry(rows[0])])
    result = response.json()["results"][0]
    assert result["status"] == "rejected"
    assert "secret" not in result["detail"]
    assert "secret" in caplog.text


def test_a_passing_database_failure_is_retried_not_rejected(client, token, rows):
    from django.db import OperationalError

    from tn25.sync import push as server_push

    batch = [entry(row) for row in rows]
    real_store = server_push.Batch._store
    calls = 0

    def fails_once(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 3:  # the bill, after its shift and order went in
            raise OperationalError("could not obtain lock")
        return real_store(self, *args, **kwargs)

    with mock.patch.object(server_push.Batch, "_store", fails_once):
        response = send(client, token, batch)
    assert response.status_code == 503
    assert "lock" not in response.content.decode()
    assert not Bill.objects.exists()  # nothing of the batch is kept
    assert not ReceivedEntry.objects.exists()
    # Storage is back: the counter sends the same batch again and it all goes in.
    assert statuses(send(client, token, batch)) == ["accepted"] * len(rows)
    assert Bill.objects.count() == 1


def test_a_passing_failure_leaves_the_counter_outbox_waiting(config, business):
    queue(2, business)
    busy = FakeServer(fail=SyncError("The server is busy.", status=503))
    with pytest.raises(SyncError):
        push.push(config, busy)
    config.refresh_from_db()
    assert config.waiting == 2
    assert not OutboxEntry.objects.filter(rejected_at__isnull=False).exists()
    assert config.next_push_at is not None
    assert push.push(config, FakeServer()) == 2
    assert config.waiting == 0


@pytest.mark.skipif(
    not connection.features.has_select_for_update, reason="row locks are PostgreSQL only"
)
def test_an_update_locks_the_row_before_checking_for_a_newer_copy(client, token, rows):
    shift = rows[0]
    assert statuses(send(client, token, [entry(shift, seq=1)])) == ["accepted"]
    with CaptureQueriesContext(connection) as queries:
        assert statuses(send(client, token, [entry(shift, seq=2)])) == ["accepted"]
    sql = [q["sql"] for q in queries.captured_queries]
    lock = next(i for i, q in enumerate(sql) if "FOR UPDATE" in q and "billing_shift" in q)
    newer = next(i for i, q in enumerate(sql) if "sync_receivedentry" in q and '"seq" >' in q)
    assert lock < newer


def test_a_created_at_without_time_zone_rejects_only_that_entry(client, token, rows):
    naive = entry(rows[0])
    naive["created_at"] = "2026-12-01T10:00:00"
    assert statuses(send(client, token, [naive, entry(rows[0])])) == ["rejected", "accepted"]


def test_a_revoked_counter_is_trusted_for_a_limited_time(client, token, rows):
    from tn25.sync import push as server_push

    revoked = timezone.now()
    DeviceToken.objects.update(revoked_at=revoked)
    before = revoked - timedelta(minutes=5)
    assert statuses(send(client, token, [entry(rows[0], created_at=before)])) == ["accepted"]
    # Long after the revoke, even an entry claiming an earlier date is refused.
    long_ago = timezone.now() - server_push.REVOKED_GRACE - timedelta(minutes=1)
    DeviceToken.objects.update(revoked_at=long_ago)
    early = long_ago - timedelta(minutes=5)
    assert statuses(send(client, token, [entry(rows[1], created_at=early)])) == ["refused"]


def test_a_revoked_counter_resending_a_delivered_entry_hears_duplicate(client, token, rows):
    from tn25.sync import push as server_push

    sent = entry(rows[0], created_at=timezone.now() - timedelta(minutes=5))
    assert statuses(send(client, token, [sent])) == ["accepted"]
    # The answer was lost; the counter is unpaired long after, then resends the same entry.
    DeviceToken.objects.update(revoked_at=timezone.now() - server_push.REVOKED_GRACE * 2)
    assert statuses(send(client, token, [sent])) == ["duplicate"]


def test_a_row_of_another_business_is_never_updated(client, token, rows, django_user_model):
    owner = django_user_model.objects.create_user(username="o2", email="o2@example.com")
    other = Business.objects.create(owner=owner, name="Other Hotel", address="Trichy")
    outlet = Outlet.objects.create(business=other, name="Main")
    counter = Counter.objects.create(business=other, outlet=outlet, name="C1", series="B")
    staff = Staff.objects.create(business=other, name="Ravi", role="cashier")
    theirs = Shift.objects.create(business=other, counter=counter, opened_by=staff,
                                  business_day=timezone.localdate(), opening_cash=500)  # fmt: skip
    ours = entry(rows[0])
    ours["object_id"] = str(theirs.pk)  # same id as their shift, our business in the fields
    assert statuses(send(client, token, [ours])) == ["rejected"]
    theirs.refresh_from_db()
    assert theirs.opening_cash == 500


def _race_receipt_check():
    """Make the first receipt lookup of each entry miss, as if another request sending the
    same entry committed it just after this one looked."""
    real_exists = QuerySet.exists
    seen: set[str] = set()

    def exists(qs):
        if qs.model is ReceivedEntry:
            key = str(qs.query)
            if key not in seen:
                seen.add(key)
                return False
        return real_exists(qs)

    return mock.patch.object(QuerySet, "exists", exists)


@hyp_settings(
    suppress_health_check=[HealthCheck.function_scoped_fixture], deadline=None, max_examples=10
)
@given(resends=st.integers(min_value=1, max_value=4))
def test_a_resend_racing_the_first_send_is_a_duplicate(client, token, rows, resends):
    """Property: however often an entry is resent while its first copy is being stored, the
    resends answer duplicate (not rejected) and the server keeps one receipt."""
    first = entry(rows[0])
    assert statuses(send(client, token, [first])) == ["accepted"]
    for _ in range(resends):
        with _race_receipt_check():
            assert statuses(send(client, token, [first])) == ["duplicate"]
    assert ReceivedEntry.objects.filter(pk=first["id"]).count() == 1


def test_another_database_error_during_a_race_is_still_rejected(client, token, rows):
    from django.db import DatabaseError

    from tn25.sync import push as server_push

    with (
        _race_receipt_check(),
        mock.patch.object(server_push.Batch, "_store", side_effect=DatabaseError("disk full")),
    ):
        assert statuses(send(client, token, [entry(rows[0])])) == ["rejected"]
