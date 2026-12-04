"""Cash in the drawer, closing a shift, closing the day and pausing (US6, FR-013b/c; T413, T414).

Expected cash = opening cash, plus cash paid for this shift's bills, less cash given back for
bills cancelled in it, credit note refunds paid from it and cash taken out. A shift closes with a
note-wise count; a difference of ₹1 or more needs a reason. Its bills can then only be
credited, never cancelled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from django.db import transaction
from django.db.models import Count, Max, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.audit import log as audit
from tn25.billing.models import (
    Bill,
    BillCancel,
    BillLine,
    CashCount,
    CashOut,
    CreditNote,
    DayEvent,
    Order,
    Payment,
    Shift,
)
from tn25.business.models import Counter, Staff
from tn25.core.businessday import business_day

NOTES = (500, 200, 100, 50, 20, 10)  # rupee notes counted one by one (US6 scenario 2)
REASON_FROM = 100  # paise: a difference of ₹1 or more needs a reason (clarified 2026-11-29)
REASON_LIMIT = 200


class ShiftError(Exception):
    """The action cannot be done; the message is shown to the cashier."""


# Business day ----------------------------------------------------------------------------


def last_closed_day(counter: Counter) -> date | None:
    closed: date | None = DayEvent.objects.filter(
        counter=counter, kind=DayEvent.Kind.CLOSE
    ).aggregate(d=Max("business_day"))["d"]
    return closed


def counter_day(counter: Counter, moment: datetime, cutoff: time) -> date:
    """The business day a new shift on ``counter`` belongs to.

    Normally the day by the cutoff time; after the owner closes a day early, the next shift
    starts the following day even if the cutoff has not passed (FR-013b).
    """
    day = business_day(moment, cutoff)
    closed = last_closed_day(counter)
    if closed is not None and day <= closed:
        return closed + timedelta(days=1)
    return day


def stale(shift: Shift, moment: datetime, cutoff: time) -> bool:
    """Whether ``shift`` was left open past its business day (a forgotten close).

    Bills take their business day from their shift, so a shift opened on Monday and still open
    on Wednesday would file Wednesday's bills under Monday. New bills wait until it is closed.
    """
    return shift.business_day < business_day(moment, cutoff)


def paused(counter: Counter) -> bool:
    """Whether new orders are stopped on ``counter`` (FR-013c)."""
    last = (
        DayEvent.objects.filter(
            counter=counter, kind__in=(DayEvent.Kind.PAUSE, DayEvent.Kind.RESUME)
        )
        .order_by("-created_at", "-id")
        .values_list("kind", flat=True)
        .first()
    )
    return last == DayEvent.Kind.PAUSE


# Expected cash ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cash:
    opening: int
    sales: int  # cash paid for this shift's bills
    cancelled: int  # given back for bills cancelled in this shift
    refunds: int  # credit notes paid from this shift
    cash_out: int

    @property
    def expected(self) -> int:
        return self.opening + self.sales - self.cancelled - self.refunds - self.cash_out


def _sum(rows: Any, name: str) -> int:
    return int(rows.aggregate(s=Sum(name))["s"] or 0)


def cash(shift: Shift) -> Cash:
    return Cash(
        opening=shift.opening_cash,
        sales=_sum(Payment.objects.filter(bill__shift=shift), "amount"),
        cancelled=_sum(BillCancel.objects.filter(shift=shift), "refund"),
        refunds=_sum(CreditNote.objects.filter(shift=shift), "total"),
        cash_out=_sum(CashOut.objects.filter(shift=shift), "amount"),
    )


def unpaid_bills(shift: Shift) -> list[Bill]:
    """Bills of this shift printed for a table and not yet paid or cancelled."""
    return list(
        Bill.objects.filter(
            shift=shift,
            order__status=Order.Status.BILLED,
            payments__isnull=True,
            cancellation__isnull=True,
        ).order_by("sequence")
    )


def _reason(text: str) -> str:
    return text.strip()[:REASON_LIMIT]


# Cash out (US6 scenario 6) ---------------------------------------------------------------


def cash_out(
    shift: Shift, staff: Staff, amount: int, reason: str, now: datetime | None = None
) -> CashOut:
    reason = _reason(reason)
    if not reason:
        raise ShiftError(_("Write what the cash is for."))
    if amount <= 0:
        raise ShiftError(_("Enter the amount taken out."))
    with transaction.atomic():
        shift = Shift.objects.select_for_update().get(pk=shift.pk)
        if shift.status != Shift.Status.OPEN:
            raise ShiftError(_("This shift is closed."))
        if amount > cash(shift).expected:
            raise ShiftError(_("The drawer should not hold that much."))
        out = CashOut.objects.create(
            business_id=shift.business_id,
            counter_id=shift.counter_id,
            shift=shift,
            staff=staff,
            amount=amount,
            reason=reason,
            created_at=now or timezone.now(),
        )
        audit.record(
            shift.business_id,
            "shift.cash_out",
            out,
            staff=staff,
            counter=shift.counter,
            after={"amount": amount},
            reason=reason,
        )
    return out


# Close shift (US6 scenarios 2-5) ---------------------------------------------------------


def counted(notes: dict[int, int], coins: int) -> int:
    """Paise in the drawer from the note counts (rupee note to how many) and coins (paise)."""
    if coins < 0 or any(count < 0 for count in notes.values()):
        raise ShiftError(_("Counts cannot be negative."))
    return sum(note * 100 * count for note, count in notes.items()) + coins


def close_shift(
    shift: Shift,
    staff: Staff,
    notes: dict[int, int],
    coins: int,
    reason: str,
    now: datetime | None = None,
) -> CashCount:
    now = now or timezone.now()
    reason = _reason(reason)
    total = counted(notes, coins)
    with transaction.atomic():
        shift = Shift.objects.select_for_update().get(pk=shift.pk)
        if shift.status != Shift.Status.OPEN:
            raise ShiftError(_("This shift is already closed."))
        if unpaid_bills(shift):
            raise ShiftError(_("Take the cash for the printed bills, or cancel them, first."))
        expected = cash(shift).expected
        difference = total - expected
        if abs(difference) >= REASON_FROM and not reason:
            raise ShiftError(_("The count differs from the expected cash. Write the reason."))
        count = CashCount.objects.create(
            business_id=shift.business_id,
            counter_id=shift.counter_id,
            shift=shift,
            staff=staff,
            notes={str(note): n for note, n in sorted(notes.items(), reverse=True) if n},
            coins=coins,
            counted=total,
            expected=expected,
            difference=difference,
            reason=reason,
            created_at=now,
        )
        shift.status = Shift.Status.CLOSED
        shift.closed_at = now
        shift.closed_by = staff
        shift.save(update_fields=["status", "closed_at", "closed_by", "updated_at"])
        audit.record(
            shift.business_id,
            "shift.closed",
            shift,
            staff=staff,
            counter=shift.counter,
            after={"expected": expected, "counted": total, "difference": difference},
            reason=reason,
        )
    return count


# Reports ---------------------------------------------------------------------------------


@dataclass
class RateRow:
    rate_bp: int
    taxable: int = 0
    cgst: int = 0
    sgst: int = 0

    @property
    def half_bp(self) -> int:
        return self.rate_bp // 2

    @property
    def total(self) -> int:
        return self.taxable + self.cgst + self.sgst


@dataclass
class Report:
    """What a shift or day report prints (US6 scenario 5)."""

    bills: int = 0
    total: int = 0
    discounts: int = 0
    by_rate: list[RateRow] = field(default_factory=list)
    cancels: list[BillCancel] = field(default_factory=list)
    credit_notes: list[CreditNote] = field(default_factory=list)
    cash_outs: list[CashOut] = field(default_factory=list)
    carried: list[Order] = field(default_factory=list)  # tables still ordering

    @property
    def cancelled_total(self) -> int:
        return sum(cancel.bill.total for cancel in self.cancels)

    @property
    def refunds(self) -> int:
        return sum(note.total for note in self.credit_notes)

    @property
    def cash_out_total(self) -> int:
        return sum(out.amount for out in self.cash_outs)


def _report(bills: Any, cancels: Any, notes: Any, outs: Any, counter: Counter | None) -> Report:
    """Add up in the database, so a busy day costs a few queries, not a row per line (T604)."""
    report = Report()
    kept = bills.filter(cancellation__isnull=True)
    sums = kept.aggregate(bills=Count("id"), total=Sum("total"), discounts=Sum("discount"))
    report.bills = sums["bills"]
    report.total = sums["total"] or 0
    report.discounts = sums["discounts"] or 0
    report.by_rate = [
        RateRow(row["gst_rate_bp"], row["taxable"], row["cgst"], row["sgst"])
        for row in BillLine.objects.filter(bill__in=kept)
        .values("gst_rate_bp")
        .annotate(taxable=Sum("taxable"), cgst=Sum("cgst"), sgst=Sum("sgst"))
        .order_by("gst_rate_bp")
    ]
    report.cancels = list(cancels.select_related("bill", "approved_by"))
    report.credit_notes = list(notes.select_related("bill", "approved_by"))
    report.cash_outs = list(outs.select_related("staff"))
    if counter is not None:
        report.carried = list(
            Order.objects.filter(
                counter=counter, status=Order.Status.OPEN, table__isnull=False
            ).select_related("table")
        )
    return report


def shift_report(shift: Shift) -> Report:
    return _report(
        Bill.objects.filter(shift=shift),
        BillCancel.objects.filter(shift=shift),
        CreditNote.objects.filter(shift=shift),
        CashOut.objects.filter(shift=shift),
        shift.counter,
    )


def day_report(counter: Counter, day: date) -> Report:
    return sales_report(counter.business_id, day, counter)


def sales_report(business_id: Any, day: date, counter: Counter | None = None) -> Report:
    """A business day's figures for one counter, or for every counter of the business.

    The counter's day report and the owner's dashboard both come from here, so they add up
    bills, cancels and refunds the same way and agree to the paisa (SC-003).
    """
    scope: dict[str, Any] = {"business_id": business_id, "business_day": day}
    if counter is not None:
        scope["counter"] = counter
    shifts = Shift.objects.filter(**scope)
    return _report(
        Bill.objects.filter(**scope),
        BillCancel.objects.filter(shift__in=shifts),
        CreditNote.objects.filter(shift__in=shifts),
        CashOut.objects.filter(shift__in=shifts),
        counter,
    )


# Close day, pause and resume (FR-013b, FR-013c) ------------------------------------------


def _event(
    counter: Counter, kind: str, day: date, staff: Staff, approver: Staff, now: datetime
) -> DayEvent:
    event = DayEvent.objects.create(
        business_id=counter.business_id,
        counter=counter,
        kind=kind,
        business_day=day,
        staff=staff,
        approved_by=approver,
        created_at=now,
    )
    audit.record(
        counter.business_id,
        f"day.{kind}",
        event,
        staff=approver,
        counter=counter,
        after={"business_day": day.isoformat(), "cashier": str(staff.pk)},
    )
    return event


def close_day(
    counter: Counter, staff: Staff, approver: Staff, cutoff: time, now: datetime | None = None
) -> DayEvent:
    """Close the business day early: the next shift starts the next day (FR-013b)."""
    now = now or timezone.now()
    with transaction.atomic():
        Counter.objects.select_for_update().get(pk=counter.pk)
        if Shift.objects.filter(counter=counter, status=Shift.Status.OPEN).exists():
            raise ShiftError(_("Close the shift first."))
        if Bill.objects.filter(
            counter=counter,
            order__status=Order.Status.BILLED,
            payments__isnull=True,
            cancellation__isnull=True,
        ).exists():
            raise ShiftError(_("A printed bill is not paid yet."))
        day = counter_day(counter, now, cutoff)
        last = Shift.objects.filter(counter=counter).order_by("-created_at").first()
        if last is None or last.business_day < day:
            # No shift yet in the current business day (the last one ended at the cutoff or
            # was closed already): there is nothing to close.
            raise ShiftError(_("This day has no shift yet; there is nothing to close."))
        return _event(counter, DayEvent.Kind.CLOSE, day, staff, approver, now)


def set_paused(
    counter: Counter,
    staff: Staff,
    approver: Staff,
    pause: bool,
    cutoff: time,
    now: datetime | None = None,
) -> DayEvent | None:
    """Pause or resume new orders. Returns None when it already was that way."""
    now = now or timezone.now()
    with transaction.atomic():
        Counter.objects.select_for_update().get(pk=counter.pk)
        if paused(counter) == pause:
            return None
        kind = DayEvent.Kind.PAUSE if pause else DayEvent.Kind.RESUME
        return _event(counter, kind, counter_day(counter, now, cutoff), staff, approver, now)
