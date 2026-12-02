"""M3 data migrations on a database that already holds M2 bills (deployed Pi and laptop)."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("billing", "0001_initial"), ("business", "0002_alter_business_bill_footer_and_more")]
AFTER = [("billing", "0002_kitchen_rounds"), ("business", "0003_counter_kitchen_and_tokens")]


@pytest.fixture
def _drop_bill_guards():
    """The flush after this test must clear the bills; the next migrate puts the guards back."""
    yield
    from tn25.billing.apps import immutable_tables

    with connection.cursor() as cursor:
        for table in immutable_tables():
            if connection.vendor == "postgresql":
                cursor.execute(f'DROP TRIGGER IF EXISTS tn25_bill_immutable ON "{table}"')
            else:
                for op in ("UPDATE", "DELETE"):
                    cursor.execute(f'DROP TRIGGER IF EXISTS "tn25_{table}_no_{op}"')


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("_drop_bill_guards")
def test_m2_bills_become_paid_and_tokens_move_to_the_counter():
    executor = MigrationExecutor(connection)
    executor.migrate(BEFORE)
    old = executor.loader.project_state(BEFORE).apps
    business = old.get_model("business", "Business").objects.create(
        name="Old Hotel", address="Salem", tokens_enabled=True
    )
    outlet = old.get_model("business", "Outlet").objects.create(business=business, name="Main")
    counter = old.get_model("business", "Counter").objects.create(
        business=business, outlet=outlet, name="Counter 1"
    )
    staff = old.get_model("business", "Staff").objects.create(business=business, name="Ravi")
    shift = old.get_model("billing", "Shift").objects.create(
        business=business, counter=counter, business_day="2026-11-30", opened_by=staff,
        opening_cash=0,
    )  # fmt: skip
    order_model = old.get_model("billing", "Order")
    paid = order_model.objects.create(
        business=business, counter=counter, created_by=staff, status="billed"
    )
    still_open = order_model.objects.create(business=business, counter=counter, created_by=staff)
    bill = old.get_model("billing", "Bill").objects.create(
        business=business, counter=counter, shift=shift, order=paid, cashier=staff,
        number="A/26-27/000001", financial_year=2026, sequence=1, bill_type="general",
        business_day="2026-11-30", taxable=100, cgst=3, sgst=2, total=105,
    )  # fmt: skip
    old.get_model("billing", "Payment").objects.create(business=business, bill=bill, amount=105)

    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(AFTER)
    new = executor.loader.project_state(AFTER).apps
    orders = new.get_model("billing", "Order").objects
    assert orders.get(pk=paid.pk).status == "paid"
    assert orders.get(pk=still_open.pk).status == "open"
    assert new.get_model("business", "Counter").objects.get(pk=counter.pk).tokens_enabled

    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())
