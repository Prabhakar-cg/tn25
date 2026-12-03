"""The counter's background worker (Windows service ``Tn25CounterWorker``).

Pulls master data on its interval or when "Sync now" is pressed, pushes the outbox a few
seconds after each bill, and makes the safety copies and nightly backup. A second thread
prints the print queue (M5), so a slow network never delays a bill on the printer. Slow
network, disk or printer work never runs inside a cashier's request (plan design: counter
processes).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import DEFAULT_DB_ALIAS, close_old_connections, connections
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from tn25.counter import backup
from tn25.counter.client import SyncError
from tn25.counter.models import CounterConfig
from tn25.counter.push import push, push_due, unsent
from tn25.counter.sync import pull
from tn25.printing import queue as print_queue

log = logging.getLogger("tn25.counter.worker")
TICK_SECONDS = 1.0
PRINT_TICK_SECONDS = 0.5


def migrations_pending() -> bool:
    """The cashier-screen service applies migrations when it starts; wait for it."""
    connection = connections[DEFAULT_DB_ALIAS]
    executor = MigrationExecutor(connection)
    return bool(executor.migration_plan(executor.loader.graph.leaf_nodes()))


def tick() -> dict[str, bool]:
    """Do whatever is due now. Returns which jobs ran."""
    ran = {"pull": False, "push": False, "safety_copy": False, "nightly": False}
    config = CounterConfig.load()
    if config.note_uptime():
        log.info("restart seen: clock check moved onto this boot")
    now = timezone.now()
    requested = config.sync_requested
    if config.due(now):
        ran["pull"] = True
        try:
            count = pull(config)
        except SyncError as exc:
            log.warning("pull failed: %s", exc)
        else:
            if count:
                log.info("pulled %d changes", count)
    if push_due(config, now, requested):
        ran["push"] = True
        try:
            sent = push(config)
        except SyncError as exc:
            log.warning("push failed: %s", exc)
        else:
            log.info("pushed %d entries", sent)
    if backup.safety_copy_due(config, now, unsent().exists()):
        ran["safety_copy"] = True
        backup.safety_copy(config, now)
    if config.is_paired and backup.nightly_due(config, now):
        ran["nightly"] = True
        backup.nightly_backup(config, now)
        log.info("nightly backup written")
    return ran


def print_round() -> int:
    """Print what is waiting. Returns how many printed."""
    try:
        printed = print_queue.run()
    except Exception:
        log.exception("print round failed")
        return 0
    if printed:
        log.info("printed %d", printed)
    return printed


def print_loop() -> None:  # pragma: no cover - service thread
    while True:
        close_old_connections()
        print_round()
        time.sleep(PRINT_TICK_SECONDS)


class Command(BaseCommand):
    help = "Run the counter's background sync worker."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--once", action="store_true", help="Run one round and exit")

    def handle(self, *args: Any, **options: Any) -> None:
        if not settings.IS_COUNTER:
            raise CommandError("counter_worker runs only in counter mode (TN25_MODE=counter)")
        if options["once"]:
            tick()
            print_round()
            return
        log.info("counter worker started")
        while migrations_pending():  # pragma: no cover - only right after an install or update
            log.info("waiting for the counter service to update the database")
            time.sleep(5)
        threading.Thread(target=print_loop, name="printing", daemon=True).start()
        while True:  # pragma: no cover - service loop
            close_old_connections()
            try:
                tick()
            except Exception:
                log.exception("worker round failed")
            time.sleep(TICK_SECONDS)
