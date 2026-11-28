from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tn25.core.money import (
    TaxBreakdown,
    format_inr,
    gst_from_inclusive,
    gst_on_taxable,
    round_to_rupee,
    rupees_to_paise,
)

amounts = st.integers(min_value=0, max_value=10**11)  # up to ₹100 crore
rates = st.sampled_from([0, 250, 500, 1200, 1800, 2800]) | st.integers(0, 10_000)


class TestRupeesToPaise:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("262.50", 26250),
            ("0", 0),
            ("1", 100),
            (Decimal("0.05"), 5),
            (12, 1200),
            ("-3.10", -310),
        ],
    )
    def test_converts(self, value, expected):
        assert rupees_to_paise(value) == expected

    def test_rejects_float(self):
        with pytest.raises(TypeError):
            rupees_to_paise(1.5)  # type: ignore[arg-type]

    @pytest.mark.parametrize("value", ["1.005", "abc", "NaN", "Infinity"])
    def test_rejects_bad_values(self, value):
        with pytest.raises(ValueError):
            rupees_to_paise(value)


class TestFormatInr:
    @pytest.mark.parametrize(
        ("paise", "text"),
        [
            (0, "₹0.00"),
            (5, "₹0.05"),
            (26200, "₹262.00"),
            (100000, "₹1,000.00"),
            (10000000, "₹1,00,000.00"),
            (1234567890, "₹1,23,45,678.90"),
            (-150, "-₹1.50"),
        ],
    )
    def test_indian_grouping(self, paise, text):
        assert format_inr(paise) == text

    def test_without_symbol(self):
        assert format_inr(10000000, symbol=False) == "1,00,000.00"

    def test_rejects_float_and_bool(self):
        with pytest.raises(TypeError):
            format_inr(1.0)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            format_inr(True)


class TestGstOnTaxable:
    def test_restaurant_bill_example(self):
        # ₹250.00 at 5%: CGST 2.5% = 6.25, SGST 2.5% = 6.25
        result = gst_on_taxable(25000, 500)
        assert result == TaxBreakdown(taxable=25000, cgst=625, sgst=625, igst=0)
        assert result.total == 26250

    def test_half_paisa_rounds_up(self):
        # 2.5% of ₹1.01 = 2.525 paise -> 3
        assert gst_on_taxable(101, 500).cgst == 3
        # 2.5% of ₹1.00 = 2.5 paise, exactly half -> 3 (half-even would give 2)
        assert gst_on_taxable(100, 500).cgst == 3

    def test_igst(self):
        assert gst_on_taxable(25000, 1800, intra_state=False) == TaxBreakdown(25000, 0, 0, 4500)

    @pytest.mark.parametrize("rate", [-1, 10_001])
    def test_rejects_bad_rate(self, rate):
        with pytest.raises(ValueError):
            gst_on_taxable(100, rate)

    @given(amounts, rates)
    def test_cgst_equals_sgst_and_close_to_exact(self, taxable, rate):
        result = gst_on_taxable(taxable, rate)
        assert result.cgst == result.sgst
        assert result.igst == 0
        exact = Decimal(taxable) * rate / 10_000
        assert abs(Decimal(result.tax) - exact) <= 1

    @given(amounts, rates)
    def test_igst_within_half_paisa(self, taxable, rate):
        result = gst_on_taxable(taxable, rate, intra_state=False)
        exact = Decimal(taxable) * rate / 10_000
        assert abs(Decimal(result.igst) - exact) <= Decimal("0.5")


class TestGstFromInclusive:
    def test_example(self):
        # ₹105.00 inclusive of 5% -> ₹100.00 + ₹5.00
        assert gst_from_inclusive(10500, 500) == TaxBreakdown(10000, 250, 250, 0)

    def test_inclusive_odd_paisa_goes_to_sgst(self):
        # ₹1.05 inclusive of 5% -> taxable 100, tax 5 split 2 + 3
        assert gst_from_inclusive(105, 500) == TaxBreakdown(100, 2, 3, 0)

    def test_inclusive_negative_mirrors_positive(self):
        assert gst_from_inclusive(-105, 500) == TaxBreakdown(-100, -2, -3, 0)

    def test_inter_state(self):
        assert gst_from_inclusive(11800, 1800, intra_state=False) == TaxBreakdown(10000, 0, 0, 1800)

    @given(amounts, rates, st.booleans())
    def test_negative_is_exact_mirror(self, gross, rate, intra):
        for fn in (gst_from_inclusive, gst_on_taxable):
            pos = fn(gross, rate, intra_state=intra)
            neg = fn(-gross, rate, intra_state=intra)
            assert neg == TaxBreakdown(-pos.taxable, -pos.cgst, -pos.sgst, -pos.igst)

    @given(amounts, rates, st.booleans())
    def test_total_always_equals_gross(self, gross, rate, intra):
        result = gst_from_inclusive(gross, rate, intra_state=intra)
        assert result.total == gross
        assert result.taxable >= 0
        assert abs(result.cgst - result.sgst) <= 1


class TestRoundToRupee:
    @pytest.mark.parametrize(
        ("amount", "rounded", "adjust"),
        [(26250, 26300, 50), (26249, 26200, -49), (26200, 26200, 0), (-150, -200, -50)],
    )
    def test_examples(self, amount, rounded, adjust):
        assert round_to_rupee(amount) == (rounded, adjust)

    @given(st.integers(-(10**11), 10**11))
    def test_properties(self, amount):
        rounded, adjust = round_to_rupee(amount)
        assert rounded % 100 == 0
        assert rounded == amount + adjust
        assert -50 < adjust <= 50 or (amount < 0 and adjust == -50)
