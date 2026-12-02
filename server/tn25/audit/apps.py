from typing import Any

from django.apps import AppConfig
from django.db import connection
from django.db.models.signals import post_migrate

_TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION tn25_audit_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit events are append-only';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS tn25_audit_append_only ON "{table}";
CREATE TRIGGER tn25_audit_append_only BEFORE UPDATE OR DELETE ON "{table}"
    FOR EACH ROW EXECUTE FUNCTION tn25_audit_append_only();
"""


def install_trigger(**kwargs: Any) -> None:
    if connection.vendor != "postgresql" or getattr(kwargs.get("sender"), "label", "") != "audit":
        return
    from tn25.audit.models import AuditEvent

    with connection.cursor() as cursor:
        cursor.execute(_TRIGGER_SQL.format(table=AuditEvent._meta.db_table))


class AuditConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tn25.audit"
    label = "audit"

    def ready(self) -> None:
        post_migrate.connect(install_trigger, dispatch_uid="tn25_audit_trigger")
