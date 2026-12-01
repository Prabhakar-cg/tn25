import os

import pytest
from django.db import connection
from hypothesis import settings

settings.register_profile("ci", max_examples=200)
settings.register_profile("nightly", max_examples=5000)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))


@pytest.fixture(autouse=True)
def _rls_bypass(request):
    """On PostgreSQL, let ordinary tests create rows for any business.

    Row-level security itself is tested in test_rls.py (marked ``rls``), which keeps it on.
    """
    if not request.node.get_closest_marker("django_db") or request.node.get_closest_marker("rls"):
        yield
        return
    request.getfixturevalue("db")
    if connection.vendor != "postgresql":
        yield
        return
    from tn25.core import rls

    with rls.bypass():
        yield


@pytest.fixture
def owner_user(django_user_model):
    return django_user_model.objects.create_user(
        username="owner@example.com", email="owner@example.com", password="a-long-test-password"
    )


@pytest.fixture
def business(owner_user):
    from tn25.business.models import Business, Counter, Outlet, Staff

    biz = Business.objects.create(owner=owner_user, name="Test Hotel", address="Madurai")
    outlet = Outlet.objects.create(business=biz, name="Main")
    Counter.objects.create(business=biz, outlet=outlet, name="Counter 1", series="A")
    owner = Staff(business=biz, name="Owner", role="owner")
    owner.set_pin("1234")
    owner.save()
    return biz


@pytest.fixture
def owner_client(client, owner_user, business):
    client.force_login(owner_user)
    return client


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Throttle counts (such as the pairing limit) live in the cache; start each test clean."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def _backup_dir(settings, tmp_path):
    """Counter backups go to a temporary folder, never into the source tree."""
    settings.TN25_BACKUP_DIR = tmp_path / "backups"
