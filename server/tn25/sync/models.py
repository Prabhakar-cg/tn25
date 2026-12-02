"""Server side of counter sync: version clock, pairing codes and device tokens (US2)."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from tn25.core.models import BusinessOwned

PAIRING_LIFETIME = timedelta(minutes=15)
# No 0/O or 1/I, so a code read aloud or from a phone is typed correctly.
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def normalise_code(code: str) -> str:
    return code.strip().upper().replace("-", "").replace(" ", "")


class SyncClock(models.Model):
    """Last version number handed out for a business's master data."""

    business = models.OneToOneField(
        "business.Business", on_delete=models.CASCADE, primary_key=True, related_name="+"
    )
    value = models.BigIntegerField(default=0)

    def __str__(self) -> str:
        return f"{self.business_id}: {self.value}"


class Pairing(BusinessOwned):
    """A one-time code the owner creates on the dashboard and types on a new counter."""

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    code_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+"
    )

    def __str__(self) -> str:
        return f"pairing for {self.counter_id}"

    @classmethod
    def new_code(cls) -> str:
        raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
        return f"{raw[:4]}-{raw[4:]}"

    @property
    def is_usable(self) -> bool:
        return self.used_at is None and timezone.now() < self.expires_at


class DeviceToken(BusinessOwned):
    """The secret a paired counter sends with every sync call. Stored only as a hash."""

    counter = models.ForeignKey(
        "business.Counter", on_delete=models.PROTECT, related_name="device_tokens"
    )
    token_hash = models.CharField(max_length=64, unique=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"token for {self.counter_id}"

    @staticmethod
    def new_token() -> str:
        return secrets.token_urlsafe(32)

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None


class ReceivedEntry(BusinessOwned):
    """An outbox entry the server has accepted, so a resent copy is recognised (FR-012).

    ``id`` is the counter's entry id. ``seq`` is the counter's outbox order, used to ignore an
    older copy of a row that arrives after a newer one.
    """

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    seq = models.BigIntegerField()
    model = models.CharField(max_length=60)
    object_id = models.UUIDField()

    class Meta:
        indexes = [models.Index(fields=["counter", "model", "object_id"])]

    def __str__(self) -> str:
        return f"{self.model} {self.object_id} (#{self.seq})"
