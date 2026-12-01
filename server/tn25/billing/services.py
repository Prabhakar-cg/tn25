"""Issuing a bill (FR-019, FR-021, SC-006).

``issue_bill`` takes the next number and writes the bill, its lines and the payment in one
transaction. On the counter that transaction starts with ``BEGIN IMMEDIATE`` (settings), so two
requests never take the same number and a power cut leaves either a whole bill or none.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.billing import calc
from tn25.billing.models import Bill, BillLine, NumberSeries, Order, OrderLine, Payment, Shift
from tn25.business.models import Business, Counter, Staff
from tn25.core.billno import financial_year_start, format_bill_number


class BillingError(Exception):
    """A bill cannot be issued; the message is shown to the cashier."""


@dataclass(frozen=True, slots=True)
class Issued:
    bill: Bill
    change: int | None


NAME_LIMIT = 120  # BillLine.name and OrderLine.name


def packing_name(name: str) -> str:
    """``Name (packing)`` in the current language, shortened to fit a bill line name."""
    full = _("%(name)s (packing)") % {"name": name}
    over = len(full) - NAME_LIMIT
    if over > 0:
        full = _("%(name)s (packing)") % {"name": name[: len(name) - over - 1] + "…"}
    return full


def next_number(counter: Counter, kind: str, day: datetime) -> tuple[int, int, str]:
    """``(financial_year, sequence, formatted)`` for the next number. Call inside a transaction."""
    local_day = timezone.localdate(day)
    year = financial_year_start(local_day)
    series, _ = NumberSeries.objects.select_for_update().get_or_create(
        business_id=counter.business_id, counter=counter, kind=kind, financial_year=year
    )
    series.last += 1
    series.save(update_fields=["last", "updated_at"])
    prefix = counter.series if kind == NumberSeries.Kind.BILL else f"{counter.series}CN"
    return year, series.last, format_bill_number(prefix, local_day, series.last)


def issue_bill(
    order: Order,
    shift: Shift,
    cashier: Staff,
    received: int | None = None,
    now: datetime | None = None,
    expected_total: int | None = None,
) -> Issued:
    """Turn an open order into a numbered, paid bill. Raises BillingError if it cannot."""
    now = now or timezone.now()
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status != Order.Status.OPEN:
            raise BillingError(_("This order has already been billed."))
        if shift.status != Shift.Status.OPEN:
            raise BillingError(_("Open a shift before billing."))
        lines = list(OrderLine.objects.filter(order=order).order_by("position", "created_at"))
        if not lines:
            raise BillingError(_("Add at least one item."))
        business = Business.objects.get(pk=order.business_id)
        composition = business.gst_scheme == Business.GstScheme.COMPOSITION
        amounts = calc.bill_amounts(
            [line.as_input() for line in lines], order.bill_type, composition
        )
        if expected_total is not None and amounts.total != expected_total:
            raise BillingError(_("The order changed. Check the new total and pay again."))
        try:
            change = calc.change_due(amounts.total, received)
        except ValueError as exc:
            raise BillingError(_("The cash received is less than the bill total.")) from exc
        counter = Counter.objects.get(pk=order.counter_id)
        year, sequence, number = next_number(counter, NumberSeries.Kind.BILL, now)
        bill = Bill.objects.create(
            business_id=order.business_id,
            counter=counter,
            shift=shift,
            order=order,
            cashier=cashier,
            number=number,
            financial_year=year,
            sequence=sequence,
            bill_type=order.bill_type,
            table_name=order.table.name if order.table else "",
            business_day=shift.business_day,
            composition=composition,
            taxable=amounts.taxable,
            cgst=amounts.cgst,
            sgst=amounts.sgst,
            total=amounts.total,
            created_at=now,
        )
        # calc returns each order line in order, each followed by its packing line if any.
        sources = iter(lines)
        source = lines[0]
        for position, amount in enumerate(amounts.lines, start=1):
            if not amount.is_packing:
                source = next(sources)
            BillLine.objects.create(
                business_id=order.business_id,
                bill=bill,
                position=position,
                item_id=source.item_id,
                variant_id=source.variant_id,
                name=packing_name(amount.name) if amount.is_packing else amount.name,
                is_packing=amount.is_packing,
                quantity=amount.quantity,
                unit_price=amount.unit_price,
                gst_rate_bp=amount.gst_rate_bp,
                hsn_sac=amount.hsn_sac,
                taxable=amount.taxable,
                cgst=amount.cgst,
                sgst=amount.sgst,
                total=amount.total,
                note="" if amount.is_packing else source.note,
                created_at=now,
            )
        Payment.objects.create(
            business_id=order.business_id,
            bill=bill,
            amount=amounts.total,
            received=received,
            change=change,
            created_at=now,
        )
        order.status = Order.Status.BILLED
        order.save(update_fields=["status", "updated_at"])
    return Issued(bill=bill, change=change)
