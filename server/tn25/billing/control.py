"""Owner-approved changes to money: discounts, cancels and credit notes (US5; T410-T412).

Each action needs the owner PIN (checked by the screen before calling here) and a reason, and
writes an audit record in the same transaction. Issued bills are never changed: a cancel and
a credit note are new rows that point at the bill (Principle III).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.audit import log as audit
from tn25.billing import calc
from tn25.billing.models import (
    Bill,
    BillCancel,
    BillLine,
    CreditNote,
    CreditNoteLine,
    NumberSeries,
    Order,
    Payment,
    Shift,
)
from tn25.billing.services import next_number
from tn25.business.models import Counter, Staff

REASON_LIMIT = 200


class ControlError(Exception):
    """The action cannot be done; the message is shown to the cashier."""


def _reason(text: str) -> str:
    reason = text.strip()[:REASON_LIMIT]
    if not reason:
        raise ControlError(_("Write the reason."))
    return reason


# Discount (US5 scenario 3) ----------------------------------------------------------------


def set_discount(
    order: Order,
    kind: str,
    value: int,
    staff: Staff,
    approver: Staff,
    reason: str,
    counter: Counter,
) -> Order:
    """Put a percent (basis points) or flat (paise) discount on an open order."""
    reason = _reason(reason)
    if kind not in (Order.DiscountKind.PERCENT, Order.DiscountKind.FLAT):
        raise ControlError(_("Choose percent or amount."))
    if value <= 0:
        raise ControlError(_("Enter the discount."))
    if kind == Order.DiscountKind.PERCENT and value > 10_000:
        raise ControlError(_("A discount cannot be more than 100%."))
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status != Order.Status.OPEN:
            raise ControlError(_("This order's bill is already printed."))
        before = {"kind": order.discount_kind, "value": order.discount_value}
        order.discount_kind = kind
        order.discount_value = value
        order.discount_by = approver
        order.discount_reason = reason
        order.save(
            update_fields=[
                "discount_kind",
                "discount_value",
                "discount_by",
                "discount_reason",
                "updated_at",
            ]
        )
        audit.record(
            order.business_id,
            "order.discount",
            order,
            staff=approver,
            counter=counter,
            before=before,
            after={"kind": kind, "value": value, "cashier": str(staff.pk)},
            reason=reason,
        )
    return order


def clear_discount(order: Order, staff: Staff, counter: Counter) -> Order:
    """Take the discount off an open order (no PIN: the guest pays more, not less)."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status != Order.Status.OPEN or not order.discount_kind:
            return order
        before = {"kind": order.discount_kind, "value": order.discount_value}
        order.discount_kind = Order.DiscountKind.NONE
        order.discount_value = 0
        order.discount_by = None
        order.discount_reason = ""
        order.save(
            update_fields=[
                "discount_kind",
                "discount_value",
                "discount_by",
                "discount_reason",
                "updated_at",
            ]
        )
        audit.record(
            order.business_id,
            "order.discount_removed",
            order,
            staff=staff,
            counter=counter,
            before=before,
        )
    return order


# Cancel (US5 scenario 1) ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cancelled:
    cancel: BillCancel
    reopened: bool  # a printed table bill: its order is back to ordering on the table


def cancel_bill(
    bill: Bill,
    staff: Staff,
    approver: Staff,
    reason: str,
    counter: Counter,
    now: datetime | None = None,
) -> Cancelled:
    """Cancel a bill of the open shift. Its number is kept; any cash paid goes back out.

    A table bill that was printed but not paid sends its order back to ordering, with its
    kitchen history, so the cashier can add items and print a new bill (spec clarification
    2026-11-29). A paid bill's order is closed as cancelled.
    """
    now = now or timezone.now()
    reason = _reason(reason)
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=bill.order_id)
        bill = Bill.objects.get(pk=bill.pk)
        if BillCancel.objects.filter(bill=bill).exists():
            raise ControlError(_("This bill is already cancelled."))
        shift = Shift.objects.select_for_update().get(pk=bill.shift_id)
        if shift.status != Shift.Status.OPEN:
            raise ControlError(
                _("This bill's shift is closed. Issue a credit note for it instead.")
            )
        refund = Payment.objects.filter(bill=bill).aggregate(s=Sum("amount"))["s"] or 0
        cancel = BillCancel.objects.create(
            business_id=bill.business_id,
            counter_id=bill.counter_id,
            bill=bill,
            shift=shift,
            staff=staff,
            approved_by=approver,
            reason=reason,
            refund=refund,
            created_at=now,
        )
        reopened = order.status == Order.Status.BILLED
        order.status = Order.Status.OPEN if reopened else Order.Status.CANCELLED
        order.save(update_fields=["status", "updated_at"])
        audit.record(
            bill.business_id,
            "bill.cancelled",
            bill,
            staff=approver,
            counter=counter,
            before={"number": bill.number, "total": bill.total},
            after={"refund": refund, "reopened": reopened, "cashier": str(staff.pk)},
            reason=reason,
        )
    return Cancelled(cancel=cancel, reopened=reopened)


# Credit notes (US5 scenario 4) ------------------------------------------------------------


def credited(bill: Bill) -> dict[Any, int]:
    """Quantity already credited for each of the bill's lines, by line id."""
    rows = (
        CreditNoteLine.objects.filter(bill_line__bill=bill)
        .values("bill_line_id")
        .annotate(q=Sum("quantity"))
    )
    return {row["bill_line_id"]: row["q"] for row in rows}


def _part(amount: int, of: int, quantity: int) -> int:
    """``amount`` x ``of`` / ``quantity``, rounded half up (amounts are never negative)."""
    return (2 * amount * of + quantity) // (2 * quantity)


def credit_amounts(line: BillLine, before: int, quantity: int) -> calc.TaxShare:
    """The share of ``line`` for ``quantity`` more units after ``before`` were credited.

    Worked out as the difference of two running totals, so crediting a line in several
    parts always adds up to the whole line, to the paisa.
    """
    upto = before + quantity
    parts = []
    for amount in (line.taxable, line.cgst, line.sgst):
        parts.append(_part(amount, upto, line.quantity) - _part(amount, before, line.quantity))
    return calc.TaxShare(taxable=parts[0], cgst=parts[1], sgst=parts[2])


def credit_note(
    bill: Bill,
    quantities: dict[Any, int],
    shift: Shift,
    staff: Staff,
    approver: Staff,
    reason: str,
    counter: Counter,
    now: datetime | None = None,
) -> CreditNote:
    """Refund ``quantities`` (bill line id to quantity) of a bill from a closed shift.

    The refund is paid in cash from ``shift``, the counter's open shift.
    """
    now = now or timezone.now()
    reason = _reason(reason)
    wanted = {key: q for key, q in quantities.items() if q}
    if not wanted:
        raise ControlError(_("Choose what to refund."))
    with transaction.atomic():
        shift = Shift.objects.select_for_update().get(pk=shift.pk)
        if shift.status != Shift.Status.OPEN:
            raise ControlError(_("Open a shift before billing."))
        bill = Bill.objects.select_for_update().get(pk=bill.pk)
        if BillCancel.objects.filter(bill=bill).exists():
            raise ControlError(_("This bill is cancelled; there is nothing to refund."))
        if Shift.objects.get(pk=bill.shift_id).status == Shift.Status.OPEN:
            raise ControlError(_("This bill's shift is still open. Cancel the bill instead."))
        if not Payment.objects.filter(bill=bill).exists():
            raise ControlError(_("This bill was never paid."))
        lines = {line.pk: line for line in BillLine.objects.filter(bill=bill)}
        done = credited(bill)
        for key, quantity in wanted.items():
            line = lines.get(key)
            if line is None:
                raise ControlError(_("That line is not on this bill."))
            left = line.quantity - done.get(line.pk, 0)
            if not 0 < quantity <= left:
                raise ControlError(
                    _("%(name)s: refund 1 to %(count)s.") % {"name": line.name, "count": left}
                )
        year, sequence, number = next_number(counter, NumberSeries.Kind.CREDIT_NOTE, now)
        note = CreditNote(
            business_id=bill.business_id,
            counter=counter,
            shift=shift,
            bill=bill,
            number=number,
            financial_year=year,
            sequence=sequence,
            business_day=shift.business_day,
            staff=staff,
            approved_by=approver,
            reason=reason,
            taxable=0,
            cgst=0,
            sgst=0,
            total=0,
            created_at=now,
        )
        rows = []
        for position, line in enumerate(
            sorted((lines[key] for key in wanted), key=lambda one: one.position), start=1
        ):
            share = credit_amounts(line, done.get(line.pk, 0), wanted[line.pk])
            rows.append(
                CreditNoteLine(
                    business_id=bill.business_id,
                    credit_note=note,
                    bill_line=line,
                    position=position,
                    name=line.name,
                    quantity=wanted[line.pk],
                    unit_price=line.unit_price,
                    gst_rate_bp=line.gst_rate_bp,
                    hsn_sac=line.hsn_sac,
                    taxable=share.taxable,
                    cgst=share.cgst,
                    sgst=share.sgst,
                    total=share.total,
                    created_at=now,
                )
            )
        note.taxable = sum(row.taxable for row in rows)
        note.cgst = sum(row.cgst for row in rows)
        note.sgst = sum(row.sgst for row in rows)
        note.total = sum(row.total for row in rows)
        note.save()
        for row in rows:
            row.save()
        audit.record(
            bill.business_id,
            "credit_note.issued",
            note,
            staff=approver,
            counter=counter,
            after={
                "number": number,
                "bill": bill.number,
                "total": note.total,
                "cashier": str(staff.pk),
            },
            reason=reason,
        )
    return note
