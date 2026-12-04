"""Shift page, cash out, close shift, close day and pause at the counter (US6, FR-013b/c).

The shift page shows the cash the drawer should hold and takes cash outs. Closing counts the
notes; the shift report prints from the shift-open screen that follows. Close day, pause and
resume need the owner PIN.
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from tn25.billing import shifts
from tn25.billing.models import CashOut, DayEvent, Shift
from tn25.billing.shifts import ShiftError
from tn25.counter import cashier as desks
from tn25.counter.cashier import Desk, cashier_view
from tn25.counter.control_views import amount
from tn25.printing import queue as print_queue
from tn25.printing.models import PrintJob

COINS = re.compile(r"\d{1,9}(\.\d{1,2})?")


def _shift_page(request: HttpRequest, desk: Desk, **extra: Any) -> HttpResponse:
    assert desk.shift is not None
    return render(
        request,
        "counter/shift.html",
        {
            "desk": desk,
            "config": desk.config,
            "cash": shifts.cash(desk.shift),
            "cash_outs": list(CashOut.objects.filter(shift=desk.shift).select_related("staff")),
            "unpaid": shifts.unpaid_bills(desk.shift),
            **extra,
        },
    )


@cashier_view()
def shift(request: HttpRequest, desk: Desk) -> HttpResponse:
    return _shift_page(
        request,
        desk,
        notice=request.GET.get("notice") == "out",
        pin_error=request.GET.get("pin_error") == "1",
    )


@require_POST
@cashier_view()
def cash_out(request: HttpRequest, desk: Desk) -> HttpResponse:
    assert desk.shift is not None and desk.cashier is not None
    paise = amount(request.POST.get("amount", ""))
    if not paise:
        return _shift_page(request, desk, error=_("Enter the amount taken out, like 200."))
    try:
        shifts.cash_out(desk.shift, desk.cashier, paise, request.POST.get("reason", ""))
    except ShiftError as exc:
        return _shift_page(request, desk, error=str(exc))
    return redirect(reverse("counter-shift") + "?notice=out")


@require_POST
@cashier_view(needs_shift=False)
def pause(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Pause (``state=pause``) or resume new orders with the owner PIN (FR-013c)."""
    back = reverse("counter-shift" if desk.shift is not None else "counter-shift-open")
    approver, _error = desks.approve(desk, request.POST.get("pin", ""))
    if approver is None:
        return redirect(f"{back}?pin_error=1")
    assert desk.cashier is not None
    shifts.set_paused(
        desk.counter,
        desk.cashier,
        approver,
        request.POST.get("state") == "pause",
        desk.business.day_cutoff,
    )
    return redirect(back)


NOTE_FIELDS = [(note, f"n{note}") for note in shifts.NOTES]


def _close_page(request: HttpRequest, desk: Desk, **extra: Any) -> HttpResponse:
    assert desk.shift is not None
    typed = {name: request.POST.get(name, "") for _, name in NOTE_FIELDS}
    return render(
        request,
        "counter/shift_close.html",
        {
            "desk": desk,
            "config": desk.config,
            "cash": shifts.cash(desk.shift),
            "unpaid": shifts.unpaid_bills(desk.shift),
            "notes": [(note, name, typed.get(name, "")) for note, name in NOTE_FIELDS],
            "coins": request.POST.get("coins", ""),
            "reason": request.POST.get("reason", ""),
            **extra,
        },
    )


@cashier_view()
def close(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Note-wise count against the expected cash, then the shift report (US6 2-5)."""
    if request.method != "POST":
        return _close_page(request, desk)
    assert desk.shift is not None and desk.cashier is not None
    notes: dict[int, int] = {}
    for note, name in NOTE_FIELDS:
        typed = request.POST.get(name, "").strip()
        if typed and (not typed.isdecimal() or len(typed) > 5):
            return _close_page(request, desk, error=_("Enter how many of each note, like 4."))
        notes[note] = int(typed or 0)
    # The same rule as the live count on the page (T540): digits, then up to 2 decimals.
    typed_coins = re.sub(r"[,₹\s]", "", request.POST.get("coins", ""))
    if typed_coins and not COINS.fullmatch(typed_coins):
        return _close_page(request, desk, error=_("Enter the coins like 35 or 35.50."))
    coins = amount(typed_coins) or 0
    try:
        shifts.close_shift(desk.shift, desk.cashier, notes, coins, request.POST.get("reason", ""))
    except ShiftError as exc:
        return _close_page(request, desk, error=str(exc))
    print_queue.enqueue("bill", PrintJob.Kind.SHIFT_REPORT, desk.shift.pk)
    return redirect(reverse("counter-shift-open") + f"?report={desk.shift.pk}")


@require_POST
@cashier_view(needs_shift=False)
def close_day(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Close the business day early with the owner PIN; the day report prints (FR-013b)."""
    page = reverse("counter-shift-open")
    approver, _error = desks.approve(desk, request.POST.get("pin", ""))
    if approver is None:
        return redirect(f"{page}?pin_error=1")
    assert desk.cashier is not None
    try:
        event = shifts.close_day(desk.counter, desk.cashier, approver, desk.business.day_cutoff)
    except ShiftError as exc:
        request.session["day_error"] = str(exc)
        return redirect(page)
    print_queue.enqueue("bill", PrintJob.Kind.DAY_REPORT, event.pk)
    return redirect(f"{page}?day={event.pk}")


def _uuid(text: str | None) -> UUID | None:
    try:
        return UUID(text or "")
    except ValueError:
        return None


def shift_open_extra(request: HttpRequest, desk: Desk) -> dict[str, Any]:
    """What the shift-open screen shows after a close: the report to print, or an error."""
    closed = None
    pk = _uuid(request.GET.get("report"))
    if pk is not None:
        closed = (
            Shift.objects.filter(pk=pk, counter=desk.counter, status=Shift.Status.CLOSED)
            .select_related("count")
            .first()
        )
    day = None
    pk = _uuid(request.GET.get("day"))
    if pk is not None:
        day = DayEvent.objects.filter(pk=pk, counter=desk.counter, kind=DayEvent.Kind.CLOSE).first()
    return {
        "closed": closed,
        "day_closed": day,
        "day_error": request.session.pop("day_error", ""),
        "pin_error": request.GET.get("pin_error") == "1",
        "next_day": shifts.counter_day(desk.counter, timezone.now(), desk.business.day_cutoff),
    }


@xframe_options_sameorigin
@cashier_view(needs_shift=False)
def shift_report(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    closed = get_object_or_404(
        Shift.objects.select_related("opened_by", "closed_by"), pk=pk, counter=desk.counter
    )
    return render(
        request,
        "counter/report_print.html",
        {
            "desk": desk,
            "shift": closed,
            "count": getattr(closed, "count", None),
            "cash": shifts.cash(closed),
            "report": shifts.shift_report(closed),
            "width": desk.config.paper_width_mm,
            "auto": request.GET.get("auto") == "1",
        },
    )


@xframe_options_sameorigin
@cashier_view(needs_shift=False)
def day_report(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    event = get_object_or_404(DayEvent, pk=pk, counter=desk.counter, kind=DayEvent.Kind.CLOSE)
    day_shifts = list(
        Shift.objects.filter(counter=desk.counter, business_day=event.business_day)
        .select_related("count", "opened_by")
        .order_by("created_at")
    )
    return render(
        request,
        "counter/report_print.html",
        {
            "desk": desk,
            "day": event,
            "shifts": day_shifts,
            "report": shifts.day_report(desk.counter, event.business_day),
            "width": desk.config.paper_width_mm,
            "auto": request.GET.get("auto") == "1",
        },
    )
