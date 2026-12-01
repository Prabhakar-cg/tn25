"""Append-only audit trail (Constitution Principle III, FR-037)."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import models

from tn25.core.models import BusinessOwned, Pushed


class AuditEvent(Pushed, BusinessOwned):
    """Who did what, when, from which device, and why. Never changed or deleted.

    PostgreSQL also refuses UPDATE and DELETE on this table with a trigger (see
    ``tn25.audit.apps``), so even a mistaken query cannot rewrite history.
    """

    action = models.CharField(max_length=40, db_index=True)
    object_type = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    staff = models.ForeignKey(
        "business.Staff", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    counter = models.ForeignKey(
        "business.Counter", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["business", "created_at"])]

    def __str__(self) -> str:
        return f"{self.action} {self.object_type} {self.object_id}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise TypeError("audit events are append-only")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise TypeError("audit events are append-only")
