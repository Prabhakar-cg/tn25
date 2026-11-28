"""WSGI entry point (Gunicorn on the server, Waitress on the counter)."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tn25.settings")

application = get_wsgi_application()
