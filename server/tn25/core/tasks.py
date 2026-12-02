"""Background tasks (server mode)."""

from celery import shared_task


@shared_task
def ping() -> str:
    """Smoke-test task used to confirm the worker is running."""
    return "pong"
