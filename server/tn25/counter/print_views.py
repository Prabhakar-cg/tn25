"""Printing from the cashier's screens when a thermal printer is set up (M5, US7).

Print again sends a copy to the print queue; Retry puts a print that failed back in the
queue (no PIN, US7 scenario 3); the status strip shows prints that failed, so the cashier
sees "Not printed" within seconds wherever they are.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from django import forms
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST
from PIL import Image

from tn25.audit import log as audit
from tn25.billing.models import Bill, CreditNote
from tn25.counter import cashier as desks
from tn25.counter.billing_views import queue_bill, reprint_allowed
from tn25.counter.cashier import Desk, cashier_view
from tn25.printing import queue as print_queue
from tn25.printing import raster
from tn25.printing.models import PrinterProfile, PrintJob
from tn25.printing.transports import PrinterError, windows_printers


def _back(request: HttpRequest, fallback: str) -> HttpResponse:
    """Back to the counter page the form was on, rebuilt from our own URLs, never elsewhere."""
    parts = urlsplit(request.POST.get("next", ""))
    if parts.scheme or parts.netloc:
        return redirect(fallback)
    try:
        match = resolve(parts.path)
    except Resolver404:
        return redirect(fallback)
    if not (match.url_name or "").startswith("counter-"):
        return redirect(fallback)
    target = reverse(match.url_name, args=match.args, kwargs=match.kwargs)
    return redirect(target + ("?queued=1" if parts.query == "queued=1" else ""))


def status_context(desk: Desk) -> dict[str, Any]:
    """Prints that failed, each with what it was ("Bill A/26-27/000012", "Kitchen ticket")."""
    jobs = [] if desk.page_bill and desk.page_kitchen else print_queue.failed_jobs()
    numbers = dict(
        Bill.objects.filter(
            pk__in=[job.object_id for job in jobs if job.kind == PrintJob.Kind.BILL]
        ).values_list("pk", "number")
    )
    failed = []
    for job in jobs:
        label = job.get_kind_display()
        if job.object_id in numbers:
            label = _("Bill %(number)s") % {"number": numbers[job.object_id]}
        failed.append({"job": job, "label": label})
    return {"desk": desk, "failed": failed}


@cashier_view(needs_shift=False)
def status(request: HttpRequest, desk: Desk) -> HttpResponse:
    """The "Not printed" strip, polled by the screens every few seconds."""
    return render(request, "counter/_print_status.html", status_context(desk))


@require_POST
@cashier_view(needs_shift=False)
def retry(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    job = get_object_or_404(PrintJob, pk=pk)
    print_queue.retry(job)
    if request.headers.get("HX-Request"):
        return render(request, "counter/_print_status.html", status_context(desk))
    return _back(request, reverse("counter-recent"))


@require_POST
@cashier_view(needs_shift=False)
def print_again(request: HttpRequest, desk: Desk, pk: UUID) -> HttpResponse:
    """A copy of a bill from this shift (DUPLICATE, no PIN) or of a credit note."""
    fallback = reverse("counter-recent")
    if request.POST.get("kind") == "credit":
        note = get_object_or_404(CreditNote, pk=pk, counter=desk.counter)
        page = reverse("counter-bill", args=[note.bill_id])
        if print_queue.enqueue("bill", PrintJob.Kind.CREDIT_NOTE, note.pk) is None:
            return redirect(f"{page}?credit={note.pk}")  # page mode: print from the window
        audit.record(
            desk.business.pk,
            "credit_note.reprinted",
            note,
            staff=desk.cashier,
            counter=desk.counter,
            after={"number": note.number},
        )
        return redirect(page + "?queued=1")
    found = get_object_or_404(Bill, pk=pk, counter=desk.counter)
    if not reprint_allowed(request, desk, found):
        return HttpResponse(_("Bills from earlier shifts are reprinted with the owner PIN."))
    if desk.page_bill:
        return redirect(reverse("counter-bill", args=[found.pk]) + f"?print={found.pk}")
    queue_bill(desk, found)
    if request.headers.get("HX-Request"):
        return HttpResponse(_("Sent to the printer."))
    return _back(request, fallback)


# Printer setup (T520) -----------------------------------------------------------------------

MAX_LOGO_BYTES = 2 * 1024 * 1024


class PrinterForm(forms.ModelForm[PrinterProfile]):
    class Meta:
        model = PrinterProfile
        fields = ["connection", "windows_name", "host", "port", "width_mm", "cutter", "drawer"]
        widgets = {"connection": forms.RadioSelect}

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        connection = data.get("connection")
        if connection == PrinterProfile.Connection.NETWORK and not data.get("host"):
            self.add_error("host", _("Enter the printer's IP address, like 192.168.1.50."))
        if connection == PrinterProfile.Connection.WINDOWS_RAW and not data.get("windows_name"):
            self.add_error("windows_name", _("Choose the printer as Windows names it."))
        port = data.get("port")
        if port is not None and not 1 <= port <= 65535:
            self.add_error("port", _("The port is a number from 1 to 65535, usually 9100."))
        return data


def _snapshot(found: PrinterProfile | None) -> dict[str, Any]:
    if found is None:
        return {}
    return {
        "connection": found.connection,
        "windows_name": found.windows_name,
        "host": found.host,
        "port": found.port,
        "width_mm": found.width_mm,
        "cutter": found.cutter,
        "drawer": found.drawer,
        "logo": bool(found.logo),
    }


def _role(role: str) -> str:
    if role not in PrinterProfile.Role.values:
        raise Http404
    return role


def _setup_page(request: HttpRequest, desk: Desk, **extra: Any) -> HttpResponse:
    found = {p.role: p for p in PrinterProfile.objects.all()}
    forms_by_role = extra.pop("forms", {})
    cards = []
    for role, label in PrinterProfile.Role.choices:
        current = found.get(role)
        form = forms_by_role.get(role) or PrinterForm(
            instance=current, initial={} if current else {"width_mm": desk.config.paper_width_mm}
        )
        cards.append({"role": role, "label": label, "profile": current, "form": form})
    context = {
        "desk": desk,
        "config": desk.config,
        "cards": cards,
        "windows": windows_printers(),
        **extra,
    }
    return render(request, "counter/printers.html", context)


@cashier_view(needs_shift=False)
def printers(request: HttpRequest, desk: Desk) -> HttpResponse:
    """Bill and kitchen printer setup; saving needs the owner PIN (US7)."""
    return _setup_page(
        request,
        desk,
        notice=request.GET.get("saved") == "1",
        test_page=request.GET.get("test_page") == "1",
    )


def _logo(upload: Any, dots: int) -> tuple[bytes | None, str]:
    if upload.size > MAX_LOGO_BYTES:
        return None, _("The logo file is too big. Use a PNG or JPG under 2 MB.")
    try:
        picture = raster.logo_image(upload.read(), dots)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None, _("That file is not a picture. Use a PNG or JPG.")
    return raster.png(picture), ""


@require_POST
@cashier_view(needs_shift=False)
def printer(request: HttpRequest, desk: Desk, role: str) -> HttpResponse:
    role = _role(role)
    current = PrinterProfile.objects.filter(role=role).first()
    action = request.POST.get("action", "save")
    if action == "test":
        return _test(request, desk, role, current)
    approver, error = desks.approve(desk, request.POST.get("pin", ""))
    if action == "remove":
        if approver is None:
            return _setup_page(request, desk, error=error)
        if current is not None and role == PrinterProfile.Role.KITCHEN:
            before = _snapshot(current)
            current.delete()
            _audit(desk, approver, role, before, {})
        return redirect(reverse("counter-printers") + "?saved=1")
    before = _snapshot(current)  # validating the form changes ``current`` in place
    form = PrinterForm(request.POST, instance=current or PrinterProfile(role=role))
    if not form.is_valid():
        return _setup_page(request, desk, forms={role: form})
    if approver is None:
        return _setup_page(request, desk, forms={role: form}, error=error)
    saved = form.save(commit=False)
    if role == PrinterProfile.Role.KITCHEN:
        saved.drawer = False
    if request.POST.get("remove_logo"):
        saved.logo = None
    upload = request.FILES.get("logo")
    if upload is not None:
        logo, problem = _logo(upload, saved.dots)
        if problem:
            return _setup_page(request, desk, forms={role: form}, error=problem)
        saved.logo = logo
    saved.save()
    if role == PrinterProfile.Role.BILL and desk.config.paper_width_mm != saved.width_mm:
        desk.config.paper_width_mm = saved.width_mm  # page mode prints at this width too
        desk.config.save(update_fields=["paper_width_mm"])
    _audit(desk, approver, role, before, _snapshot(saved))
    return redirect(reverse("counter-printers") + "?saved=1")


def _audit(
    desk: Desk, approver: Any, role: str, before: dict[str, Any], after: dict[str, Any]
) -> None:
    audit.record(
        desk.business.pk,
        "printer.changed",
        None,
        staff=approver,
        counter=desk.counter,
        before={"role": role, **before},
        after={"role": role, **after},
    )


def _test(
    request: HttpRequest, desk: Desk, role: str, current: PrinterProfile | None
) -> HttpResponse:
    """Print the test page now and say how it went, within 5 seconds (US7 scenarios 1-2)."""
    if current is None or not current.raw:
        return redirect(reverse("counter-printers") + "?test_page=1")
    what = f"{current.get_role_display()}: {current.get_connection_display()} {current.place}"
    options = {"business": str(desk.business.pk), "what": what}
    job = PrintJob(role=role, kind=PrintJob.Kind.TEST, options=options)
    try:
        print_queue.print_now(job, current)
    except PrinterError as exc:
        return _setup_page(request, desk, error=str(exc), tested=role)
    return _setup_page(request, desk, test_ok=role)


@xframe_options_sameorigin  # printed from a hidden frame
@cashier_view(needs_shift=False)
def test_print(request: HttpRequest, desk: Desk) -> HttpResponse:
    """The test page for a printer in page mode, printed from the window."""
    return render(
        request,
        "counter/test_print.html",
        {"desk": desk, "width": desk.config.paper_width_mm, "auto": True},
    )
