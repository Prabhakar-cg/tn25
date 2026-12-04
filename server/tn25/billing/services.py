"""Issuing a bill and taking cash for it (FR-019, FR-021, FR-022a, FR-023, SC-006).

``issue_bill`` takes the next number and writes the bill, its lines and (for General and
Parcel) the payment in one transaction. A table bill is issued unpaid when it is printed for
the guests; ``record_payment`` takes the cash later and frees the table. On the counter the
transaction starts with ``BEGIN IMMEDIATE`` (settings), so two requests never take the same
number and a power cut leaves either a whole bill or none.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from django.db import transaction
from django.db.models import Max
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from tn25.billing import calc
from tn25.billing.kitchen import bill_inputs, live_lines, queue, send_round
from tn25.billing.models import (
    Bill,
    BillLine,
    BillType,
    KitchenTicket,
    NumberSeries,
    Order,
    Payment,
    Shift,
)
from tn25.business.models import Business, Counter, Staff
from tn25.core.billno import financial_year_start, format_bill_number
from tn25.core.businessday import business_day


class BillingError(Exception):
    """A bill cannot be issued; the message is shown to the cashier."""


@dataclass(frozen=True, slots=True)
class Issued:
    bill: Bill
    change: int | None
    ticket: KitchenTicket | None = None  # the kitchen round sent with the bill, if any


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


def next_token(counter: Counter, day: date) -> int:
    """The next daily token on this counter (FR-022a). Call inside the issue transaction."""
    last = Bill.objects.filter(counter=counter, business_day=day).aggregate(m=Max("token"))["m"]
    return (last or 0) + 1


def issue_bill(
    order: Order,
    shift: Shift,
    cashier: Staff,
    received: int | None = None,
    now: datetime | None = None,
    expected_total: int | None = None,
    pay: bool = True,
) -> Issued:
    """Turn an open order into a numbered bill. Raises BillingError if it cannot.

    With ``pay`` (General and Parcel) the cash is taken in the same transaction. Without it
    (a table bill printed for the guests) any lines not yet sent go to the kitchen as a last
    round first (decided 2026-12-01), and the bill waits for ``record_payment``.
    """
    now = now or timezone.now()
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status != Order.Status.OPEN:
            raise BillingError(_("This order has already been billed."))
        shift = Shift.objects.select_for_update().get(pk=shift.pk)  # a close may have just run
        if shift.status != Shift.Status.OPEN:
            raise BillingError(_("Open a shift before billing."))
        lines = live_lines(order)
        if not lines:
            raise BillingError(_("Add at least one item."))
        business = Business.objects.get(pk=order.business_id)
        if business_day(now, business.day_cutoff) > shift.business_day:
            raise BillingError(
                _("The shift of %(day)s is still open. Close it to start today's bills.")
                % {"day": formats.date_format(shift.business_day, "j M")}
            )
        composition = business.gst_scheme == Business.GstScheme.COMPOSITION
        amounts = calc.bill_amounts(
            [given for _, given in bill_inputs(lines)],
            order.bill_type,
            composition,
            order.discount,
        )
        if expected_total is not None and amounts.total != expected_total:
            raise BillingError(_("The order changed. Check the new total and pay again."))
        try:
            change = calc.change_due(amounts.total, received)
        except ValueError as exc:
            raise BillingError(_("The cash received is less than the bill total.")) from exc
        counter = Counter.objects.get(pk=order.counter_id)
        walk_in = order.bill_type in (BillType.GENERAL, BillType.PARCEL)
        token = (
            next_token(counter, shift.business_day) if walk_in and counter.tokens_enabled else None
        )
        ticket = None
        if not walk_in or counter.prints_kitchen:
            # Tables: the last round before the bill. Walk-in: the whole order, when this
            # counter prints kitchen tickets (FR-023).
            ticket = send_round(order, cashier, now, token=token)
            if ticket is not None:
                lines = live_lines(order)  # fresh copies that know their round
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
            token=token,
            business_day=shift.business_day,
            composition=composition,
            discount=amounts.discount,
            taxable=amounts.taxable,
            cgst=amounts.cgst,
            sgst=amounts.sgst,
            total=amounts.total,
            created_at=now,
        )
        # calc returns each order line in order, each followed by its packing line if any.
        firsts = [first for first, _ in bill_inputs(lines)]
        sources = iter(firsts)
        source = firsts[0]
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
                discount=amount.discount,
                taxable=amount.taxable,
                cgst=amount.cgst,
                sgst=amount.sgst,
                total=amount.total,
                note="" if amount.is_packing else source.note,
                created_at=now,
            )
        for line in lines:
            if line.ticket_id is None:
                queue(line)  # never sent to a kitchen: the bill is what sends it to the server
        if pay:
            Payment.objects.create(
                business_id=order.business_id,
                bill=bill,
                amount=amounts.total,
                received=received,
                change=change,
                created_at=now,
            )
        order.status = Order.Status.PAID if pay else Order.Status.BILLED
        order.save(update_fields=["status", "updated_at"])
    return Issued(bill=bill, change=change if pay else None, ticket=ticket)


def record_payment(bill: Bill, received: int | None = None, now: datetime | None = None) -> Issued:
    """Take cash for a printed table bill; the table becomes free (US4 scenario 5)."""
    now = now or timezone.now()
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=bill.order_id)
        if order.status != Order.Status.BILLED or Payment.objects.filter(bill=bill).exists():
            raise BillingError(_("This bill is already paid."))
        try:
            change = calc.change_due(bill.total, received)
        except ValueError as exc:
            raise BillingError(_("The cash received is less than the bill total.")) from exc
        Payment.objects.create(
            business_id=bill.business_id,
            bill=bill,
            amount=bill.total,
            received=received,
            change=change,
            created_at=now,
        )
        order.status = Order.Status.PAID
        order.save(update_fields=["status", "updated_at"])
    return Issued(bill=bill, change=change)
