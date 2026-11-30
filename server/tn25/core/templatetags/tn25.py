"""Template filters for money and rates (Principle IX: Indian digit grouping)."""

from __future__ import annotations

from decimal import Decimal

from django import template

from tn25.core.money import format_inr

register = template.Library()


@register.filter
def inr(paise: int | str | None) -> str:
    """``26200`` -> ``₹262.00``; ``10000000`` -> ``₹1,00,000.00``."""
    if paise is None or paise == "":
        return ""
    return format_inr(int(paise))


@register.filter
def percent(basis_points: int | None) -> str:
    """``500`` -> ``5%``; ``250`` -> ``2.5%``."""
    if basis_points is None:
        return ""
    value = (Decimal(int(basis_points)) / 100).normalize()
    return f"{value:f}%"
