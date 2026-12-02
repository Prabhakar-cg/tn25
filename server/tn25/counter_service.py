"""Entry point for the Windows counter service.

WinSW runs ``python -m tn25.counter_service``. It applies pending migrations to the local
SQLite database and collects static files (served by WhiteNoise), then serves Django with
Waitress on localhost only (Principle I: no network dependency for billing).
"""

from __future__ import annotations

import os


def main() -> None:
    os.environ.setdefault("TN25_MODE", "counter")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tn25.settings")

    import django
    from django.core.management import call_command

    django.setup()
    call_command("migrate", interactive=False, verbosity=0)
    call_command("collectstatic", interactive=False, verbosity=0)

    from waitress import serve

    from tn25.wsgi import application

    host = os.environ.get("TN25_COUNTER_HOST", "127.0.0.1")
    port = int(os.environ.get("TN25_COUNTER_PORT", "8765"))
    serve(application, host=host, port=port, threads=4)


if __name__ == "__main__":  # pragma: no cover
    main()
