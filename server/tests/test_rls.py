"""Row-level security keeps businesses apart (Principle V). PostgreSQL only."""

import pytest
from django.db import connection, transaction

from tn25.business.models import Business, Staff
from tn25.core import rls
from tn25.menu.models import Category

pytestmark = [pytest.mark.django_db, pytest.mark.rls]

ROLE = "tn25_rls_test"


@pytest.fixture
def as_plain_role():
    """Run queries as a role without superuser or BYPASSRLS, like the app on the Pi."""
    if connection.vendor != "postgresql":
        pytest.skip("row-level security is PostgreSQL only")
    with connection.cursor() as cursor:
        cursor.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
        privileged = cursor.fetchone()[0]
    if not privileged:
        yield  # already a plain role (as on the Pi): the table owner is bound by FORCE RLS
        return
    with connection.cursor() as cursor:
        cursor.execute(
            f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') "
            f"THEN CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS; END IF; END $$"
        )
        cursor.execute(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {ROLE}")
        cursor.execute(f"SET ROLE {ROLE}")
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("RESET ROLE")


@pytest.fixture
def two_businesses(django_user_model):
    with rls.bypass():
        a = Business.objects.create(name="A", address="x")
        b = Business.objects.create(name="B", address="y")
        Category.objects.create(business=a, name="A tiffin")
        Category.objects.create(business=b, name="B tiffin")
    return a, b


def test_policies_cover_every_business_table():
    if connection.vendor != "postgresql":
        pytest.skip("row-level security is PostgreSQL only")
    with connection.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_policies WHERE policyname = %s", [rls.POLICY])
        covered = {row[0] for row in cursor.fetchall()}
    assert {table for table, _ in rls.protected_tables()} <= covered
    assert {"business_business", "menu_category", "sync_devicetoken"} <= covered


def test_scope_shows_only_one_business(two_businesses, as_plain_role):
    a, b = two_businesses
    with rls.business_scope(a.id):
        assert list(Category.objects.values_list("name", flat=True)) == ["A tiffin"]
        assert list(Business.objects.values_list("name", flat=True)) == ["A"]
    with rls.business_scope(b.id):
        assert list(Category.objects.values_list("name", flat=True)) == ["B tiffin"]


def test_nothing_visible_without_a_scope(two_businesses, as_plain_role):
    assert Category.objects.count() == 0
    assert Business.objects.count() == 0


def test_cannot_write_into_another_business(two_businesses, as_plain_role):
    a, b = two_businesses
    # bulk_create skips the model's save(), so only the database policy can refuse this row.
    with (
        rls.business_scope(a.id),
        pytest.raises(Exception, match="row-level security"),
        transaction.atomic(),
    ):
        Staff.objects.bulk_create([Staff(business=b, name="Intruder", pin_hash="x", version=1)])
    with rls.bypass():
        assert not Staff.objects.filter(name="Intruder").exists()


def test_bypass_sees_everything(two_businesses, as_plain_role):
    with rls.bypass():
        assert Category.objects.count() == 2
    assert Category.objects.count() == 0
