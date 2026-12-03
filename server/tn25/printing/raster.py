"""Images for ESC/POS printers: the logo, and text the printer cannot print (T511, T515).

Most thermal printers only know a Latin code page, so a line with Tamil in it is drawn with
the bundled Noto Sans Tamil font (SIL OFL, ``fonts/OFL.txt``) and printed as a picture. The
Tamil and Latin parts of a line use the matching font files; Pillow's Raqm layout shapes the
Tamil (vowel signs, conjuncts) correctly.
"""

from __future__ import annotations

import io
import math
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, features

FONTS = Path(__file__).resolve().parent / "fonts"
TAMIL = range(0x0B80, 0x0C00)
DOT_HEIGHT = 24  # one line of the printer's standard font is 24 dots high
CELL = 12  # and each character is 12 dots wide
MAX_LOGO_HEIGHT = 240


@cache
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    layout = ImageFont.Layout.RAQM if features.check("raqm") else ImageFont.Layout.BASIC
    return ImageFont.truetype(str(FONTS / name), size, layout_engine=layout)


def _runs(text: str) -> list[tuple[str, bool]]:
    """``text`` split into runs of Tamil letters and of everything else (spaces included,
    so they keep the printer's cell width)."""
    runs: list[tuple[str, bool]] = []
    for char in text:
        tamil = ord(char) in TAMIL
        if runs and runs[-1][1] == tamil:
            runs[-1] = (runs[-1][0] + char, tamil)
        else:
            runs.append((char, tamil))
    return runs


def _size(big: bool) -> int:
    return int(DOT_HEIGHT * (2 if big else 1) * 0.8)


def _tamil_font(big: bool) -> ImageFont.FreeTypeFont:
    return _font("NotoSansTamil-Tamil.woff", _size(big))


def columns(text: str) -> int:
    """How many printer columns ``text`` takes when drawn: Latin characters one each, a
    Tamil word as many as its drawn width needs."""
    total = 0
    for run, tamil in _runs(text):
        if tamil:
            total += math.ceil(_tamil_font(False).getlength(run) / CELL)
        else:
            total += len(run)
    return total


def has_tamil(text: str) -> bool:
    return any(ord(char) in TAMIL for char in text)


def text_image(
    text: str, dots: int, *, big: bool = False, bold: bool = False, align: str = "left"
) -> Image.Image:
    """``text`` drawn as a 1-bit image ``dots`` wide, one printer line high (two when big).

    Latin characters sit in the printer's own 12-dot cells, so columns line up with the
    lines printed as text; Tamil runs take the whole cells their drawn width needs.
    """
    scale = 2 if big else 1
    cell, height = CELL * scale, DOT_HEIGHT * scale
    latin = _font("NotoSansTamil-Latin.woff", _size(big))
    used = columns(text) * cell
    image = Image.new("L", (dots, height + 6), 255)
    draw = ImageDraw.Draw(image)
    x = max({"center": (dots - used) // 2, "right": dots - used}.get(align, 0), 0)
    stroke = 1 if bold else 0  # the bundled fonts are regular weight; bold is a thicker pen
    for run, tamil in _runs(text):
        if tamil:
            draw.text(
                (x, 0), run, font=_tamil_font(big), fill=0, stroke_width=stroke, stroke_fill=0
            )
            x += math.ceil(_tamil_font(False).getlength(run) / CELL) * cell
            continue
        for char in run:
            left = x + (cell - latin.getlength(char)) / 2
            draw.text((left, 0), char, font=latin, fill=0, stroke_width=stroke, stroke_fill=0)
            x += cell
    return image.point(lambda value: 0 if value < 160 else 255, mode="1")


def logo_image(data: bytes, dots: int) -> Image.Image:
    """A logo upload made ready to print: grey, at most the paper's width, dithered."""
    with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as opened:
        image = ImageOps.exif_transpose(opened)
        if image.mode in ("RGBA", "LA", "P"):
            image = image.convert("RGBA")
            background = Image.new("RGBA", image.size, (255, 255, 255, 255))
            image = Image.alpha_composite(background, image)
        image = image.convert("L")
    width = min(image.width, dots)
    height = max(1, round(image.height * width / image.width))
    if height > MAX_LOGO_HEIGHT:
        width = max(1, round(width * MAX_LOGO_HEIGHT / height))
        height = MAX_LOGO_HEIGHT
    image = image.resize((width, height))
    return image.convert("1")  # Floyd-Steinberg dithering


def png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def from_png(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as opened:
        return opened.convert("1")
