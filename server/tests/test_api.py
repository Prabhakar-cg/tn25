import pytest

from tn25.core.tasks import ping

pytestmark = pytest.mark.django_db


def test_openapi_schema_is_published(client):
    response = client.get("/api/schema/")
    assert response.status_code == 200
    assert b"Tn25 API" in response.content


def test_ping_task_runs_eagerly():
    assert ping.apply().get() == "pong"
