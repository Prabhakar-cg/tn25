"""Seating areas and tables (FR-006). General and Parcel need no setup."""

from __future__ import annotations

from django.db import models
from django.utils.translation import gettext_lazy as _

from tn25.core.models import ServerOwned


class Area(ServerOwned):
    name = models.CharField(_("area"), max_length=60, help_text=_("For example AC hall or Outside"))
    position = models.PositiveIntegerField(_("display order"), default=0)

    class Meta:
        ordering = ["position", "name"]

    def __str__(self) -> str:
        return self.name


class Table(ServerOwned):
    area = models.ForeignKey(
        Area, on_delete=models.PROTECT, related_name="tables", verbose_name=_("area")
    )
    name = models.CharField(_("table"), max_length=20, help_text=_("For example T1"))
    position = models.PositiveIntegerField(_("display order"), default=0)

    class Meta:
        ordering = ["area__position", "position", "name"]

    def __str__(self) -> str:
        return self.name
