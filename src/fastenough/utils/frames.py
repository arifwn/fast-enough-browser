"""Moving the pixels of a frame (scroll 1, ADR 0045).

A scrolled frame is the last one moved, plus the rectangles that could not be
moved. The engine moves its own copy this way, and a shell the one it holds.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["apply_moved", "move_pixels"]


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


def apply_moved(pixels: bytearray, frame: Mapping[str, Any]) -> None:
    """Bring ``pixels``, those of the frame that ``frame`` was made from, up to
    date: move them by ``frame["moved"]`` and write ``frame["rects"]``, whose
    pixels ``frame["rgba"]`` holds one after the other.
    """
    width, height = frame["width"], frame["height"]
    move_pixels(pixels, width, height, *frame["moved"])
    stride, data, at = width * 4, memoryview(frame["rgba"]), 0
    for x, y, w, h in frame["rects"]:
        row = w * 4
        for line in range(y, y + h):
            start = line * stride + x * 4
            pixels[start : start + row] = data[at : at + row]
            at += row
