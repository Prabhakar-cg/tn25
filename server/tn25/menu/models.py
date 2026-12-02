"""Menu: categories, items and variants (spec US1, FR-003, FR-004, clarification on sizes)."""

from __future__ import annotations

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from tn25.core.models import ServerOwned

DEFAULT_GST_RATE_BP = 500  # 5%, restaurant service
DEFAULT_HSN_SAC = "996331"  # restaurant service
GST_RATE_CHOICES_BP = (0, 500, 1200, 1800)  # offered defaults; any rate can be typed


class Category(ServerOwned):
    name = models.CharField(_("category"), max_length=60)
    position = models.PositiveIntegerField(_("display order"), default=0)

    class Meta:
        ordering = ["position", "name"]
        verbose_name_plural = _("categories")

    def __str__(self) -> str:
        return self.name


class MenuItem(ServerOwned):
    """A dish or product. Prices are integer paise (Principle II).

    When an item has variants (Half, Full), each variant is its own counter button with its own
    price and packing charge; the item's own price is then not used.
    """

    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="items", verbose_name=_("category")
    )
    name = models.CharField(_("item name"), max_length=80)
    short_name = models.CharField(
        _("short name for bills"),
        max_length=32,
        blank=True,
        help_text=_("Leave empty to use the name"),
    )
    code = models.CharField(
        _("item code"),
        max_length=8,
        blank=True,
        help_text=_("Optional number or letters the cashier can type, for example 12"),
    )
    price = models.BigIntegerField(_("price (paise)"), default=0, validators=[MinValueValidator(0)])
    price_includes_gst = models.BooleanField(_("price includes GST"), default=False)
    gst_rate_bp = models.PositiveIntegerField(
        _("GST rate (basis points)"),
        default=DEFAULT_GST_RATE_BP,
        validators=[MaxValueValidator(10_000)],
    )
    hsn_sac = models.CharField(_("HSN/SAC code"), max_length=8, default=DEFAULT_HSN_SAC)
    packing_charge = models.BigIntegerField(
        _("parcel packing charge (paise)"), default=0, validators=[MinValueValidator(0)]
    )
    position = models.PositiveIntegerField(_("display order"), default=0)

    class Meta:
        ordering = ["category__position", "position", "name"]

    def __str__(self) -> str:
        return self.name

    @property
    def bill_name(self) -> str:
        return self.short_name or self.name


class Variant(ServerOwned):
    """A size or portion of an item, for example Half or Full. Shares the item's GST rate."""

    item = models.ForeignKey(
        MenuItem, on_delete=models.PROTECT, related_name="variants", verbose_name=_("menu item")
    )
    name = models.CharField(_("variant"), max_length=32, help_text=_("For example Half or Full"))
    code = models.CharField(_("item code"), max_length=8, blank=True)
    price = models.BigIntegerField(_("price (paise)"), validators=[MinValueValidator(0)])
    packing_charge = models.BigIntegerField(
        _("parcel packing charge (paise)"), default=0, validators=[MinValueValidator(0)]
    )
    position = models.PositiveIntegerField(_("display order"), default=0)

    class Meta:
        ordering = ["position", "name"]

    def __str__(self) -> str:
        return f"{self.item.name} · {self.name}"
