"""Bill arithmetic in integer paise (spec FR-005, FR-020; plan "Testing").

Pure functions: no database, no clock. GST is worked out per line with the phase 0 money module,
so a bill's totals are always the sum of its lines. Totals are never rounded to the rupee.

- Tax-exclusive price: GST is added on top of quantity x price.
- Tax-inclusive price: the guest pays quantity x price; GST is the part of it above the taxable
  value.
- Parcel bills add each item's packing charge (per unit) as its own line, taxed at the item's
  rate and treated like the item's price (inclusive or exclusive).
- Composition scheme: no GST on bills; the taxable value is the amount charged.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from tn25.core.money import BasisPoints, Paise, TaxBreakdown, gst_from_inclusive, gst_on_taxable

GENERAL = "general"
PARCEL = "parcel"
TABLE = "table"
BILL_TYPES = (GENERAL, PARCEL, TABLE)


@dataclass(frozen=True, slots=True)
class LineInput:
    """One item on an order, with the price and tax rate frozen when it was added."""

    name: str
    unit_price: Paise
    quantity: int
    gst_rate_bp: BasisPoints
    price_includes_gst: bool = False
    packing_charge: Paise = 0
    hsn_sac: str = ""

    def __post_init__(self) -> None:
        for field in ("unit_price", "packing_charge", "gst_rate_bp", "quantity"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{field} must be int, got {type(value).__name__}")
        if self.quantity <= 0:
            raise ValueError("quantity must be 1 or more")
        if self.unit_price < 0 or self.packing_charge < 0:
            raise ValueError("prices cannot be negative")


@dataclass(frozen=True, slots=True)
class LineAmount:
    """A priced line of the bill. ``is_packing`` marks a parcel packing charge line."""

    name: str
    quantity: int
    unit_price: Paise
    gst_rate_bp: BasisPoints
    hsn_sac: str
    taxable: Paise
    cgst: Paise
    sgst: Paise
    is_packing: bool = False

    @property
    def tax(self) -> Paise:
        return self.cgst + self.sgst

    @property
    def total(self) -> Paise:
        return self.taxable + self.tax


@dataclass(frozen=True, slots=True)
class RateSummary:
    gst_rate_bp: BasisPoints
    taxable: Paise
    cgst: Paise
    sgst: Paise


@dataclass(frozen=True, slots=True)
class BillAmounts:
    lines: tuple[LineAmount, ...]
    taxable: Paise
    cgst: Paise
    sgst: Paise
    total: Paise
    by_rate: tuple[RateSummary, ...]


def _price(gross: Paise, rate_bp: BasisPoints, inclusive: bool, composition: bool) -> TaxBreakdown:
    if composition:
        return TaxBreakdown(taxable=gross, cgst=0, sgst=0, igst=0)
    if inclusive:
        return gst_from_inclusive(gross, rate_bp)
    return gst_on_taxable(gross, rate_bp)


def _line(
    item: LineInput, unit: Paise, composition: bool, *, packing: bool, name: str
) -> LineAmount:
    rate = 0 if composition else item.gst_rate_bp
    tax = _price(unit * item.quantity, rate, item.price_includes_gst, composition)
    return LineAmount(
        name=name,
        quantity=item.quantity,
        unit_price=unit,
        gst_rate_bp=rate,
        hsn_sac=item.hsn_sac,
        taxable=tax.taxable,
        cgst=tax.cgst,
        sgst=tax.sgst,
        is_packing=packing,
    )


def bill_amounts(
    items: Iterable[LineInput], bill_type: str = GENERAL, composition: bool = False
) -> BillAmounts:
    """Price a bill. Parcel bills get a packing line after each item that has a charge."""
    if bill_type not in BILL_TYPES:
        raise ValueError(f"unknown bill type: {bill_type}")
    lines: list[LineAmount] = []
    for item in items:
        lines.append(_line(item, item.unit_price, composition, packing=False, name=item.name))
        if bill_type == PARCEL and item.packing_charge:
            lines.append(
                _line(item, item.packing_charge, composition, packing=True, name=item.name)
            )
    rates: dict[int, list[int]] = {}
    for line in lines:
        bucket = rates.setdefault(line.gst_rate_bp, [0, 0, 0])
        bucket[0] += line.taxable
        bucket[1] += line.cgst
        bucket[2] += line.sgst
    by_rate = tuple(
        RateSummary(gst_rate_bp=rate, taxable=t, cgst=c, sgst=s)
        for rate, (t, c, s) in sorted(rates.items())
    )
    taxable = sum(line.taxable for line in lines)
    cgst = sum(line.cgst for line in lines)
    sgst = sum(line.sgst for line in lines)
    return BillAmounts(
        lines=tuple(lines),
        taxable=taxable,
        cgst=cgst,
        sgst=sgst,
        total=taxable + cgst + sgst,
        by_rate=by_rate,
    )


def change_due(total: Paise, received: Paise | None) -> Paise | None:
    """Change to give back, or None if no amount was typed. Short payment is an error."""
    if received is None:
        return None
    if received < total:
        raise ValueError("cash received is less than the bill total")
    return received - total
