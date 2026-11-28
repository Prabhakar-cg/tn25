import json
from unittest import mock

import pytest
from django.test import override_settings

pytestmark = pytest.mark.django_db


def test_health_server_mode_reports_broker(client):
    with mock.patch("redis.Redis.ping", return_value=True):
        response = client.get("/healthz")
    body = json.loads(response.content)
    assert response.status_code == 200
    assert body["mode"] == "server"
    assert body["checks"] == {"database": "ok", "broker": "ok"}


def test_health_fails_when_broker_down(client):
    with mock.patch("redis.Redis.ping", side_effect=ConnectionError):
        response = client.get("/healthz")
    assert response.status_code == 503
    assert json.loads(response.content)["checks"]["broker"] == "error"


@override_settings(TN25_MODE="counter", IS_COUNTER=True)
def test_health_counter_mode_skips_broker(client):
    response = client.get("/healthz")
    body = json.loads(response.content)
    assert response.status_code == 200
    assert body["mode"] == "counter"
    assert body["checks"]["broker"] == "not used"


def test_health_reports_database_error(client):
    with (
        mock.patch("tn25.core.views.connection.cursor", side_effect=RuntimeError),
        mock.patch("redis.Redis.ping", return_value=True),
    ):
        response = client.get("/healthz")
    assert response.status_code == 503
    assert json.loads(response.content)["checks"]["database"] == "error"


def test_health_rejects_post(client):
    assert client.post("/healthz").status_code == 405
