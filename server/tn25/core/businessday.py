"""Business day: the trading day a moment belongs to (spec FR-013a).

A hotel open until 1 AM counts those sales in the day it opened. The day ends at a cutoff time
(default 04:00 Asia/Kolkata), set by the owner. Bill dates and GST reports always use the real
date and time; only day reports, today's sales and the sold-out reset use the business day.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

INDIA = ZoneInfo("Asia/Kolkata")
DEFAULT_CUTOFF = time(4, 0)


def business_day(moment: datetime, cutoff: time = DEFAULT_CUTOFF) -> date:
    """The business day of an aware ``moment``. Before the cutoff it is still the day before."""
    if moment.tzinfo is None:
        raise ValueError("moment must be timezone-aware")
    local = moment.astimezone(INDIA)
    if local.time() < cutoff:
        return local.date() - timedelta(days=1)
    return local.date()


def business_day_start(day: date, cutoff: time = DEFAULT_CUTOFF) -> datetime:
    """The aware moment a business day begins."""
    return datetime.combine(day, cutoff, tzinfo=INDIA)


def business_day_bounds(day: date, cutoff: time = DEFAULT_CUTOFF) -> tuple[datetime, datetime]:
    """Start (inclusive) and end (exclusive) of a business day."""
    start = business_day_start(day, cutoff)
    return start, business_day_start(day + timedelta(days=1), cutoff)


def parse_cutoff(value: str) -> time:
    """Parse ``"HH:MM"`` as stored in business settings."""
    try:
        hours, minutes = value.split(":")
        return time(int(hours), int(minutes))
    except (ValueError, TypeError) as exc:
        raise ValueError(f"cutoff must look like 04:00, got {value!r}") from exc
