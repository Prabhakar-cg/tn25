"""Bill arithmetic (FR-005, FR-020): property and example tests."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tn25.billing.calc import GENERAL, PARCEL, LineInput, bill_amounts, change_due

RATES = st.sampled_from([0, 500, 1200, 1800, 2800, 250])
lines = st.builds(
    LineInput,
    name=st.just("Item"),
    unit_price=st.integers(min_value=0, max_value=5_000_00),
    quantity=st.integers(min_value=1, max_value=50),
    gst_rate_bp=RATES,
    price_includes_gst=st.booleans(),
    packing_charge=st.integers(min_value=0, max_value=50_00),
)


@given(st.lists(lines, min_size=1, max_size=20), st.sampled_from([GENERAL, PARCEL]))
def test_totals_are_the_sum_of_lines(items, bill_type):
    bill = bill_amounts(items, bill_type)
    assert bill.total == sum(line.total for line in bill.lines)
    assert bill.taxable == sum(r.taxable for r in bill.by_rate)
    assert bill.cgst == sum(r.cgst for r in bill.by_rate)
    assert bill.sgst == sum(r.sgst for r in bill.by_rate)
    assert bill.total == bill.taxable + bill.cgst + bill.sgst


@given(st.lists(lines, min_size=1, max_size=20))
def test_inclusive_prices_charge_exactly_the_menu_price(items):
    inclusive = [i for i in items if i.price_includes_gst]
    bill = bill_amounts(inclusive, PARCEL)
    expected = sum((i.unit_price + i.packing_charge) * i.quantity for i in inclusive)
    assert bill.total == expected


@given(st.lists(lines, min_size=1, max_size=20))
def test_exclusive_cgst_equals_sgst(items):
    exclusive = [i for i in items if not i.price_includes_gst]
    for line in bill_amounts(exclusive).lines:
        assert line.cgst == line.sgst


@given(st.lists(lines, min_size=1, max_size=20))
def test_packing_lines_only_on_parcel(items):
    general = bill_amounts(items, GENERAL)
    parcel = bill_amounts(items, PARCEL)
    assert not any(line.is_packing for line in general.lines)
    assert sum(line.is_packing for line in parcel.lines) == sum(
        1 for i in items if i.packing_charge
    )


@given(st.lists(lines, min_size=1, max_size=20))
def test_composition_has_no_gst(items):
    bill = bill_amounts(items, PARCEL, composition=True)
    assert bill.cgst == bill.sgst == 0
    assert all(line.gst_rate_bp == 0 for line in bill.lines)


def test_example_bill_has_no_round_off():
    # 2 x Ghee Dosa at ₹120 + 5% exclusive, 1 x Coffee ₹22 inclusive at 5%
    bill = bill_amounts(
        [
            LineInput("Ghee Dosa", 12000, 2, 500),
            LineInput("Coffee", 2200, 1, 500, price_includes_gst=True),
        ]
    )
    dosa, coffee = bill.lines
    assert (dosa.taxable, dosa.cgst, dosa.sgst) == (24000, 600, 600)
    assert (coffee.taxable, coffee.cgst, coffee.sgst) == (2095, 52, 53)
    assert bill.total == 25200 + 2200


def test_parcel_packing_line_taxed_at_item_rate():
    bill = bill_amounts([LineInput("Biryani · Half", 14000, 1, 500, packing_charge=500)], PARCEL)
    item, packing = bill.lines
    assert packing.is_packing and packing.taxable == 500 and packing.cgst == 13
    assert bill.total == item.total + packing.total


def test_bad_inputs_are_refused():
    with pytest.raises(ValueError):
        LineInput("x", 100, 0, 500)
    with pytest.raises(TypeError):
        LineInput("x", 1.5, 1, 500)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        bill_amounts([], "takeaway")


def test_change_due():
    assert change_due(26240, None) is None
    assert change_due(26240, 30000) == 3760
    with pytest.raises(ValueError):
        change_due(26240, 26000)
