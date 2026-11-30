"""Write audit events."""

from __future__ import annotations

from typing import Any

from django.db import models

from tn25.audit.models import AuditEvent


def record(
    business_id: Any,
    action: str,
    obj: models.Model | None = None,
    *,
    user: Any = None,
    staff: Any = None,
    counter: Any = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str = "",
) -> AuditEvent:
    return AuditEvent.objects.create(
        business_id=business_id,
        action=action,
        object_type=obj._meta.label if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        user=user if getattr(user, "is_authenticated", False) else None,
        staff=staff,
        counter=counter,
        before=before or {},
        after=after or {},
        reason=reason,
    )


def changes(old: dict[str, Any], new: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Only the fields that changed, as (before, after)."""
    keys = [key for key in new if old.get(key) != new[key]]
    return {key: old.get(key) for key in keys}, {key: new[key] for key in keys}
