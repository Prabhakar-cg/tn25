"""The owner's audit list (FR-037, T610-T611): every sensitive action, newest first.

Events are stored as the code wrote them (``tn25.audit.log``). This module groups their actions
into the types the owner filters by, works out who did each one and who approved it, finds the
bill it was about, and writes the before and after values in words.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import QuerySet
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from tn25.audit.models import AuditEvent
from tn25.billing.models import Bill, CreditNote, OrderLine
from tn25.business.models import Business, Counter, Staff
from tn25.core.money import format_inr

PAGE_SIZE = 50

# The types on the filter, and the actions each one covers.
TYPES: dict[str, tuple[Any, tuple[str, ...]]] = {
    "cancels": (_("Cancels and refunds"), ("bill.cancelled", "credit_note.issued")),
    "discounts": (_("Discounts"), ("order.discount", "order.discount_removed")),
    "reprints": (
        _("Reprints"),
        ("bill.reprint_approved", "bill.reprinted", "credit_note.reprinted"),
    ),
    "removed": (_("Removed sent items"), ("kitchen.item_removed",)),
    "cash": (_("Cash differences and cash outs"), ("shift.closed", "shift.cash_out")),
    "changes": (
        _("Price, menu, printer and setting changes"),
        (
            "price.changed",
            "item.changed",
            "printer.changed",
            "business.changed",
            "counter.changed",
            "pin.changed",
            "export.downloaded",
            "menu.imported",
        ),
    ),
    "logins": (_("Sign-ins and locked PINs"), ("cashier.signed_in", "pin.locked")),
}

LABELS = {
    "bill.cancelled": _("Bill cancelled"),
    "bill.printed": _("Bill printed"),
    "bill.reprint_approved": _("Reprint approved"),
    "bill.reprinted": _("Bill printed again"),
    "business.changed": _("Business details changed"),
    "business.created": _("Business created"),
    "cashier.signed_in": _("Signed in"),
    "counter.changed": _("Counter settings changed"),
    "counter.pairing_code": _("Pairing code made"),
    "counter.revoked": _("Counter unpaired"),
    "credit_note.issued": _("Credit note"),
    "credit_note.reprinted": _("Credit note printed again"),
    "day.close": _("Day closed"),
    "export.downloaded": _("Export downloaded"),
    "day.pause": _("Billing paused"),
    "day.resume": _("Billing resumed"),
    "item.changed": _("Menu item changed"),
    "menu.imported": _("Menu imported from a file"),
    "kitchen.item_removed": _("Sent item removed"),
    "order.discount": _("Discount"),
    "order.discount_removed": _("Discount removed"),
    "order.moved": _("Order moved to another table"),
    "pin.changed": _("PIN changed"),
    "pin.locked": _("PIN locked after wrong tries"),
    "price.changed": _("Price changed"),
    "printer.changed": _("Printer changed"),
    "shift.cash_out": _("Cash out"),
    "shift.closed": _("Shift closed"),
    "shift.opened": _("Shift opened"),
}

# Values in these keys are paise and are shown as rupees.
MONEY = {
    "amount",
    "counted",
    "difference",
    "expected",
    "opening_cash",
    "packing_charge",
    "price",
    "refund",
    "total",
}
HIDDEN = {"cashier"}
# Keys that name what changed: shown even when before and after are the same.
NAMES = {"variant"}

# Names for the fields audit events record; any other field shows its own name.
FIELDS = {
    "amount": _("amount"),
    "business_day": _("business day"),
    "counted": _("counted"),
    "difference": _("difference"),
    "added": _("added"),
    "changed": _("changed"),
    "rows": _("rows"),
    "expected": _("expected"),
    "file": _("file"),
    "from": _("from"),
    "to": _("to"),
    "kind": _("kind"),
    "name": _("name"),
    "number": _("number"),
    "opening_cash": _("opening cash"),
    "packing_charge": _("packing charge"),
    "price": _("price"),
    "quantity": _("quantity"),
    "refund": _("refund"),
    "removed": _("removed"),
    "reopened": _("reopened"),
    "role": _("printer"),
    "table": _("table"),
    "total": _("total"),
    "value": _("value"),
    "variant": _("variant"),
}  # shown as "who did it" instead


@dataclass
class Filters:
    start: date
    end: date
    kind: str = ""
    counter: Counter | None = None
    object_id: str = ""

    def query(self) -> str:
        parts = [f"start={self.start.isoformat()}", f"end={self.end.isoformat()}"]
        if self.kind:
            parts.append(f"type={self.kind}")
        if self.counter is not None:
            parts.append(f"counter={self.counter.pk}")
        if self.object_id:
            parts.append(f"object={self.object_id}")
        return "&".join(parts)


@dataclass
class Row:
    event: AuditEvent
    label: Any
    by: str
    approver: str
    bill: Bill | None
    changes: list[str] = field(default_factory=list)


def _date(value: str | None, default: date) -> date:
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return default


def parse_filters(params: Any, business: Business, today: date) -> Filters:
    end = min(_date(params.get("end"), today), today)
    start = min(_date(params.get("start"), end - timedelta(days=6)), end)
    kind = params.get("type", "")
    counter_id = _uuid(params.get("counter"))
    counter = (
        Counter.objects.filter(business=business, pk=counter_id).first() if counter_id else None
    )
    return Filters(
        start=start,
        end=end,
        kind=kind if kind in TYPES else "",
        counter=counter,
        object_id=_uuid(params.get("object")) or "",
    )


def _uuid(value: str | None) -> str | None:
    try:
        return str(uuid.UUID(value or ""))
    except ValueError:
        return None


def events(business: Business, filters: Filters) -> QuerySet[AuditEvent]:
    zone = timezone.get_current_timezone()
    since = datetime.combine(filters.start, time.min, tzinfo=zone)
    until = datetime.combine(filters.end + timedelta(days=1), time.min, tzinfo=zone)
    rows = AuditEvent.objects.filter(business=business, created_at__gte=since, created_at__lt=until)
    if filters.kind:
        rows = rows.filter(action__in=TYPES[filters.kind][1])
    if filters.counter is not None:
        rows = rows.filter(counter=filters.counter)
    if filters.object_id:
        rows = rows.filter(object_id__in=_related_ids(business, filters.object_id))
    return rows.select_related("user", "staff", "counter").order_by("-created_at", "-pk")


def _related_ids(business: Business, object_id: str) -> list[str]:
    """A bill's own events and those of its order and credit notes (T611)."""
    ids = [object_id]
    bill = Bill.objects.filter(business=business, pk=object_id).first()
    if bill is not None:
        ids.append(str(bill.order_id))
        ids += [str(pk) for pk in CreditNote.objects.filter(bill=bill).values_list("pk", flat=True)]
        ids += [
            str(pk)
            for pk in OrderLine.objects.filter(order=bill.order_id).values_list("pk", flat=True)
        ]
    return ids


def rows(business: Business, page: list[AuditEvent]) -> list[Row]:
    """The page's events in words, with their bills found in three queries at most."""
    staff_ids = {e.after.get("cashier") for e in page if isinstance(e.after.get("cashier"), str)}
    names = {
        str(pk): name
        for pk, name in Staff.objects.filter(
            business=business, pk__in=staff_ids - {""}
        ).values_list("pk", "name")
    }
    bills = _bills(business, page)
    result = []
    for event in page:
        cashier = names.get(event.after.get("cashier") or "")
        actor = event.staff.name if event.staff else ""
        if cashier:
            by, approver = cashier, actor
        else:
            by = actor or (event.user.email if event.user else "")
            approver = ""
        result.append(
            Row(
                event=event,
                label=LABELS.get(event.action, event.action),
                by=by,
                approver=approver if approver != by else "",
                bill=bills.get(event.object_id),
                changes=describe(event.before, event.after),
            )
        )
    return result


def _bills(business: Business, page: list[AuditEvent]) -> dict[str, Bill]:
    by_type: dict[str, set[str]] = {}
    for event in page:
        by_type.setdefault(event.object_type, set()).add(event.object_id)
    found: dict[str, Bill] = {}
    for bill in Bill.objects.filter(business=business, pk__in=by_type.get("billing.Bill", set())):
        found[str(bill.pk)] = bill
    notes = CreditNote.objects.filter(
        business=business, pk__in=by_type.get("billing.CreditNote", set())
    ).select_related("bill")
    for note in notes:
        found[str(note.pk)] = note.bill
    # A removed kitchen item is logged against its order line: find the bill through the order.
    line_orders = {
        str(pk): str(order)
        for pk, order in OrderLine.objects.filter(
            business=business, pk__in=by_type.get("billing.OrderLine", set())
        ).values_list("pk", "order_id")
    }
    orders = by_type.get("billing.Order", set()) | set(line_orders.values())
    latest: dict[str, Bill] = {}
    if orders:
        for bill in Bill.objects.filter(business=business, order_id__in=orders).order_by(
            "created_at"
        ):
            latest[str(bill.order_id)] = bill  # the latest bill of the order
    found.update(latest)
    found.update({line: latest[order] for line, order in line_orders.items() if order in latest})
    return found


def _value(key: str, value: Any, percent: bool = False) -> str:
    if isinstance(value, bool):
        return str(_("yes") if value else _("no"))
    if key == "value" and isinstance(value, int):  # a discount: basis points or paise
        return f"{(Decimal(value) / 100).normalize():f}%" if percent else format_inr(value)
    if key in MONEY and isinstance(value, int):
        return format_inr(value)
    if value in (None, ""):
        return "-"
    return str(value)


def describe(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """``{"price": 1000}``, ``{"price": 1200}`` -> ``["price: ₹10.00 → ₹12.00"]``."""
    lines = []
    for key in [*before, *(k for k in after if k not in before)]:
        if key in HIDDEN:
            continue
        name = str(FIELDS.get(key, key.replace("_", " ")))
        old, new = before.get(key), after.get(key)
        if key in before and key in after:
            if old == new:
                if key in NAMES:
                    lines.append(f"{name}: {_value(key, new)}")
                continue
            old_text = _value(key, old, before.get("kind") == "percent")
            lines.append(f"{name}: {old_text} → {_value(key, new, after.get('kind') == 'percent')}")
        elif key in after:
            lines.append(f"{name}: {_value(key, new, after.get('kind') == 'percent')}")
        else:
            lines.append(f"{name}: {_value(key, old, before.get('kind') == 'percent')}")
    return lines
