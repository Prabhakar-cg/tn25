"""Counter-only state: pairing details and sync status (US2)."""

from __future__ import annotations

import time
from datetime import datetime

from django.db import models
from django.utils import timezone

from tn25.core.ids import uuid7
from tn25.counter.boot import boot_id

UPTIME_NOTE_SECONDS = 60  # how often the worker saves the monotonic clock (T300)


class CounterConfig(models.Model):
    """One row (id 1) on each counter PC. Timings are settings, not constants (plan topic 4)."""

    server_url = models.URLField(blank=True)
    ca_pem = models.TextField(
        blank=True, help_text="Server CA pinned at pairing; empty = public CA"
    )
    ca_fingerprint = models.CharField(max_length=20, blank=True)
    device_token = models.CharField(max_length=100, blank=True)
    business_id = models.UUIDField(null=True, blank=True)
    counter_id = models.UUIDField(null=True, blank=True)
    paired_at = models.DateTimeField(null=True, blank=True)

    cursor = models.BigIntegerField(default=0)
    first_pull_done = models.BooleanField(default=False)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    offline_since = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    clock_drift_seconds = models.IntegerField(null=True, blank=True)
    # When the drift was measured, by this PC's wall clock and its monotonic clock, so a clock
    # moved while offline shows at once (T200).
    clock_checked_at = models.DateTimeField(null=True, blank=True)
    clock_checked_mono = models.FloatField(null=True, blank=True)
    # This PC's monotonic clock as the worker last saw it, so a restart shows even when the new
    # uptime is already higher than the reading taken with the drift (T300).
    clock_seen_mono = models.FloatField(null=True, blank=True)
    # The operating system's id for the boot the drift was measured in (tn25.counter.boot).
    clock_boot_id = models.CharField(max_length=80, blank=True, default="")
    # One pull at a time (T202): set while a pull runs.
    pulling_since = models.DateTimeField(null=True, blank=True)
    sync_requested = models.BooleanField(default=False)

    # Cashier PIN entry: 5 wrong tries lock it for 5 minutes (plan "Security").
    pin_failures = models.PositiveSmallIntegerField(default=0)
    pin_locked_until = models.DateTimeField(null=True, blank=True)
    paper_width_mm = models.PositiveSmallIntegerField(
        default=80, choices=[(80, "80 mm"), (58, "58 mm")]
    )

    pull_interval_seconds = models.PositiveIntegerField(default=60)
    # Push: a few seconds after a bill, batches of up to 100, back-off capped at 5 minutes.
    push_delay_seconds = models.PositiveIntegerField(default=3)
    push_batch_size = models.PositiveIntegerField(default=100)
    push_backoff_max_seconds = models.PositiveIntegerField(default=5 * 60)
    push_failures = models.PositiveIntegerField(default=0)
    next_push_at = models.DateTimeField(null=True, blank=True)
    # Safety copies while unsent records exist, and a nightly backup (FR-041).
    safety_copy_minutes = models.PositiveIntegerField(default=15)
    last_safety_copy_at = models.DateTimeField(null=True, blank=True)
    backup_hour = models.PositiveSmallIntegerField(default=3)
    backups_kept = models.PositiveSmallIntegerField(default=7)
    clock_warn_seconds = models.PositiveIntegerField(default=5 * 60)
    clock_block_seconds = models.PositiveIntegerField(default=60 * 60)

    def __str__(self) -> str:
        return f"counter config ({self.server_url or 'not paired'})"

    @classmethod
    def load(cls) -> CounterConfig:
        config, _ = cls.objects.get_or_create(pk=1)
        return config

    @property
    def is_paired(self) -> bool:
        return bool(self.device_token and self.business_id)

    def record_drift(self, server_time: datetime) -> None:
        now = timezone.now()
        self.clock_drift_seconds = round((server_time - now).total_seconds())
        self.clock_checked_at = now
        self.clock_checked_mono = self.clock_seen_mono = time.monotonic()
        self.clock_boot_id = boot_id()

    def _restarted(self, mono: float) -> bool:
        """True when this is a later boot than the one the drift was measured in.

        The system's boot id decides whenever this PC has one: a drift saved without an id
        (before ids were kept) counts as another boot, so it is used as measured and the check
        moves onto this boot. Only a system with no boot id at all falls back to the monotonic
        clock being behind an earlier reading.
        """
        current = boot_id()
        if current:
            return current != self.clock_boot_id
        readings = [r for r in (self.clock_checked_mono, self.clock_seen_mono) if r is not None]
        return any(mono < reading for reading in readings)

    def note_uptime(self) -> bool:
        """Called by the worker each round (T300). Returns True after a restart.

        A restart shows as a new system boot id, or, where the system gives none, as a
        monotonic clock below the last reading the worker noted (at least once a minute). The
        clock check is then moved onto this boot, keeping the drift measured at the last sync.
        """
        mono = time.monotonic()
        fields = ["clock_seen_mono"]
        restarted = self._restarted(mono)
        if restarted:
            if self.clock_checked_at is not None:
                self.clock_checked_at = timezone.now()
                self.clock_checked_mono = mono
                self.clock_boot_id = boot_id()
                fields += ["clock_checked_at", "clock_checked_mono", "clock_boot_id"]
        elif self.clock_seen_mono is not None and mono - self.clock_seen_mono < UPTIME_NOTE_SECONDS:
            return False
        self.clock_seen_mono = mono
        self.save(update_fields=fields)
        return restarted

    def current_drift(self) -> int:
        """The measured drift, corrected for any change of this PC's clock since (T200).

        The monotonic clock is not moved when someone changes the date and time, so the gap
        between how far it and the wall clock have moved is exactly the change. After a
        restart the monotonic clock starts again and the measured drift is used as it is
        until the worker moves the check onto the new boot (``note_uptime``).
        """
        drift = self.clock_drift_seconds or 0
        if self.clock_checked_at is None or self.clock_checked_mono is None:
            return drift
        mono = time.monotonic()
        if self._restarted(mono):
            return drift
        mono_gone = mono - self.clock_checked_mono
        wall_gone = (timezone.now() - self.clock_checked_at).total_seconds()
        return round(drift - (wall_gone - mono_gone))

    @property
    def clock_state(self) -> str:
        """``ok``, ``warn`` or ``block`` (spec US2 scenario 5)."""
        drift = abs(self.current_drift())
        if drift > self.clock_block_seconds:
            return "block"
        if drift > self.clock_warn_seconds:
            return "warn"
        return "ok"

    @property
    def clock_warn_minutes(self) -> int:
        return self.clock_warn_seconds // 60

    @property
    def clock_block_minutes(self) -> int:
        return self.clock_block_seconds // 60

    @property
    def can_bill(self) -> bool:
        """Billing needs a completed first pull and a clock that is not far off."""
        return self.is_paired and self.first_pull_done and self.clock_state != "block"

    @property
    def waiting(self) -> int:
        """Records not yet confirmed by the server, for the status bar."""
        return OutboxEntry.objects.filter(rejected_at__isnull=True).count()

    @property
    def waiting_bills(self) -> int:
        """Bills among the waiting records: what the cashier cares about."""
        return OutboxEntry.objects.filter(rejected_at__isnull=True, model="billing.Bill").count()

    @property
    def not_sendable(self) -> int:
        return OutboxEntry.objects.filter(rejected_at__isnull=False).count()

    def due(self, now: datetime) -> bool:
        if not self.is_paired:
            return False
        if self.sync_requested or self.last_attempt_at is None:
            return True
        return (now - self.last_attempt_at).total_seconds() >= self.pull_interval_seconds


class OutboxEntry(models.Model):
    """A copy of a counter-made row waiting to be sent to the server (FR-012).

    ``seq`` keeps the order rows were saved in, so parents always reach the server before
    their children. ``entry_id`` lets the server accept each entry exactly once. An entry
    leaves the outbox only when the server confirms it.
    """

    seq = models.BigAutoField(primary_key=True)
    entry_id = models.UUIDField(default=uuid7, unique=True, editable=False)
    model = models.CharField(max_length=60)
    object_id = models.UUIDField()
    fields = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now)
    rejected_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["seq"]

    def __str__(self) -> str:
        return f"{self.seq} {self.model} {self.object_id}"

    def as_payload(self) -> dict[str, object]:
        return {
            "id": str(self.entry_id),
            "seq": self.seq,
            "model": self.model,
            "object_id": str(self.object_id),
            "created_at": self.created_at.isoformat(),
            "fields": self.fields,
        }
