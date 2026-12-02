"""Counter side of sync: pairing and pulling master data (US2, plan topic 4)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Protocol

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.counter.client import ServerClient, SyncError
from tn25.counter.models import CounterConfig
from tn25.sync.records import apply_record

MAX_PAGES_PER_RUN = 200


class Puller(Protocol):
    def pull(self, cursor: int) -> dict[str, Any]: ...


def client_for(config: CounterConfig) -> ServerClient:
    return ServerClient(config.server_url, config.ca_pem, config.device_token)


def complete_pairing(server_url: str, ca_pem: str, ca_fingerprint: str, code: str) -> CounterConfig:
    """Send the pairing code over a link verified with the pinned CA and store the token."""
    client = ServerClient(server_url, ca_pem)
    result = client.pair(code)
    try:
        token = str(result["token"])
        business_id = uuid.UUID(result["business_id"])
        counter_id = uuid.UUID(result["counter_id"])
        server_time = str(result["server_time"])
        datetime.fromisoformat(server_time)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise SyncError(_("The server sent data the counter does not understand.")) from exc
    config = CounterConfig.load()
    config.server_url = server_url.rstrip("/")
    config.ca_pem = ca_pem
    config.ca_fingerprint = ca_fingerprint
    config.device_token = token
    config.business_id = business_id
    config.counter_id = counter_id
    config.paired_at = timezone.now()
    config.cursor = 0
    config.first_pull_done = False
    config.record_drift(datetime.fromisoformat(server_time))
    config.save()
    return config


STALE_PULL = timedelta(minutes=10)  # a pull still "running" after this was cut off


def pull(config: CounterConfig | None = None, client: Puller | None = None) -> int:
    """Fetch master-data changes, one pull at a time on this counter (T202).

    The worker and the pairing screen run in different processes; a flag on the config row
    claimed with one UPDATE lets only one of them pull. A flag left by a pull that was cut off
    (power cut) is ignored after ten minutes.
    """
    config = config or CounterConfig.load()
    if not config.is_paired:
        raise SyncError(_("This counter is not paired yet."))
    now = timezone.now()
    claimed = (
        CounterConfig.objects.filter(pk=config.pk)
        .filter(Q(pulling_since__isnull=True) | Q(pulling_since__lt=now - STALE_PULL))
        .update(pulling_since=now)
    )
    if not claimed:
        raise SyncError(_("A sync is already running. Try again in a moment."))
    try:
        return _pull(config, client)
    finally:
        # Release only our own claim: if this pull ran past STALE_PULL and another pull took
        # over, its claim (a different time) stays.
        CounterConfig.objects.filter(pk=config.pk, pulling_since=now).update(pulling_since=None)


def _pull(config: CounterConfig, client: Puller | None = None) -> int:
    """Fetch every master-data change since the last cursor. Returns the number of records.

    All pages of one run are applied in one transaction, so a half-finished run leaves the
    counter's copy exactly as it was, and rows may arrive in any order (SQLite checks foreign
    keys at commit).
    """
    client = client or client_for(config)
    now = timezone.now()
    config.last_attempt_at = now
    if config.sync_requested:
        # Cleared now, so a "Sync now" pressed during this pull asks for another one.
        CounterConfig.objects.filter(pk=config.pk).update(sync_requested=False)
        config.sync_requested = False
    applied = 0
    finished = False
    try:
        with transaction.atomic():
            cursor = config.cursor
            for _page_number in range(MAX_PAGES_PER_RUN):
                page = client.pull(cursor)
                try:
                    for record in page["records"]:
                        apply_record(record)
                    applied += len(page["records"])
                    cursor = int(page["cursor"])
                    server_time = str(page["server_time"])
                    more = bool(page["more"])
                except (KeyError, TypeError, ValueError, LookupError, ValidationError) as exc:
                    raise SyncError(
                        _("The server sent data the counter does not understand.")
                    ) from exc
                if not more:
                    finished = True
                    break
            config.cursor = cursor
    except SyncError as exc:
        # Save only the failure fields, so a concurrent successful pull is not overwritten.
        config.last_error = str(exc)
        if config.offline_since is None:
            config.offline_since = now
        config.save(update_fields=["last_attempt_at", "last_error", "offline_since"])
        raise
    config.record_drift(datetime.fromisoformat(server_time))
    config.first_pull_done = config.first_pull_done or finished
    config.last_sync_at = timezone.now()
    config.offline_since = None
    config.last_error = ""
    # The cursor only moves forward, so a pull overtaken by a newer one (after its claim went
    # stale) cannot take the stored cursor back.
    CounterConfig.objects.filter(pk=config.pk, cursor__lt=config.cursor).update(
        cursor=config.cursor
    )
    # Only the fields a pull owns, so a PIN lockout or push result saved meanwhile is kept.
    config.save(
        update_fields=[
            "last_attempt_at", "clock_drift_seconds", "clock_checked_at",
            "clock_checked_mono", "clock_seen_mono", "clock_boot_id", "first_pull_done",
            "last_sync_at", "offline_since", "last_error",
        ]
    )  # fmt: skip
    return applied
