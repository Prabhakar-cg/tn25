"""A receipt as a list of simple lines, the same for every ESC/POS printer (T510).

The layout builders in ``layout`` make these; ``escpos`` turns them into bytes. Text is kept
as typed (Tamil included): the encoder decides what the printer's character set can print
and draws the rest as an image.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from tn25.printing import raster

Align = Literal["left", "center", "right"]


@dataclass(frozen=True)
class Text:
    text: str
    align: Align = "left"
    bold: bool = False
    big: bool = False  # double width and height: half as many characters fit


@dataclass(frozen=True)
class Rule:
    char: str = "-"


@dataclass(frozen=True)
class Feed:
    lines: int = 1


@dataclass(frozen=True)
class Logo:
    """The printer's logo, if it has one."""


Line = Text | Rule | Feed | Logo

# Characters the layout may use that the printer's code page 437 lacks, with what to print
# instead. Widths are measured after this, so "₹" takes the two columns "Rs" prints in.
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
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean(text: str) -> str:
    """``text`` with control characters (ESC, GS and the like) removed, so that what a
    cashier typed can never act as a printer command."""
    return CONTROL.sub("", text)


def width(text: str) -> int:
    """Printer columns ``text`` takes: one per character as printed, Tamil as wide as it is
    drawn. Double-size text takes twice this, so it is measured against half the columns."""
    if raster.has_tamil(text):
        return raster.columns(text)
    return len(text.translate(PLAIN))


def _split(word: str, columns: int) -> list[str]:
    """A word too long for a line, cut into pieces that fit."""
    pieces, piece = [], ""
    for char in word:
        if piece and width(piece + char) > columns:
            pieces.append(piece)
            piece = ""
        piece += char
    return [*pieces, piece] if piece else pieces


def wrap(text: str, columns: int) -> list[str]:
    """Break ``text`` into lines no wider than ``columns`` as printed, keeping words whole
    where possible (Tamil measured as drawn)."""
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}" if line else word
            if width(candidate) <= columns:
                line = candidate
                continue
            if line:
                lines.append(line)
            *full, line = _split(word, columns) or [""]
            lines += full
        lines.append(line)
    return lines


def pair(left: str, right: str, columns: int, *, bold: bool = False) -> list[Text]:
    """``left`` and ``right`` on one line, the right part against the edge.

    When both do not fit, the left part wraps and the right part goes on its last line, or
    on a line of its own when even that is too full.
    """
    gap = 1
    if width(left) + gap + width(right) <= columns:
        space = columns - width(left) - width(right)
        return [Text(left + " " * space + right, bold=bold)]
    lines = wrap(left, columns)
    last = lines[-1]
    out = [Text(line, bold=bold) for line in lines[:-1]]
    if width(last) + gap + width(right) <= columns:
        out.append(Text(last + " " * (columns - width(last) - width(right)) + right, bold=bold))
    else:
        out.append(Text(last, bold=bold))
        out.append(Text(right, align="right", bold=bold))
    return out


def centred(text: str, columns: int, *, bold: bool = False, big: bool = False) -> list[Text]:
    across = columns // 2 if big else columns
    return [Text(line, align="center", bold=bold, big=big) for line in wrap(text, across)]


def big_pair(left: str, right: str, columns: int) -> list[Text]:
    """Like ``pair`` in double size, for the total."""
    return [
        Text(line.text, align=line.align, bold=True, big=True)
        for line in pair(left, right, columns // 2)
    ]
