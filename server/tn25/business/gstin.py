"""GSTIN validation (spec US1 scenario 2).

A GSTIN has 15 characters: 2-digit state code, 10-character PAN, entity number, the letter Z
and a check character computed with the GSTN base-36 algorithm.
"""

from __future__ import annotations

import re

TAMIL_NADU = "33"
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_PATTERN = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]")


def check_character(first14: str) -> str:
    total = 0
    for index, char in enumerate(first14):
        product = _ALPHABET.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return _ALPHABET[(36 - total % 36) % 36]


def normalise(value: str) -> str:
    return value.strip().upper().replace(" ", "")


def is_valid(value: str) -> bool:
    gstin = normalise(value)
    return bool(_PATTERN.fullmatch(gstin)) and check_character(gstin[:14]) == gstin[14]


def state_code(value: str) -> str:
    return normalise(value)[:2]
