"""Moving the pixels of a frame (scroll 1, ADR 0045).

A scrolled frame is the last one moved, plus the rectangles that could not be
moved. The engine moves its own copy this way, and a shell the one it holds.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["apply_moved", "move_pixels", "resized_pixels"]


def move_pixels(pixels: bytearray, width: int, height: int, dx: int, dy: int) -> None:
    """Move RGBA ``pixels`` in place: ``(x, y)`` gets what ``(x + dx, y + dy)``
    held. What nothing moves to keeps what it held. Its length never changes.
    """
    across, down = width - abs(dx), height - abs(dy)
    if across <= 0 or down <= 0 or not (dx or dy):
        return
    stride = width * 4
    if not dx:
        if dy > 0:
            pixels[: down * stride] = pixels[dy * stride :]
        else:
            pixels[-dy * stride :] = pixels[: down * stride]
        return
    row = across * 4
    # Away from the rows already written.
    rows = range(down) if dy >= 0 else range(height - 1, -dy - 1, -1)
    for y in rows:
        to = y * stride + max(0, -dx) * 4
        at = (y + dy) * stride + max(0, dx) * 4
        pixels[to : to + row] = pixels[at : at + row]


def resized_pixels(
    pixels: bytes | bytearray,
    old: tuple[int, int],
    size: tuple[int, int],
    dx: int,
    dy: int,
) -> bytearray:
    """A frame of ``size`` whose ``(x, y)`` is what ``(x + dx, y + dy)`` of
    ``pixels``, of ``old`` size, held; the rest is zero."""
    (old_width, old_height), (width, height) = old, size
    out = bytearray(width * height * 4)
    left, right = max(0, -dx), min(width, old_width - dx)
    view = memoryview(pixels)
    row = max(0, right - left) * 4
    for y in range(max(0, -dy), min(height, old_height - dy)):
        to = (y * width + left) * 4
        at = ((y + dy) * old_width + left + dx) * 4
        out[to : to + row] = view[at : at + row]
    return out


def apply_moved(pixels: bytearray, frame: Mapping[str, Any]) -> bytearray:
    """Bring ``pixels``, those of the frame that ``frame`` was made from, up to
    date: move them by ``frame["moved"]`` and write ``frame["rects"]``, whose
    pixels ``frame["rgba"]`` holds one after the other. A frame that grew has
    ``from``, the size of the one before it.

    Returns the pixels of ``frame``: ``pixels``, or new ones if it grew.
    """
    width, height = frame["width"], frame["height"]
    if "from" in frame:
        old = tuple(frame["from"])
        pixels = resized_pixels(pixels, old, (width, height), *frame["moved"])
    else:
        move_pixels(pixels, width, height, *frame["moved"])
    stride, data, at = width * 4, memoryview(frame["rgba"]), 0
    for x, y, w, h in frame["rects"]:
        row = w * 4
        for line in range(y, y + h):
            start = line * stride + x * 4
            pixels[start : start + row] = data[at : at + row]
            at += row
    return pixels
