"""Getting bytes to a printer: over the network on port 9100, or through the Windows spooler.

pywin32 is imported only when a Windows printer is used, so the Pi and the tests never need
it (T512). Every failure becomes a ``PrinterError`` with a message the cashier can act on.
"""

from __future__ import annotations

import logging
import socket
import sys
from typing import Any

from django.utils.translation import gettext as _

from tn25.printing.models import PrinterProfile

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5.0  # US7 scenario 2: a clear error within 5 seconds

# Windows printer status bits that mean the job would only sit in the queue.
PRINTER_STATUS_PAUSED = 0x1
PRINTER_STATUS_ERROR = 0x2
PRINTER_STATUS_PAPER_JAM = 0x8
PRINTER_STATUS_PAPER_OUT = 0x10
PRINTER_STATUS_OFFLINE = 0x80
PRINTER_STATUS_NOT_AVAILABLE = 0x1000
PRINTER_STATUS_DOOR_OPEN = 0x400000
PRINTER_ATTRIBUTE_WORK_OFFLINE = 0x400
STOPPED = (
    PRINTER_STATUS_PAUSED
    | PRINTER_STATUS_ERROR
    | PRINTER_STATUS_PAPER_JAM
    | PRINTER_STATUS_PAPER_OUT
    | PRINTER_STATUS_OFFLINE
    | PRINTER_STATUS_NOT_AVAILABLE
    | PRINTER_STATUS_DOOR_OPEN
)


class PrinterError(Exception):
    """The printer could not take the job; the message is shown to the cashier."""


def send(profile: PrinterProfile, data: bytes) -> None:
    if profile.connection == PrinterProfile.Connection.NETWORK:
        send_network(profile.host, profile.port, data)
    elif profile.connection == PrinterProfile.Connection.WINDOWS_RAW:
        send_windows(profile.windows_name, data)
    else:
        raise PrinterError(_("This printer prints from the cashier's screen (page mode)."))


def send_network(host: str, port: int, data: bytes, timeout: float = TIMEOUT_SECONDS) -> None:
    if not host:
        raise PrinterError(_("Enter the printer's IP address."))
    try:
        with socket.create_connection((host, port), timeout=timeout) as connection:
            connection.settimeout(timeout)
            connection.sendall(data)
    except TimeoutError as exc:
        raise PrinterError(
            _("No printer answered at %(host)s. Check that it is on and on the network.")
            % {"host": host}
        ) from exc
    except ConnectionRefusedError as exc:
        raise PrinterError(
            _("%(host)s is on the network but is not taking print jobs on port %(port)s.")
            % {"host": host, "port": port}
        ) from exc
    except OSError as exc:
        raise PrinterError(
            _("Could not reach the printer at %(host)s (%(error)s).")
            % {"host": host, "error": exc.strerror or exc}
        ) from exc


def _win32print() -> Any:
    if sys.platform != "win32":
        raise PrinterError(_("Windows printers can only be used on the Windows counter PC."))
    try:
        import win32print  # Windows only, and only when a printer is used
    except ImportError as exc:
        raise PrinterError(_("Windows printing is not installed. Run update.ps1 again.")) from exc
    return win32print


def windows_printers() -> list[str]:
    """Names of the printers installed in Windows, for the setup screen; [] elsewhere."""
    try:
        win32print = _win32print()
    except PrinterError:
        return []
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    try:
        return sorted({row[2] for row in win32print.EnumPrinters(flags)})
    except Exception:  # the print spooler is stopped: network printers can still be set up
        log.warning("could not list the Windows printers", exc_info=True)
        return []


def send_windows(name: str, data: bytes) -> None:
    """Send raw ESC/POS through the spooler (USB printers with a Windows driver)."""
    if not name:
        raise PrinterError(_("Choose the Windows printer."))
    win32print = _win32print()
    try:
        handle = win32print.OpenPrinter(name)
    except Exception as exc:  # pywin32 raises pywintypes.error
        raise PrinterError(_("Windows has no printer called %(name)s.") % {"name": name}) from exc
    try:
        info = win32print.GetPrinter(handle, 2)
        if info["Status"] & STOPPED or info["Attributes"] & PRINTER_ATTRIBUTE_WORK_OFFLINE:
            raise PrinterError(_("The printer is off, offline or out of paper."))
        win32print.StartDocPrinter(handle, 1, ("Tn25", None, "RAW"))
        try:
            win32print.StartPagePrinter(handle)
            win32print.WritePrinter(handle, data)
            win32print.EndPagePrinter(handle)
        finally:
            win32print.EndDocPrinter(handle)
    except PrinterError:
        raise
    except Exception as exc:
        raise PrinterError(_("Windows could not print: %(error)s") % {"error": exc}) from exc
    finally:
        win32print.ClosePrinter(handle)
