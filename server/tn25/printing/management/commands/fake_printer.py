"""A pretend network thermal printer, for trying M5 with no printer (T523).

Listens on port 9100 like a real ESC/POS printer. Each job is saved as the bytes received
and as a PNG picture of how a thermal printer would print it, and its text is logged.
Stop it with Ctrl+C to try "printer off". Run two on different ports for a bill printer and
a kitchen printer::

    python manage.py fake_printer --port 9100 --out ~/fake-printer/bill
    python manage.py fake_printer --port 9101 --out ~/fake-printer/kitchen
"""

from __future__ import annotations

import socket
import socketserver
from datetime import datetime
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from tn25.printing import preview

IDLE_SECONDS = 1.0  # a job ends when the counter closes the connection, or goes quiet
MAX_JOB_BYTES = 4 * 1024 * 1024  # a real receipt with a logo is well under 100 KB


def save_job(data: bytes, out: Path, dots: int) -> tuple[Path, preview.Printout]:
    out.mkdir(parents=True, exist_ok=True)
    stem = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    (out / f"{stem}.bin").write_bytes(data)
    printout = preview.read(data, dots)
    picture = out / f"{stem}.png"
    preview.picture(printout, dots).save(picture)
    return picture, printout


class Command(BaseCommand):
    help = "Pretend to be a network thermal printer: save each print as a picture."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--port", type=int, default=9100)
        parser.add_argument(
            "--host",
            default="0.0.0.0",  # noqa: S104 - the counter is usually another PC on the network
            help="Address to listen on. Use 127.0.0.1 when the counter runs on this machine; "
            "otherwise run it only on a trusted network, and stop it after the trial",
        )
        parser.add_argument("--out", default="fake-printer", help="Folder for the prints")
        parser.add_argument("--width", type=int, choices=[58, 80], default=80)

    def handle(self, *args: Any, **options: Any) -> None:
        out = Path(options["out"]).expanduser()
        dots = 384 if options["width"] == 58 else 576
        command = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                connection: socket.socket = self.request
                connection.settimeout(IDLE_SECONDS)
                chunks = []
                size = 0
                while True:
                    try:
                        chunk = connection.recv(65536)
                    except TimeoutError:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > MAX_JOB_BYTES:
                        sender = self.client_address[0]
                        command.stderr.write(f"Dropped a job too big to be a receipt from {sender}")
                        return
                data = b"".join(chunks)
                if not data:
                    return
                picture, printout = save_job(data, out, dots)
                extras = []
                if printout.cuts:
                    extras.append("cut")
                if printout.drawer:
                    extras.append("drawer opened")
                command.stdout.write(
                    f"Printed {len(data)} bytes from {self.client_address[0]}"
                    f" ({', '.join(extras) or 'no cut'}): {picture}"
                )
                for line in printout.text:
                    if line.strip():
                        command.stdout.write(f"  | {line}")

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        with socketserver.ThreadingTCPServer((options["host"], options["port"]), Handler) as server:
            self.stdout.write(
                f"Fake printer on port {options['port']} ({options['width']} mm), "
                f"saving prints in {out}. Ctrl+C to switch it off."
            )
            try:
                server.serve_forever()
            except KeyboardInterrupt:  # pragma: no cover - interactive
                self.stdout.write("Fake printer off.")
