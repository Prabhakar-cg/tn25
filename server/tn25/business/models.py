"""Business, outlet, counter and staff (spec US1, FR-001, FR-002, FR-007)."""

from __future__ import annotations

from datetime import time
from typing import Any

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from tn25.core.ids import uuid7
from tn25.core.models import ServerOwned, Versioned


def default_bill_footer() -> str:
    """The footer a new business starts with, in the language in use when it is created."""
    return str(_("Thank you! Visit again."))


class Business(Versioned):
    """A hotel or shop. Every other business row belongs to one of these."""

    class GstScheme(models.TextChoices):
        REGULAR = "regular", _("Regular (GST on bills)")
        COMPOSITION = "composition", _("Composition (no GST on bills)")

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    # Server only: the owner's web login. Counters never receive it, so it can be empty there.
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="businesses",
        null=True,
        blank=True,
        editable=False,
    )
    name = models.CharField(_("business name"), max_length=120)
    address = models.TextField(_("address"))
    phone = models.CharField(_("phone"), max_length=20, blank=True)
    gstin = models.CharField(_("GSTIN"), max_length=15, blank=True)
    fssai = models.CharField(_("FSSAI licence number"), max_length=14, blank=True)
    gst_scheme = models.CharField(
        _("GST scheme"), max_length=12, choices=GstScheme, default=GstScheme.REGULAR
    )
    bill_header = models.TextField(_("bill header"), blank=True)
    bill_footer = models.TextField(_("bill footer"), blank=True, default=default_bill_footer)
    day_cutoff = models.TimeField(_("business day ends at"), default=time(4, 0))
    idle_lock_minutes = models.PositiveSmallIntegerField(
        _("lock the counter after idle minutes"),
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = _("businesses")
        constraints = [
            # One business per owner login; the owner pages assume it (US1).
            models.UniqueConstraint(
                fields=["owner"],
                condition=models.Q(owner__isnull=False),
                name="business_one_per_owner",
            )
        ]

    def __str__(self) -> str:
        return self.name

    def version_business_id(self) -> Any:
        return self.id


class Outlet(ServerOwned):
    """A location of the business. Phase 1 screens show one."""

    name = models.CharField(_("outlet name"), max_length=120)
    address = models.TextField(_("address"), blank=True)

    def __str__(self) -> str:
        return self.name


class Counter(ServerOwned):
    """A billing PC at an outlet, with its own bill number series (Principle II)."""

    outlet = models.ForeignKey(Outlet, on_delete=models.PROTECT, related_name="counters")
    name = models.CharField(_("counter name"), max_length=60)
    series = models.CharField(
        _("bill series"),
        max_length=3,
        default="A",
        help_text=_("1-3 capital letters or digits, starting with a letter. Example: A"),
    )

    class KitchenTickets(models.TextChoices):
        PRINT = "print", _("Print kitchen tickets")
        NONE = "none", _("No kitchen tickets")

    # Settings of this counter, not the whole business, so branches can differ.
    kitchen_tickets = models.CharField(
        _("kitchen tickets"),
        max_length=10,
        choices=KitchenTickets,
        default=KitchenTickets.NONE,
        help_text=_("Kitchen screens come later. Until then: print, or none."),
    )
    tokens_enabled = models.BooleanField(
        _("token numbers on General and Parcel bills"),
        default=False,
        help_text=_("Starts at 1 each business day. Never replaces the bill number."),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["business", "series"], name="counter_series_unique")
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def prints_kitchen(self) -> bool:
        return self.kitchen_tickets == self.KitchenTickets.PRINT


class Staff(ServerOwned):
    """Someone who uses the counter: the owner (approvals) or a cashier."""

    class Role(models.TextChoices):
        OWNER = "owner", _("Owner")
        CASHIER = "cashier", _("Cashier")

    name = models.CharField(_("name"), max_length=80)
    role = models.CharField(_("role"), max_length=10, choices=Role, default=Role.CASHIER)
    pin_hash = models.CharField(max_length=128, editable=False)

    class Meta:
        verbose_name_plural = "staff"

    def __str__(self) -> str:
        return self.name

    def set_pin(self, pin: str) -> None:
        from tn25.business.pins import make_pin_hash

        self.pin_hash = make_pin_hash(pin)

    def check_pin(self, pin: str) -> bool:
        from tn25.business.pins import check_pin

        return check_pin(pin, self.pin_hash)
