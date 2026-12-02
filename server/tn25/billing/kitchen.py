"""Table orders and kitchen rounds (US4, FR-023, FR-024, FR-026; T311).

Each Send to kitchen makes one ticket holding only the lines not sent before, with the next
round number. A sent line is never deleted: removing it needs the owner's PIN and a reason,
lowers its quantity or marks it removed, and makes a CANCELLED ticket. Every function runs in
one transaction that starts by locking the order, so two windows cannot send the same line
twice or move an order onto a table another window has just taken.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.audit import log as audit
from tn25.billing import calc
from tn25.billing.models import KitchenTicket, KitchenTicketLine, Order, OrderLine
from tn25.business.models import Counter, Staff
from tn25.seating.models import Table

REASON_LIMIT = 200


class KitchenError(Exception):
    """The action cannot be done; the message is shown to the cashier."""


def queue(obj: Any) -> None:
    """Queue ``obj`` for the server now, on a counter (rows such as order lines that wait)."""
    if settings.IS_COUNTER:
        from tn25.counter.outbox import enqueue

        enqueue(obj)


def taking_order(table: Table) -> Order | None:
    """The order that holds ``table`` now: still ordering, or its bill waiting for cash."""
    return Order.objects.filter(table=table, status__in=Order.TAKEN).order_by("-created_at").first()


def live_lines(order: Order) -> list[OrderLine]:
    """The lines that count for the kitchen and the bill (removed lines left out)."""
    return list(
        OrderLine.objects.filter(order=order, removed=False).order_by("position", "created_at")
    )


def bill_inputs(lines: list[OrderLine]) -> list[tuple[OrderLine, calc.LineInput]]:
    """The bill's lines: the same dish from several kitchen rounds becomes one line.

    Lines join when everything printed or taxed about them is the same (item, variant, name,
    price, tax, packing charge and note). The first line stands for the group on the bill.
    The screen's totals use this too, so the total shown is the total issued.
    """
    groups: dict[tuple[Any, ...], tuple[OrderLine, int]] = {}
    for line in lines:
        key = (
            line.item_id,
            line.variant_id,
            line.name,
            line.unit_price,
            line.price_includes_gst,
            line.gst_rate_bp,
            line.hsn_sac,
            line.packing_charge,
            line.note,
        )
        first, quantity = groups.get(key, (line, 0))
        groups[key] = (first, quantity + line.quantity)
    return [
        (first, replace(first.as_input(), quantity=quantity)) for first, quantity in groups.values()
    ]


def _locked_open(order: Order) -> Order:
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status != Order.Status.OPEN:
        raise KitchenError(_("This order's bill is already printed."))
    return order


def _ticket(
    order: Order,
    staff: Staff,
    kind: str,
    now: datetime,
    *,
    token: int | None = None,
    approved_by: Staff | None = None,
    reason: str = "",
) -> KitchenTicket:
    number = None
    if kind == KitchenTicket.Kind.ROUND:
        number = (
            KitchenTicket.objects.filter(order=order, kind=KitchenTicket.Kind.ROUND).count() + 1
        )
    return KitchenTicket.objects.create(
        business_id=order.business_id,
        counter_id=order.counter_id,
        order=order,
        kind=kind,
        round=number,
        bill_type=order.bill_type,
        table_name=order.table.name if order.table_id else "",  # type: ignore[union-attr]
        token=token,
        staff=staff,
        approved_by=approved_by,
        reason=reason,
        created_at=now,
    )


def send_round(
    order: Order, staff: Staff, now: datetime | None = None, token: int | None = None
) -> KitchenTicket | None:
    """Send the order's unsent lines as the next round. Call inside a transaction holding
    the order. Returns None when nothing is new."""
    now = now or timezone.now()
    unsent = [line for line in live_lines(order) if line.ticket_id is None]
    if not unsent:
        return None
    ticket = _ticket(order, staff, KitchenTicket.Kind.ROUND, now, token=token)
    for position, line in enumerate(unsent, start=1):
        line.ticket = ticket
        line.save(update_fields=["ticket", "updated_at"])  # queued: the line is now sent
        KitchenTicketLine.objects.create(
            business_id=order.business_id,
            ticket=ticket,
            order_line=line,
            position=position,
            name=line.name,
            quantity=line.quantity,
            note=line.note,
            created_at=now,
        )
    return ticket


def send_to_kitchen(order: Order, staff: Staff, now: datetime | None = None) -> KitchenTicket:
    """Send to kitchen (US4 scenario 2). Raises KitchenError when there is nothing new."""
    with transaction.atomic():
        order = _locked_open(order)
        ticket = send_round(order, staff, now)
        if ticket is None:
            raise KitchenError(_("Nothing new to send to the kitchen."))
    return ticket


def remove_sent(
    line: OrderLine,
    quantity: int,
    staff: Staff,
    approver: Staff,
    reason: str,
    counter: Counter,
    now: datetime | None = None,
) -> KitchenTicket:
    """Take ``quantity`` of a sent line off the order with the owner's approval (scenario 3)."""
    now = now or timezone.now()
    reason = reason.strip()[:REASON_LIMIT]
    if not reason:
        raise KitchenError(_("Write the reason for removing it."))
    with transaction.atomic():
        order = _locked_open(line.order)
        line = OrderLine.objects.get(pk=line.pk, order=order)
        if line.ticket_id is None or line.removed:
            raise KitchenError(_("This item was not sent to the kitchen."))
        if not 1 <= quantity <= line.quantity:
            raise KitchenError(_("Remove 1 to %(count)s.") % {"count": line.quantity})
        before = {"name": line.name, "quantity": line.quantity}
        if quantity == line.quantity:
            line.removed = True
            line.save(update_fields=["removed", "updated_at"])
        else:
            line.quantity -= quantity
            line.save(update_fields=["quantity", "updated_at"])
        ticket = _ticket(
            order,
            staff,
            KitchenTicket.Kind.CANCEL,
            now,
            approved_by=approver,
            reason=reason,
        )
        KitchenTicketLine.objects.create(
            business_id=order.business_id,
            ticket=ticket,
            order_line=line,
            position=1,
            name=line.name,
            quantity=quantity,
            note=line.note,
            created_at=now,
        )
        audit.record(
            order.business_id,
            "kitchen.item_removed",
            line,
            staff=approver,
            counter=counter,
            before=before,
            after={
                "name": line.name,
                "quantity": 0 if line.removed else line.quantity,
                "removed": quantity,
                "cashier": str(staff.pk),
            },
            reason=reason,
        )
    return ticket


def move_order(order: Order, table: Table, staff: Staff, counter: Counter) -> Order:
    """Move an ordering table's order, with its kitchen history, to a free table (scenario 6)."""
    with transaction.atomic():
        order = _locked_open(order)
        if order.table_id is None:
            raise KitchenError(_("Only table orders can move."))
        if table.hidden or table.business_id != order.business_id:
            raise KitchenError(_("That table is not in use."))
        if table.pk == order.table_id:
            return order
        if taking_order(table) is not None:
            raise KitchenError(_("%(table)s is not free.") % {"table": table.name})
        before = {"table": order.table.name}  # type: ignore[union-attr]
        order.table = table
        order.save(update_fields=["table", "updated_at"])
        audit.record(
            order.business_id,
            "order.moved",
            order,
            staff=staff,
            counter=counter,
            before=before,
            after={"table": table.name},
        )
    return order
