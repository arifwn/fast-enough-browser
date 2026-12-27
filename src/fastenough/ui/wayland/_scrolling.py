"""Showing the held frame where the user has scrolled to (ADR 0051).

The engine's frame for a scroll takes a while. Until it comes the window shows
the frame it holds, moved, with the parts that frame does not cover in the
canvas colour, and what stays in the view (fixed and sticky boxes) left where
it is. Positions are the page's CSS pixels, offsets device pixels of the frame.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

from ._compose import Canvas

__all__ = ["Rect", "blit_moved", "drawn_at", "limits", "offset"]

# x, y, width, height
Rect = tuple[int, int, int, int]

_FAR = 1e9  # past any page


def limits(frame: dict[str, Any] | None) -> tuple[float, float]:
    """How far the page of ``frame`` can be scrolled."""
    if frame is None:
        return _FAR, _FAR
    scale = frame["scale"]
    return (
        max(0.0, frame["content_width"] - frame["width"] / scale),
        max(0.0, frame["content_height"] - frame["height"] / scale),
    )


def offset(frame: dict[str, Any], asked: tuple[float, float] | None) -> tuple[int, int]:
    """Where the view is in ``frame``, from its top left, when ``asked`` for:
    rounded as the engine rounds the positions of its frames."""
    if asked is None:
        return 0, 0
    scale = frame["scale"]
    x, y = (
        math.floor(a * scale + 0.5) - math.floor(frame[key] * scale + 0.5)
        for a, key in zip(asked, ("scroll_x", "scroll_y"), strict=True)
    )
    return x, y


def _kept(frame: dict[str, Any], dx: int, dy: int) -> Iterator[tuple[Rect, Rect]]:
    """Where each rectangle that stays is in the frame and where it is shown."""
    for x, y, width, height, axes in frame.get("fixed", ()):
        at = x if axes & 1 else x - dx, y if axes & 2 else y - dy
        yield (x, y, width, height), (*at, width, height)


def _cut(rect: Rect, width: int, height: int) -> Rect | None:
    """The part of ``rect`` in the ``width`` x ``height`` view, or ``None``."""
    x, y, w, h = rect
    left, top = max(0, x), max(0, y)
    right, bottom = min(width, x + w), min(height, y + h)
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def blit_moved(
    canvas: Canvas, frame: dict[str, Any], x: int, y: int, dx: int, dy: int
) -> None:
    """Draw ``frame`` at ``(x, y)`` of ``canvas``, the view moved by ``(dx,
    dy)`` in it."""
    width, height = frame["width"], frame["height"]
    pixels = frame["rgba"]
    if not (dx or dy):
        canvas.blit(pixels, width, (0, 0, width, height), x, y)
        return
    color = tuple(frame.get("canvas", (255, 255, 255)))
    canvas.fill(x, y, width, height, color)
    part = _cut((-dx, -dy, width, height), width, height)
    if part is not None:
        left, top, across, down = part
        canvas.blit(
            pixels, width, (left + dx, top + dy, across, down), x + left, y + top
        )
    kept = list(_kept(frame, dx, dy))
    # What stays was moved along with the rest: blank that first.
    for (rx, ry, w, h), shown in kept:
        ghost = _cut((rx - dx, ry - dy, w, h), width, height)
        if ghost is not None and (rx - dx, ry - dy, w, h) != shown:
            canvas.fill(x + ghost[0], y + ghost[1], ghost[2], ghost[3], color)
    for (rx, ry, _, _), shown in kept:
        part = _cut(shown, width, height)
        if part is not None:
            left, top, across, down = part
            source = rx + left - shown[0], ry + top - shown[1], across, down
            canvas.blit(pixels, width, source, x + left, y + top)


def drawn_at(frame: dict[str, Any], u: float, v: float, dx: int, dy: int) -> bool:
    """Whether the view's pixel ``(u, v)`` shows a part of ``frame``, not one
    it does not cover."""
    if not (dx or dy):
        return True
    if 0 <= u + dx < frame["width"] and 0 <= v + dy < frame["height"]:
        return True
    return any(
        x <= u < x + w and y <= v < y + h for _, (x, y, w, h) in _kept(frame, dx, dy)
    )
