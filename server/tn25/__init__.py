"""Tn25: billing, stock and analytics for Tamil Nadu hotels."""

__version__ = "0.2.0"  # x-release-please-version

# Load Celery only in server mode, so the counter never needs Redis.
from typing import Any

celery_app: Any
try:
    from .celery import app as celery_app
except ImportError:  # pragma: no cover - counter installs have no celery
    celery_app = None

__all__ = ["__version__", "celery_app"]
