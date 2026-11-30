import string
import uuid
from datetime import UTC, date, datetime, time

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tn25.business import gstin
from tn25.business.pins import check_pin, is_valid_pin, make_pin_hash
from tn25.core.businessday import business_day, business_day_bounds, parse_cutoff
from tn25.core.ids import uuid7, uuid7_time_ms


def test_uuid7_version_and_variant():
    value = uuid7()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_uuid7_increases_within_one_millisecond_and_when_clock_goes_back():
    ids = [uuid7(now_ms=1_700_000_000_000) for _ in range(5000)]
    ids.append(uuid7(now_ms=1_600_000_000_000))  # clock stepped back
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)


def test_uuid7_carries_time():
    assert abs(uuid7_time_ms(uuid7(now_ms=1_800_000_000_123)) - 1_800_000_000_123) < 5


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(2026, 11, 30, 3, 59, tzinfo=UTC), date(2026, 11, 30)),  # 09:29 IST
        (datetime(2026, 11, 30, 22, 29, tzinfo=UTC), date(2026, 11, 30)),  # 03:59 IST next day
        (datetime(2026, 11, 30, 22, 30, tzinfo=UTC), date(2026, 12, 1)),  # 04:00 IST
        (datetime(2027, 3, 31, 20, 0, tzinfo=UTC), date(2027, 3, 31)),  # 01:30 IST 1 April
    ],
)
def test_business_day_with_default_4am_cutoff(moment, expected):
    assert business_day(moment) == expected


def test_business_day_midnight_cutoff_and_bounds():
    assert business_day(datetime(2026, 11, 30, 18, 31, tzinfo=UTC), time(0, 0)) == date(2026, 12, 1)
    start, end = business_day_bounds(date(2026, 12, 1))
    assert (end - start).total_seconds() == 24 * 3600
    assert start.hour == 4


def test_business_day_rejects_naive_and_parses_cutoff():
    with pytest.raises(ValueError, match="aware"):
        business_day(datetime(2026, 1, 1))
    assert parse_cutoff("04:30") == time(4, 30)
    with pytest.raises(ValueError):
        parse_cutoff("4")


@pytest.mark.parametrize("value", ["27AAPFU0939F1ZV", "29AAGCB7383J1Z4", "33AABCT1332L1ZL"])
def test_valid_gstins(value):
    assert gstin.is_valid(value)
    assert gstin.is_valid(value.lower())


@pytest.mark.parametrize("value", ["", "33AABCT1332L1ZM", "33AABCT1332L1Z", "3XAABCT1332L1ZL"])
def test_invalid_gstins(value):
    assert not gstin.is_valid(value)


def test_gstin_state_code():
    assert gstin.state_code(" 33aabct1332l1zl ") == gstin.TAMIL_NADU


def test_pin_hash_round_trip_and_salt():
    first, second = make_pin_hash("1234"), make_pin_hash("1234")
    assert first != second
    assert check_pin("1234", first)
    assert not check_pin("1235", first)
    assert not check_pin("1234", "garbage")
    assert not check_pin("abcd", first)


@given(st.text(max_size=8))
def test_pin_validation(pin):
    assert is_valid_pin(pin) == (pin.isascii() and pin.isdigit() and 4 <= len(pin) <= 6)


def test_make_pin_hash_rejects_bad_pin():
    with pytest.raises(ValueError):
        make_pin_hash("12")


def _reference_check_character(first14: str) -> str:
    """GSTN check digit written out independently: weights 1,2,1,2...; base-36 digit sum."""
    digits = [int(char, 36) for char in first14]
    total = 0
    for position, value in enumerate(digits):
        weighted = value * (1 if position % 2 == 0 else 2)
        quotient, remainder = divmod(weighted, 36)
        total += quotient + remainder
    check = (36 - total % 36) % 36
    return "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[check]


@given(
    state=st.integers(min_value=1, max_value=38),
    pan_letters=st.text(alphabet=string.ascii_uppercase, min_size=6, max_size=6),
    pan_digits=st.text(alphabet=string.digits, min_size=4, max_size=4),
    entity=st.sampled_from("123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
)
def test_gstin_check_character_matches_reference(state, pan_letters, pan_digits, entity):
    first14 = f"{state:02d}{pan_letters[:5]}{pan_digits}{pan_letters[5]}{entity}Z"
    check = _reference_check_character(first14)
    assert gstin.is_valid(first14 + check)
    wrong = next(c for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c != check)
    assert not gstin.is_valid(first14 + wrong)
