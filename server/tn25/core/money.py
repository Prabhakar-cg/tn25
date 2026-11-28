"""Money in integer paise (Constitution Principle II).

All amounts are ``int`` paise: ₹262.00 is ``26200``. Floats are rejected everywhere.
Tax rates are ``int`` basis points: 5% is ``500``. Rounding is ROUND_HALF_UP to the paisa.

- Tax on a taxable value (``gst_on_taxable``): each component (CGST, SGST or IGST) is rounded
  once, so CGST always equals SGST and the total is taxable value plus components.
- Tax-inclusive prices (``gst_from_inclusive``): the taxable value is rounded, the tax is the
  rest of the gross price, and that tax is split with any odd paisa going to SGST. CGST and SGST
  can then differ by one paisa, and the total always equals the price on the menu.
- Negative amounts (credit notes, refunds) give exactly the negated result of the positive
  amount, in both functions.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

Paise = int
BasisPoints = int

_BP_SCALE = 10_000


def _check_paise(value: object, name: str = "amount") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be int paise, got {type(value).__name__}")
    return value


def _check_rate(rate_bp: object) -> int:
    rate = _check_paise(rate_bp, "rate_bp")
    if not 0 <= rate <= _BP_SCALE:
        raise ValueError(f"rate_bp must be between 0 and {_BP_SCALE}, got {rate}")
    return rate


def _round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def rupees_to_paise(rupees: str | Decimal | int) -> Paise:
    """Convert a rupee amount like ``"262.50"`` to paise. More than 2 decimals is an error."""
    if isinstance(rupees, float):
        raise TypeError("floats are not allowed for money; pass a string or Decimal")
    try:
        value = Decimal(rupees)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"not a valid rupee amount: {rupees!r}") from exc
    if not value.is_finite():
        raise ValueError(f"not a valid rupee amount: {rupees!r}")
    paise = value * 100
    if paise != paise.to_integral_value():
        raise ValueError(f"rupee amount has more than 2 decimal places: {rupees!r}")
    return int(paise)


def format_inr(paise: Paise, symbol: bool = True) -> str:
    """Format paise with Indian digit grouping: ``10000000`` -> ``₹1,00,000.00``."""
    amount = _check_paise(paise)
    sign = "-" if amount < 0 else ""
    rupees, p = divmod(abs(amount), 100)
    digits = str(rupees)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        groups.insert(0, head)
        digits = ",".join([*groups, tail])
    return f"{sign}{'₹' if symbol else ''}{digits}.{p:02d}"


@dataclass(frozen=True, slots=True)
class TaxBreakdown:
    """Tax on one taxable amount. Intra-state uses CGST + SGST; inter-state uses IGST."""

    taxable: Paise
    cgst: Paise
    sgst: Paise
    igst: Paise

    @property
    def tax(self) -> Paise:
        return self.cgst + self.sgst + self.igst

    @property
    def total(self) -> Paise:
        return self.taxable + self.tax


def gst_on_taxable(taxable: Paise, rate_bp: BasisPoints, intra_state: bool = True) -> TaxBreakdown:
    """GST for a tax-exclusive price.

    Intra-state: CGST and SGST are each half the rate, each rounded to the paisa, so they are
    always equal. Inter-state: IGST at the full rate.
    """
    amount = _check_paise(taxable, "taxable")
    rate = _check_rate(rate_bp)
    if intra_state:
        half = _round_half_up(Decimal(amount) * Decimal(rate) / Decimal(2 * _BP_SCALE))
        return TaxBreakdown(taxable=amount, cgst=half, sgst=half, igst=0)
    igst = _round_half_up(Decimal(amount) * Decimal(rate) / Decimal(_BP_SCALE))
    return TaxBreakdown(taxable=amount, cgst=0, sgst=0, igst=igst)


def gst_from_inclusive(
    gross: Paise, rate_bp: BasisPoints, intra_state: bool = True
) -> TaxBreakdown:
    """Split a tax-inclusive price into taxable value and tax. ``total`` always equals ``gross``."""
    amount = _check_paise(gross, "gross")
    rate = _check_rate(rate_bp)
    taxable = _round_half_up(Decimal(amount) * _BP_SCALE / Decimal(_BP_SCALE + rate))
    tax = amount - taxable
    if intra_state:
        # Split by size, then restore the sign, so a credit note mirrors its bill exactly.
        cgst = abs(tax) // 2 * (1 if tax >= 0 else -1)
        return TaxBreakdown(taxable=taxable, cgst=cgst, sgst=tax - cgst, igst=0)
    return TaxBreakdown(taxable=taxable, cgst=0, sgst=0, igst=tax)


def round_to_rupee(amount: Paise) -> tuple[Paise, Paise]:
    """Round a bill total to the nearest rupee (50 paise rounds up).

    Returns ``(rounded_total, adjustment)`` where ``rounded_total == amount + adjustment``.
    """
    value = _check_paise(amount)
    rounded = _round_half_up(Decimal(value) / 100) * 100
    return rounded, rounded - value
