from typing import Any

from django.apps import AppConfig
from django.db import connection
from django.db.models.signals import post_migrate

# Issued bills, their lines and payments, cancels, credit notes, cash outs, cash counts and day
# events are tax and cash records: never changed or deleted (Principle III). The models refuse
# it; these triggers make the database refuse it too.
_POSTGRES = """
CREATE OR REPLACE FUNCTION tn25_bill_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'issued bills are never changed or deleted';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS tn25_bill_immutable ON "{table}";
CREATE TRIGGER tn25_bill_immutable BEFORE UPDATE OR DELETE ON "{table}"
    FOR EACH ROW EXECUTE FUNCTION tn25_bill_immutable();
"""
_SQLITE = (
    'CREATE TRIGGER IF NOT EXISTS "tn25_{table}_no_{op}" BEFORE {op} ON "{table}" '
    "BEGIN SELECT RAISE(ABORT, 'issued bills are never changed or deleted'); END"
)


def immutable_tables() -> list[str]:
    from tn25.billing import models as m

    guarded = (
        m.Bill,
        m.BillLine,
        m.Payment,
        m.BillCancel,
        m.CreditNote,
        m.CreditNoteLine,
        m.CashOut,
        m.CashCount,
        m.DayEvent,
    )
    return [model._meta.db_table for model in guarded]


def install_triggers(**kwargs: Any) -> None:
    if getattr(kwargs.get("sender"), "label", "") != "billing":
        return
    with connection.cursor() as cursor:
        for table in immutable_tables():
            if connection.vendor == "postgresql":
                cursor.execute(_POSTGRES.format(table=table))
            elif connection.vendor == "sqlite":
                for op in ("UPDATE", "DELETE"):
                    cursor.execute(_SQLITE.format(table=table, op=op))


class BillingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tn25.billing"
    label = "billing"

    def ready(self) -> None:
        post_migrate.connect(install_triggers, dispatch_uid="tn25_bill_triggers")
