from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tn25.core.billno import financial_year_label, financial_year_start, format_bill_number


@pytest.mark.parametrize(
    ("day", "label"),
    [
        (date(2026, 11, 28), "26-27"),
        (date(2026, 4, 1), "26-27"),
        (date(2026, 3, 31), "25-26"),
        (date(2027, 3, 31), "26-27"),
        (date(2099, 12, 31), "99-00"),
    ],
)
def test_financial_year_label(day, label):
    assert financial_year_label(day) == label


def test_financial_year_start():
    assert financial_year_start(date(2027, 1, 15)) == 2026


def test_format_example():
    assert format_bill_number("A", date(2026, 11, 28), 142) == "A/26-27/000142"


@pytest.mark.parametrize("series", ["", "a", "1A", "ABCD", "A-1", "A\n"])
def test_rejects_bad_series(series):
    with pytest.raises(ValueError):
        format_bill_number(series, date(2026, 11, 28), 1)


@pytest.mark.parametrize("sequence", [0, -1, 1_000_000])
def test_rejects_out_of_range_sequence(sequence):
    with pytest.raises(ValueError):
        format_bill_number("A", date(2026, 11, 28), sequence)


def test_rejects_non_int_sequence():
    with pytest.raises(TypeError):
        format_bill_number("A", date(2026, 11, 28), "1")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        format_bill_number("A", date(2026, 11, 28), True)


@given(
    st.from_regex(r"[A-Z][A-Z0-9]{0,2}", fullmatch=True),
    st.dates(min_value=date(2000, 1, 1), max_value=date(2099, 12, 31)),
    st.integers(1, 999_999),
)
def test_always_within_gst_limit_and_sortable(series, day, sequence):
    number = format_bill_number(series, day, sequence)
    assert len(number) <= 16
    assert number.split("/")[2] == f"{sequence:06d}"
