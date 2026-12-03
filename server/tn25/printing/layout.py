"""What each print says, as lines for an ESC/POS printer of a given width (T510).

The content follows the page-mode templates (``counter/bill_print.html`` and friends) so a
bill reads the same on a thermal printer and on a page printer. Amounts are printed without
the rupee sign, which most thermal printers cannot print.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.billing.models import (
    Bill,
    BillCancel,
    BillLine,
    CashCount,
    CreditNote,
    DayEvent,
    KitchenTicket,
    Shift,
)
from tn25.billing.shifts import Cash, RateRow, Report
from tn25.business.models import Business, Counter
from tn25.core.money import format_inr
from tn25.printing.doc import Feed, Line, Logo, Rule, Text, big_pair, centred, pair, wrap


def money(paise: int) -> str:
    return format_inr(paise, symbol=False)


def percent(basis_points: int) -> str:
    value = (Decimal(basis_points) / 100).normalize()
    return f"{value:f}%"


def stamp(when: datetime, fmt: str = "%d-%m-%Y %H:%M") -> str:
    return timezone.localtime(when).strftime(fmt)


def day(value: date) -> str:
    return value.strftime("%d-%m-%Y")


def header(business: Business, columns: int) -> list[Line]:
    lines: list[Line] = [Logo()]
    lines += centred(business.name, columns, bold=True, big=True)
    for text in (business.address or "").splitlines():
        lines += centred(text, columns)
    if business.phone:
        lines += centred(f"{_('Ph')}: {business.phone}", columns)
    if business.gstin:
        lines += centred(f"{_('GSTIN')}: {business.gstin}", columns)
    if business.fssai:
        lines += centred(f"{_('FSSAI')}: {business.fssai}", columns)
    for text in (business.bill_header or "").splitlines():
        lines += centred(text, columns)
    lines.append(Rule())
    return lines


def _by_rate(lines: list[BillLine]) -> list[RateRow]:
    rates: dict[int, RateRow] = {}
    for line in lines:
        row = rates.setdefault(line.gst_rate_bp, RateRow(line.gst_rate_bp))
        row.taxable += line.taxable
        row.cgst += line.cgst
        row.sgst += line.sgst
    return [rates[key] for key in sorted(rates)]


def _line_name(line: BillLine) -> str:
    if line.is_packing:
        return _("%(name)s (packing)") % {"name": line.name}
    return line.name


def bill(found: Bill, columns: int, copy: str = "") -> list[Line]:
    """A bill per FR-032; ``copy`` is "duplicate" or "cancelled" for the stamped copies."""
    business = Business.objects.get(pk=found.business_id)
    bill_lines = list(found.lines.all())
    payment = found.payments.first()
    cancel: BillCancel | None = getattr(found, "cancellation", None)
    lines = header(business, columns)
    if copy == "cancelled" or cancel is not None:
        lines += centred(f"*** {_('CANCELLED')} ***", columns, bold=True, big=True)
    elif copy == "duplicate":
        lines += centred(f"*** {_('DUPLICATE')} ***", columns, bold=True, big=True)
    title = _("BILL OF SUPPLY") if found.composition else _("TAX INVOICE")
    lines += centred(title, columns, bold=True)
    lines += pair(f"{_('Bill')}: {found.number}", stamp(found.created_at), columns)
    kind = found.get_bill_type_display()
    if found.table_name:
        kind = f"{kind} - {found.table_name}"
    lines += pair(kind, found.cashier.name, columns)
    if found.bill_type == "parcel":
        lines += centred(_("PARCEL"), columns, bold=True)
    if found.token:
        lines += centred(_("Token %(token)s") % {"token": found.token}, columns, big=True)
    lines.append(Rule())
    for line in bill_lines:
        amount = money(line.unit_price * line.quantity)
        rate = f"{line.quantity} x {money(line.unit_price)}"
        lines += pair(_line_name(line), f"{rate} {amount:>9}", columns)
        if line.note:
            lines += [Text(f"  {text}") for text in wrap(line.note, columns - 2)]
    lines.append(Rule())
    if found.discount:
        lines += pair(_("Discount"), f"-{money(found.discount)}", columns)
    if not found.composition:
        for row in _by_rate(bill_lines):
            lines += pair(f"{_('Taxable')} @ {percent(row.rate_bp)}", money(row.taxable), columns)
            if row.rate_bp:
                half = percent(row.half_bp)
                lines += pair(f"{_('CGST')} {half}", money(row.cgst), columns)
                lines += pair(f"{_('SGST')} {half}", money(row.sgst), columns)
    lines += big_pair(_("TOTAL"), money(found.total), columns)
    if payment is not None:
        if payment.received:
            lines += pair(_("Cash received"), money(payment.received), columns)
            if payment.change:
                lines += pair(_("Change"), money(payment.change), columns)
        else:
            lines += pair(_("Cash"), money(payment.amount), columns)
    if cancel is not None:
        lines.append(Rule())
        text = f"{_('Cancelled')} {stamp(cancel.created_at)} {cancel.approved_by.name}: "
        lines += [Text(part) for part in wrap(text + cancel.reason, columns)]
    if found.composition:
        notice = _("Composition taxable person, not eligible to collect tax on supplies")
        lines += centred(notice, columns)
    lines.append(Rule())
    for text in (business.bill_footer or "").splitlines():
        lines += centred(text, columns)
    return lines


def kitchen(ticket: KitchenTicket, columns: int) -> list[Line]:
    """A kitchen ticket: where it goes, the round, and only its lines (US4 scenario 2)."""
    cancelled = ticket.kind == KitchenTicket.Kind.CANCEL
    lines: list[Line] = []
    head = f"*** {_('CANCELLED')} ***" if cancelled else _("KITCHEN")
    lines += centred(head, columns, bold=True)
    if ticket.table_name:
        place = ticket.table_name
    elif ticket.token:
        place = _("Token %(token)s") % {"token": ticket.token}
    else:
        place = ticket.get_bill_type_display()
    lines += centred(place, columns, bold=True, big=True)
    if ticket.round:
        what = _("Round %(round)s") % {"round": ticket.round}
    else:
        what = ticket.get_bill_type_display()
    if ticket.table_name and ticket.token:
        what += " - " + _("Token %(token)s") % {"token": ticket.token}
    lines += pair(what, stamp(ticket.created_at, "%H:%M"), columns)
    parcel = _("PARCEL") if ticket.bill_type == "parcel" else ""
    lines += pair(parcel, ticket.staff.name, columns, bold=bool(parcel))
    lines.append(Rule())
    for line in ticket.lines.all():
        quantity = f"-{line.quantity}" if cancelled else str(line.quantity)
        first, *rest = wrap(line.name, columns // 2 - 4) or [""]
        lines.append(Text(f"{quantity:>3} {first}", bold=True, big=True))
        lines += [Text(f"    {more}", bold=True, big=True) for more in rest]
        if line.note:
            lines += [Text(f"    >> {text}", bold=True) for text in wrap(line.note, columns - 7)]
    if cancelled and ticket.reason:
        lines.append(Rule())
        lines += [Text(text) for text in wrap(f"{_('Reason')}: {ticket.reason}", columns)]
    lines.append(Rule())
    return lines


def credit_note(note: CreditNote, columns: int) -> list[Line]:
    business = Business.objects.get(pk=note.business_id)
    lines: list[Line] = [Logo()]
    lines += centred(business.name, columns, bold=True, big=True)
    for text in (business.address or "").splitlines():
        lines += centred(text, columns)
    if business.gstin:
        lines += centred(f"{_('GSTIN')}: {business.gstin}", columns)
    lines.append(Rule())
    lines += centred(_("CREDIT NOTE"), columns, bold=True)
    lines += pair(f"{_('No')}: {note.number}", stamp(note.created_at), columns)
    lines += pair(f"{_('Against bill')}: {note.bill.number}", day(note.bill.business_day), columns)
    lines.append(Rule())
    for line in note.lines.all():
        lines += pair(line.name, f"{line.quantity} x {money(line.unit_price)}", columns)
        detail = ""
        if line.gst_rate_bp:
            detail = f"{_('Taxable')} {money(line.taxable)} {_('GST')} {percent(line.gst_rate_bp)}"
        lines += pair(detail, money(line.total), columns)
    lines.append(Rule())
    lines += pair(_("Taxable"), money(note.taxable), columns)
    if note.cgst or note.sgst:
        lines += pair(_("CGST"), money(note.cgst), columns)
        lines += pair(_("SGST"), money(note.sgst), columns)
    lines += big_pair(_("REFUND"), money(note.total), columns)
    lines.append(Rule())
    lines += [Text(text) for text in wrap(f"{_('Reason')}: {note.reason}", columns)]
    approved = f"{_('Approved by')}: {note.approved_by.name} - {note.staff.name}"
    lines += [Text(text) for text in wrap(approved, columns)]
    return lines


def _report_body(report: Report, columns: int) -> list[Line]:
    lines: list[Line] = []
    lines += pair(_("Bills"), str(report.bills), columns)
    lines += pair(_("Sales"), money(report.total), columns, bold=True)
    for row in report.by_rate:
        lines += pair(f"{_('Taxable')} @ {percent(row.rate_bp)}", money(row.taxable), columns)
        if row.rate_bp:
            half = percent(row.half_bp)
            lines += pair(f" {_('CGST')} {half}", money(row.cgst), columns)
            lines += pair(f" {_('SGST')} {half}", money(row.sgst), columns)
    if report.discounts:
        lines += pair(_("Discounts given"), money(report.discounts), columns)
    if report.cancels:
        lines += [Rule(), Text(_("Cancelled bills"), bold=True)]
        for cancel in report.cancels:
            lines += pair(
                f"{cancel.bill.number} {cancel.approved_by.name}", money(cancel.bill.total), columns
            )
            lines += [Text(f"  {text}") for text in wrap(cancel.reason, columns - 2)]
    if report.credit_notes:
        lines += [Rule(), Text(_("Credit notes"), bold=True)]
        for note in report.credit_notes:
            lines += pair(f"{note.number} ({note.bill.number})", money(note.total), columns)
            lines += [Text(f"  {text}") for text in wrap(note.reason, columns - 2)]
    if report.cash_outs:
        lines += [Rule(), Text(_("Cash taken out"), bold=True)]
        for out in report.cash_outs:
            lines += pair(f"{out.reason} - {out.staff.name}", money(out.amount), columns)
    return lines


def _cash(cash: Cash, count: CashCount | None, columns: int) -> list[Line]:
    lines: list[Line] = [Rule()]
    lines += pair(_("Opening cash"), money(cash.opening), columns)
    lines += pair(_("Cash bills"), money(cash.sales), columns)
    if cash.cancelled:
        lines += pair(_("Cancelled, given back"), f"-{money(cash.cancelled)}", columns)
    if cash.refunds:
        lines += pair(_("Credit note refunds"), f"-{money(cash.refunds)}", columns)
    if cash.cash_out:
        lines += pair(_("Cash taken out"), f"-{money(cash.cash_out)}", columns)
    lines += pair(_("Expected"), money(cash.expected), columns, bold=True)
    if count is None:
        return lines
    lines += pair(_("Counted"), money(count.counted), columns, bold=True)
    if count.difference < 0:
        label = _("Short")
    elif count.difference > 0:
        label = _("Over")
    else:
        label = _("Difference")
    lines += pair(label, money(abs(count.difference)), columns, bold=True)
    if count.reason:
        lines += [Text(text) for text in wrap(f"{_('Reason')}: {count.reason}", columns)]
    lines += [Rule(), Text(_("Note count"), bold=True)]
    for note, number in count.notes.items():
        lines += pair(f"{note} x {number}", money(int(note) * 100 * int(number)), columns)
    if count.coins:
        lines += pair(_("Coins"), money(count.coins), columns)
    return lines


def _report_head(business: Business, counter: Counter, title: str, columns: int) -> list[Line]:
    lines: list[Line] = [*centred(business.name, columns, bold=True, big=True)]
    lines += centred(counter.name, columns)
    lines.append(Rule())
    lines += centred(title, columns, bold=True)
    return lines


def _footer(columns: int) -> list[Line]:
    return [Rule(), *centred(f"{_('Printed')} {stamp(timezone.now())}", columns)]


def shift_report(shift: Shift, columns: int, report: Report, cash: Cash) -> list[Line]:
    business = Business.objects.get(pk=shift.business_id)
    counter = Counter.objects.get(pk=shift.counter_id)
    lines = _report_head(business, counter, _("SHIFT REPORT"), columns)
    lines += pair(_("Business day"), day(shift.business_day), columns)
    opened = f"{stamp(shift.created_at, '%d-%m %H:%M')} {shift.opened_by.name}"
    lines += pair(_("Opened"), opened, columns)
    if shift.closed_at and shift.closed_by:
        closed = f"{stamp(shift.closed_at, '%d-%m %H:%M')} {shift.closed_by.name}"
        lines += pair(_("Closed"), closed, columns)
    lines.append(Rule())
    lines += _report_body(report, columns)
    lines += _cash(cash, getattr(shift, "count", None), columns)
    lines += _carried(report, columns)
    return lines + _footer(columns)


def _carried(report: Report, columns: int) -> list[Line]:
    if not report.carried:
        return []
    names = ", ".join(order.table.name for order in report.carried if order.table)
    return [
        Rule(),
        Text(_("Tables still ordering (carried over)"), bold=True),
        *[Text(text) for text in wrap(names, columns)],
    ]


def day_report(event: DayEvent, columns: int, report: Report, shifts: list[Shift]) -> list[Line]:
    business = Business.objects.get(pk=event.business_id)
    counter = Counter.objects.get(pk=event.counter_id)
    lines = _report_head(business, counter, _("DAY REPORT"), columns)
    lines += pair(_("Business day"), day(event.business_day), columns)
    lines += pair(_("Closed"), stamp(event.created_at), columns)
    lines += pair(_("Approved by"), event.approved_by.name, columns)
    lines.append(Rule())
    lines += _report_body(report, columns)
    if shifts:
        lines += [Rule(), Text(_("Shifts"), bold=True)]
        for one in shifts:
            count: Any = getattr(one, "count", None)
            right = ""
            if count is not None:
                right = f"{money(count.counted)} ({money(count.difference)})"
            lines += pair(f"{stamp(one.created_at, '%H:%M')} {one.opened_by.name}", right, columns)
    lines += _carried(report, columns)
    return lines + _footer(columns)


def test_page(business: Business, columns: int, what: str) -> list[Line]:
    """The setup screen's test print: header, a sample bill and a cut (US7 scenario 1)."""
    lines = header(business, columns)
    lines += centred(_("TEST PRINT"), columns, bold=True, big=True)
    lines += [Text(text) for text in wrap(what, columns)]
    lines += pair(_("Paper"), _("%(n)s characters across") % {"n": columns}, columns)
    lines.append(Rule())
    lines += pair("Masala Dosa", f"2 x {money(6000)} {money(12000):>9}", columns)
    lines += pair("Filter Coffee", f"1 x {money(2500)} {money(2500):>9}", columns)
    lines += pair("தோசை", f"1 x {money(5000)} {money(5000):>9}", columns)
    lines.append(Rule())
    lines += pair(f"{_('Taxable')} @ 5%", money(19500), columns)
    lines += pair(f"{_('CGST')} 2.5%", money(488), columns)
    lines += pair(f"{_('SGST')} 2.5%", money(488), columns)
    lines += big_pair(_("TOTAL"), money(20476), columns)
    lines.append(Rule("="))
    lines += centred("1234567890" * (columns // 10) + "1234567890"[: columns % 10], columns)
    lines.append(Feed(1))
    return lines
