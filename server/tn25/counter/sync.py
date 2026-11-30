"""Counter side of sync: pairing and pulling master data (US2, plan topic 4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Protocol

from django.db import transaction
from django.utils import timezone

from tn25.counter.client import ServerClient, SyncError
from tn25.counter.models import CounterConfig
from tn25.sync.records import apply_record

MAX_PAGES_PER_RUN = 200


class Puller(Protocol):
    def pull(self, cursor: int) -> dict[str, Any]: ...


def client_for(config: CounterConfig) -> ServerClient:
    return ServerClient(config.server_url, config.ca_pem, config.device_token)


def _drift_seconds(server_time: str, now: datetime) -> int:
    return round((datetime.fromisoformat(server_time) - now).total_seconds())


def complete_pairing(server_url: str, ca_pem: str, ca_fingerprint: str, code: str) -> CounterConfig:
    """Send the pairing code over a link verified with the pinned CA and store the token."""
    client = ServerClient(server_url, ca_pem)
    result = client.pair(code)
    config = CounterConfig.load()
    config.server_url = server_url.rstrip("/")
    config.ca_pem = ca_pem
    config.ca_fingerprint = ca_fingerprint
    config.device_token = result["token"]
    config.business_id = uuid.UUID(result["business_id"])
    config.counter_id = uuid.UUID(result["counter_id"])
    config.paired_at = timezone.now()
    config.cursor = 0
    config.first_pull_done = False
    config.clock_drift_seconds = _drift_seconds(result["server_time"], timezone.now())
    config.save()
    return config


def pull(config: CounterConfig | None = None, client: Puller | None = None) -> int:
    """Fetch every master-data change since the last cursor. Returns the number of records.

    All pages of one run are applied in one transaction, so a half-finished run leaves the
    counter's copy exactly as it was, and rows may arrive in any order (SQLite checks foreign
    keys at commit).
    """
    config = config or CounterConfig.load()
    if not config.is_paired:
        raise SyncError("This counter is not paired yet.")
    client = client or client_for(config)
    now = timezone.now()
    config.last_attempt_at = now
    config.sync_requested = False
    applied = 0
    finished = False
    try:
        with transaction.atomic():
            cursor = config.cursor
            for _ in range(MAX_PAGES_PER_RUN):
                page = client.pull(cursor)
                for record in page["records"]:
                    apply_record(record)
                applied += len(page["records"])
                cursor = int(page["cursor"])
                server_time = page["server_time"]
                if not page["more"]:
                    finished = True
                    break
            config.cursor = cursor
    except SyncError as exc:
        config.last_error = str(exc)
        if config.offline_since is None:
            config.offline_since = now
        config.save()
        raise
    config.clock_drift_seconds = _drift_seconds(server_time, timezone.now())
    config.first_pull_done = config.first_pull_done or finished
    config.last_sync_at = timezone.now()
    config.offline_since = None
    config.last_error = ""
    config.save()
    return applied
