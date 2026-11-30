"""The counter's background worker (Windows service ``Tn25CounterWorker``).

Pulls master data on its interval or when "Sync now" is pressed. Later milestones add the
outbox push, print queue and safety copy here, so slow network or printer work never runs
inside a cashier's request (plan design: counter processes).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import DEFAULT_DB_ALIAS, close_old_connections, connections
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from tn25.counter.client import SyncError
from tn25.counter.models import CounterConfig
from tn25.counter.sync import pull

log = logging.getLogger("tn25.counter.worker")
TICK_SECONDS = 1.0


def migrations_pending() -> bool:
    """The cashier-screen service applies migrations when it starts; wait for it."""
    connection = connections[DEFAULT_DB_ALIAS]
    executor = MigrationExecutor(connection)
    return bool(executor.migration_plan(executor.loader.graph.leaf_nodes()))


def tick() -> bool:
    """Do whatever is due now. Returns True if a pull ran."""
    config = CounterConfig.load()
    if not config.due(timezone.now()):
        return False
    try:
        count = pull(config)
    except SyncError as exc:
        log.warning("pull failed: %s", exc)
    else:
        if count:
            log.info("pulled %d changes", count)
    return True


class Command(BaseCommand):
    help = "Run the counter's background sync worker."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--once", action="store_true", help="Run one round and exit")

    def handle(self, *args: Any, **options: Any) -> None:
        if not settings.IS_COUNTER:
            raise CommandError("counter_worker runs only in counter mode (TN25_MODE=counter)")
        if options["once"]:
            tick()
            return
        log.info("counter worker started")
        while migrations_pending():  # pragma: no cover - only right after an install or update
            log.info("waiting for the counter service to update the database")
            time.sleep(5)
        while True:  # pragma: no cover - service loop
            close_old_connections()
            try:
                tick()
            except Exception:
                log.exception("worker round failed")
            time.sleep(TICK_SECONDS)
