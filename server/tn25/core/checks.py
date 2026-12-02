"""System checks for a safe server setup (T204)."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Warning, register
from django.db import DatabaseError, connection


@register()
def database_role_respects_rls(**kwargs: Any) -> list[CheckMessage]:
    """Row-level security does not apply to superusers or roles with BYPASSRLS."""
    if settings.IS_COUNTER or connection.vendor != "postgresql":
        return []
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
            )
            row = cursor.fetchone()
    except DatabaseError:
        return []  # no database yet: nothing to say
    if row and (row[0] or row[1]):
        return [
            Warning(
                "The server connects to PostgreSQL as a superuser or a role with BYPASSRLS, "
                "so row-level security does not keep businesses apart.",
                hint="Connect as the ordinary tn25 role that deploy/setup.sh creates.",
                id="tn25.W001",
            )
        ]
    return []
