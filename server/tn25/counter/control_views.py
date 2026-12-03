"""Owner-approved actions at the counter: discount, cancel, reprint and credit notes (US5).

Each one asks for the owner PIN (shared 5-tries lockout) and a reason, then calls
``tn25.billing.control``. Reprints of a bill from this shift need no PIN and print DUPLICATE.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.db.models import Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from tn25.audit import log as audit
from tn25.billing import control
from tn25.billing.control import ControlError
from tn25.billing.models import Bill, CreditNote, Shift
from tn25.core.money import rupees_to_paise
from tn25.counter import cashier as desks
from tn25.counter.billing_views import (
    SESSION_REPRINT,
    _order,
    _render_panel,
    _same_order,
    queue_bill,
)
from tn25.counter.cashier import Desk, cashier_view
from tn25.printing import queue as print_queue
from tn25.printing.models import PrintJob

MOST = 10**12  # paise (₹1,000 crore): more than any typed amount should be


def amount(text: str) -> int | None:
    """Rupees as typed (``250``, ``1,000.50``) in paise, or None if it is not an amount.

    The same parse turns a typed percent (``12.5``) into basis points.
    """
    typed = text.replace(",", "").replace("₹", "").replace("%", "").strip()
    if not typed:
        return None
    try:
        value = rupees_to_paise(typed)
    except (TypeError, ValueError):
        return None
    return value if 0 <= value <= MOST else None


# Discount on the order (T420) ------------------------------------------------------------


@require_POST
@cashier_view()
def discount(request: HttpRequest, desk: Desk) -> HttpResponse:
    order = _order(request, desk)
    if not _same_order(request, order):
        return _render_panel(request, desk, error=_("The order changed. Check it first."))
    assert order is not None and desk.cashier is not None
    kind = request.POST.get("kind", "")
    value = amount(request.POST.get("value", ""))
    if value is None or value == 0:
        return _render_panel(request, desk, error=_("Enter the discount, like 10 or 50."))
    reason = request.POST.get("reason", "")
    if not reason.strip():
        return _render_panel(request, desk, error=_("Write the reason."))
    approver, error = desks.approve(desk, request.POST.get("pin", ""))
    if approver is None:
        return _render_panel(request, desk, error=error)
    try:
        control.set_discount(order, kind, value, desk.cashier, approver, reason, desk.counter)
    except ControlError as exc:
        return _render_panel(request, desk, error=str(exc))
    return _render_panel(request, desk, notice=_("Discount approved."))


@require_POST
@cashier_view()
def discount_clear(request: HttpRequest, desk: Desk) -> HttpResponse:
    order = _order(request, desk)
    if not _same_order(request, order):
        return _render_panel(request, desk, error=_("The order changed. Check it first."))
    assert order is not None and desk.cashier is not None
    control.clear_discount(order, desk.cashier, desk.counter)
    return _render_panel(request, desk)


# Finding a bill, cancel, reprint, credit note (T421) -------------------------------------


def _counter_bill(desk: Desk, pk: UUID) -> Bill:
    return get_object_or_404(
        Bill.objects.select_related("shift", "cashier"), pk=pk, counter=desk.counter
    )


@cashier_view(needs_shift=False)
def find(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Find a bill of this counter by its number, or by the last digits of it."""
    text = request.GET.get("number", "").strip()
    if not text:
        return redirect("counter-recent")
    bills = Bill.objects.filter(counter=desk.counter)
    if text.isdigit() and len(text) <= 9:
        found = bills.filter(Q(sequence=int(text)) | Q(number__iexact=text))
    else:
        found = bills.filter(number__iexact=text)
    bill = found.order_by("-financial_year", "-sequence").first()
    if bill is None:
        return render(
            request,
            "counter/bill.html",
            {"desk": desk, "config": desk.config, "missing": text},
        )
    return redirect("counter-bill", pk=bill.pk)


def _bill_page(request: HttpRequest, desk: Desk, bill: Bill, **extra: Any) -> HttpResponse:
    done = control.credited(bill)
    lines = [
        {
            "line": line,
            "value": line.unit_price * line.quantity,
            "credited": done.get(line.pk, 0),
            "left": line.quantity - done.get(line.pk, 0),
        }
        for line in bill.lines.all()
    ]
    shift_open = bill.shift.status == Shift.Status.OPEN
    paid = bill.payments.exists()
    cancel = getattr(bill, "cancellation", None)
    context = {
        "desk": desk,
        "config": desk.config,
        "bill": bill,
        "lines": lines,
        "cancel": cancel,
        "paid": paid,
        "this_shift": desk.shift is not None and bill.shift_id == desk.shift.pk,
        "can_cancel": cancel is None and shift_open,
        "can_credit": cancel is None and not shift_open and paid and any(r["left"] for r in lines),
        "credit_notes": list(bill.credit_notes.all()),
        "printing": _printing(request, desk),
        "credit_printing": _credit(desk, request.GET.get("credit")),
        "queued": request.GET.get("queued") == "1",
        "job": print_queue.latest([bill.pk]).get(bill.pk),
        **extra,
    }
    return render(request, "counter/bill.html", context)


def _printing(request: HttpRequest, desk: Desk) -> Bill | None:
    try:
        pk = UUID(request.GET.get("print", ""))
    except ValueError:
        return None
    return Bill.objects.filter(pk=pk, counter=desk.counter).first()


def _credit(desk: Desk, credit_id: str | None) -> CreditNote | None:
    try:
        pk = UUID(credit_id or "")
    except ValueError:
        return None
    return CreditNote.objects.filter(pk=pk, counter=desk.counter).first()


@cashier_view(needs_shift=False)
def bill(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    return _bill_page(request, desk, _counter_bill(desk, pk))


@require_POST
@cashier_view()
def cancel(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    """Cancel with the owner PIN and a reason; a CANCELLED copy prints (US5 scenario 1)."""
    found = _counter_bill(desk, pk)
    reason = request.POST.get("reason", "")
    if not reason.strip():
        return _bill_page(request, desk, found, error=_("Write the reason."))
    approver, error = desks.approve(desk, request.POST.get("pin", ""))
    if approver is None:
        return _bill_page(request, desk, found, error=error)
    assert desk.cashier is not None
    try:
        done = control.cancel_bill(found, desk.cashier, approver, reason, desk.counter)
    except ControlError as exc:
        return _bill_page(request, desk, found, error=str(exc))
    query = f"?print={found.pk}&cancelled=1"
    if queue_bill(desk, found) is not None:
        query = "?queued=1&cancelled=1"
    if done.reopened:
        query += "&reopened=1"
    return redirect(reverse("counter-bill", args=[found.pk]) + query)


@require_POST
@cashier_view(needs_shift=False)
def reprint(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    """Reprint a bill from an earlier shift: owner PIN and reason (FR-024)."""
    found = _counter_bill(desk, pk)
    if desk.shift is not None and found.shift_id == desk.shift.pk:
        return redirect(reverse("counter-bill", args=[found.pk]) + f"?print={found.pk}")
    reason = request.POST.get("reason", "").strip()[:200]
    if not reason:
        return _bill_page(request, desk, found, error=_("Write the reason."))
    approver, error = desks.approve(desk, request.POST.get("pin", ""))
    if approver is None:
        return _bill_page(request, desk, found, error=error)
    allowed = [*request.session.get(SESSION_REPRINT, [])[-9:], str(found.pk)]
    request.session[SESSION_REPRINT] = allowed
    audit.record(
        desk.business.pk,
        "bill.reprint_approved",
        found,
        staff=approver,
        counter=desk.counter,
        after={"number": found.number, "cashier": str(desk.cashier.pk) if desk.cashier else ""},
        reason=reason,
    )
    if not desk.page_bill:
        request.session[SESSION_REPRINT] = allowed[:-1]  # the copy goes to the printer now
        queue_bill(desk, found)
        return redirect(reverse("counter-bill", args=[found.pk]) + "?queued=1")
    return redirect(reverse("counter-bill", args=[found.pk]) + f"?print={found.pk}")


@require_POST
@cashier_view()
def credit(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    """Credit note for chosen quantities of a bill from a closed shift (US5 scenario 4)."""
    found = _counter_bill(desk, pk)
    quantities: dict[Any, int] = {}
    for line in found.lines.all():
        typed = request.POST.get(f"q-{line.pk}", "").strip()
        if typed:
            if not typed.isdigit() or len(typed) > 4:
                return _bill_page(request, desk, found, error=_("Enter whole quantities."))
            quantities[line.pk] = int(typed)
    reason = request.POST.get("reason", "")
    if not reason.strip():
        return _bill_page(request, desk, found, error=_("Write the reason."))
    if not any(quantities.values()):
        return _bill_page(request, desk, found, error=_("Choose what to refund."))
    approver, error = desks.approve(desk, request.POST.get("pin", ""))
    if approver is None:
        return _bill_page(request, desk, found, error=error)
    assert desk.cashier is not None and desk.shift is not None
    try:
        note = control.credit_note(
            found, quantities, desk.shift, desk.cashier, approver, reason, desk.counter
        )
    except ControlError as exc:
        return _bill_page(request, desk, found, error=str(exc))
    queued = print_queue.enqueue("bill", PrintJob.Kind.CREDIT_NOTE, note.pk)
    suffix = "&queued=1" if queued is not None else ""
    return redirect(reverse("counter-bill", args=[found.pk]) + f"?credit={note.pk}{suffix}")


@xframe_options_sameorigin  # printed from a hidden frame
@cashier_view(needs_shift=False)
def credit_print(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    note = get_object_or_404(
        CreditNote.objects.select_related("bill", "approved_by", "staff"),
        pk=pk,
        counter=desk.counter,
    )
    return render(
        request,
        "counter/credit_print.html",
        {
            "desk": desk,
            "note": note,
            "lines": list(note.lines.all()),
            "width": desk.config.paper_width_mm,
            "auto": request.GET.get("auto") == "1",
        },
    )
