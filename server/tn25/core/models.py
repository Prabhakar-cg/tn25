"""Base models shared by every app (Constitution Principles I, III and V)."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

from tn25.core.ids import uuid7


class BusinessOwned(models.Model):
    """A row that belongs to one business.

    The primary key is a UUIDv7 made where the row is created, so counters can create rows
    offline and the server accepts each exactly once. PostgreSQL row-level security on
    ``business_id`` keeps businesses apart (see ``tn25.core.rls``).
    """

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    business = models.ForeignKey(
        "business.Business", on_delete=models.PROTECT, related_name="+", editable=False
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Versioned(models.Model):
    """Master data edited on the dashboard and pulled by counters.

    Each save on the server takes the next number from the business's sync clock, so a counter
    can ask for "everything changed after N". Rows are hidden, never deleted (FR-009).
    """

    hidden = models.BooleanField(default=False)
    version = models.BigIntegerField(default=0, db_index=True, editable=False)

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        if settings.IS_COUNTER:
            # Counters store the server's version as received and never change master data.
            super().save(*args, **kwargs)
            return
        from tn25.sync.clock import next_version

        with transaction.atomic():
            self.version = next_version(self.version_business_id())
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "version", "updated_at"}
            super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise TypeError(f"{type(self).__name__} rows are hidden, never deleted (FR-009)")

    def version_business_id(self) -> Any:
        return self.business_id  # type: ignore[attr-defined]


class ServerOwned(Versioned, BusinessOwned):
    """Business-owned master data synced to counters."""

    class Meta:
        abstract = True


class Pushed(models.Model):
    """A row made at the counter and pushed to the server through the outbox (FR-012).

    On the counter, saving the row also writes its outbox entry in the same transaction, so a
    power cut leaves both or neither. The server stamps ``received_at`` when the row arrives.
    """

    received_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not settings.IS_COUNTER:
            super().save(*args, **kwargs)
            return
        from tn25.counter.outbox import enqueue

        with transaction.atomic():
            super().save(*args, **kwargs)
            if self.push_now():
                enqueue(self)

    def push_now(self) -> bool:
        """Whether this save is queued for the server. Rows that wait (order lines) say no."""
        return True
