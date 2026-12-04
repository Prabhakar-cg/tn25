"""Bill arithmetic in integer paise (spec FR-005, FR-020; plan "Testing").

Pure functions: no database, no clock. GST is worked out per line with the phase 0 money module,
so a bill's totals are always the sum of its lines. Totals are never rounded to the rupee.

- Tax-exclusive price: GST is added on top of quantity x price.
- Tax-inclusive price: the guest pays quantity x price; GST is the part of it above the taxable
  value.
- Parcel bills add each item's packing charge (per unit) as its own line, taxed at the item's
  rate and treated like the item's price (inclusive or exclusive).
- Composition scheme: no GST on bills; the taxable value is the amount charged.
- Discount (percent or flat, on the whole bill): taken off before tax (FR-020). It is spread
  over the lines, packing lines included, in proportion to each line's value; the paise left
  over go to the lines with the largest remainders, so the shares add up exactly. Each line's
  GST is then worked out on its discounted value.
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
class Discount:
    """A whole-bill discount: ``percent_bp`` (1000 = 10%) or ``flat`` paise, not both."""

    percent_bp: BasisPoints = 0
    flat: Paise = 0

    def __post_init__(self) -> None:
        for field in ("percent_bp", "flat"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{field} must be int, got {type(value).__name__}")
        if not 0 <= self.percent_bp <= 10_000:
            raise ValueError("percent must be 0 to 100")
        if self.flat < 0:
            raise ValueError("a discount cannot be negative")
        if self.percent_bp and self.flat:
            raise ValueError("a discount is a percent or an amount, not both")

    def amount(self, base: Paise) -> Paise:
        """The discount on ``base`` paise: a percent rounds half up; a flat amount is capped."""
        if self.percent_bp:
            return (base * self.percent_bp + 5_000) // 10_000
        return min(self.flat, base)


@dataclass(frozen=True, slots=True)
class LineAmount:
    """A priced line of the bill. ``is_packing`` marks a parcel packing charge line.

    ``discount`` is this line's share of the bill discount; ``taxable`` and the tax are worked
    out after it.
    """

    name: str
    quantity: int
    unit_price: Paise
    gst_rate_bp: BasisPoints
    hsn_sac: str
    taxable: Paise
    cgst: Paise
    sgst: Paise
    is_packing: bool = False
    discount: Paise = 0

    @property
    def tax(self) -> Paise:
        return self.cgst + self.sgst

    @property
    def total(self) -> Paise:
        return self.taxable + self.tax


@dataclass(frozen=True, slots=True)
class TaxShare:
    """Part of a bill line, for example the units refunded by a credit note."""

    taxable: Paise
    cgst: Paise
    sgst: Paise

    @property
    def total(self) -> Paise:
        return self.taxable + self.cgst + self.sgst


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
    discount: Paise = 0
    subtotal: Paise = 0  # the lines' value before the discount (quantity x price)


def _price(gross: Paise, rate_bp: BasisPoints, inclusive: bool, composition: bool) -> TaxBreakdown:
    if composition:
        return TaxBreakdown(taxable=gross, cgst=0, sgst=0, igst=0)
    if inclusive:
        return gst_from_inclusive(gross, rate_bp)
    return gst_on_taxable(gross, rate_bp)


def _line(
    item: LineInput, unit: Paise, composition: bool, *, packing: bool, name: str, discount: Paise
) -> LineAmount:
    rate = 0 if composition else item.gst_rate_bp
    tax = _price(unit * item.quantity - discount, rate, item.price_includes_gst, composition)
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
        discount=discount,
    )


def spread(amount: Paise, weights: list[Paise]) -> list[Paise]:
    """Split ``amount`` over ``weights`` in proportion, exactly (largest remainder).

    Ties go to the earlier line. ``amount`` must not be more than the sum of the weights.
    """
    base = sum(weights)
    if amount == 0 or base == 0:
        return [0] * len(weights)
    if not 0 < amount <= base:
        raise ValueError("cannot spread more than the total")
    shares = [amount * weight // base for weight in weights]
    left = amount - sum(shares)
    by_remainder = sorted(range(len(weights)), key=lambda i: (-(amount * weights[i] % base), i))
    for i in by_remainder[:left]:
        shares[i] += 1
    return shares


def bill_amounts(
    items: Iterable[LineInput],
    bill_type: str = GENERAL,
    composition: bool = False,
    discount: Discount | None = None,
) -> BillAmounts:
    """Price a bill. Parcel bills get a packing line after each item that has a charge."""
    if bill_type not in BILL_TYPES:
        raise ValueError(f"unknown bill type: {bill_type}")
    priced: list[tuple[LineInput, Paise, bool]] = []
    for item in items:
        priced.append((item, item.unit_price, False))
        if bill_type == PARCEL and item.packing_charge:
            priced.append((item, item.packing_charge, True))
    values = [unit * item.quantity for item, unit, _ in priced]
    subtotal = sum(values)
    off = discount.amount(subtotal) if discount is not None else 0
    lines = [
        _line(item, unit, composition, packing=packing, name=item.name, discount=share)
        for (item, unit, packing), share in zip(priced, spread(off, values), strict=True)
    ]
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
        discount=off,
        subtotal=subtotal,
    )


def change_due(total: Paise, received: Paise | None) -> Paise | None:
    """Change to give back, or None if no amount was typed. Short payment is an error."""
    if received is None:
        return None
    if received < total:
        raise ValueError("cash received is less than the bill total")
    return received - total
