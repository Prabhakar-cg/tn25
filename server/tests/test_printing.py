# ruff: noqa: F811 - the screen fixtures come from test_control
"""Real printers (M5, US7): the ESC/POS encoder, layouts, network printing, the print queue,
the setup screen and "Not printed - Retry".

Network printers are played by small TCP servers on this machine that keep what they
receive, the same way ``manage.py fake_printer`` does on the Pi.
"""

from __future__ import annotations

import io
import re
import socket
import socketserver
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from tn25.audit.models import AuditEvent
from tn25.billing import shifts
from tn25.billing.models import Bill, CreditNote, KitchenTicket, Shift
from tn25.business.models import Counter
from tn25.printing import escpos, layout, preview
from tn25.printing import queue as print_queue
from tn25.printing.doc import Feed, Line, Logo, Rule, Text, pair, width, wrap
from tn25.printing.management.commands.fake_printer import save_job
from tn25.printing.models import PrinterProfile, PrintJob
from tn25.printing.transports import PrinterError, send_network

from .support.counter import shown
from .test_control import OWNER_PIN, add, desk, hx, on_shift, pay  # noqa: F401

pytestmark = pytest.mark.django_db


class Printer:
    """A pretend network printer on a free local port."""

    def __init__(self) -> None:
        self.jobs: list[bytes] = []
        printer = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                chunks = []
                while chunk := self.request.recv(65536):
                    chunks.append(chunk)
                printer.jobs.append(b"".join(chunks))

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def settle(self) -> None:
        """Let connections already made be read (they are handled on their own threads)."""
        seen, deadline = -1, time.monotonic() + 3
        while time.monotonic() < deadline and seen != len(self.jobs):
            seen = len(self.jobs)
            time.sleep(0.3)

    def wait_for(self, count: int) -> None:
        """Wait until ``count`` jobs have arrived; fail clearly if they do not."""
        deadline = time.monotonic() + 5
        while len(self.jobs) < count:
            assert time.monotonic() < deadline, f"{len(self.jobs)} of {count} jobs arrived"
            time.sleep(0.05)

    def close(self) -> None:
        self.settle()
        self.server.shutdown()
        self.server.server_close()

    def text(self, index: int = -1) -> str:
        self.settle()
        return "\n".join(preview.read(self.jobs[index]).text)


@contextmanager
def printer():
    found = Printer()
    try:
        yield found
    finally:
        found.close()


def free_port() -> int:
    """A local port with nothing listening: a printer that is switched off."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def network(role: str, port: int, **fields: object) -> PrinterProfile:
    return PrinterProfile.objects.update_or_create(
        role=role,
        defaults={"connection": "network", "host": "127.0.0.1", "port": port, **fields},
    )[0]


def printable_width(text: str) -> int:
    plain = escpos.printable(text)
    assert plain is not None
    return len(plain)


def run_queue() -> int:
    """One round of the worker's print thread (the tests already run in counter mode)."""
    return print_queue.run()


# --- the encoder and the layout helpers (T510, T511) ----------------------------------------


def test_encoder_sends_the_commands_a_thermal_printer_needs():
    lines: list[Line] = [
        Text("Hotel", align="center", bold=True, big=True),
        Rule(),
        Text("Dosa  50.00"),
        Feed(2),
    ]
    data = escpos.encode(lines, columns=48, dots=576, drawer=True)
    assert data.startswith(b"\x1b@\x1bt\x00")  # initialise, code page 437
    assert data.index(escpos.DRAWER) < data.index(b"Hotel")  # drawer opens first
    assert b"\x1ba\x01\x1bE\x01\x1d!\x11Hotel\n" in data  # centred, bold, double size
    assert b"-" * 48 + b"\n" in data
    assert b"\x1bd\x02" in data
    assert data.endswith(escpos.CUT)
    torn = escpos.encode(lines, columns=48, dots=576, cut=False)
    assert escpos.CUT not in torn and escpos.DRAWER not in torn


def test_rupee_sign_and_dashes_print_as_plain_letters():
    assert escpos.printable("₹50 \N{MINUS SIGN}10 \N{MULTIPLICATION SIGN}2") == "Rs50 -10 x2"
    assert escpos.printable("தோசை") is None


def test_tamil_is_printed_as_a_picture():
    data = escpos.encode([Text("2 தோசை")], columns=48, dots=576)
    assert b"\x1dv0\x00" in data  # a raster image, not text
    printout = preview.read(data)
    picture = next(row for row in printout.rows if row.height >= 24)
    assert picture.width == 576 and picture.getextrema()[0] == 0  # something black was drawn
    bold = escpos.encode([Text("2 தோசை", bold=True)], columns=48, dots=576)
    assert bold != data  # bold Tamil is drawn with a thicker pen


def test_typed_control_characters_never_reach_the_printer():
    note = "Less spicy\x1bp\x00\x19 please"  # a note trying to pulse the drawer
    for text in (note, note + " தோசை"):
        data = escpos.encode([Text(text)], columns=48, dots=576)
        assert b"\x1bp" not in data
    assert b"Less spicyp please" in escpos.encode([Text(note)], columns=48, dots=576)


def test_rupee_sign_is_measured_as_printed_and_tamil_wraps_to_the_paper():
    line = pair("\N{INDIAN RUPEE SIGN} Dosa", "50.00", 32)[0].text
    assert printable_width(line) == 32 and line.endswith("50.00")
    for columns, big in ((32, False), (48, False), (32, True)):
        across = columns // 2 if big else columns
        lines = wrap("\N{TAMIL LETTER KA}" * 40 + " " + "தோசை " * 10, across)
        assert all(width(text) <= across for text in lines)


def test_pair_puts_the_amount_against_the_right_edge_and_wraps_long_names():
    assert pair("Dosa", "50.00", 20) == [Text("Dosa           50.00")]
    lines = pair("Ghee Roast Masala Dosa Special", "2 x 120.00", 24)
    assert all(len(line.text) <= 24 for line in lines)
    assert lines[-1].text.endswith("2 x 120.00")
    assert wrap("a" * 50, 20) == ["a" * 20, "a" * 20, "a" * 10]


# --- what prints (T510) ---------------------------------------------------------------------


@pytest.mark.parametrize("columns", [48, 32])
def test_bill_layout_has_every_fr032_field_and_fits_the_paper(client, on_shift, columns):
    business = on_shift["business"]
    business.address = "1 Car Street\nMadurai"
    business.gstin, business.fssai = "33AAAAA0000A1Z5", "12345678901234"
    business.bill_footer = "Thank you, visit again"
    business.save()
    on_shift["dosa"].name = "Ghee Roast Masala Dosa with extra chutney"
    on_shift["dosa"].save()
    add(client, "5*2")
    bill = pay(client)
    lines = layout.bill(bill, columns)
    texts = [line for line in lines if isinstance(line, Text)]
    for line in texts:
        assert len(line.text) <= (columns // 2 if line.big else columns), line
    printed = "\n".join(line.text for line in texts)
    for expected in (
        business.name, "Madurai", "GSTIN: 33AAAAA0000A1Z5", "FSSAI: 12345678901234",
        bill.number, "TAX INVOICE", "Ravi", "Taxable @ 5%", "CGST 2.5%", "SGST 2.5%",
        "TOTAL", "105.00", "Thank you, visit again",
    ):  # fmt: skip
        assert expected in printed, expected


def test_a_lakh_rupee_total_keeps_indian_grouping():
    assert layout.money(1_00_000_00) == "1,00,000.00"
    assert layout.money(-5000) == "-50.00"


def test_kitchen_ticket_and_reports_render(client, on_shift):
    on_shift["counter"].kitchen_tickets = Counter.KitchenTickets.PRINT
    on_shift["counter"].save()
    add(client, "5")
    pay(client)
    ticket = KitchenTicket.objects.get()
    text = "\n".join(line.text for line in layout.kitchen(ticket, 48) if isinstance(line, Text))
    assert "KITCHEN" in text and "1 Dosa" in text


# --- sending (T512) -------------------------------------------------------------------------


def test_network_printer_gets_the_bytes():
    with printer() as fake:
        send_network("127.0.0.1", fake.port, b"\x1b@hello\n")
    assert fake.jobs == [b"\x1b@hello\n"]


def test_a_printer_that_is_off_gives_a_clear_message_quickly():
    started = time.monotonic()
    # The default timeout: Windows takes about 2 s to report a closed port, even on localhost.
    with pytest.raises(PrinterError, match="not taking print jobs"):
        send_network("127.0.0.1", free_port(), b"x")
    assert time.monotonic() - started < 5  # US7 scenario 2
    with pytest.raises(PrinterError, match="IP address"):
        send_network("", 9100, b"x")


def test_no_answer_within_the_timeout(monkeypatch):
    def hang(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(socket, "create_connection", hang)
    with pytest.raises(PrinterError, match=r"No printer answered at 192\.168\.1\.50"):
        send_network("192.168.1.50", 9100, b"x")


# --- the queue on the cashier's screens (T513, T514, T521, T522) --------------------------


def test_page_mode_stays_as_before(client, on_shift):
    add(client, "5")
    bill = pay(client)
    assert not PrintJob.objects.exists()
    page = client.get(f"/counter/bill/?print={bill.pk}").content.decode()
    assert "print-frame" in page


def test_bill_drawer_and_kitchen_ticket_go_to_their_printers(client, on_shift):
    on_shift["counter"].kitchen_tickets = Counter.KitchenTickets.PRINT
    on_shift["counter"].save()
    with printer() as bills, printer() as kitchen:
        network("bill", bills.port, drawer=True)
        network("kitchen", kitchen.port)
        add(client, "5*2")
        bill = pay(client, "200")
        page = client.get(f"/counter/bill/?print={bill.pk}").content.decode()
        assert 'id="print-frame"' not in page  # the worker prints, not the window
        assert run_queue() == 2
    assert len(bills.jobs) == 1 and len(kitchen.jobs) == 1
    assert escpos.DRAWER in bills.jobs[0] and escpos.CUT in bills.jobs[0]
    assert bill.number in bills.text() and "Cash received" in bills.text()
    assert "KITCHEN" in kitchen.text() and escpos.DRAWER not in kitchen.jobs[0]
    assert set(PrintJob.objects.values_list("status", flat=True)) == {"printed"}


def test_kitchen_tickets_use_the_bill_printer_when_there_is_no_kitchen_printer(client, on_shift):
    on_shift["counter"].kitchen_tickets = Counter.KitchenTickets.PRINT
    on_shift["counter"].save()
    with printer() as bills:
        network("bill", bills.port)
        add(client, "5")
        pay(client)
        run_queue()
    assert len(bills.jobs) == 2 and "KITCHEN" in bills.text(1)


def test_no_kitchen_tickets_means_none_print(client, on_shift):
    with printer() as bills:
        network("bill", bills.port)
        client.post(f"/counter/tables/{on_shift['t1'].pk}/open/")
        add(client, "5")
        hx(client, "/counter/bill/send/", {"order": shown(client)["order"]})
        assert KitchenTicket.objects.count() == 1  # the order is still marked sent
        run_queue()
    assert not PrintJob.objects.filter(kind="kitchen").exists()
    assert not bills.jobs


def test_printer_off_shows_not_printed_and_retry_prints_without_a_pin(client, on_shift):
    port = free_port()
    network("bill", port)
    add(client, "5")
    bill = pay(client)
    assert run_queue() == 0
    job = PrintJob.objects.get(object_id=bill.pk)
    assert job.status == "failed" and "not taking print jobs" in job.error
    strip = client.get("/counter/print/status/").content.decode()
    assert "Not printed" in strip and bill.number in strip
    recent = client.get("/counter/bills/").content.decode()
    assert "Not printed" in recent and "Retry" in recent
    assert Bill.objects.filter(pk=bill.pk).exists()  # the bill is saved all the same
    with printer() as fake:
        network("bill", fake.port)  # switched on again (here: on another port)
        hx(client, f"/counter/print/{job.pk}/retry/")
        assert run_queue() == 1
    assert bill.number in fake.text()
    assert "DUPLICATE" not in fake.text()  # the first copy that came out
    assert "Not printed" not in client.get("/counter/print/status/").content.decode()


def test_retry_goes_back_only_to_a_counter_page(client, on_shift):
    network("bill", free_port())
    add(client, "5")
    bill = pay(client)
    run_queue()
    job = PrintJob.objects.get(object_id=bill.pk)
    url = f"/counter/print/{job.pk}/retry/"
    page = f"/counter/bills/{bill.pk}/"
    assert client.post(url, {"next": page + "?queued=1"})["Location"] == page + "?queued=1"
    for elsewhere in ("https://example.com/", "//example.com/", "/owner/", "/nowhere/"):
        assert client.post(url, {"next": elsewhere})["Location"] == "/counter/bills/"


def test_one_dead_printer_does_not_hold_up_the_other(client, on_shift):
    on_shift["counter"].kitchen_tickets = Counter.KitchenTickets.PRINT
    on_shift["counter"].save()
    network("kitchen", free_port())
    with printer() as bills:
        network("bill", bills.port)
        for _ in range(2):
            add(client, "5")
            pay(client)
        assert run_queue() == 2
    assert len(bills.jobs) == 2
    assert PrintJob.objects.filter(kind="kitchen", status="failed").count() == 2


def test_print_again_prints_duplicate(client, on_shift):
    with printer() as fake:
        network("bill", fake.port, drawer=True)
        add(client, "5")
        bill = pay(client)
        client.post(f"/counter/print/{bill.pk}/again/")
        run_queue()
    assert "DUPLICATE" not in fake.text(0) and "DUPLICATE" in fake.text(1)
    assert escpos.DRAWER in fake.jobs[0] and escpos.DRAWER not in fake.jobs[1]
    assert AuditEvent.objects.filter(action="bill.reprinted").count() == 1


def test_credit_note_copy_is_audited_and_page_mode_prints_from_the_window(client, on_shift):
    add(client, "5")
    bill = pay(client)
    shifts.close_shift(on_shift["shift"], on_shift["cashier"], {500: 2}, 0, "Short")
    client.post("/counter/shift/open/", {"opening_cash": "500"})
    dosa = bill.lines.get(name="Dosa")
    client.post(
        f"/counter/bills/{bill.pk}/credit/",
        {f"q-{dosa.pk}": "1", "reason": "Cold", "pin": OWNER_PIN},
    )
    note = CreditNote.objects.get()
    again = {"kind": "credit"}
    page = f"/counter/bills/{bill.pk}/"
    assert client.post(f"/counter/print/{note.pk}/again/", again)["Location"] == (
        f"{page}?credit={note.pk}"  # no thermal printer: printed from the window, as before
    )
    network("bill", free_port())
    assert client.post(f"/counter/print/{note.pk}/again/", again)["Location"] == page + "?queued=1"
    event = AuditEvent.objects.get(action="credit_note.reprinted")
    assert event.after["number"] == note.number


def test_cancel_prints_cancelled_and_cash_for_a_table_opens_the_drawer(client, on_shift):
    with printer() as fake:
        network("bill", fake.port, drawer=True)
        add(client, "5")
        bill = pay(client)
        response = client.post(
            f"/counter/bills/{bill.pk}/cancel/", {"reason": "Wrong item", "pin": OWNER_PIN}
        )
        assert "queued=1" in response["Location"]
        run_queue()
        fake.wait_for(2)  # the paid bill, then its cancelled copy
        assert "CANCELLED" in fake.text(1)
        client.post(f"/counter/tables/{on_shift['t1'].pk}/open/")
        add(client, "5")
        hx(client, "/counter/bill/print-table/", shown(client))
        table_bill = Bill.objects.filter(bill_type="table").get()
        hx(client, "/counter/bill/table-cash/", {"bill": str(table_bill.pk)})
        run_queue()
    assert escpos.DRAWER not in fake.jobs[-2]  # the table bill printed before cash
    assert fake.jobs[-1] == escpos.INIT + escpos.DRAWER  # cash taken: only the drawer


def test_shift_report_goes_to_the_printer(client, on_shift):
    with printer() as fake:
        network("bill", fake.port)
        add(client, "5")
        pay(client)
        client.post("/counter/shift/close/", {"n500": "2", "coins": "52.50"})
        assert Shift.objects.get().status == "closed"
        page = client.get(f"/counter/shift/open/?report={on_shift['shift'].pk}").content.decode()
        assert "sent to the printer" in page and "print-frame" not in page
        run_queue()
    assert "SHIFT REPORT" in fake.text(-1) and "Expected" in fake.text(-1)


def test_a_job_left_printing_by_a_stopped_worker_is_marked_not_printed(client, on_shift):
    from datetime import timedelta

    from django.utils import timezone

    network("bill", free_port())
    job = PrintJob.objects.create(
        role="bill",
        kind="test",
        status="printing",
        started_at=timezone.now() - timedelta(minutes=5),
    )
    run_queue()
    job.refresh_from_db()
    assert job.status == "failed" and "interrupted" in job.error


# --- the setup screen (T520) ----------------------------------------------------------------


def test_setup_needs_the_owner_pin_and_is_audited(client, on_shift):
    data = {
        "action": "save", "connection": "network", "host": "192.168.1.60", "port": "9100",
        "width_mm": "58", "cutter": "on", "pin": "0000",
    }  # fmt: skip
    page = client.post("/counter/printers/bill/", data).content.decode()
    assert "Wrong owner PIN" in page and not PrinterProfile.objects.exists()
    response = client.post("/counter/printers/bill/", {**data, "pin": OWNER_PIN})
    assert response.status_code == 302
    saved = PrinterProfile.objects.get(role="bill")
    assert (saved.host, saved.width_mm, saved.columns) == ("192.168.1.60", 58, 32)
    assert saved.cutter
    event = AuditEvent.objects.get(action="printer.changed")
    assert event.staff == on_shift["owner"] and event.after["host"] == "192.168.1.60"
    from tn25.counter.models import CounterConfig

    assert CounterConfig.load().paper_width_mm == 58  # page mode follows the paper width
    client.post("/counter/printers/bill/", {**data, "host": "192.168.1.61", "pin": OWNER_PIN})
    changed = AuditEvent.objects.filter(action="printer.changed").latest("created_at")
    assert (changed.before["host"], changed.after["host"]) == ("192.168.1.60", "192.168.1.61")


def test_setup_checks_the_address(client, on_shift):
    data = {"action": "save", "connection": "network", "host": "", "width_mm": "80"}
    data["pin"] = OWNER_PIN
    page = client.post("/counter/printers/bill/", data).content.decode()
    assert "Enter the printer" in page and not PrinterProfile.objects.exists()


def test_test_print_shows_the_result_or_the_error(client, on_shift):
    with printer() as fake:
        network("kitchen", fake.port)
        page = client.post("/counter/printers/kitchen/", {"action": "test"}).content.decode()
        assert "Test print sent" in page
    assert "TEST PRINT" in fake.text() and escpos.CUT in fake.jobs[0]
    network("kitchen", free_port())
    page = client.post("/counter/printers/kitchen/", {"action": "test"}).content.decode()
    assert "not taking print jobs" in page
    page = client.get("/counter/printers/").content.decode()
    assert "Kitchen printer" in page and "Bill printer" in page


def test_logo_is_resized_for_the_paper_and_printed(client, on_shift):
    picture = Image.new("RGB", (1200, 300), "white")
    picture.paste((0, 0, 0), (100, 100, 1100, 200))
    upload = io.BytesIO()
    picture.save(upload, format="PNG")
    data = {
        "action": "save", "connection": "network", "host": "127.0.0.1", "port": "9100",
        "width_mm": "58", "pin": OWNER_PIN,
        "logo": SimpleUploadedFile("logo.png", upload.getvalue(), content_type="image/png"),
    }  # fmt: skip
    client.post("/counter/printers/bill/", data)
    stored = PrinterProfile.objects.get(role="bill").logo
    assert stored is not None
    with Image.open(io.BytesIO(bytes(stored))) as logo:
        assert logo.width == 384  # 58 mm paper
    lines: list[Line] = [Logo(), Text("x")]
    encoded = escpos.encode(lines, columns=32, dots=384, logo=bytes(stored))
    assert b"\x1dv0\x00" in encoded
    gif = io.BytesIO()
    picture.save(gif, format="GIF")
    other = {**data, "logo": SimpleUploadedFile("logo.gif", gif.getvalue())}
    assert "not a picture" in client.post("/counter/printers/bill/", other).content.decode()
    bad = {**data, "logo": SimpleUploadedFile("logo.png", b"not a picture")}
    assert "not a picture" in client.post("/counter/printers/bill/", bad).content.decode()


def test_fake_printer_saves_a_picture(tmp_path):
    data = escpos.encode([Text("Hello", bold=True), Rule()], columns=48, dots=576, drawer=True)
    picture, printout = save_job(data, tmp_path, 576)
    assert picture.exists() and picture.with_suffix(".bin").read_bytes() == data
    assert printout.text[0] == "Hello" and printout.cuts == 1 and printout.drawer == 1


def test_coins_are_read_the_same_way_as_the_live_count(client, on_shift):
    """T540 (from the PR #25 review): "50." shows nothing in the live count, so it is refused."""
    page = client.post("/counter/shift/close/", {"n500": "2", "coins": "50."}).content.decode()
    assert "Enter the coins like 35 or 35.50" in page
    assert Shift.objects.get().status == "open"


def test_an_empty_print_status_takes_no_room_on_the_screen(client, on_shift):
    """With nothing to report, the status row is truly empty, so the screen keeps its height.

    A newline inside it once kept it on screen as a blank grid row that pushed the item buttons
    to the bottom half of the billing screen.
    """
    with override_settings(IS_COUNTER=True, TN25_MODE="counter"):
        page = client.get("/counter/bill/").content.decode()
    assert re.search(r'<div id="print-status"[^>]*></div>', page)
    css = (Path(settings.BASE_DIR) / "tn25" / "static" / "counter.css").read_text()
    assert "grid-template-rows: auto auto 1fr auto" in css
    # The empty notice must stay in the grid (no display: none), or the screen leaves the 1fr row.
    empty = re.search(r"\.print-status:empty\s*\{([^}]*)\}", css)
    assert empty and "display" not in empty.group(1) and "padding: 0" in empty.group(1)
