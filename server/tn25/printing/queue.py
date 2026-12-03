"""The print queue: jobs are saved with the bill, the worker prints them (T502, T513, T514).

The cashier's request only adds rows; the worker renders and sends them, so a printer that
is off or slow never holds up billing (FR-033). Page-mode printers keep printing from the
cashier's window as before, and get no jobs.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.billing import shifts
from tn25.billing.models import Bill, CreditNote, DayEvent, KitchenTicket, Shift
from tn25.business.models import Business
from tn25.printing import escpos, layout
from tn25.printing.doc import Line
from tn25.printing.models import PrinterProfile, PrintJob
from tn25.printing.transports import PrinterError, send

log = logging.getLogger("tn25.printing")
Kind = PrintJob.Kind
Role = PrinterProfile.Role
STUCK_AFTER = timedelta(minutes=2)  # a job left "printing" by a stopped worker


def profile(role: str) -> PrinterProfile | None:
    """The printer for ``role``. Kitchen tickets use the bill printer when there is no
    kitchen printer."""
    profiles = {p.role: p for p in PrinterProfile.objects.all()}
    if role == Role.KITCHEN and Role.KITCHEN in profiles:
        return profiles[Role.KITCHEN]
    return profiles.get(Role.BILL)


def is_raw(role: str) -> bool:
    found = profile(role)
    return found is not None and found.raw


def enqueue(role: str, kind: str, object_id: UUID | None = None, **options: Any) -> PrintJob | None:
    """Queue a print for a raw printer; None when ``role`` prints in page mode."""
    if not is_raw(role):
        return None
    return PrintJob.objects.create(role=role, kind=kind, object_id=object_id, options=options)


def bill(found: Bill, *, drawer: bool = False, copy: str = "") -> PrintJob | None:
    return enqueue(Role.BILL, Kind.BILL, found.pk, drawer=drawer, copy=copy)


def kitchen(ticket: KitchenTicket | None) -> PrintJob | None:
    if ticket is None:
        return None
    return enqueue(Role.KITCHEN, Kind.KITCHEN, ticket.pk)


def retry(job: PrintJob) -> None:
    """Put a job that did not print back in the queue (US7 scenario 3, no PIN)."""
    PrintJob.objects.filter(pk=job.pk, status=PrintJob.Status.FAILED).update(
        status=PrintJob.Status.WAITING, error=""
    )


def latest(object_ids: Iterable[UUID], kind: str = Kind.BILL) -> dict[UUID, PrintJob]:
    """The newest job for each of ``object_ids``, for the print status on the screens."""
    jobs: dict[UUID, PrintJob] = {}
    rows = PrintJob.objects.filter(kind=kind, object_id__in=list(object_ids)).order_by("created_at")
    for job in rows:
        if job.object_id is not None:
            jobs[job.object_id] = job
    return jobs


def failed_jobs() -> list[PrintJob]:
    return list(PrintJob.objects.filter(status=PrintJob.Status.FAILED).order_by("-created_at")[:20])


# Rendering --------------------------------------------------------------------------------


def lines_for(job: PrintJob, columns: int) -> list[Line]:
    """What ``job`` prints, at ``columns`` characters across."""
    copy = str(job.options.get("copy", ""))
    if job.kind == Kind.TEST:
        business = Business.objects.get(pk=job.options["business"])
        return layout.test_page(business, columns, str(job.options.get("what", "")))
    if job.object_id is None:
        raise ValueError(f"print job {job.pk} names nothing to print")
    if job.kind == Kind.BILL:
        found = Bill.objects.select_related("cashier", "cancellation__approved_by").get(
            pk=job.object_id
        )
        return layout.bill(found, columns, copy)
    if job.kind == Kind.KITCHEN:
        ticket = KitchenTicket.objects.select_related("staff").get(pk=job.object_id)
        return layout.kitchen(ticket, columns)
    if job.kind == Kind.CREDIT_NOTE:
        note = CreditNote.objects.select_related("bill", "approved_by", "staff").get(
            pk=job.object_id
        )
        return layout.credit_note(note, columns)
    if job.kind == Kind.SHIFT_REPORT:
        shift = Shift.objects.select_related("opened_by", "closed_by").get(pk=job.object_id)
        return layout.shift_report(shift, columns, shifts.shift_report(shift), shifts.cash(shift))
    if job.kind == Kind.DAY_REPORT:
        event = DayEvent.objects.select_related("approved_by").get(pk=job.object_id)
        day_shifts = list(
            Shift.objects.filter(counter_id=event.counter_id, business_day=event.business_day)
            .select_related("count", "opened_by")
            .order_by("created_at")
        )
        report = shifts.day_report(event.counter, event.business_day)
        return layout.day_report(event, columns, report, day_shifts)
    raise ValueError(f"unknown print job kind {job.kind}")


def render(job: PrintJob, printer: PrinterProfile) -> bytes:
    if job.kind == Kind.DRAWER:  # cash for a table bill printed earlier: nothing to print
        return escpos.INIT + escpos.DRAWER if printer.drawer else b""
    return escpos.encode(
        lines_for(job, printer.columns),
        columns=printer.columns,
        dots=printer.dots,
        cut=printer.cutter,
        drawer=bool(job.options.get("drawer")) and printer.drawer,
        logo=bytes(printer.logo) if printer.logo else None,
    )


def print_now(job: PrintJob, printer: PrinterProfile) -> None:
    """Render and send ``job``; one quick second try. Raises ``PrinterError``."""
    data = render(job, printer)
    if not data:
        return
    try:
        send(printer, data)
    except PrinterError:
        log.info("print failed once, trying again: %s", job)
        send(printer, data)


# The worker -------------------------------------------------------------------------------


def _claim(job: PrintJob) -> bool:
    with transaction.atomic():
        claimed = PrintJob.objects.filter(pk=job.pk, status=PrintJob.Status.WAITING).update(
            status=PrintJob.Status.PRINTING, started_at=timezone.now(), tries=job.tries + 1
        )
    return claimed == 1


def run(limit: int = 50) -> int:
    """Print waiting jobs, oldest first. Returns how many printed.

    When a printer fails, its other waiting jobs are marked as not printed with the same
    message, so the cashier sees them all and one dead printer is tried once per round; jobs
    for the other printer still go.
    """
    stuck = timezone.now() - STUCK_AFTER
    PrintJob.objects.filter(status=PrintJob.Status.PRINTING, started_at__lt=stuck).update(
        status=PrintJob.Status.FAILED, error=_("Printing was interrupted. Press Retry.")
    )
    printed = 0
    dead: dict[UUID, str] = {}
    waiting = PrintJob.objects.filter(status=PrintJob.Status.WAITING).order_by("created_at")
    for job in list(waiting[:limit]):
        if not _claim(job):  # only the worker that holds a job may print it or fail it
            continue
        printer = profile(job.role)
        if printer is None or not printer.raw:
            _fail(job, _("No thermal printer is set up for this. Set one up, then Retry."))
            continue
        if printer.pk in dead:
            _fail(job, dead[printer.pk])
            continue
        try:
            print_now(job, printer)
        except PrinterError as exc:
            dead[printer.pk] = str(exc)
            _fail(job, str(exc))
            log.warning("print failed: %s: %s", job, exc)
        except Exception as exc:  # a bug in a layout must not stop the queue
            log.exception("could not print %s", job)
            _fail(job, _("Could not print: %(error)s") % {"error": exc})
        else:
            PrintJob.objects.filter(pk=job.pk).update(
                status=PrintJob.Status.PRINTED, printed_at=timezone.now(), error=""
            )
            printed += 1
    return printed


def _fail(job: PrintJob, message: str) -> None:
    PrintJob.objects.filter(pk=job.pk).update(status=PrintJob.Status.FAILED, error=message[:300])
