"""Helpers for driving the cashier screen in tests."""

from __future__ import annotations

import re
from typing import Any

_TOTAL = re.compile(r'name="total" value="(\d+)"')
_ORDER = re.compile(r'name="order" value="([0-9a-f-]+)"')


def shown(client: Any) -> dict[str, str]:
    """The total and order the screen shows now, as its Pay form sends them."""
    page = client.get("/counter/bill/").content.decode()
    found = {}
    for name, pattern in (("total", _TOTAL), ("order", _ORDER)):
        match = pattern.search(page)
        if match:
            found[name] = match.group(1)
    return found


def pay(client: Any, data: dict[str, str] | None = None) -> Any:
    """Press Pay the way the screen does: with the total and order the cashier sees on it."""
    data = {**shown(client), **(data or {})}
    return client.post("/counter/bill/pay/", data, HTTP_HX_REQUEST="true")
