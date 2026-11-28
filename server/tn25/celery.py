"""Celery application for server mode."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tn25.settings")

app = Celery("tn25")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
