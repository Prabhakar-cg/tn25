"""PostgreSQL row-level security per business (Constitution Principle V, FR-038).

Every table with a ``business_id`` column (and the business table itself, on ``id``) gets a
policy that only shows rows of the business named in the ``tn25.business_id`` setting of the
database session. ``FORCE ROW LEVEL SECURITY`` makes the policy apply to the table owner too,
which is the role the app connects as. Nothing set means nothing visible: a code path that
forgets to choose a business sees no rows rather than every business's rows.

System work that must see every business (pairing lookups, the back office, management
commands) uses :func:`bypass`. SQLite (counter, local tests) has no row-level security; the
counter holds one business only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from django.apps import apps
from django.db import connection, transaction
from django.http import HttpRequest, HttpResponse

POLICY = "tn25_business"
BUSINESS_SETTING = "tn25.business_id"
BYPASS_SETTING = "tn25.bypass_rls"


def _enabled() -> bool:
    return connection.vendor == "postgresql"


def _get(name: str) -> str:
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting(%s, true)", [name])
        row = cursor.fetchone()
    return (row[0] or "") if row else ""


def _set(name: str, value: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config(%s, %s, false)", [name, value])


@contextmanager
def business_scope(business_id: Any) -> Iterator[None]:
    """Let queries inside the block see only ``business_id``'s rows."""
    if not _enabled():
        yield
        return
    previous = _get(BUSINESS_SETTING)
    _set(BUSINESS_SETTING, str(business_id))
    try:
        yield
    finally:
        _set(BUSINESS_SETTING, previous)


@contextmanager
def bypass() -> Iterator[None]:
    """Let queries inside the block see every business. Use only for system work."""
    if not _enabled():
        yield
        return
    previous = _get(BYPASS_SETTING)
    _set(BYPASS_SETTING, "on")
    try:
        yield
    finally:
        _set(BYPASS_SETTING, previous)


def protected_tables() -> list[tuple[str, str]]:
    """``(table, column)`` for every table that row-level security covers."""
    from tn25.business.models import Business
    from tn25.core.models import BusinessOwned
    from tn25.sync.models import SyncClock

    tables = [(Business._meta.db_table, "id"), (SyncClock._meta.db_table, "business_id")]
    for model in apps.get_models():
        if issubclass(model, BusinessOwned) and not model._meta.proxy:
            tables.append((model._meta.db_table, "business_id"))
    return sorted(set(tables))


def install_policies(**kwargs: Any) -> None:
    """post_migrate handler: (re)create the policy on every protected table. Idempotent."""
    sender = kwargs.get("sender")
    if not _enabled() or getattr(sender, "label", "core") != "core":
        return  # post_migrate is sent once per app; doing the work once is enough
    condition = (
        f"current_setting('{BYPASS_SETTING}', true) = 'on' "
        f"OR {{column}}::text = current_setting('{BUSINESS_SETTING}', true)"
    )
    for table, column in protected_tables():
        check = condition.format(column=column)
        # One transaction per table: never leave a table with security on and no policy
        # (that would hide every row) if the drop commits and the create does not.
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
            cursor.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
            cursor.execute(f'DROP POLICY IF EXISTS {POLICY} ON "{table}"')
            cursor.execute(
                f'CREATE POLICY {POLICY} ON "{table}" USING ({check}) WITH CHECK ({check})'
            )


def owner_business_id(user: Any) -> Any:
    """The business owned by a logged-in user, or None."""
    from tn25.business.models import Business

    if not getattr(user, "is_authenticated", False):
        return None
    with bypass():
        return Business.objects.filter(owner=user).values_list("id", flat=True).first()


class BusinessScopeMiddleware:
    """Scope each request to the logged-in owner's business.

    Superusers get the whole database only in the back office (``/admin/``). Device (counter)
    API calls choose their business in the view, after the device token is checked.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        user = getattr(request, "user", None)
        if request.path.startswith("/admin/") and getattr(user, "is_superuser", False):
            with bypass():
                return self.get_response(request)
        business_id = owner_business_id(user)
        request.business_id = business_id  # type: ignore[attr-defined]
        if business_id is None:
            return self.get_response(request)
        with business_scope(business_id):
            return self.get_response(request)
