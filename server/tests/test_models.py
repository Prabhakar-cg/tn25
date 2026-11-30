import pytest
from django.db import DatabaseError, IntegrityError, transaction

from tn25.audit.log import changes, record
from tn25.audit.models import AuditEvent
from tn25.business.models import Business, Counter, Staff
from tn25.menu.models import Category, MenuItem
from tn25.sync.clock import current_version

pytestmark = pytest.mark.django_db


def test_every_save_takes_the_next_version(business):
    category = Category.objects.create(business=business, name="Tiffin")
    item = MenuItem.objects.create(business=business, category=category, name="Idli", price=3000)
    assert category.version < item.version
    item.price = 3500
    item.save()
    assert item.version == current_version(business.id)
    business.name = "Renamed"
    business.save()
    assert business.version > item.version


def test_save_with_update_fields_still_bumps_version(business):
    category = Category.objects.create(business=business, name="Tiffin")
    before = category.version
    category.name = "Breakfast"
    category.save(update_fields=["name"])
    category.refresh_from_db()
    assert category.version > before


def test_master_data_is_hidden_never_deleted(business):
    category = Category.objects.create(business=business, name="Tiffin")
    with pytest.raises(TypeError, match="hidden"):
        category.delete()
    with pytest.raises(TypeError):
        business.delete()


def test_staff_pin(business):
    owner = Staff.objects.get(business=business, role="owner")
    assert owner.check_pin("1234")
    assert not owner.check_pin("0000")
    assert "1234" not in owner.pin_hash


def test_counter_series_unique_per_business(business):
    outlet = Counter.objects.get(business=business).outlet
    with pytest.raises(IntegrityError), transaction.atomic():
        Counter.objects.create(business=business, outlet=outlet, name="Counter 2", series="A")


def test_audit_events_are_append_only(business):
    event = record(business.id, "test.action", business, reason="because")
    assert event.object_type == "business.Business"
    event.reason = "changed"
    with pytest.raises(TypeError):
        event.save()
    with pytest.raises(TypeError):
        event.delete()


def test_audit_trigger_blocks_queryset_updates_on_postgresql(business):
    from django.db import connection

    if connection.vendor != "postgresql":
        pytest.skip("database trigger is PostgreSQL only")
    record(business.id, "test.action", business)
    with pytest.raises(DatabaseError), transaction.atomic():
        AuditEvent.objects.filter(business=business).update(reason="rewritten")
    with pytest.raises(DatabaseError), transaction.atomic():
        AuditEvent.objects.filter(business=business).delete()


def test_changes_keeps_only_changed_fields():
    assert changes({"a": 1, "b": 2}, {"a": 1, "b": 3}) == ({"b": 2}, {"b": 3})


def test_business_str(business):
    assert str(business) == "Test Hotel"
    assert Business.objects.count() == 1
