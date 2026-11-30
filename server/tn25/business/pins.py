"""Staff PINs (FR-007): stored only as salted hashes, checked offline at the counter.

PBKDF2-SHA256 with fewer rounds than Django's password hasher, because the counter checks a
PIN on every unlock and must stay quick on a 2018 dual-core PC. A 4-6 digit PIN cannot resist
an offline guess anyway; the protection is the salted hash plus the counter's lockout after
5 wrong tries.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 60_000
_PIN = re.compile(r"[0-9]{4,6}")


def is_valid_pin(pin: str) -> bool:
    return bool(_PIN.fullmatch(pin))


def _derive(pin: str, salt: str, iterations: int) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), iterations).hex()


def make_pin_hash(pin: str) -> str:
    if not is_valid_pin(pin):
        raise ValueError("PIN must be 4 to 6 digits")
    salt = secrets.token_hex(16)
    return f"{ALGORITHM}${ITERATIONS}${salt}${_derive(pin, salt, ITERATIONS)}"


def check_pin(pin: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, digest = encoded.split("$")
        rounds = int(iterations)
    except ValueError:
        return False
    if algorithm != ALGORITHM or not is_valid_pin(pin):
        return False
    return hmac.compare_digest(_derive(pin, salt, rounds), digest)
