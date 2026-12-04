"""Cashier billing screens (US3): sign in, open shift, bill, pay cash, print (T220-T226).

Every action is a small local write to SQLite; nothing waits for the network or the printer.
htmx swaps the order panel after each tap so the page never reloads while billing.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django import forms
from django.db import IntegrityError, transaction
from django.db.models import Max, Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from tn25.audit import log as audit
from tn25.audit.models import AuditEvent
from tn25.billing import calc, kitchen
from tn25.billing.kitchen import KitchenError, bill_inputs, live_lines, taking_order
from tn25.billing.models import (
    Bill,
    BillType,
    KitchenTicket,
    Order,
    OrderLine,
    Shift,
    SoldOutSwitch,
)
from tn25.billing.models import sold_out_keys as _sold_out_keys
from tn25.billing.services import BillingError, issue_bill, packing_name, record_payment
from tn25.billing.shifts import counter_day
from tn25.business.models import Business, Staff
from tn25.core.money import rupees_to_paise
from tn25.counter import cashier as desks
from tn25.counter.cashier import Desk, cashier_view
from tn25.counter.models import CounterConfig
from tn25.counter.views import counter_view
from tn25.menu.models import Category, MenuItem, Variant
from tn25.printing import queue as print_queue
from tn25.printing.models import PrintJob
from tn25.seating.models import Table

SESSION_ORDER = "order_id"
SESSION_TYPE = "bill_type"
SESSION_TABLE = "table_id"  # the table open on the billing screen; none means walk-in
SESSION_REPRINT = "reprint_ok"  # bills from earlier shifts the owner allowed to print once
_CODE = re.compile(r"^([^\s*]+)\s*(?:\*\s*(\d+))?$")


# Sign in and shift -----------------------------------------------------------------------


@counter_view
def login(request: HttpRequest) -> HttpResponse:
    config = CounterConfig.load()
    rows = desks.paired(config)
    if rows is None:
        return redirect("counter-pair")
    business, counter = rows
    staff = list(Staff.objects.filter(business=business, hidden=False).order_by("role", "name"))
    error = ""
    chosen = None
    if request.method == "POST":
        chosen = next((s for s in staff if str(s.pk) == request.POST.get("staff")), None)
        if chosen is None:
            error = _("Tap your name first.")
        elif desks.try_pin(config, counter, chosen, request.POST.get("pin", "")):
            desks.sign_in(request, chosen)
            audit.record(business.pk, "cashier.signed_in", chosen, staff=chosen, counter=counter)
            return redirect("counter-billing")
        elif desks.pin_locked(config):
            error = _("Too many wrong PINs. Try again in 5 minutes.")
        else:
            error = _("Wrong PIN.")
    return render(
        request,
        "counter/login.html",
        {
            "config": config,
            "business": business,
            "staff": staff,
            "chosen": chosen,
            "error": error,
            "locked": desks.pin_locked(config),
        },
    )


@require_POST
@counter_view
def lock(request: HttpRequest) -> HttpResponse:
    desks.sign_out(request)
    return redirect("counter-login")


class OpenShiftForm(forms.Form):
    opening_cash = forms.CharField(
        label=gettext_lazy("Opening cash in the drawer (₹)"), max_length=12, initial="0"
    )

    def clean_opening_cash(self) -> int:
        try:
            paise = rupees_to_paise(self.cleaned_data["opening_cash"].replace(",", "").strip())
        except (TypeError, ValueError) as exc:
            raise forms.ValidationError(_("Enter an amount like 1000 or 1000.50.")) from exc
        if paise < 0:
            raise forms.ValidationError(_("The amount cannot be negative."))
        return paise


@cashier_view(needs_shift=False)
def shift_open(request: HttpRequest, desk: Desk) -> HttpResponse:
    if desk.shift is not None:
        return redirect("counter-billing")
    form = OpenShiftForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        assert desk.cashier is not None
        now = timezone.now()
        try:
            with transaction.atomic():
                shift = Shift.objects.create(
                    business=desk.business,
                    counter=desk.counter,
                    business_day=counter_day(desk.counter, now, desk.business.day_cutoff),
                    opened_by=desk.cashier,
                    opening_cash=form.cleaned_data["opening_cash"],
                    created_at=now,
                )
                audit.record(
                    desk.business.pk,
                    "shift.opened",
                    shift,
                    staff=desk.cashier,
                    counter=desk.counter,
                    after={"opening_cash": shift.opening_cash},
                )
        except IntegrityError:
            pass  # another tab opened this counter's shift a moment earlier: use that one
        return redirect("counter-billing")
    from tn25.counter.shift_views import shift_open_extra

    return render(
        request,
        "counter/shift_open.html",
        {"desk": desk, "form": form, "config": desk.config, **shift_open_extra(request, desk)},
    )


# Menu and order --------------------------------------------------------------------------


@dataclass(frozen=True)
class Button:
    item: MenuItem
    variant: Variant | None
    name: str
    code: str
    price: int
    sold_out: bool


def _buttons(
    business_id: Any, category: Category | None, sold_out: set[tuple[Any, Any]]
) -> list[Button]:
    if category is None:
        return []
    found: list[Button] = []
    for item in category.items.all():
        if not item.hidden:
            found.extend(_item_buttons(item, sold_out))
    return found


def _item_buttons(item: MenuItem, sold_out: set[tuple[Any, Any]]) -> list[Button]:
    """One button per visible variant, or one for the item when it has none."""
    item_off = (item.pk, None) in sold_out
    variants = [v for v in item.variants.all() if not v.hidden]
    if not variants:
        return [Button(item, None, item.name, item.code, item.price, item_off)]
    return [
        Button(
            item,
            v,
            f"{item.name} · {v.name}",
            v.code,
            v.price,
            item_off or (item.pk, v.pk) in sold_out,
        )
        for v in variants
    ]


def _today(desk: Desk) -> Any:
    if desk.shift is not None:
        return desk.shift.business_day
    return counter_day(desk.counter, timezone.now(), desk.business.day_cutoff)


def _sold_out(desk: Desk) -> set[tuple[Any, Any]]:
    return _sold_out_keys(desk.business.pk, _today(desk))


def _table(request: HttpRequest, desk: Desk) -> Table | None:
    table_id = request.session.get(SESSION_TABLE)
    if not table_id:
        return None
    return Table.objects.filter(pk=table_id, business=desk.business).first()


def _order(request: HttpRequest, desk: Desk, create: bool = False) -> Order | None:
    """The open order on the screen: the chosen table's, or the walk-in order in the session.

    A table whose bill is printed has no open order; ``_table_bill`` shows that bill instead.
    """
    table = _table(request, desk)
    if table is not None:
        taken = taking_order(table)
        if taken is not None:
            return taken if taken.status == Order.Status.OPEN else None
        if not create:
            return None
        assert desk.cashier is not None
        return Order.objects.create(
            business=desk.business,
            counter=desk.counter,
            bill_type=BillType.TABLE,
            table=table,
            created_by=desk.cashier,
        )
    order = None
    order_id = request.session.get(SESSION_ORDER)
    if order_id:
        order = Order.objects.filter(
            pk=order_id, counter=desk.counter, status=Order.Status.OPEN, table__isnull=True
        ).first()
    if order is None and create:
        assert desk.cashier is not None
        order = Order.objects.create(
            business=desk.business,
            counter=desk.counter,
            bill_type=request.session.get(SESSION_TYPE, BillType.GENERAL),
            created_by=desk.cashier,
        )
        request.session[SESSION_ORDER] = str(order.pk)
    return order


def _table_bill(table: Table | None) -> Bill | None:
    """The printed, unpaid bill holding ``table``, if any."""
    if table is None:
        return None
    taken = taking_order(table)
    if taken is None or taken.status != Order.Status.BILLED:
        return None
    return Bill.objects.filter(order=taken, cancellation__isnull=True).first()


def _panel(request: HttpRequest, desk: Desk, **extra: Any) -> dict[str, Any]:
    table = _table(request, desk)
    order = _order(request, desk)
    lines = live_lines(order) if order else []
    bill_type: str
    if table is not None:
        bill_type = BillType.TABLE
    else:
        bill_type = (
            order.bill_type if order else request.session.get(SESSION_TYPE, BillType.GENERAL)
        )
    composition = desk.business.gst_scheme == Business.GstScheme.COMPOSITION
    amounts = calc.bill_amounts(
        [given for _, given in bill_inputs(lines)],
        bill_type,
        composition,
        order.discount if order else None,
    )
    rounds: dict[Any, int | None] = {}
    if order is not None:
        rounds = dict(
            KitchenTicket.objects.filter(order=order, kind=KitchenTicket.Kind.ROUND).values_list(
                "pk", "round"
            )
        )
    rows = []
    for line in lines:
        packing = line.packing_charge * line.quantity if bill_type == BillType.PARCEL else 0
        rows.append(
            {
                "line": line,
                "value": line.unit_price * line.quantity,
                "packing_name": packing_name(line.name) if packing else "",
                "packing": packing,
                "round": rounds.get(line.ticket_id),
            }
        )
    table_bill = _table_bill(table)
    free_tables: list[Table] = []
    if table is not None and order is not None:
        free_tables = [t for t in _visible_tables(desk) if t.pk != table.pk and not _taken(t)]
    return {
        "desk": desk,
        "order": order,
        "table": table,
        "table_bill": table_bill,
        "free_tables": free_tables,
        "rows": rows,
        "unsent": sum(1 for line in lines if line.ticket_id is None),
        "bill_type": bill_type,
        "bill_types": [
            (BillType.GENERAL, BillType.GENERAL.label, "F2"),
            (BillType.PARCEL, BillType.PARCEL.label, "F3"),
        ],
        "amounts": amounts,
        "item_count": sum(line.quantity for line in lines),
        "quick_cash": quick_cash(table_bill.total if table_bill else amounts.total),
        **extra,
    }


def _visible_tables(desk: Desk) -> list[Table]:
    return list(
        Table.objects.filter(business=desk.business, hidden=False, area__hidden=False)
        .select_related("area")
        .order_by("area__position", "area__name", "position", "name")
    )


def _taken(table: Table) -> bool:
    return taking_order(table) is not None


NOTES = (10, 20, 50, 100, 200, 500, 2000)  # rupee notes a guest is likely to hand over


def quick_cash(total: int, count: int = 3) -> list[int]:
    """The next few notes (in paise) that cover ``total``, for one-tap cash buttons."""
    if total <= 0:
        return []
    covering = [note * 100 for note in NOTES if note * 100 > total]
    return covering[:count]


def _render_panel(request: HttpRequest, desk: Desk, **extra: Any) -> HttpResponse:
    return render(request, "counter/_order.html", _panel(request, desk, **extra))


def _add(
    request: HttpRequest, desk: Desk, item: MenuItem, variant: Variant | None, quantity: int = 1
) -> str:
    """Add to the open order. Returns an error message, or "" when added."""
    if item.hidden or item.category.hidden or (variant is not None and variant.hidden):
        return _("%(name)s is not on the menu.") % {"name": item.name}
    off = _sold_out(desk)
    if (item.pk, None) in off or (variant is not None and (item.pk, variant.pk) in off):
        return _("%(name)s is sold out.") % {"name": item.name}
    if not desk.config.can_bill:
        return _("Billing is stopped until the PC's clock is corrected.")
    with transaction.atomic():
        if _table_bill(_table(request, desk)) is not None:
            return _(
                "This table's bill is printed. To add items, the bill must be cancelled "
                "with the owner PIN."
            )
        order = _order(request, desk)
        if order is None and desk.paused:
            return _("New orders are paused. The owner resumes them with their PIN.")
        order = order or _order(request, desk, create=True)
        assert order is not None
        line = (
            order.lines.filter(
                item=item, variant=variant, note="", ticket__isnull=True, removed=False
            )
            .order_by("position")
            .first()
        )
        if line is not None:
            line.quantity += quantity
            line.save(update_fields=["quantity", "updated_at"])
            return ""
        position = (order.lines.aggregate(m=Max("position"))["m"] or 0) + 1
        OrderLine.objects.create(
            business=desk.business,
            order=order,
            item=item,
            variant=variant,
            name=f"{item.bill_name} · {variant.name}" if variant else item.bill_name,
            unit_price=variant.price if variant else item.price,
            price_includes_gst=item.price_includes_gst,
            gst_rate_bp=item.gst_rate_bp,
            hsn_sac=item.hsn_sac,
            packing_charge=variant.packing_charge if variant else item.packing_charge,
            quantity=quantity,
            position=position,
        )
    return ""


@cashier_view()
def billing(request: HttpRequest, desk: Desk) -> HttpResponse:
    categories = list(
        Category.objects.filter(business=desk.business, hidden=False).prefetch_related(
            "items__variants"
        )
    )
    selected = request.GET.get("category")
    current = next((c for c in categories if str(c.pk) == selected), None) or (
        categories[0] if categories else None
    )
    buttons = _buttons(desk.business.pk, current, _sold_out(desk))
    printed = _bill(desk, request.GET.get("print"))
    reprint = request.GET.get("reprint") == "1"
    kot = _ticket(desk, request.GET.get("kot"))
    context = _panel(request, desk)
    context.update(
        {
            "config": desk.config,
            "categories": categories,
            "current": current,
            "accent": categories.index(current) % 6 if current is not None else 0,
            "buttons": buttons,
            "printed": printed,
            "reprint": reprint,
            "kot": kot,
            "change": request.GET.get("change"),
        }
    )
    if request.headers.get("HX-Request") and request.GET.get("category"):
        return render(request, "counter/_menu.html", context)
    return render(request, "counter/billing.html", context)


@require_POST
@cashier_view()
def add(request: HttpRequest, desk: Desk) -> HttpResponse:
    item = get_object_or_404(MenuItem, pk=request.POST.get("item"), business=desk.business)
    variant = None
    if request.POST.get("variant"):
        variant = get_object_or_404(Variant, pk=request.POST["variant"], item=item)
    error = _add(request, desk, item, variant)
    return _render_panel(request, desk, error=error)


@require_POST
@cashier_view()
def code(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Code box: ``12`` adds item code 12; ``12*3`` adds three. Other text searches names."""
    text = request.POST.get("code", "").strip()
    matches: list[Button] = []
    error = ""
    if not text:
        return _render_panel(request, desk)
    match = _CODE.match(text)
    if match:
        key, typed_quantity = match.groups()
        try:
            quantity = int(typed_quantity or 1)
        except ValueError:  # more digits than Python converts
            quantity = 0
        if not 1 <= quantity <= 999:
            return _render_panel(request, desk, error=_("Quantity must be 1 to 999."))
        variant = (
            Variant.objects.filter(business=desk.business, code__iexact=key, hidden=False)
            .select_related("item")
            .first()
        )
        if variant is not None:
            return _render_panel(
                request, desk, error=_add(request, desk, variant.item, variant, quantity)
            )
        item = MenuItem.objects.filter(
            business=desk.business, code__iexact=key, hidden=False
        ).first()
        if item is not None:
            return _render_panel(request, desk, error=_add(request, desk, item, None, quantity))
    matches = _search(desk, text)
    if not matches:
        error = _("No item with code or name %(text)s.") % {"text": text}
    elif len(matches) == 1:
        error = _add(request, desk, matches[0].item, matches[0].variant)
        matches = []
    return _render_panel(request, desk, error=error, matches=matches)


def _search(desk: Desk, text: str) -> list[Button]:
    items = (
        MenuItem.objects.filter(business=desk.business, hidden=False, category__hidden=False)
        .filter(Q(name__icontains=text) | Q(short_name__icontains=text))
        .prefetch_related("variants")[:20]
    )
    off = _sold_out(desk)
    found: list[Button] = []
    for item in items:
        found.extend(_item_buttons(item, off))
    return found[:12]


@require_POST
@cashier_view()
def line(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    """``action`` is plus, minus, remove or note. Unsent lines change freely, without a PIN.

    A line already sent to the kitchen stays as sent: plus adds a new line for the next
    round, and taking it off needs the owner PIN (``remove_sent``).
    """
    action = request.POST.get("action")
    # The check and the change run in one transaction (BEGIN IMMEDIATE on the counter), so a
    # Send to kitchen from another window cannot land between them.
    with transaction.atomic():
        order = _order(request, desk)
        if order is None:
            return _render_panel(request, desk)
        item_line = get_object_or_404(OrderLine, pk=pk, order=order, removed=False)
        sent = item_line.ticket_id is not None
        if not sent:
            _change_unsent(item_line, action, request.POST.get("note", ""))
    if not sent:
        return _render_panel(request, desk)
    if action == "plus":
        error = _add(request, desk, item_line.item, item_line.variant)
        return _render_panel(request, desk, error=error)
    return _render_panel(
        request, desk, error=_("Sent to the kitchen. Removing it needs the owner PIN.")
    )


def _change_unsent(item_line: OrderLine, action: str | None, note: str) -> None:
    if action == "plus":
        item_line.quantity += 1
        item_line.save(update_fields=["quantity", "updated_at"])
    elif action == "minus" and item_line.quantity > 1:
        item_line.quantity -= 1
        item_line.save(update_fields=["quantity", "updated_at"])
    elif action in ("minus", "remove"):
        item_line.delete()
    elif action == "note":
        item_line.note = note.strip()[:120]
        item_line.save(update_fields=["note", "updated_at"])


@require_POST
@cashier_view()
def bill_type(request: HttpRequest, desk: Desk) -> HttpResponse:
    chosen = request.POST.get("type")
    if chosen in (BillType.GENERAL, BillType.PARCEL):
        request.session.pop(SESSION_TABLE, None)  # back to the walk-in order
        request.session[SESSION_TYPE] = chosen
        order = _order(request, desk)
        if order is not None:
            order.bill_type = chosen
            order.save(update_fields=["bill_type", "updated_at"])
    return _render_panel(request, desk)


@require_POST
@cashier_view()
def clear(request: HttpRequest, desk: Desk) -> HttpResponse:
    error = ""
    with transaction.atomic():  # check and discard together, as in ``line``
        order = _order(request, desk)
        if order is not None and request.POST.get("order") != str(order.pk):
            # Another tab changed the ticket since this one was drawn: show it, clear nothing.
            error = _("The order changed in another window. Check it first.")
        elif order is not None and any(line.ticket_id for line in live_lines(order)):
            error = _("Items were sent to the kitchen. Remove them with the owner PIN first.")
        elif order is not None:
            order.status = Order.Status.DISCARDED
            order.save(update_fields=["status", "updated_at"])
    if error:
        return _render_panel(request, desk, error=error)
    if order is None or order.table_id is None:
        request.session.pop(SESSION_ORDER, None)
    return _render_panel(request, desk)


@require_POST
@cashier_view()
def pay(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Issue the bill (saved before printing), then show the screen ready for the next one."""
    order = _order(request, desk)
    if order is None:
        return _render_panel(request, desk, error=_("Add at least one item."))
    if order.bill_type == BillType.TABLE:
        return _render_panel(request, desk, error=_("Print the table's bill first."))
    if not desk.config.can_bill:
        return _render_panel(
            request, desk, error=_("Billing is stopped until the PC's clock is corrected.")
        )
    received, error = _received(request)
    if error:
        return _render_panel(request, desk, error=error)
    # The total and order on screen are required, so a page from before the order changed
    # (or an old tab without these fields) cannot issue a bill the cashier did not see.
    expected = _shown_total(request)
    if expected is None or request.POST.get("order") != str(order.pk):
        return _render_panel(
            request, desk, error=_("The order changed. Check the new total and pay again.")
        )
    assert desk.cashier is not None and desk.shift is not None
    try:
        issued = issue_bill(
            order, desk.shift, desk.cashier, received=received, expected_total=expected
        )
    except BillingError as exc:
        return _render_panel(request, desk, error=str(exc))
    request.session.pop(SESSION_ORDER, None)
    request.session.pop(SESSION_TYPE, None)  # each new order starts as General
    queue_bill(desk, issued.bill, drawer=True)
    queue_kitchen(desk, issued.ticket)
    return _done("counter-billing", issued.bill, issued.change, issued.ticket)


def _shown_total(request: HttpRequest) -> int | None:
    """The total on the cashier's screen, or None when it is missing or not plain digits."""
    shown = request.POST.get("total", "")
    # At most 12 digits (₹100 crore in paise, 10^11, is 12 digits), so int() cannot fail.
    if shown.isascii() and shown.isdigit() and len(shown) <= 12:
        return int(shown)
    return None


def _received(request: HttpRequest) -> tuple[int | None, str]:
    """Cash received as typed (optional), and an error message if it is not an amount."""
    typed = request.POST.get("received", "").replace(",", "").replace("₹", "").strip()
    if not typed:
        return None, ""
    try:
        return rupees_to_paise(typed), ""
    except (TypeError, ValueError):
        return None, _("Enter the cash received like 500.")


def _done(
    page: str,
    bill: Bill | None = None,
    change: int | None = None,
    ticket: KitchenTicket | None = None,
    paid: bool = False,
) -> HttpResponse:
    """Load ``page`` showing what was saved, printing the bill and/or kitchen ticket."""
    query = []
    if bill is not None:
        query.append(f"{'paid' if paid else 'print'}={bill.pk}")
    if change is not None:
        query.append(f"change={change}")
    if ticket is not None:
        query.append(f"kot={ticket.pk}")
    response = HttpResponse(status=204)
    response["HX-Redirect"] = reverse(page) + ("?" + "&".join(query) if query else "")
    return response


# Tables and kitchen (US4) ----------------------------------------------------------------


def _bill(desk: Desk, bill_id: str | None) -> Bill | None:
    """This counter's bill named in the address, or None."""
    try:
        pk = UUID(bill_id or "")
    except ValueError:
        return None
    return Bill.objects.filter(pk=pk, counter=desk.counter).first()


def _ticket(desk: Desk, ticket_id: str | None) -> KitchenTicket | None:
    """This counter's kitchen ticket named in the address, or None."""
    try:
        pk = UUID(ticket_id or "")
    except ValueError:
        return None
    return KitchenTicket.objects.filter(pk=pk, counter=desk.counter).first()


def _same_order(request: HttpRequest, order: Order | None) -> bool:
    """The order the cashier's screen was drawn for is still the one open."""
    return order is not None and request.POST.get("order") == str(order.pk)


@require_POST
@cashier_view()
def send(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Send to kitchen: one ticket with only the new lines, then back to the tables."""
    order = _order(request, desk)
    if not _same_order(request, order):
        return _render_panel(request, desk, error=_("The order changed. Check it first."))
    assert order is not None and desk.cashier is not None
    try:
        ticket = kitchen.send_to_kitchen(order, desk.cashier)
    except KitchenError as exc:
        return _render_panel(request, desk, error=str(exc))
    queue_kitchen(desk, ticket)
    return _done("counter-tables", ticket=ticket)


@require_POST
@cashier_view()
def print_table_bill(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Print bill for a table: issued unpaid, unsent items sent with it (US4 scenario 4)."""
    order = _order(request, desk)
    expected = _shown_total(request)
    if not _same_order(request, order) or expected is None:
        return _render_panel(
            request, desk, error=_("The order changed. Check the new total and print again.")
        )
    assert order is not None and desk.cashier is not None and desk.shift is not None
    if order.bill_type != BillType.TABLE:
        return _render_panel(request, desk, error=_("Only table bills are printed before cash."))
    if not desk.config.can_bill:
        return _render_panel(
            request, desk, error=_("Billing is stopped until the PC's clock is corrected.")
        )
    try:
        issued = issue_bill(order, desk.shift, desk.cashier, expected_total=expected, pay=False)
    except BillingError as exc:
        return _render_panel(request, desk, error=str(exc))
    queue_bill(desk, issued.bill)
    queue_kitchen(desk, issued.ticket)
    return _done("counter-tables", issued.bill, ticket=issued.ticket)


@require_POST
@cashier_view()
def table_cash(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Record cash for a printed table bill; the table becomes free (US4 scenario 5)."""
    bill = _table_bill(_table(request, desk))
    if bill is None or request.POST.get("bill") != str(bill.pk):
        return _render_panel(request, desk, error=_("This bill is already paid."))
    received, error = _received(request)
    if error:
        return _render_panel(request, desk, error=error)
    try:
        paid = record_payment(bill, received)
    except BillingError as exc:
        return _render_panel(request, desk, error=str(exc))
    request.session.pop(SESSION_TABLE, None)
    if not desk.page_bill:
        print_queue.enqueue("bill", PrintJob.Kind.DRAWER, paid.bill.pk, drawer=True)
    return _done("counter-tables", paid.bill, paid.change, paid=True)


@require_POST
@cashier_view()
def remove_sent(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    """Take a sent item off with the owner PIN and a reason; a CANCELLED ticket prints."""
    order = _order(request, desk)
    if order is None:
        return _render_panel(request, desk)
    item_line = get_object_or_404(OrderLine, pk=pk, order=order, removed=False)
    try:
        quantity = int(request.POST.get("quantity", "1"))
    except ValueError:
        quantity = 0
    reason = request.POST.get("reason", "")
    if not reason.strip():
        return _render_panel(request, desk, error=_("Write the reason for removing it."))
    approver = desks.owner_approval(desk.config, desk.counter, request.POST.get("pin", ""))
    if approver is None:
        if desks.pin_locked(desk.config):
            error = _("Too many wrong PINs. Try again in 5 minutes.")
        else:
            error = _("Wrong owner PIN.")
        return _render_panel(request, desk, error=error)
    assert desk.cashier is not None
    try:
        ticket = kitchen.remove_sent(
            item_line, quantity, desk.cashier, approver, reason, desk.counter
        )
    except KitchenError as exc:
        return _render_panel(request, desk, error=str(exc))
    if not desk.counter.prints_kitchen:
        return _render_panel(request, desk)
    queue_kitchen(desk, ticket)
    return _render_panel(request, desk, kot=ticket)


@require_POST
@cashier_view()
def move(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Move the table's order to a free table (US4 scenario 6)."""
    order = _order(request, desk)
    if not _same_order(request, order):
        return _render_panel(request, desk, error=_("The order changed. Check it first."))
    assert order is not None and desk.cashier is not None
    table = None
    with contextlib.suppress(ValueError):
        chosen = UUID(request.POST.get("table", ""))
        table = Table.objects.filter(pk=chosen, business=desk.business).first()
    if table is None:
        return _render_panel(request, desk, error=_("Choose a free table."))
    try:
        kitchen.move_order(order, table, desk.cashier, desk.counter)
    except KitchenError as exc:
        return _render_panel(request, desk, error=str(exc))
    request.session[SESSION_TABLE] = str(table.pk)
    return _render_panel(request, desk, notice=_("Moved to %(table)s.") % {"table": table.name})


@cashier_view()
def tables(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Each table: free, ordering or bill printed, with total and minutes open (scenario 1)."""
    now = timezone.now()
    composition = desk.business.gst_scheme == Business.GstScheme.COMPOSITION
    visible = _visible_tables(desk)
    orders = {
        order.table_id: order
        for order in Order.objects.filter(
            business=desk.business, table__isnull=False, status__in=Order.TAKEN
        ).order_by("created_at")
    }
    bills = {
        bill.order_id: bill
        for bill in Bill.objects.filter(
            order__in=[o for o in orders.values() if o.status == "billed"],
            cancellation__isnull=True,
        )
    }
    lines_of: dict[Any, list[OrderLine]] = {}
    for one in OrderLine.objects.filter(
        order__in=[o for o in orders.values() if o.status == Order.Status.OPEN], removed=False
    ).order_by("position", "created_at"):
        lines_of.setdefault(one.order_id, []).append(one)  # one query for every open table
    areas: dict[Any, dict[str, Any]] = {}
    for table in visible:
        order = orders.get(table.pk)
        state, total, minutes = "free", 0, None
        if order is not None:
            minutes = max(0, int((now - order.created_at).total_seconds() // 60))
            bill = bills.get(order.pk)
            if order.status == Order.Status.BILLED and bill is not None:
                state, total = "billed", bill.total
            else:
                state = "ordering"
                inputs = [given for _, given in bill_inputs(lines_of.get(order.pk, []))]
                total = calc.bill_amounts(inputs, BillType.TABLE, composition, order.discount).total
        area = areas.setdefault(table.area_id, {"area": table.area, "tables": []})
        area["tables"].append({"table": table, "state": state, "total": total, "minutes": minutes})
    printed = _bill(desk, request.GET.get("print"))
    paid = _bill(desk, request.GET.get("paid"))
    kot = _ticket(desk, request.GET.get("kot"))
    return render(
        request,
        "counter/tables.html",
        {
            "desk": desk,
            "config": desk.config,
            "areas": list(areas.values()),
            "printed": printed,
            "paid": paid,
            "kot": kot,
            "change": request.GET.get("change"),
        },
    )


@require_POST
@cashier_view()
def table_open(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    table = get_object_or_404(Table, pk=pk, business=desk.business)
    request.session[SESSION_TABLE] = str(table.pk)
    return redirect("counter-billing")


@xframe_options_sameorigin  # printed from a hidden frame
@cashier_view(needs_shift=False)
def kitchen_print(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    ticket = get_object_or_404(KitchenTicket, pk=pk, counter=desk.counter)
    return render(
        request,
        "counter/kitchen_print.html",
        {
            "desk": desk,
            "ticket": ticket,
            "width": desk.config.paper_width_mm,
            "auto": request.GET.get("auto") == "1",
        },
    )


# Printing and recent bills ---------------------------------------------------------------


@xframe_options_sameorigin  # printed from a hidden frame on the billing screen
@cashier_view(needs_shift=False)
def bill_print(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    bill = get_object_or_404(Bill, pk=pk, counter=desk.counter)
    if not reprint_allowed(request, desk, bill):
        return HttpResponse(_("Bills from earlier shifts are reprinted with the owner PIN."))
    printed_before = note_print(desk, bill)
    return render(
        request,
        "counter/bill_print.html",
        {
            "desk": desk,
            "bill": bill,
            "lines": [
                {
                    "name": bl.name,
                    "is_packing": bl.is_packing,
                    "note": bl.note,
                    "quantity": bl.quantity,
                    "unit_price": bl.unit_price,
                    "amount": bl.unit_price * bl.quantity,
                    "discount": bl.discount,
                }
                for bl in bill.lines.all()
            ],
            "payment": bill.payments.first(),
            "duplicate": printed_before,
            "cancel": getattr(bill, "cancellation", None),
            "ticket": _ticket(desk, request.GET.get("kot")),
            "by_rate": _by_rate(bill),
            "width": desk.config.paper_width_mm,
            "auto": request.GET.get("auto") == "1",
        },
    )


def note_print(desk: Desk, bill: Bill) -> bool:
    """Record a print of ``bill`` in the audit log. Returns True when it is a reprint.

    The first print of a bill is recorded as bill.printed; every later one, including a
    refresh of the billing screen, is a reprint and recorded as one.
    """
    printed_before = AuditEvent.objects.filter(
        business_id=desk.business.pk,
        action__in=("bill.printed", "bill.reprinted"),
        object_type=Bill._meta.label,
        object_id=str(bill.pk),
    ).exists()
    audit.record(
        desk.business.pk,
        "bill.reprinted" if printed_before else "bill.printed",
        bill,
        staff=desk.cashier,
        counter=desk.counter,
        after={"number": bill.number},
    )
    return printed_before


def queue_bill(desk: Desk, bill: Bill, *, drawer: bool = False) -> PrintJob | None:
    """Send ``bill`` to the thermal bill printer; None when bills print from the window.

    A cancelled bill prints CANCELLED, any other bill printed before prints DUPLICATE.
    """
    if desk.page_bill:
        return None
    printed_before = note_print(desk, bill)
    copy = "duplicate" if printed_before else ""
    return print_queue.bill(bill, drawer=drawer and not printed_before, copy=copy)


def queue_kitchen(desk: Desk, ticket: KitchenTicket | None) -> PrintJob | None:
    """Send a kitchen ticket to its thermal printer; None when it prints from the window,
    or when this counter does not print kitchen tickets (the order is still marked sent)."""
    if ticket is None or not desk.counter.prints_kitchen or desk.page_kitchen:
        return None
    return print_queue.kitchen(ticket)


def reprint_allowed(request: HttpRequest, desk: Desk, found: Bill) -> bool:
    """Whether ``found`` may print now: this shift's bill, or one the owner just allowed.

    An allowed bill from an earlier shift prints once; another copy needs the PIN again.
    """
    if desk.shift is not None and found.shift_id == desk.shift.pk:
        return True
    allowed = request.session.get(SESSION_REPRINT, [])
    if str(found.pk) not in allowed:
        return False
    request.session[SESSION_REPRINT] = [one for one in allowed if one != str(found.pk)]
    return True


def _by_rate(bill: Bill) -> list[dict[str, int]]:
    rates: dict[int, dict[str, int]] = {}
    for bill_line in bill.lines.all():
        row = rates.setdefault(
            bill_line.gst_rate_bp,
            {
                "rate_bp": bill_line.gst_rate_bp,
                "half_bp": bill_line.gst_rate_bp // 2,
                "taxable": 0,
                "cgst": 0,
                "sgst": 0,
            },
        )
        row["taxable"] += bill_line.taxable
        row["cgst"] += bill_line.cgst
        row["sgst"] += bill_line.sgst
    return [rates[key] for key in sorted(rates)]


@cashier_view()
def recent(request: HttpRequest, desk: Desk) -> HttpResponse:
    assert desk.shift is not None
    bills = (
        Bill.objects.filter(shift=desk.shift)
        .select_related("cancellation")
        .prefetch_related("payments")
        .order_by("-sequence")[:50]
    )
    jobs = {} if desk.page_bill else print_queue.latest(bill.pk for bill in bills)
    rows = [{"bill": bill, "job": jobs.get(bill.pk)} for bill in bills]
    return render(
        request,
        "counter/recent.html",
        {"desk": desk, "bills": bills, "rows": rows, "config": desk.config},
    )


# Sold out --------------------------------------------------------------------------------


@cashier_view()
def sold_out(request: HttpRequest, desk: Desk) -> HttpResponse:
    if request.method == "POST":
        item = get_object_or_404(MenuItem, pk=request.POST.get("item"), business=desk.business)
        variant = None
        if request.POST.get("variant"):
            variant = get_object_or_404(Variant, pk=request.POST["variant"], item=item)
        state = request.POST.get("state")
        if state in SoldOutSwitch.State.values:
            assert desk.cashier is not None
            SoldOutSwitch.objects.create(
                business=desk.business,
                counter=desk.counter,
                item=item,
                variant=variant,
                state=state,
                business_day=_today(desk),
                staff=desk.cashier,
            )
        return redirect("counter-sold-out")
    categories = list(
        Category.objects.filter(business=desk.business, hidden=False).prefetch_related(
            "items__variants"
        )
    )
    off = _sold_out(desk)
    rows = [(category, _buttons(desk.business.pk, category, off)) for category in categories]
    return render(
        request, "counter/sold_out.html", {"desk": desk, "rows": rows, "config": desk.config}
    )
