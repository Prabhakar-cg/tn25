"""Counter-only state: pairing details and sync status (US2)."""

from __future__ import annotations

from datetime import datetime

from django.db import models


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
    sync_requested = models.BooleanField(default=False)

    # Cashier PIN entry: 5 wrong tries lock it for 5 minutes (plan "Security").
    pin_failures = models.PositiveSmallIntegerField(default=0)
    pin_locked_until = models.DateTimeField(null=True, blank=True)
    paper_width_mm = models.PositiveSmallIntegerField(
        default=80, choices=[(80, "80 mm"), (58, "58 mm")]
    )

    pull_interval_seconds = models.PositiveIntegerField(default=60)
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

    @property
    def clock_state(self) -> str:
        """``ok``, ``warn`` or ``block`` (spec US2 scenario 5)."""
        drift = abs(self.clock_drift_seconds or 0)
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

    def due(self, now: datetime) -> bool:
        if not self.is_paired:
            return False
        if self.sync_requested or self.last_attempt_at is None:
            return True
        return (now - self.last_attempt_at).total_seconds() >= self.pull_interval_seconds
