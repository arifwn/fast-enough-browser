"""Finding, in a display list, what has to be drawn again for an animation."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from ..display_list import (
    DisplayList,
    DrawBorder,
    DrawGradient,
    DrawImage,
    DrawLine,
    DrawPath,
    DrawShadow,
    DrawText,
    DrawTextClip,
    DrawTiledImage,
    FillRect,
    PopClip,
    PopGroup,
    PopMask,
    PopPathClip,
    PopTransform,
    PushClip,
    PushGroup,
    PushMask,
    PushPathClip,
    PushTransform,
)
from ..fonts.truetype import VectorFont
from ..geometry import Rect
from ..images import AnimatedImage, Image
from ..vector import Transform
from ._scrolled import with_shifts
from .raster import _command_bounds

__all__ = ["command_bounds", "commands_in", "image_regions"]

# Commands that only draw, so one that cannot reach a rectangle can be left out.
_DRAWING = frozenset(
    {
        DrawBorder,
        DrawGradient,
        DrawImage,
        DrawLine,
        DrawPath,
        DrawShadow,
        DrawText,
        DrawTextClip,
        DrawTiledImage,
        FillRect,
    }
)
_PUSH = frozenset({PushClip, PushGroup, PushMask, PushPathClip, PushTransform})
_POP = frozenset({PopClip, PopGroup, PopMask, PopPathClip, PopTransform})


def _mapped(matrix: Transform, rect: Rect) -> Rect:
    """The box around ``rect`` under ``matrix``."""
    xs, ys = [], []
    for x, y in (
        (rect.x, rect.y),
        (rect.right, rect.y),
        (rect.x, rect.bottom),
        (rect.right, rect.bottom),
    ):
        xs.append(matrix.a * x + matrix.c * y + matrix.e)
        ys.append(matrix.b * x + matrix.d * y + matrix.f)
    return Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def image_regions(
    display_list: DisplayList, scroll: tuple[float, float] = (0.0, 0.0)
) -> dict[Image, list[Rect | None]]:
    """The page rectangles where each :class:`AnimatedImage` is drawn at the
    scroll position (``None``: a background that may be anywhere)."""
    found: dict[Image, list[Rect | None]] = {}
    matrices: list[Transform] = []
    for command, (dx, dy) in with_shifts(display_list, *scroll):
        kind = type(command)
        if kind is PushTransform:
            matrices.append(
                matrices[-1] @ command.matrix if matrices else command.matrix
            )
        elif kind is PopTransform:
            if matrices:
                matrices.pop()
        else:
            drawn = [command]
            if kind is PushMask:
                # A mask that moves changes what shows wherever it reaches.
                drawn = [
                    layer.image for layer in command.layers if layer.image is not None
                ]
            for one in drawn:
                _note_image(found, one, matrices, dx, dy)
    return found


def _note_image(
    found: dict[Image, list[Rect | None]],
    command: object,
    matrices: list[Transform],
    dx: float,
    dy: float,
) -> None:
    kind = type(command)
    if (kind is DrawImage or kind is DrawTiledImage) and isinstance(
        command.image, AnimatedImage
    ):
        if kind is DrawImage:
            rect = command.rect
            if command.clip_rect is not None:
                clip = command.clip_rect
                x, y = max(rect.x, clip.x), max(rect.y, clip.y)
                rect = Rect(
                    x,
                    y,
                    max(0.0, min(rect.right, clip.right) - x),
                    max(0.0, min(rect.bottom, clip.bottom) - y),
                )
        else:
            rect = command.clip_rect
        if rect is not None and matrices:
            rect = _mapped(matrices[-1], rect)
        if rect is not None and (dx or dy):
            rect = Rect(rect.x + dx, rect.y + dy, rect.width, rect.height)
        found.setdefault(command.image, []).append(rect)


def command_bounds(
    display_list: DisplayList,
    fonts: Mapping[str, VectorFont] | None = None,
    tick: Callable[[], object] | None = None,
) -> list[tuple[float, float, float, float] | None]:
    """For each command the page rectangle that holds all it draws, ``None``
    where it has to be kept. Worth keeping: text is measured for it."""
    bounds = []
    for command in display_list:
        if tick is not None:
            tick()
        bounds.append(
            _command_bounds(command, fonts) if type(command) in _DRAWING else None
        )
    return bounds


def commands_in(
    display_list: DisplayList,
    clip: Rect,
    bounds: list[tuple[float, float, float, float] | None],
    scroll: tuple[float, float] = (0.0, 0.0),
) -> DisplayList:
    """``display_list`` without the commands that cannot draw inside ``clip``.

    Whatever is under a transform is kept: its bounds are not in page
    coordinates. ``clip`` is where things are at the ``scroll`` position, and
    the scrolling pairs are kept for ``resolve``.
    """
    kept: list = []
    # Where each open scope begins in ``kept``, and whether it is a transform.
    scopes: list[tuple[int, bool]] = []
    turned = 0
    for (command, (dx, dy)), box in zip(
        with_shifts(display_list, *scroll), bounds, strict=True
    ):
        kind = type(command)
        if kind in _PUSH:
            scopes.append((len(kept), kind is PushTransform))
            turned += kind is PushTransform
        elif kind in _POP:
            if scopes:
                start, transform = scopes.pop()
                turned -= transform
                if len(kept) == start + 1:
                    # A scope with nothing left in it.
                    kept.pop()
                    continue
        elif (
            not turned
            and box is not None
            and (
                box[0] + dx >= clip.right
                or box[2] + dx <= clip.x
                or box[1] + dy >= clip.bottom
                or box[3] + dy <= clip.y
            )
        ):
            continue
        kept.append(command)
    return DisplayList(kept)
