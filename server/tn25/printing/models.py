"""The counter's printers and its print queue (US7, T501-T502).

Both tables live only on the counter PC: they describe the printers wired to it and the jobs
waiting for them, so they are never pushed or pulled. Who changed a printer is still recorded
in the audit log, which is pushed.
"""

from __future__ import annotations

from django.db import models
from django.utils.translation import gettext_lazy as _

from tn25.core.ids import uuid7

DOTS = {80: 576, 58: 384}  # printable dots across the paper at 203 dpi
COLUMNS = {80: 48, 58: 32}  # characters across in the printer's standard font


class PrinterProfile(models.Model):
    """One bill printer and at most one kitchen printer per counter (FR-030, FR-031)."""

    class Role(models.TextChoices):
        BILL = "bill", _("Bill printer")
        KITCHEN = "kitchen", _("Kitchen printer")

    class Connection(models.TextChoices):
        PAGE = "page", _("Windows printer, page mode (any printer, Print to PDF)")
        WINDOWS_RAW = "windows_raw", _("Thermal printer on this PC (USB, through Windows)")
        NETWORK = "network", _("Network thermal printer (IP address)")

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    role = models.CharField(max_length=10, choices=Role, unique=True)
    connection = models.CharField(max_length=12, choices=Connection, default=Connection.PAGE)
    windows_name = models.CharField(_("Windows printer"), max_length=200, blank=True)
    host = models.CharField(_("IP address"), max_length=100, blank=True)
    port = models.PositiveIntegerField(default=9100)
    width_mm = models.PositiveSmallIntegerField(
        _("paper width"), default=80, choices=[(80, "80 mm"), (58, "58 mm")]
    )
    cutter = models.BooleanField(_("cut the paper after each print"), default=True)
    drawer = models.BooleanField(_("open the cash drawer on cash bills"), default=False)
    # The logo as a 1-bit PNG already sized to the paper, ready to print.
    logo = models.BinaryField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.get_role_display()}: {self.get_connection_display()}"

    @property
    def raw(self) -> bool:
        """ESC/POS sent by the worker; page mode prints from the cashier's window instead."""
        return self.connection != self.Connection.PAGE

    @property
    def columns(self) -> int:
        return COLUMNS.get(self.width_mm, 48)

    @property
    def dots(self) -> int:
        return DOTS.get(self.width_mm, 576)

    @property
    def place(self) -> str:
        """Where the printer is, for messages: its IP address or Windows name."""
        if self.connection == self.Connection.NETWORK:
            return f"{self.host}:{self.port}" if self.port != 9100 else self.host
        return self.windows_name


class PrintJob(models.Model):
    """Something waiting to print, or printed, on a raw (ESC/POS) printer (FR-033)."""

    class Kind(models.TextChoices):
        BILL = "bill", _("Bill")
        KITCHEN = "kitchen", _("Kitchen ticket")
        CREDIT_NOTE = "credit_note", _("Credit note")
        SHIFT_REPORT = "shift_report", _("Shift report")
        DAY_REPORT = "day_report", _("Day report")
        TEST = "test", _("Test print")
        DRAWER = "drawer", _("Open the cash drawer")

    class Status(models.TextChoices):
        WAITING = "waiting", _("Waiting")
        PRINTING = "printing", _("Printing")
        PRINTED = "printed", _("Printed")
        FAILED = "failed", _("Not printed")

    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    # The printer is looked up again when the job prints, so a corrected IP address or a
    # newly added kitchen printer applies to a job put back in the queue with Retry.
    role = models.CharField(max_length=10, choices=PrinterProfile.Role)
    kind = models.CharField(max_length=20, choices=Kind)
    object_id = models.UUIDField(null=True, blank=True)
    # copy: "duplicate" or "cancelled"; drawer: open the cash drawer.
    options = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.WAITING)
    tries = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    printed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["object_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} ({self.get_status_display()})"
