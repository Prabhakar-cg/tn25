"""UUIDv7 identifiers made on the device that creates a record (Constitution Principle I).

Python 3.12 has no ``uuid.uuid7``, so this follows RFC 9562 section 5.7: a 48-bit Unix time in
milliseconds, version 7, 12 bits of sub-millisecond ordering, variant bits and 62 random bits.
IDs made by one process always increase, even within the same millisecond or if the clock
steps back, so they sort in creation order on that device.
"""

from __future__ import annotations

import os
import threading
import time
import uuid

_lock = threading.Lock()
_last_ms = 0
_last_seq = 0
_SEQ_MAX = 0xFFF


def uuid7(now_ms: int | None = None) -> uuid.UUID:
    """Return a new UUIDv7. ``now_ms`` is for tests only."""
    global _last_ms, _last_seq
    with _lock:
        ms = time.time_ns() // 1_000_000 if now_ms is None else now_ms
        if ms > _last_ms:
            _last_ms = ms
            _last_seq = int.from_bytes(os.urandom(2), "big") & 0x3FF  # leave room to count up
        else:
            # Same millisecond, or the clock went back: keep the last time and count up.
            _last_seq += 1
            if _last_seq > _SEQ_MAX:
                _last_ms += 1
                _last_seq = 0
        ms, seq = _last_ms, _last_seq
    rand = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= seq << 64
    value |= 0b10 << 62
    value |= rand
    return uuid.UUID(int=value)


def uuid7_time_ms(value: uuid.UUID) -> int:
    """The Unix time in milliseconds stored in a UUIDv7."""
    return value.int >> 80
