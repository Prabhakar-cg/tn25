"""Bill numbers per counter and Indian financial year (Constitution Principle II).

Format: ``<series>/<yy-yy>/<sequence>`` for example ``A/26-27/000142``. GST rules require a
unique, consecutive serial of at most 16 characters per financial year; each counter has its
own series so counters never clash, even offline.
"""

from __future__ import annotations

import re
from datetime import date

MAX_LENGTH = 16
MAX_SEQUENCE = 999_999
_SERIES = re.compile(r"[A-Z][A-Z0-9]{0,2}")


def financial_year_start(day: date) -> int:
    """Calendar year in which the Indian financial year (April-March) containing ``day`` starts."""
    return day.year if day.month >= 4 else day.year - 1


def financial_year_label(day: date) -> str:
    """``date(2026, 11, 28)`` -> ``"26-27"``; ``date(2027, 3, 31)`` -> ``"26-27"``."""
    start = financial_year_start(day)
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def format_bill_number(series: str, day: date, sequence: int) -> str:
    """Build a bill number. ``series`` is 1-3 characters, starting with a capital letter."""
    if not _SERIES.fullmatch(series):
        raise ValueError(
            f"series must be 1-3 characters A-Z/0-9 starting with a letter: {series!r}"
        )
    if isinstance(sequence, bool) or not isinstance(sequence, int):
        raise TypeError("sequence must be an int")
    if not 1 <= sequence <= MAX_SEQUENCE:
        raise ValueError(f"sequence must be between 1 and {MAX_SEQUENCE}, got {sequence}")
    number = f"{series}/{financial_year_label(day)}/{sequence:06d}"
    if len(number) > MAX_LENGTH:  # pragma: no cover - guaranteed by the checks above
        raise ValueError(f"bill number longer than {MAX_LENGTH} characters: {number}")
    return number
