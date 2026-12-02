"""Writing counter-made rows to the outbox (FR-012). Called from ``Pushed.save``."""

from __future__ import annotations

from django.db import models

from tn25.counter.models import OutboxEntry
from tn25.sync.records import PUSHED_MODELS, to_push_fields


def enqueue(obj: models.Model) -> OutboxEntry:
    """Queue a copy of ``obj`` as it is now. Must run in the transaction that saved it."""
    label = obj._meta.label
    if label not in PUSHED_MODELS:
        raise ValueError(f"not a pushed model: {label}")
    return OutboxEntry.objects.create(model=label, object_id=obj.pk, fields=to_push_fields(obj))
