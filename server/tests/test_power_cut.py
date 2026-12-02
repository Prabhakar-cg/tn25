"""SC-006: killing the counter while it issues bills never skips, repeats or half-saves a number.

A separate process issues bills against a real SQLite file with the counter's settings and is
killed at random moments. TN25_POWER_CUTS sets how many kills (default 20; 100 for SC-006).
"""

import os
import random
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parent.parent
KILLS = int(os.environ.get("TN25_POWER_CUTS", "20"))


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own interpreter and fixed arguments
        [sys.executable, *args], cwd=SERVER, env=env, check=True, capture_output=True, text=True
    )


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="uses SIGKILL")
def test_killing_the_counter_never_breaks_bill_numbers(tmp_path):
    env = {
        **os.environ,
        "TN25_MODE": "counter",
        "TN25_DATA_DIR": str(tmp_path),
        "DJANGO_SECRET_KEY": "power-cut-test",
        "PYTHONPATH": str(SERVER),
    }
    env.pop("DATABASE_URL", None)
    _run(env, "manage.py", "migrate", "--noinput", "-v", "0")
    _run(env, "-m", "tests.support.powercut", "setup")
    database = tmp_path / "counter.sqlite3"
    rng = random.Random(6)  # noqa: S311 - timing jitter, not security
    for _ in range(KILLS):
        worker = subprocess.Popen(
            [sys.executable, "-m", "tests.support.powercut", "issue"], cwd=SERVER, env=env
        )
        time.sleep(rng.uniform(0.3, 0.9))
        worker.kill()
        returncode = worker.wait()
        # Killed as planned; any other ending means the worker failed on its own.
        assert returncode == -signal.SIGKILL, f"worker ended by itself with {returncode}"

    with closing(sqlite3.connect(database)) as db:
        sequences = [row[0] for row in db.execute(
            "SELECT sequence FROM billing_bill ORDER BY sequence"
        )]  # fmt: skip
        assert sequences, "no bills were issued; raise the sleep time"
        assert sequences == list(range(1, len(sequences) + 1))
        (last,) = db.execute("SELECT last FROM billing_numberseries").fetchone()
        assert last == len(sequences)
        incomplete = db.execute(
            "SELECT COUNT(*) FROM billing_bill b WHERE "
            "(SELECT COUNT(*) FROM billing_billline l WHERE l.bill_id = b.id) != 3 OR "
            "(SELECT COUNT(*) FROM billing_payment p WHERE p.bill_id = b.id) != 1"
        ).fetchone()[0]
        assert incomplete == 0
        unbilled = db.execute(
            "SELECT COUNT(*) FROM billing_order o WHERE o.status IN ('billed', 'paid') "
            "AND NOT EXISTS (SELECT 1 FROM billing_bill b WHERE b.order_id = o.id)"
        ).fetchone()[0]
        assert unbilled == 0
