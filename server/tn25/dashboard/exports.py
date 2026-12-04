"""CSV exports for the accountant (US8, FR-036, T630-T632).

Both files stream straight from the request, so a year of bills starts downloading at once and
never sits in memory. They are UTF-8 with a byte-order mark, so Excel on Windows shows ₹ and
Tamil item names correctly. Money columns are rupees with two decimals, worked out from paise
with integer arithmetic (Principle II).

The GST summary adds up bill lines by rate the same way as the counter's reports and the
dashboard (``billing.shifts``), with credit notes taken off, so all of them agree (SC-003).
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.billing.models import Bill, BillLine, BillType, CreditNote, CreditNoteLine, Payment
from tn25.business.models import Business, Counter
from tn25.core import rls

BOM = "﻿"
CHUNK = 2000


def rupees(paise: int) -> str:
    """``-123456`` -> ``-1234.56``: no grouping and no symbol, so Excel reads a number."""
    sign = "-" if paise < 0 else ""
    whole, part = divmod(abs(paise), 100)
    return f"{sign}{whole}.{part:02d}"


def percent(basis_points: int) -> str:
    whole, part = divmod(basis_points, 100)
    return f"{whole}%" if not part else f"{whole}.{part:02d}".rstrip("0") + "%"


@dataclass
class Range:
    start: date
    end: date
    counter: Counter | None = None

    def scope(self, prefix: str = "") -> dict[str, Any]:
        found: dict[str, Any] = {
            f"{prefix}business_day__gte": self.start,
            f"{prefix}business_day__lte": self.end,
        }
        if self.counter is not None:
            found[f"{prefix}counter"] = self.counter
        return found

    def filename(self, kind: str) -> str:
        return f"{kind}_{self.start.isoformat()}_{self.end.isoformat()}.csv"


def financial_year_start(day: date) -> date:
    return date(day.year if day.month >= 4 else day.year - 1, 4, 1)


def quick_ranges(today: date) -> list[tuple[str, date, date]]:
    """Today, yesterday, this month, last month and this financial year (T632)."""
    first = today.replace(day=1)
    last_month_end = first - timedelta(days=1)
    return [
        (_("Today"), today, today),
        (_("Yesterday"), today - timedelta(days=1), today - timedelta(days=1)),
        (_("This month"), first, today),
        (_("Last month"), last_month_end.replace(day=1), last_month_end),
        (_("This financial year"), financial_year_start(today), today),
    ]


class _Echo:
    def write(self, value: str) -> str:
        return value


def text(value: str) -> str:
    """Text typed by staff (a counter or table name) must never open as a formula in Excel."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def stream(rows: Iterable[list[str]], business_id: Any = None) -> Iterator[str]:
    """CSV text for Excel. The response is written after the request's business scope has
    ended, so the rows are read inside a scope of their own (row-level security on PostgreSQL).
    """
    writer = csv.writer(_Echo())
    yield BOM
    if business_id is None:
        for row in rows:
            yield writer.writerow(row)
        return
    with rls.business_scope(business_id):
        for row in rows:
            yield writer.writerow(row)


# --- Bills (T630) --------------------------------------------------------------------------


def bill_rows(business: Business, chosen: Range) -> Iterator[list[str]]:
    yield [
        _("Number"), _("Date"), _("Time"), _("Counter"), _("Type"), _("Table or bill"),
        _("Items value"), _("Discount"), _("Taxable value"), _("CGST"), _("SGST"), _("Total"),
        _("Payment"), _("Status"),
    ]  # fmt: skip
    labels = {key: str(label) for key, label in Payment.Method.choices}
    types = {key: str(label) for key, label in BillType.choices}
    counters = dict(Counter.objects.filter(business=business).values_list("pk", "name"))
    issued, cancelled = str(_("Issued")), str(_("Cancelled"))
    zone = timezone.get_current_timezone()
    bills = (
        Bill.objects.filter(business=business, **chosen.scope())
        .order_by("business_day", "created_at", "number")
        .values_list(
            "pk", "number", "business_day", "created_at", "counter_id", "bill_type", "table_name",
            "discount", "taxable", "cgst", "sgst", "total", "cancellation__id",
        )
    )  # fmt: skip
    # Plain rows in chunks, with each chunk's payments in one query: a year of bills streams in
    # a few seconds without building a model object per bill.
    chunk: list[tuple[Any, ...]] = []
    for row in bills.iterator(chunk_size=CHUNK):
        chunk.append(row)
        if len(chunk) == CHUNK:
            yield from _bill_chunk(chunk, labels, types, counters, issued, cancelled, zone)
            chunk = []
    yield from _bill_chunk(chunk, labels, types, counters, issued, cancelled, zone)
    notes = (
        CreditNote.objects.filter(business=business, **chosen.scope())
        .select_related("counter", "bill")
        .order_by("business_day", "created_at", "number")
    )
    for note in notes.iterator(chunk_size=CHUNK):
        yield [
            note.number,
            note.business_day.isoformat(),
            timezone.localtime(note.created_at).strftime("%H:%M"),
            text(note.counter.name),
            str(_("Credit note")),
            note.bill.number,
            rupees(-note.taxable),
            rupees(0),
            rupees(-note.taxable),
            rupees(-note.cgst),
            rupees(-note.sgst),
            rupees(-note.total),
            str(_("Cash")),
            str(_("Refund")),
        ]


def _bill_chunk(
    chunk: list[tuple[Any, ...]],
    labels: dict[str, str],
    types: dict[str, str],
    counters: dict[Any, str],
    issued: str,
    cancelled: str,
    zone: Any,
) -> Iterator[list[str]]:
    methods: dict[Any, set[str]] = {}
    paid = Payment.objects.filter(bill_id__in=[row[0] for row in chunk])
    for bill_id, method in paid.values_list("bill_id", "method"):
        methods.setdefault(bill_id, set()).add(labels.get(method, method))
    for (pk, number, day, made, counter, kind, table, discount, taxable, cgst, sgst, total,
         cancel) in chunk:  # fmt: skip
        yield [
            number,
            day.isoformat(),
            made.astimezone(zone).strftime("%H:%M"),
            text(counters.get(counter, "")),
            types.get(kind, kind),
            text(table),
            rupees(taxable + discount),
            rupees(discount),
            rupees(taxable),
            rupees(cgst),
            rupees(sgst),
            rupees(total),
            ", ".join(sorted(methods.get(pk, ()))),
            cancelled if cancel else issued,
        ]


# --- GST summary (T631) --------------------------------------------------------------------


@dataclass
class RateTotal:
    rate_bp: int
    taxable: int = 0
    cgst: int = 0
    sgst: int = 0

    @property
    def tax(self) -> int:
        return self.cgst + self.sgst

    @property
    def total(self) -> int:
        return self.taxable + self.tax


def gst_by_rate(business: Business, chosen: Range) -> list[RateTotal]:
    """Bill lines by rate for bills not cancelled, less credit-note lines (SC-003)."""
    rates: dict[int, RateTotal] = {}
    sold = (
        BillLine.objects.filter(
            business=business, bill__cancellation__isnull=True, **chosen.scope("bill__")
        )
        .values("gst_rate_bp")
        .annotate(
            taxable_sum=models.Sum("taxable"),
            cgst_sum=models.Sum("cgst"),
            sgst_sum=models.Sum("sgst"),
        )
    )
    credited = (
        CreditNoteLine.objects.filter(business=business, **chosen.scope("credit_note__"))
        .values("gst_rate_bp")
        .annotate(
            taxable_sum=models.Sum("taxable"),
            cgst_sum=models.Sum("cgst"),
            sgst_sum=models.Sum("sgst"),
        )
    )
    for rows, sign in ((sold, 1), (credited, -1)):
        for row in rows:
            total = rates.setdefault(row["gst_rate_bp"], RateTotal(row["gst_rate_bp"]))
            total.taxable += sign * row["taxable_sum"]
            total.cgst += sign * row["cgst_sum"]
            total.sgst += sign * row["sgst_sum"]
    return [rates[key] for key in sorted(rates)]


def gst_rows(business: Business, chosen: Range) -> Iterator[list[str]]:
    rates = gst_by_rate(business, chosen)
    sum_taxable = sum(row.taxable for row in rates)
    sum_cgst = sum(row.cgst for row in rates)
    sum_sgst = sum(row.sgst for row in rates)
    if business.gst_scheme == Business.GstScheme.COMPOSITION:
        # A composition business charges no GST on bills: the accountant needs the turnover.
        yield [_("From"), _("To"), _("Turnover")]
        yield [
            chosen.start.isoformat(),
            chosen.end.isoformat(),
            rupees(sum_taxable + sum_cgst + sum_sgst),
        ]
        return
    yield [
        _("GST rate"),
        _("Taxable value"),
        _("CGST"),
        _("SGST"),
        _("Total tax"),
        _("Value with tax"),
    ]
    for row in rates:
        yield [
            percent(row.rate_bp),
            rupees(row.taxable),
            rupees(row.cgst),
            rupees(row.sgst),
            rupees(row.tax),
            rupees(row.total),
        ]
    yield [
        _("Total"),
        rupees(sum_taxable),
        rupees(sum_cgst),
        rupees(sum_sgst),
        rupees(sum_cgst + sum_sgst),
        rupees(sum_taxable + sum_cgst + sum_sgst),
    ]
