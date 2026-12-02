"""Health endpoint used by install scripts, CI and monitoring."""

from __future__ import annotations

from django.conf import settings
from django.db import connection
from django.http import HttpRequest, HttpResponseRedirect, JsonResponse
from django.views.decorators.http import require_GET

import tn25


def _database_status() -> str:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return "error"
    return "ok"


def _broker_status() -> str:
    if settings.IS_COUNTER:
        return "not used"
    try:
        import redis

        client = redis.Redis.from_url(str(settings.CELERY_BROKER_URL), socket_timeout=1)
        client.ping()
    except Exception:
        return "error"
    return "ok"


@require_GET
def healthz(request: HttpRequest) -> JsonResponse:
    checks = {"database": _database_status(), "broker": _broker_status()}
    healthy = all(value in ("ok", "not used") for value in checks.values())
    return JsonResponse(
        {
            "status": "ok" if healthy else "error",
            "mode": settings.TN25_MODE,
            "version": tn25.__version__,
            "checks": checks,
        },
        status=200 if healthy else 503,
    )


def root(request: HttpRequest) -> HttpResponseRedirect:
    """The counter's desktop shortcut opens ``/``; owners land on their pages."""
    return HttpResponseRedirect("/counter/" if settings.IS_COUNTER else "/owner/")
