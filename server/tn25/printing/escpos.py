"""A small ESC/POS encoder: only the commands phase 1 needs (T511).

Commands (Epson ESC/POS, which TVS, Epson, Rugtek and most 58/80 mm printers follow):
``ESC @`` initialise, ``ESC t 0`` code page 437, ``ESC a n`` align, ``ESC E n`` bold,
``GS ! n`` character size, ``ESC d n`` feed, ``GS V 66 n`` feed and partial cut,
``ESC p 0 t1 t2`` drawer pulse, ``GS v 0`` raster image.
"""

from __future__ import annotations

from PIL import Image

from tn25.printing import raster
from tn25.printing.doc import Feed, Line, Logo, Rule, Text

ESC = b"\x1b"
GS = b"\x1d"
INIT = ESC + b"@" + ESC + b"t\x00"
ALIGN = {"left": 0, "center": 1, "right": 2}
CUT = GS + b"V\x42\x03"  # feed 3 lines, then a partial cut
DRAWER = ESC + b"p\x00\x19\xfa"  # pin 2, 50 ms on, 500 ms off
FEED_BEFORE_TEAR = 4

# Characters the layout may use that code page 437 lacks, with what to print instead.
PLAIN = str.maketrans(
    {
        "\N{INDIAN RUPEE SIGN}": "Rs",
        "\N{MINUS SIGN}": "-",
        "\N{EN DASH}": "-",
        "\N{EM DASH}": "-",
        "\N{MULTIPLICATION SIGN}": "x",
        "\N{MIDDLE DOT}": "-",
        "\N{RIGHT SINGLE QUOTATION MARK}": "'",
    }
)


def printable(text: str) -> str | None:
    """``text`` as the printer's ASCII, or None when it has to be drawn as an image."""
    plain = text.translate(PLAIN)
    return plain if plain.isascii() else None


def image(picture: Image.Image, align: str = "center") -> bytes:
    """``GS v 0``: a 1-bit image, black where the picture is black."""
    picture = picture.convert("1")
    width_bytes = (picture.width + 7) // 8
    padded = Image.new("1", (width_bytes * 8, picture.height), 1)
    padded.paste(picture, (0, 0))
    # PIL's "1" mode packs white as 1; the printer wants 1 for a black dot.
    data = bytes(255 - byte for byte in padded.tobytes())
    head = (
        GS
        + b"v0\x00"
        + bytes(
            [width_bytes % 256, width_bytes // 256, picture.height % 256, picture.height // 256]
        )
    )
    return ESC + b"a" + bytes([ALIGN.get(align, 1)]) + head + data


def _text(line: Text, columns: int, dots: int) -> bytes:
    plain = printable(line.text)
    if plain is None:
        return image(raster.text_image(line.text, dots, big=line.big, align=line.align), "left")
    out = ESC + b"a" + bytes([ALIGN[line.align]])
    out += ESC + b"E" + (b"\x01" if line.bold else b"\x00")
    out += GS + b"!" + (b"\x11" if line.big else b"\x00")
    across = columns // 2 if line.big else columns
    out += plain[:across].encode("ascii") + b"\n"
    if line.big or line.bold:
        out += GS + b"!\x00" + ESC + b"E\x00"
    return out


def encode(
    lines: list[Line],
    *,
    columns: int,
    dots: int,
    cut: bool = True,
    drawer: bool = False,
    logo: bytes | None = None,
) -> bytes:
    """The whole print job as bytes for the printer."""
    out = bytearray(INIT)
    if drawer:
        out += DRAWER  # first, so the drawer opens while the bill prints
    for line in lines:
        if isinstance(line, Text):
            out += _text(line, columns, dots)
        elif isinstance(line, Rule):
            out += ESC + b"a\x00" + (line.char * columns).encode("ascii") + b"\n"
        elif isinstance(line, Feed):
            out += ESC + b"d" + bytes([min(line.lines, 255)])
        elif isinstance(line, Logo) and logo:
            out += image(raster.from_png(logo), "center") + b"\n"
    out += ESC + b"a\x00"
    if cut:
        out += CUT
    else:
        out += ESC + b"d" + bytes([FEED_BEFORE_TEAR])
    return bytes(out)
