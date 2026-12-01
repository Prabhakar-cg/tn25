"""Server side of push: store counter-made rows exactly once (FR-012, spec US2 scenario 6).

Each entry is checked on its own: it must belong to the device's business and counter, and
every row it points to must belong to the same business. One bad entry is rejected without
stopping the rest of the batch; its children are then rejected too, because their parent is
missing.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import DatabaseError, OperationalError, models, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.sync.models import DeviceToken, ReceivedEntry
from tn25.sync.records import INSERT_ONLY, PUSHED_MODELS, pushed_fields

logger = logging.getLogger(__name__)

MAX_BATCH = 100
# How long after a revoke the server still takes entries the counter made before it.
REVOKED_GRACE = timedelta(days=int(getattr(settings, "TN25_REVOKED_PUSH_GRACE_DAYS", 30)))

ACCEPTED = "accepted"
DUPLICATE = "duplicate"  # already stored: the counter may drop it
STALE = "stale"  # a newer copy of the row is already stored: the counter may drop it
REJECTED = "rejected"  # can never be stored: the counter keeps it aside
REFUSED = "refused"  # made after this counter was unpaired: the counter keeps it


class RejectedError(Exception):
    """An entry the server will never store. ``reason`` is written for the counter's screen.

    Only ``reason`` is sent back, never the text of another exception, so database or
    library errors stay in the server log.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RetryLaterError(Exception):
    """The database failed for a passing reason (a lock timeout, a lost connection). The whole
    batch is answered "try again later", so the counter keeps every entry and backs off."""


@dataclass
class Batch:
    token: DeviceToken
    now: datetime = field(default_factory=timezone.now)
    stored: dict[str, set[Any]] = field(default_factory=dict)  # rows saved in this batch

    def result(self, entry: Any) -> dict[str, str]:
        entry_id = entry.get("id") if isinstance(entry, dict) else None
        try:
            status = self._apply(entry)
        except RejectedError as exc:
            return {"id": str(entry_id), "status": REJECTED, "detail": exc.reason}
        return {"id": str(entry_id), "status": status}

    def _apply(self, entry: Any) -> str:
        try:
            entry_id = uuid.UUID(str(entry["id"]))
            seq = int(entry["seq"])
            label = str(entry["model"])
            object_id = uuid.UUID(str(entry["object_id"]))
            created_at = datetime.fromisoformat(str(entry["created_at"]))
            if created_at.tzinfo is None:
                raise ValueError("created_at needs a time zone")
            raw = entry["fields"]
            if not isinstance(raw, dict):
                raise TypeError("fields must be an object")
        except (KeyError, TypeError, ValueError) as exc:
            raise RejectedError(_("The entry is not complete.")) from exc
        if label not in PUSHED_MODELS:
            raise RejectedError(_("%(model)s rows are not sent by counters.") % {"model": label})
        received = ReceivedEntry.objects.filter(pk=entry_id, business_id=self.token.business_id)
        if received.exists():
            # Checked before the revoke rule, so a resend of an entry already stored is
            # answered as delivered and leaves the counter's outbox.
            return DUPLICATE
        revoked_at = self.token.revoked_at
        if revoked_at is not None and (
            created_at >= revoked_at or self.now > revoked_at + REVOKED_GRACE
        ):
            # created_at comes from the counter, so a revoked counter is trusted for a limited
            # time only: long enough to deliver bills it made before the revoke.
            return REFUSED
        model = apps.get_model(label)
        values = self._values(model, raw)
        try:
            with transaction.atomic():
                status = self._store(model, label, object_id, seq, values)
                ReceivedEntry.objects.create(
                    id=entry_id,
                    business_id=self.token.business_id,
                    counter_id=self.token.counter_id,
                    seq=seq,
                    model=label,
                    object_id=object_id,
                )
        except DatabaseError as exc:
            # The database's message stays in the server log; the counter gets a plain reason.
            # entry_id is a parsed UUID and the label comes from the app registry; the error
            # text may echo pushed values, so line breaks are taken out before logging.
            error = str(exc).replace("\r", " ").replace("\n", " ")
            name = model._meta.label
            if isinstance(exc, OperationalError):
                logger.warning("Push entry %s (%s) to retry: %s", entry_id, name, error)
                raise RetryLaterError from exc
            if received.exists():
                return DUPLICATE  # the same entry, stored by a resend running at the same time
            logger.warning("Push entry %s (%s) not stored: %s", entry_id, name, error)
            raise RejectedError(_("The server could not store this entry.")) from exc
        if status == ACCEPTED:
            self.stored.setdefault(label, set()).add(object_id)
        return status

    def _values(self, model: type[models.Model], raw: dict[str, Any]) -> dict[str, Any]:
        known = pushed_fields(model)
        values: dict[str, Any] = {}
        for name, value in raw.items():
            if name not in known:
                continue  # a field from a newer counter: ignore it
            try:
                values[name] = known[name].to_python(value)
            except ValidationError as exc:
                raise RejectedError(_("%(field)s is not valid.") % {"field": name}) from exc
        if values.get("business_id") != self.token.business_id:
            raise RejectedError(_("The entry belongs to another business."))
        if "counter_id" in known and values.get("counter_id") != self.token.counter_id:
            raise RejectedError(_("The entry belongs to another counter."))
        for name, model_field in known.items():
            if isinstance(model_field, models.ForeignKey) and name != "business_id":
                self._check_parent(model_field, values.get(name))
        return values

    def _check_parent(self, model_field: models.ForeignKey[Any, Any], value: Any) -> None:
        if value is None:
            return
        target = model_field.related_model
        assert isinstance(target, type)
        label = target._meta.label
        if label == "business.Business":
            ok = value == self.token.business_id
        elif any(f.name == "business" for f in target._meta.concrete_fields):
            ok = value in self.stored.get(label, set()) or (
                target._default_manager.filter(
                    pk=value, business_id=self.token.business_id
                ).exists()
            )
        else:
            ok = False  # for example an owner login: counters never point at one
        if not ok:
            raise RejectedError(
                _("%(field)s points to a row this server does not have.")
                % {"field": model_field.name}
            )

    def _store(
        self,
        model: type[models.Model],
        label: str,
        object_id: uuid.UUID,
        seq: int,
        values: dict[str, Any],
    ) -> str:
        rows = model._default_manager.filter(pk=object_id, business_id=self.token.business_id)
        # Lock the row first, so a push of a newer copy running at the same time waits here
        # and then sees this one's receipt, instead of both passing the "newer" check.
        exists = bool(list(rows.select_for_update().values_list("pk", flat=True)))
        if exists and label in INSERT_ONLY:
            return DUPLICATE
        if exists:
            newer = ReceivedEntry.objects.filter(
                counter_id=self.token.counter_id, model=label, object_id=object_id, seq__gt=seq
            ).exists()
            if newer:
                return STALE
            rows.update(**(values | {"updated_at": self.now}))
            return ACCEPTED
        row = model(pk=object_id, received_at=self.now, **values)
        row.save(force_insert=True)
        return ACCEPTED
