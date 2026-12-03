"""Reading ESC/POS back into a picture, for the fake printer and the tests (T523).

Understands the commands ``escpos`` sends. Text is drawn in fixed cells the way a thermal
printer prints it (12 x 24 dots, double for big text), images as they are, a dashed line
where the paper is cut, and a note where the cash drawer would open.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from tn25.printing import raster

CELL_W, CELL_H = 12, 24


@dataclass
class Printout:
    """What the printer was asked to do."""

    rows: list[Image.Image] = field(default_factory=list)
    text: list[str] = field(default_factory=list)  # each printed text line, as sent
    cuts: int = 0
    drawer: int = 0


def _text_row(text: str, dots: int, align: int, bold: bool, big: bool) -> Image.Image:
    scale = 2 if big else 1
    cell_w, cell_h = CELL_W * scale, CELL_H * scale
    row = Image.new("L", (dots, cell_h), 255)
    draw = ImageDraw.Draw(row)
    font = raster._font("NotoSansTamil-Latin.woff", int(cell_h * 0.75))
    used = len(text) * cell_w
    x0 = {1: (dots - used) // 2, 2: dots - used}.get(align, 0)
    for index, char in enumerate(text):
        x = max(x0, 0) + index * cell_w
        offset = (cell_w - font.getlength(char)) / 2
        for dx in (0, 1) if bold else (0,):
            draw.text((x + offset + dx, 0), char, font=font, fill=0)
    return row


def read(data: bytes, dots: int = 576) -> Printout:
    out = Printout()
    align, bold, big = 0, False, False
    line = bytearray()
    i = 0

    def flush() -> None:
        text = line.decode("cp437")
        out.text.append(text)
        out.rows.append(_text_row(text, dots, align, bold, big))
        line.clear()

    while i < len(data):
        byte = data[i]
        if data.startswith(b"\x1b@", i):
            align, bold, big = 0, False, False
            i += 2
        elif data.startswith(b"\x1bt", i):
            i += 3
        elif data.startswith(b"\x1ba", i):
            align = data[i + 2]
            i += 3
        elif data.startswith(b"\x1bE", i):
            bold = bool(data[i + 2])
            i += 3
        elif data.startswith(b"\x1d!", i):
            big = bool(data[i + 2])
            i += 3
        elif data.startswith(b"\x1bd", i):
            out.rows += [Image.new("L", (dots, CELL_H), 255)] * data[i + 2]
            i += 3
        elif data.startswith(b"\x1dV", i):
            out.cuts += 1
            cut = Image.new("L", (dots, CELL_H), 255)
            ImageDraw.Draw(cut).line((0, CELL_H // 2, dots, CELL_H // 2), fill=128, width=2)
            out.rows.append(cut)
            i += 4
        elif data.startswith(b"\x1bp", i):
            out.drawer += 1
            i += 5
        elif data.startswith(b"\x1dv0", i):
            xl, xh, yl, yh = data[i + 4 : i + 8]
            width_bytes, height = xl + 256 * xh, yl + 256 * yh
            size = width_bytes * height
            bits = bytes(255 - b for b in data[i + 8 : i + 8 + size])
            picture = Image.frombytes("1", (width_bytes * 8, height), bits).convert("L")
            row = Image.new("L", (dots, height), 255)
            x = {1: (dots - picture.width) // 2, 2: dots - picture.width}.get(align, 0)
            row.paste(picture, (max(x, 0), 0))
            out.rows.append(row)
            i += 8 + size
        elif byte == 0x0A:
            flush()
            i += 1
        else:
            line.append(byte)
            i += 1
    if line:
        flush()
    return out


def picture(printout: Printout, dots: int = 576) -> Image.Image:
    height = sum(row.height for row in printout.rows) or 1
    page = Image.new("L", (dots + 24, height + 24), 255)
    y = 12
    for row in printout.rows:
        page.paste(row, (12, y))
        y += row.height
    if printout.drawer:
        ImageDraw.Draw(page).text((dots - 120, 0), "[drawer]", fill=0)
    return page
