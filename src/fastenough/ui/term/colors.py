"""The terminal's own colours for a page in text mode (``--colors terminal``).

A cell whose background is unset or close to the page's canvas colour keeps
the terminal's own background, and unset text on it the terminal's own text
colour. A text colour with a WCAG contrast below 3:1 against what it is drawn
on has its lightness flipped, keeping the hue, and becomes the terminal's text
colour if that is still not enough. Character-cell images are left as drawn.
"""

from __future__ import annotations

import colorsys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .capabilities import luminance

__all__ = ["MIN_CONTRAST", "TerminalColors", "canvas_color", "contrast"]

MIN_CONTRAST = 3.0
# How far a background may be from the canvas, per channel, and still be it.
_NEAR = 16
_WHITE = (255, 255, 255)
_BLACK = (0, 0, 0)
# The characters ``renderer/backends/cellart.py`` draws images with: the block
# elements (halves and quadrants), the sextants and Braille.
_IMAGE_RANGES = ((0x2580, 0x259F), (0x2800, 0x28FF), (0x1FB00, 0x1FB3B))

RGB = tuple[int, int, int]


def contrast(first: RGB, second: RGB) -> float:
    """The WCAG contrast ratio of two colours, 1 to 21."""
    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


def canvas_color(rows: Sequence[Sequence[Any]]) -> RGB:
    """The canvas colour of a page's cells: every row is padded with it, so
    the last row's last cell has it (``None`` is white)."""
    color = rows[-1][-1].bg if rows and rows[-1] else None
    return _WHITE if color is None else color


def _is_image(char: str) -> bool:
    if len(char) != 1:
        return False
    code = ord(char)
    return any(low <= code <= high for low, high in _IMAGE_RANGES)


def _flipped(color: RGB) -> RGB:
    hue, light, saturation = colorsys.rgb_to_hls(*(c / 255.0 for c in color))
    r, g, b = colorsys.hls_to_rgb(hue, 1.0 - light, saturation)
    return (round(r * 255), round(g * 255), round(b * 255))


@dataclass(frozen=True, slots=True)
class TerminalColors:
    """``background`` is the terminal's, black when unknown; ``canvas`` the
    page's, as :func:`canvas_color` finds it."""

    background: RGB = _BLACK
    canvas: RGB = _WHITE

    def adapt(
        self, char: str, fg: RGB | None, bg: RGB | None
    ) -> tuple[RGB | None, RGB | None]:
        """The colours to draw a cell with; ``None`` is the terminal's own.

        ``fg`` and ``bg`` are the renderer's, where ``None`` is black text and
        a white background.
        """
        if _is_image(char):
            return (_BLACK if fg is None else fg), (_WHITE if bg is None else bg)
        if bg is None or all(
            abs(a - b) <= _NEAR for a, b in zip(bg, self.canvas, strict=True)
        ):
            bg, under = None, self.background
        else:
            under = bg
            fg = _BLACK if fg is None else fg
        if fg is not None and contrast(fg, under) < MIN_CONTRAST:
            fg = _flipped(fg)
            if contrast(fg, under) < MIN_CONTRAST:
                fg = None
        return fg, bg
