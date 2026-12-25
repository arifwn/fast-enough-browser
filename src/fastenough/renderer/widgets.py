"""The parts of a form control that CSS cannot draw, as small images.

Check boxes, radio buttons and the arrow of a ``<select>`` are generated
RGBA images, painted by the ordinary ``DrawImage`` command. Coverage is
computed by supersampling with integer arithmetic, so the pixels are the
same on every platform.
"""

from __future__ import annotations

import functools
from collections.abc import Callable

from .images import Image

__all__ = [
    "arrow_image",
    "check_box_image",
    "radio_image",
    "solid_image",
    "thumb_image",
]

RGBA = tuple[int, int, int, int]

# Larger widgets are generated at this size and scaled by the backend.
_MAX_SIZE = 64
_SUB = 4
_CLEAR: RGBA = (0, 0, 0, 0)
_WHITE: RGBA = (255, 255, 255, 255)
_BORDER: RGBA = (118, 118, 118, 255)
_DISABLED_BORDER: RGBA = (118, 118, 118, 77)
_DISABLED_FILL: RGBA = (239, 239, 239, 77)
_DISABLED_MARK: RGBA = (118, 118, 118, 128)
# The same under a dark used color scheme, sampled from Chrome 158.
_DARK_BORDER: RGBA = (133, 133, 133, 255)
_DARK_FILL: RGBA = (59, 59, 59, 255)
_DARK_DISABLED_BORDER: RGBA = (98, 98, 98, 255)
_DARK_DISABLED_MARK: RGBA = (117, 117, 117, 255)


def _render(width: int, height: int, sample: Callable[[int, int], RGBA]) -> Image:
    """Average ``sample`` over a ``_SUB`` x ``_SUB`` grid inside every pixel.

    ``sample`` gets coordinates in units of ``1 / (2 * _SUB)`` pixel.
    """
    out = bytearray()
    step = 2 * _SUB
    for py in range(height):
        for px in range(width):
            r = g = b = a = 0
            for sy in range(_SUB):
                for sx in range(_SUB):
                    cr, cg, cb, ca = sample(
                        px * step + 2 * sx + 1, py * step + 2 * sy + 1
                    )
                    r += cr * ca
                    g += cg * ca
                    b += cb * ca
                    a += ca
            if a:
                out += bytes((r // a, g // a, b // a, a // (_SUB * _SUB)))
            else:
                out += b"\0\0\0\0"
    return Image(width, height, bytes(out))


def _near(
    x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float
) -> bool:
    """Whether ``(x, y)`` is within ``r`` of the segment."""
    dx, dy = x1 - x0, y1 - y0
    length = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / length)) if length else 0.0
    ex, ey = x - x0 - t * dx, y - y0 - t * dy
    return ex * ex + ey * ey <= r * r


def _palette(dark: bool) -> tuple[RGBA, RGBA, RGBA, RGBA, RGBA]:
    """``(disabled mark, disabled border, border, fill, check mark)``."""
    if dark:
        return (
            _DARK_DISABLED_MARK,
            _DARK_DISABLED_BORDER,
            _DARK_BORDER,
            _DARK_FILL,
            _DARK_FILL,
        )
    return (_DISABLED_MARK, _DISABLED_BORDER, _BORDER, _WHITE, _WHITE)


@functools.lru_cache(maxsize=128)
def check_box_image(
    size: int, checked: bool, disabled: bool, accent: RGBA, dark: bool = False
) -> Image:
    """A square check box of ``size`` pixels."""
    size = max(1, min(size, _MAX_SIZE))
    full = size * 2 * _SUB
    border = full / 13.0
    disabled_mark, disabled_border, border_color, fill_color, check = _palette(dark)
    if checked:
        edge = fill = disabled_mark if disabled else accent
    else:
        edge = disabled_border if disabled else border_color
        fill = (_DARK_FILL if dark else _DISABLED_FILL) if disabled else fill_color

    def sample(x: int, y: int) -> RGBA:
        if checked:
            u, v = x / full, y / full
            if _near(u, v, 0.20, 0.52, 0.42, 0.72, 0.075) or _near(
                u, v, 0.42, 0.72, 0.80, 0.28, 0.075
            ):
                return check
        if x < border or y < border or x > full - border or y > full - border:
            return edge
        return fill

    return _render(size, size, sample)


@functools.lru_cache(maxsize=128)
def radio_image(
    size: int, checked: bool, disabled: bool, accent: RGBA, dark: bool = False
) -> Image:
    """A round radio button ``size`` pixels across."""
    size = max(1, min(size, _MAX_SIZE))
    full = size * 2 * _SUB
    center = full / 2.0
    outer = center * center
    inner = (center - full / 13.0) ** 2
    dot = (center * 0.54) ** 2
    disabled_mark, disabled_border, border_color, fill_color, _ = _palette(dark)
    mark = disabled_mark if disabled else accent
    edge = mark if checked else (disabled_border if disabled else border_color)
    fill = (_DARK_FILL if dark else _DISABLED_FILL) if disabled else fill_color

    def sample(x: int, y: int) -> RGBA:
        d = (x - center) ** 2 + (y - center) ** 2
        if d > outer:
            return _CLEAR
        if d > inner:
            return edge
        if checked and d <= dot:
            return mark
        return fill

    return _render(size, size, sample)


@functools.lru_cache(maxsize=128)
def arrow_image(width: int, color: RGBA) -> Image:
    """The downward chevron of a ``<select>``, ``width`` pixels wide."""
    width = max(3, min(width, _MAX_SIZE))
    height = max(2, (width * 5 + 4) // 9)
    fw = width * 2 * _SUB
    fh = height * 2 * _SUB
    r = fw * 0.1

    def sample(x: int, y: int) -> RGBA:
        if _near(x, y, r, r, fw / 2.0, fh - r, r) or _near(
            x, y, fw / 2.0, fh - r, fw - r, r, r
        ):
            return color
        return _CLEAR

    return _render(width, height, sample)


@functools.lru_cache(maxsize=256)
def solid_image(color: RGBA) -> Image:
    """One pixel of ``color``, stretched to fill a rectangle of a gauge."""
    return Image(1, 1, bytes(color))


@functools.lru_cache(maxsize=128)
def thumb_image(size: int, color: RGBA) -> Image:
    """The round thumb of a range input, ``size`` pixels across."""
    size = max(1, min(size, _MAX_SIZE))
    center = size * _SUB
    limit = center * center

    def sample(x: int, y: int) -> RGBA:
        inside = (x - center) ** 2 + (y - center) ** 2 <= limit
        return color if inside else _CLEAR

    return _render(size, size, sample)
