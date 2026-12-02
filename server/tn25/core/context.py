"""Template context available on every page."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.http import HttpRequest

import tn25


def site(request: HttpRequest) -> dict[str, Any]:
    return {"TN25_MODE": settings.TN25_MODE, "TN25_VERSION": tn25.__version__}
