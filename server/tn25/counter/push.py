"""Counter side of push: send the outbox to the server (FR-012, plan topic 4).

The worker sends a batch a few seconds after a bill is saved. Entries leave the outbox only
when the server confirms them, so a lost answer just means the same entries are sent again
and the server reports them as duplicates. Failures back off: 5 s, 10 s, 20 s, ... up to the
configured cap (5 minutes by default).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Protocol

from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.counter.client import SyncError
from tn25.counter.models import CounterConfig, OutboxEntry
from tn25.counter.sync import client_for

FIRST_BACKOFF_SECONDS = 5
DONE = {"accepted", "duplicate", "stale"}
KNOWN = DONE | {"rejected", "refused"}


class Pusher(Protocol):
    def push(self, entries: list[dict[str, Any]]) -> dict[str, Any]: ...


def unsent() -> Any:
    return OutboxEntry.objects.filter(rejected_at__isnull=True).order_by("seq")


def push_due(config: CounterConfig, now: datetime, requested: bool = False) -> bool:
    """Something waits, it is a few seconds old (or "Sync now" was pressed), no back-off."""
    if not config.is_paired:
        return False
    oldest = unsent().first()
    if oldest is None:
        return False
    if requested:
        return True
    if config.next_push_at is not None and now < config.next_push_at:
        return False
    waited: timedelta = now - oldest.created_at
    return waited >= timedelta(seconds=config.push_delay_seconds)


def backoff(config: CounterConfig) -> timedelta:
    seconds = FIRST_BACKOFF_SECONDS * 2 ** max(config.push_failures - 1, 0)
    return timedelta(seconds=min(seconds, config.push_backoff_max_seconds))


def push(config: CounterConfig | None = None, client: Pusher | None = None) -> int:
    """Send one batch. Returns how many entries left the outbox."""
    config = config or CounterConfig.load()
    if not config.is_paired:
        raise SyncError(_("This counter is not paired yet."))
    batch = list(unsent()[: config.push_batch_size])
    if not batch:
        return 0
    client = client or client_for(config)
    now = timezone.now()
    try:
        answer = client.push([entry.as_payload() for entry in batch])
        results = answer["results"]
        if not isinstance(results, list) or len(results) != len(batch):
            raise TypeError("one result per entry expected")
        by_id = {str(result["id"]): result for result in results}
        if set(by_id) != {str(entry.entry_id) for entry in batch}:
            raise ValueError("result ids do not match the batch")
        if any(result.get("status") not in KNOWN for result in results):
            raise ValueError("unknown result status")
    except SyncError as exc:
        _failed(config, now, str(exc))
        raise
    except (KeyError, TypeError, ValueError) as exc:
        message = _("The server sent data the counter does not understand.")
        _failed(config, now, message)
        raise SyncError(message) from exc
    done: list[int] = []
    refused = False
    for entry in batch:
        result = by_id[str(entry.entry_id)]
        status = result["status"]
        if status in DONE:
            done.append(entry.seq)
        elif status == "rejected":
            entry.rejected_at = now
            entry.error = str(result.get("detail", ""))[:500]
            entry.save(update_fields=["rejected_at", "error"])
        elif status == "refused":
            refused = True
    OutboxEntry.objects.filter(seq__in=done).delete()
    if refused:
        _failed(config, now, _("This counter was unpaired on the server. Call the owner."))
        return len(done)
    config.push_failures = 0
    config.next_push_at = None
    config.last_sync_at = now
    config.offline_since = None
    config.last_error = ""
    config.save(
        update_fields=[
            "push_failures", "next_push_at", "last_sync_at", "offline_since", "last_error",
        ]
    )  # fmt: skip
    return len(done)


def _failed(config: CounterConfig, now: datetime, message: str) -> None:
    config.push_failures += 1
    config.next_push_at = now + backoff(config)
    config.last_error = message
    if config.offline_since is None:
        config.offline_since = now
    config.save(update_fields=["push_failures", "next_push_at", "last_error", "offline_since"])
