"""Shifts, orders, bills and payments: created at the counter, pushed to the server (US3, US6).

Everything here is counter-owned (plan "Data ownership"): the row is made on the counter with a
UUIDv7 key and the device's time, and the server stores it as received. Bills copy the names,
prices and tax rates they were issued with, so later menu changes never alter them (FR-009).
Issued bills, their lines and payments are never changed or deleted (Principle III).
"""

from __future__ import annotations

from typing import Any

from django.db import models
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from django.utils.translation import gettext_lazy as _

from tn25.billing import calc
from tn25.core.models import BusinessOwned, Pushed


class Immutable(models.Model):
    """Rows that may be inserted once and never updated or deleted."""

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise TypeError(f"{type(self).__name__} rows are never changed after they are made")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise TypeError(f"{type(self).__name__} rows are never deleted")


class BillType(models.TextChoices):
    GENERAL = calc.GENERAL, _("General")
    PARCEL = calc.PARCEL, _("Parcel")
    TABLE = calc.TABLE, _("Table")


class Shift(Pushed, BusinessOwned):
    """A cashier's time at the counter, from opening cash to the cash count (FR-027, FR-028)."""

    class Status(models.TextChoices):
        OPEN = "open", _("Open")
        CLOSED = "closed", _("Closed")

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    business_day = models.DateField(_("business day"))
    opened_by = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    opening_cash = models.BigIntegerField(_("opening cash (paise)"))
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        "business.Staff", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["counter"],
                condition=models.Q(status="open"),
                name="shift_one_open_per_counter",
            ),
            models.CheckConstraint(
                condition=models.Q(opening_cash__gte=0), name="shift_opening_cash_not_negative"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.business_day} {self.get_status_display()}"


class Order(Pushed, BusinessOwned):
    """An open ticket before it becomes a bill. Lines keep the price at the time they were added."""

    class Status(models.TextChoices):
        OPEN = "open", _("Open")
        BILLED = "billed", _("Bill printed")  # issued, waiting for cash (table bills)
        PAID = "paid", _("Paid")
        DISCARDED = "discarded", _("Discarded")
        CANCELLED = "cancelled", _("Bill cancelled")  # its paid bill was cancelled (M4)

    class DiscountKind(models.TextChoices):
        NONE = "", _("No discount")
        PERCENT = "percent", _("Percent")
        FLAT = "flat", _("Amount")

    # A table is taken while its order is still ordering or its bill waits for cash.
    TAKEN = (Status.OPEN, Status.BILLED)

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    bill_type = models.CharField(max_length=10, choices=BillType, default=BillType.GENERAL)
    table = models.ForeignKey(
        "seating.Table", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    created_by = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    # A discount on the whole bill, approved with the owner PIN (US5 scenario 3). Percent is
    # in basis points (1000 = 10%), flat in paise. It is applied before tax when the bill is
    # issued, so it always fits the order's lines at that moment.
    discount_kind = models.CharField(max_length=10, choices=DiscountKind, blank=True, default="")
    discount_value = models.PositiveBigIntegerField(default=0)
    discount_by = models.ForeignKey(
        "business.Staff", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    discount_reason = models.CharField(max_length=200, blank=True)

    def __str__(self) -> str:
        return f"{self.get_bill_type_display()} {self.get_status_display()}"

    @property
    def discount(self) -> calc.Discount | None:
        if self.discount_kind == self.DiscountKind.PERCENT and self.discount_value:
            return calc.Discount(percent_bp=self.discount_value)
        if self.discount_kind == self.DiscountKind.FLAT and self.discount_value:
            return calc.Discount(flat=self.discount_value)
        return None


class OrderLine(Pushed, BusinessOwned):
    """One item on an order. Lines keep the price at the time they were added.

    A line is pushed once it matters outside the counter: when it is sent to the kitchen,
    removed after sending, or billed (T301). Edits before that stay on the counter, and a
    line that was never sent may simply be deleted. A sent line is never deleted: removing
    it lowers its quantity or marks it removed, and a CANCELLED kitchen ticket records it.
    """

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey("menu.MenuItem", on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey(
        "menu.Variant", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    name = models.CharField(max_length=120)
    unit_price = models.BigIntegerField()
    price_includes_gst = models.BooleanField(default=False)
    gst_rate_bp = models.PositiveIntegerField()
    hsn_sac = models.CharField(max_length=8, blank=True)
    packing_charge = models.BigIntegerField(default=0)
    quantity = models.PositiveIntegerField(default=1)
    note = models.CharField(_("kitchen note"), max_length=120, blank=True)
    position = models.PositiveIntegerField(default=0)
    ticket = models.ForeignKey(
        "billing.KitchenTicket",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="sent_lines",
        help_text="The kitchen round this line was sent in; empty until sent.",
    )
    removed = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gte=1), name="orderline_qty_min_1")
        ]

    def __str__(self) -> str:
        return f"{self.quantity} x {self.name}"

    @property
    def sent(self) -> bool:
        return self.ticket_id is not None

    def push_now(self) -> bool:
        return self.ticket_id is not None or self.removed

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        if self.ticket_id is not None:
            raise TypeError("A line sent to the kitchen is never deleted; remove it instead")
        return super().delete(*args, **kwargs)

    def as_input(self) -> calc.LineInput:
        return calc.LineInput(
            name=self.name,
            unit_price=self.unit_price,
            quantity=self.quantity,
            gst_rate_bp=self.gst_rate_bp,
            price_includes_gst=self.price_includes_gst,
            packing_charge=self.packing_charge,
            hsn_sac=self.hsn_sac,
        )


class KitchenTicket(Pushed, Immutable, BusinessOwned):
    """One Send to kitchen (a round of new lines) or a cancellation of sent lines (FR-023).

    The ticket keeps its own copy of what was printed, so the kitchen history of an order
    survives moves, removals and menu changes.
    """

    class Kind(models.TextChoices):
        ROUND = "round", _("Kitchen round")
        CANCEL = "cancel", _("Cancelled")

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="tickets")
    kind = models.CharField(max_length=10, choices=Kind, default=Kind.ROUND)
    round = models.PositiveIntegerField(null=True, blank=True)
    bill_type = models.CharField(max_length=10, choices=BillType)
    table_name = models.CharField(max_length=40, blank=True)
    token = models.PositiveIntegerField(null=True, blank=True)
    staff = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(
        "business.Staff", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.round or ''}".strip()


class KitchenTicketLine(Pushed, Immutable, BusinessOwned):
    ticket = models.ForeignKey(KitchenTicket, on_delete=models.PROTECT, related_name="lines")
    order_line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="+")
    position = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField()
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["position"]

    def __str__(self) -> str:
        return f"{self.quantity} x {self.name}"


class NumberSeries(BusinessOwned):
    """Last number used per counter, kind and financial year (plan "Bill numbering")."""

    class Kind(models.TextChoices):
        BILL = "bill", _("Bill")
        CREDIT_NOTE = "credit", _("Credit note")

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=10, choices=Kind)
    financial_year = models.PositiveIntegerField()
    last = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["counter", "kind", "financial_year"], name="numberseries_unique"
            )
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.financial_year}: {self.last}"


class Bill(Pushed, Immutable, BusinessOwned):
    """An issued bill: a GST tax invoice. Its own copy of every name, price and tax amount."""

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="bills")
    # Usually one bill per order. A printed table bill that is cancelled sends its order back
    # to ordering, and the next bill for that table is a second bill on the same order.
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="bills")
    cashier = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    number = models.CharField(_("bill number"), max_length=16)
    financial_year = models.PositiveIntegerField()
    sequence = models.PositiveIntegerField()
    bill_type = models.CharField(max_length=10, choices=BillType)
    table_name = models.CharField(max_length=40, blank=True)
    token = models.PositiveIntegerField(null=True, blank=True)
    business_day = models.DateField()
    composition = models.BooleanField(default=False)
    discount = models.BigIntegerField(default=0, help_text="Taken off before tax, in paise.")
    taxable = models.BigIntegerField()
    cgst = models.BigIntegerField()
    sgst = models.BigIntegerField()
    total = models.BigIntegerField()

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["business", "number"], name="bill_number_unique"),
            models.UniqueConstraint(
                fields=["counter", "financial_year", "sequence"], name="bill_sequence_unique"
            ),
        ]
        indexes = [
            models.Index(fields=["business", "business_day"]),
            models.Index(fields=["counter", "business_day"]),
        ]

    def __str__(self) -> str:
        return self.number

    @property
    def paid(self) -> bool:
        return bool(self.payments.all())  # uses prefetched payments when a list has them

    @property
    def cancelled(self) -> bool:
        return hasattr(self, "cancellation")


class BillLine(Pushed, Immutable, BusinessOwned):
    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveIntegerField()
    item = models.ForeignKey(
        "menu.MenuItem", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    variant = models.ForeignKey(
        "menu.Variant", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    name = models.CharField(max_length=120)
    is_packing = models.BooleanField(default=False)
    quantity = models.PositiveIntegerField()
    unit_price = models.BigIntegerField()
    gst_rate_bp = models.PositiveIntegerField()
    hsn_sac = models.CharField(max_length=8, blank=True)
    discount = models.BigIntegerField(default=0, help_text="This line's share, before tax.")
    taxable = models.BigIntegerField()
    cgst = models.BigIntegerField()
    sgst = models.BigIntegerField()
    total = models.BigIntegerField()
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["bill", "position"], name="billline_position_unique")
        ]

    def __str__(self) -> str:
        return f"{self.quantity} x {self.name}"


class Payment(Pushed, Immutable, BusinessOwned):
    """Cash paid for a bill (more methods in phase 2). ``received`` and ``change`` are optional."""

    class Method(models.TextChoices):
        CASH = "cash", _("Cash")

    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="payments")
    method = models.CharField(max_length=10, choices=Method, default=Method.CASH)
    amount = models.BigIntegerField()
    received = models.BigIntegerField(null=True, blank=True)
    change = models.BigIntegerField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.method} {self.amount}"


class BillCancel(Pushed, Immutable, BusinessOwned):
    """A bill cancelled with the owner PIN (US5 scenario 1). The bill keeps its number.

    ``refund`` is the cash given back from the drawer: the bill's payment, or nothing for a
    table bill that was printed but not yet paid.
    """

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    bill = models.OneToOneField(Bill, on_delete=models.PROTECT, related_name="cancellation")
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="cancels")
    staff = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=200)
    refund = models.BigIntegerField(default=0)

    def __str__(self) -> str:
        return f"{self.bill_id} cancelled"


class CreditNote(Pushed, Immutable, BusinessOwned):
    """A refund against a bill of a closed shift (US5 scenario 4, FR-025).

    It has its own number series per counter and financial year (``ACN/26-27/0001``) and
    copies the credited lines and their amounts. The refund is paid in cash from ``shift``.
    """

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="credit_notes")
    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="credit_notes")
    number = models.CharField(_("credit note number"), max_length=18)
    financial_year = models.PositiveIntegerField()
    sequence = models.PositiveIntegerField()
    business_day = models.DateField()
    staff = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=200)
    taxable = models.BigIntegerField()
    cgst = models.BigIntegerField()
    sgst = models.BigIntegerField()
    total = models.BigIntegerField()

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["business", "number"], name="creditnote_number_unique"),
            models.UniqueConstraint(
                fields=["counter", "financial_year", "sequence"],
                name="creditnote_sequence_unique",
            ),
        ]

    def __str__(self) -> str:
        return self.number


class CreditNoteLine(Pushed, Immutable, BusinessOwned):
    credit_note = models.ForeignKey(CreditNote, on_delete=models.PROTECT, related_name="lines")
    bill_line = models.ForeignKey(BillLine, on_delete=models.PROTECT, related_name="credits")
    position = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField()
    unit_price = models.BigIntegerField()
    gst_rate_bp = models.PositiveIntegerField()
    hsn_sac = models.CharField(max_length=8, blank=True)
    taxable = models.BigIntegerField()
    cgst = models.BigIntegerField()
    sgst = models.BigIntegerField()
    total = models.BigIntegerField()

    class Meta:
        ordering = ["position"]

    def __str__(self) -> str:
        return f"{self.quantity} x {self.name}"


class CashOut(Pushed, Immutable, BusinessOwned):
    """Cash taken from the drawer during a shift, for example to pay a supplier (US6 sc. 6)."""

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="cash_outs")
    staff = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    amount = models.BigIntegerField()
    reason = models.CharField(max_length=200)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="cashout_amount_positive")
        ]

    def __str__(self) -> str:
        return f"{self.amount} {self.reason}"


class CashCount(Pushed, Immutable, BusinessOwned):
    """The note-wise count that closed a shift (US6 scenarios 2 and 3, FR-028).

    ``notes`` maps each note in rupees ("500") to how many were counted; ``coins`` is the coin
    total in paise. ``expected`` is what the drawer should hold, worked out when it closed.
    """

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    shift = models.OneToOneField(Shift, on_delete=models.PROTECT, related_name="count")
    staff = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    notes = models.JSONField(default=dict)
    coins = models.BigIntegerField(default=0)
    counted = models.BigIntegerField()
    expected = models.BigIntegerField()
    difference = models.BigIntegerField(help_text="Counted minus expected: below 0 is short.")
    reason = models.CharField(max_length=200, blank=True)

    def __str__(self) -> str:
        return f"{self.shift_id}: {self.counted}"


class DayEvent(Pushed, Immutable, BusinessOwned):
    """Close day, pause or resume at the counter, each with the owner PIN (FR-013b, FR-013c)."""

    class Kind(models.TextChoices):
        CLOSE = "close", _("Day closed")
        PAUSE = "pause", _("Paused")
        RESUME = "resume", _("Resumed")

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=10, choices=Kind)
    business_day = models.DateField()
    staff = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.business_day} {self.kind}"


class SoldOutSwitch(Pushed, Immutable, BusinessOwned):
    """One press of the sold-out switch at the counter (FR-013). The latest press wins.

    ``today`` is sold out until the next business day; ``held`` stays off until switched back;
    ``on`` makes the item available again. Each press is kept, so the switches are their own
    audit trail and sync to the server like bills.
    """

    class State(models.TextChoices):
        TODAY = "today", _("Sold out today")
        HELD = "held", _("Off until switched back")
        ON = "on", _("Available")

    counter = models.ForeignKey("business.Counter", on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey("menu.MenuItem", on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey(
        "menu.Variant", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    state = models.CharField(max_length=10, choices=State)
    business_day = models.DateField()
    staff = models.ForeignKey("business.Staff", on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.item_id}/{self.variant_id}: {self.state}"


def sold_out_keys(business_id: Any, day: Any) -> set[tuple[Any, Any]]:
    """``(item_id, variant_id)`` pairs that are off on ``day`` (variant_id None for the item)."""
    # The database picks the latest switch per item and variant, so a dish switched on and
    # off many times still costs one row. A later "on" row hides an older "held" one.
    latest = (
        SoldOutSwitch.objects.filter(business_id=business_id)
        .annotate(
            newest=Window(
                RowNumber(),
                partition_by=[F("item_id"), F("variant_id")],
                order_by=[F("created_at").desc(), F("id").desc()],
            )
        )
        .filter(newest=1)
        .values_list("item_id", "variant_id", "state", "business_day")
    )
    return {
        (item_id, variant_id)
        for item_id, variant_id, state, switch_day in latest
        if state == SoldOutSwitch.State.HELD
        or (state == SoldOutSwitch.State.TODAY and switch_day == day)
    }
