"""The ``TextMeasurer`` protocol and the text-mode ``CellMeasurer``.

A measurer gives the advance width of a text run in a computed style, the
line box height, and ``snap_inline(px)``/``snap_block(px)``.

``CellMeasurer`` lays pages out on a character grid: one column is 8 CSS
pixels and one row 16, every line box is one row whatever the font size,
characters with East Asian width W or F take two columns, categories Mn,
Me and Cf take none, and everything else takes one. Its snapping rounds
half up (``floor(px / unit + 0.5)``) to whole columns and rows, so every
border box starts and ends on the grid. A raster measurer's snapping is
the identity.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

__all__ = [
    "CellMeasurer",
    "TextMeasurer",
    "TextMetrics",
    "char_cell_width",
    "text_cell_width",
]

_ZERO_WIDTH_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
_WIDE_EAST_ASIAN = frozenset({"W", "F"})


@dataclass(frozen=True, slots=True)
class TextMetrics:
    """Measured dimensions of a text run in CSS pixels."""

    width: float
    height: float
    ascent: float
    descent: float
    # The height of a lowercase ``x`` above the baseline, for
    # ``vertical-align: middle``; ``None`` counts as half the font size.
    x_height: float | None = None


class TextMeasurer(Protocol):
    """Protocol for measuring text runs and snapping layout lengths."""

    def measure_width(self, text: str, style: Mapping[str, Any]) -> float:
        """Return the advance width of ``text`` in CSS pixels."""
        ...

    def line_height(self, style: Mapping[str, Any]) -> float:
        """Return the line box height in CSS pixels."""
        ...

    def space_width(self, style: Mapping[str, Any]) -> float:
        """Return the advance width of a single space in CSS pixels."""
        ...

    def font_metrics(self, style: Mapping[str, Any]) -> TextMetrics:
        """Return font ascent, descent, and normal line height in CSS pixels."""
        ...

    def snap_inline(self, px: float) -> float:
        """Snap an inline-axis length in CSS pixels."""
        ...

    def snap_block(self, px: float) -> float:
        """Snap a block-axis length in CSS pixels."""
        ...


def char_cell_width(ch: str) -> int:
    """Return the character-cell column width of a single code point (0, 1, or 2)."""
    if ord(ch) < 0x7F and ch >= " ":
        return 1
    if unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES:
        return 0
    if unicodedata.east_asian_width(ch) in _WIDE_EAST_ASIAN:
        return 2
    return 1


def text_cell_width(text: str) -> int:
    """Return the total character-cell column width of ``text``."""
    if text.isascii():
        return len(text)
    total = 0
    for ch in text:
        if ord(ch) < 0x7F and ch >= " ":
            total += 1
        elif unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES:
            continue
        elif unicodedata.east_asian_width(ch) in _WIDE_EAST_ASIAN:
            total += 2
        else:
            total += 1
    return total


@dataclass(frozen=True, slots=True)
class CellMeasurer:
    """Character-grid ``TextMeasurer`` for text-mode rendering."""

    cell_width: float = 8.0
    cell_height: float = 16.0
    #: Write counters and markers in ASCII (set by ``TextBackend(ascii=True)``).
    ascii: bool = False
    _metrics: TextMetrics = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_metrics",
            TextMetrics(
                width=float(self.cell_width),
                height=float(self.cell_height),
                ascent=float(self.cell_height),
                descent=0.0,
                x_height=float(self.cell_height) / 2.0,
            ),
        )

    def measure_width(self, text: str, style: Mapping[str, Any]) -> float:
        """Return ``text_cell_width(text) * self.cell_width``."""
        return float(text_cell_width(text) * self.cell_width)

    def line_height(self, style: Mapping[str, Any]) -> float:
        """Return the fixed row height in CSS pixels."""
        return float(self.cell_height)

    def space_width(self, style: Mapping[str, Any]) -> float:
        """Return the fixed column width in CSS pixels."""
        return float(self.cell_width)

    def font_metrics(self, style: Mapping[str, Any]) -> TextMetrics:
        """Return fixed cell ascent/descent so every line box stays one row tall."""
        return self._metrics

    def snap_inline(self, px: float) -> float:
        """Snap ``px`` to the nearest column boundary, rounding half up."""
        if px == 0.0:
            return 0.0
        return float(math.floor(px / self.cell_width + 0.5) * self.cell_width)

    def snap_block(self, px: float) -> float:
        """Snap ``px`` to the nearest row boundary, rounding half up."""
        if px == 0.0:
            return 0.0
        return float(math.floor(px / self.cell_height + 0.5) * self.cell_height)
