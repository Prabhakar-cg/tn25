from unittest import mock

import pytest

from tn25 import counter_service


@pytest.mark.django_db
def test_main_migrates_then_serves_on_localhost(monkeypatch):
    monkeypatch.setenv("TN25_MODE", "counter")
    monkeypatch.delenv("TN25_COUNTER_HOST", raising=False)
    monkeypatch.setenv("TN25_COUNTER_PORT", "9999")
    with (
        mock.patch("django.core.management.call_command") as call_command,
        mock.patch("waitress.serve") as serve,
    ):
        counter_service.main()
    assert call_command.call_args_list == [
        mock.call("migrate", interactive=False, verbosity=0),
        mock.call("collectstatic", interactive=False, verbosity=0),
    ]
    _, kwargs = serve.call_args
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 9999
