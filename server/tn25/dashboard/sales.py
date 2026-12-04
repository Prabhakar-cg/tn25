"""A business day's sales for the owner's dashboard (US8, FR-035, T601-T603).

The totals come from ``billing.shifts.sales_report``, the same function the counter's day report
uses, so the dashboard, the counter's printed reports and the GST export agree to the paisa
(SC-003). The rest (sales by hour, top items, discounts, cash differences and how fresh each
counter's figures are) is worked out here from the rows the counters have pushed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from django.db import models
from django.utils import timezone

from tn25.billing import shifts
from tn25.billing.models import Bill, BillLine, CashCount, Payment
from tn25.business.models import Business, Counter
from tn25.sync.models import DeviceToken

TOP_ITEMS = 10
FIRST_HOUR, LAST_HOUR = 7, 22  # the chart always shows at least 7 am to 10 pm
STALE_AFTER = timedelta(minutes=10)  # amber: figures may be a little behind
OFFLINE_AFTER = timedelta(hours=1)  # red: the counter has not synced for a while


@dataclass
class Freshness:
    """When a counter last reached the server (US8 scenario 2)."""

    counter: Counter
    last_seen: datetime | None
    level: str  # "ok", "stale" or "offline"


@dataclass
class DaySales:
    day: date
    counter: Counter | None
    report: shifts.Report
    hours: list[dict[str, int]] = field(default_factory=list)
    top: list[dict[str, Any]] = field(default_factory=list)
    payments: list[dict[str, Any]] = field(default_factory=list)
    discounts: list[Bill] = field(default_factory=list)
    counts: list[CashCount] = field(default_factory=list)
    freshness: list[Freshness] = field(default_factory=list)

    @property
    def average(self) -> int:
        """Average bill in paise, rounded half up."""
        if not self.report.bills:
            return 0
        return (2 * self.report.total + self.report.bills) // (2 * self.report.bills)

    @property
    def gst(self) -> int:
        return sum(row.cgst + row.sgst for row in self.report.by_rate)

    @property
    def net(self) -> int:
        """Sales less refunds on credit notes."""
        return self.report.total - self.report.refunds

    @property
    def cash_difference(self) -> int:
        return sum(count.difference for count in self.counts)

    @property
    def behind(self) -> bool:
        return any(row.level != "ok" for row in self.freshness)


def _hours(bills: Any) -> list[dict[str, int]]:
    by_hour = [0] * 24
    amount = [0] * 24
    for made, total in bills.values_list("created_at", "total"):
        hour = timezone.localtime(made).hour
        by_hour[hour] += 1
        amount[hour] += total
    busiest = max(amount) or 1
    used = [hour for hour in range(24) if by_hour[hour]]
    first = min([FIRST_HOUR, *used])
    last = max([LAST_HOUR, *used])
    return [
        {
            "hour": hour,
            "bills": by_hour[hour],
            "amount": amount[hour],
            "height": round(100 * amount[hour] / busiest),
        }
        for hour in range(first, last + 1)
    ]


def freshness(business: Business, now: datetime | None = None) -> list[Freshness]:
    """Each paired counter with the last time it reached the server; revoked ones left out."""
    now = now or timezone.now()
    seen: dict[Any, datetime | None] = {}
    tokens = DeviceToken.objects.filter(business=business, revoked_at__isnull=True)
    for counter_id, last_seen in tokens.values_list("counter_id", "last_seen_at"):
        known = seen.get(counter_id)
        if counter_id not in seen or (last_seen and (known is None or last_seen > known)):
            seen[counter_id] = last_seen
    rows = []
    for counter in Counter.objects.filter(pk__in=seen).order_by("name"):
        last_seen = seen[counter.pk]
        if last_seen is None or now - last_seen > OFFLINE_AFTER:
            level = "offline"
        elif now - last_seen > STALE_AFTER:
            level = "stale"
        else:
            level = "ok"
        rows.append(Freshness(counter, last_seen, level))
    return rows


def day_sales(business: Business, day: date, counter: Counter | None = None) -> DaySales:
    report = shifts.sales_report(business.pk, day, counter)
    scope: dict[str, Any] = {"business": business, "business_day": day}
    if counter is not None:
        scope["counter"] = counter
    kept = Bill.objects.filter(**scope, cancellation__isnull=True)
    top = (
        BillLine.objects.filter(bill__in=kept, is_packing=False)
        .values("name")
        .annotate(quantity=models.Sum("quantity"), amount=models.Sum("total"))
        .order_by("-amount", "name")[:TOP_ITEMS]
    )
    payments = (
        Payment.objects.filter(bill__in=kept)
        .values("method")
        .annotate(amount=models.Sum("amount"), bills=models.Count("bill", distinct=True))
        .order_by("method")
    )
    labels = dict(Payment.Method.choices)
    count_scope = {f"shift__{key}": value for key, value in scope.items()}
    return DaySales(
        day=day,
        counter=counter,
        report=report,
        hours=_hours(kept),
        top=[{**row} for row in top],
        payments=[{**row, "label": labels.get(row["method"], row["method"])} for row in payments],
        discounts=list(
            kept.filter(discount__gt=0)
            .select_related("order__discount_by", "counter")
            .order_by("created_at")
        ),
        counts=list(
            CashCount.objects.filter(**count_scope)
            .exclude(difference=0)
            .select_related("shift__counter", "staff")
            .order_by("created_at")
        ),
        freshness=freshness(business),
    )


def by_counter(business: Business, day: date) -> list[dict[str, Any]]:
    """Sales per outlet and counter, so a second branch slots in without a new page (T602)."""
    rows = (
        Bill.objects.filter(business=business, business_day=day, cancellation__isnull=True)
        .values("counter", "counter__name", "counter__outlet__name")
        .annotate(bills=models.Count("id"), amount=models.Sum("total"))
        .order_by("counter__outlet__name", "counter__name")
    )
    return [
        {
            "counter": row["counter"],
            "name": row["counter__name"],
            "outlet": row["counter__outlet__name"],
            "bills": row["bills"],
            "amount": row["amount"],
        }
        for row in rows
    ]
