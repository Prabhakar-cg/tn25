"""Copies of the counter database (FR-041, plan Principle VIII).

- Safety copy: every 15 minutes (configurable) while records wait to be sent, so a dead disk
  or a stolen PC loses at most a few minutes of bills that the server does not have yet.
  The last four are kept.
- Nightly backup: one a day, the first worker round after the backup hour (3 AM by default,
  or later if the PC was off); the last seven are kept.

Both use SQLite's online backup, which copies a consistent snapshot while the cashier keeps
billing. Copies are written to a temporary name and then renamed, so a power cut never
leaves a half-written file under a backup's name.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

from tn25.counter.models import CounterConfig

SAFETY_KEPT = 4


def backup_dir() -> Path:
    path = Path(settings.TN25_BACKUP_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path | None:
    """The counter's SQLite file, or None for another database or an in-memory one (tests)."""
    if connection.vendor != "sqlite":
        return None
    name = str(connection.settings_dict["NAME"])
    if not name or name == ":memory:" or "mode=memory" in name:
        return None
    return Path(name)


def copy_database(target: Path) -> Path | None:
    """Write a consistent copy of the counter database to ``target``. None if there is none.

    A connection of its own reads the file, so the worker's own transaction never blocks the
    copy, and WAL mode lets the cashier keep billing while it runs.
    """
    path = database_path()
    if path is None:
        return None
    temporary = target.with_name(target.name + ".part")
    source = sqlite3.connect(path, timeout=30)
    try:
        destination = sqlite3.connect(temporary)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()
    os.replace(temporary, target)
    _sync_directory(target.parent)
    return target


def _sync_directory(path: Path) -> None:
    """Make the rename itself survive a power cut (POSIX; Windows has no directory fsync)."""
    if os.name != "posix":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _prune(pattern: str, keep: int) -> None:
    for old in sorted(backup_dir().glob(pattern))[:-keep]:
        old.unlink(missing_ok=True)


def safety_copy_due(config: CounterConfig, now: datetime, unsent: bool) -> bool:
    if not unsent:
        return False
    last = config.last_safety_copy_at
    return last is None or now - last >= timedelta(minutes=config.safety_copy_minutes)


def safety_copy(config: CounterConfig, now: datetime) -> Path | None:
    stamp = timezone.localtime(now).strftime("%Y%m%d-%H%M%S")
    copied = copy_database(backup_dir() / f"safety-{stamp}.sqlite3")
    config.last_safety_copy_at = now
    config.save(update_fields=["last_safety_copy_at"])
    _prune("safety-*.sqlite3", SAFETY_KEPT)
    return copied


def nightly_path(now: datetime) -> Path:
    return backup_dir() / f"nightly-{timezone.localtime(now):%Y-%m-%d}.sqlite3"


def nightly_due(config: CounterConfig, now: datetime) -> bool:
    local = timezone.localtime(now)
    return local.hour >= config.backup_hour and not nightly_path(now).exists()


def nightly_backup(config: CounterConfig, now: datetime) -> Path | None:
    copied = copy_database(nightly_path(now))
    _prune("nightly-*.sqlite3", max(config.backups_kept, 1))
    return copied
