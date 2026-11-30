"""Turn master-data rows into sync records and back (shared by server and counter)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Any

from django.apps import apps
from django.db import models

# Server-owned models pulled by counters, parents before children.
PULLED_MODELS = (
    "business.Business",
    "business.Outlet",
    "business.Counter",
    "business.Staff",
    "menu.Category",
    "menu.MenuItem",
    "menu.Variant",
    "seating.Area",
    "seating.Table",
)
# Fields that stay on the server.
EXCLUDED_FIELDS = {"business.Business": {"owner"}}


def pulled_models() -> list[type[models.Model]]:
    return [apps.get_model(label) for label in PULLED_MODELS]


def _fields(model: type[models.Model]) -> list[models.Field[Any, Any]]:
    excluded = EXCLUDED_FIELDS.get(model._meta.label, set())
    return [
        field
        for field in model._meta.concrete_fields
        if field.name not in excluded and not field.primary_key
    ]


def _encode(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return value


def to_record(obj: models.Model) -> dict[str, Any]:
    fields = {field.attname: _encode(getattr(obj, field.attname)) for field in _fields(type(obj))}
    return {
        "model": obj._meta.label,
        "id": str(obj.pk),
        "version": fields["version"],
        "fields": fields,
    }


def apply_record(record: dict[str, Any]) -> None:
    """Insert or update one row exactly as the server sent it (server wins for master data)."""
    label = record["model"]
    if label not in PULLED_MODELS:
        raise ValueError(f"not a pulled model: {label}")
    model = apps.get_model(label)
    known = {field.attname: field for field in _fields(model)}
    values = {
        name: known[name].to_python(value)
        for name, value in record["fields"].items()
        if name in known
    }
    pk = model._meta.pk.to_python(record["id"])
    model._default_manager.update_or_create(pk=pk, defaults=values)
