"""A receipt as a list of simple lines, the same for every ESC/POS printer (T510).

The layout builders in ``layout`` make these; ``escpos`` turns them into bytes. Text is kept
as typed (Tamil included): the encoder decides what the printer's character set can print
and draws the rest as an image.
"""

from __future__ import annotations

import textwrap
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


def width(text: str) -> int:
    """Printer columns ``text`` takes: one per character, Tamil as wide as it is drawn."""
    if raster.has_tamil(text):
        return raster.columns(text)
    return len(text)


def wrap(text: str, columns: int) -> list[str]:
    """Break ``text`` into lines of at most ``columns``, keeping words whole where possible."""
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        lines += textwrap.wrap(paragraph, columns, break_long_words=True) or [""]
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
