"""Helpers for driving the cashier screen in tests."""

from __future__ import annotations

import re
from typing import Any

_TOTAL = re.compile(r'name="total" value="(\d+)"')


def pay(client: Any, data: dict[str, str] | None = None) -> Any:
    """Press Pay the way the screen does: with the total the cashier sees on it."""
    data = dict(data or {})
    if "total" not in data:
        shown = _TOTAL.search(client.get("/counter/bill/").content.decode())
        if shown:
            data["total"] = shown.group(1)
    return client.post("/counter/bill/pay/", data, HTTP_HX_REQUEST="true")
