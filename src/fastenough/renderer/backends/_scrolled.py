"""A display list as it is at a scroll position (scroll 2, ADR 0050).

Commands between ``PushScrolling`` and ``PopScrolling`` are moved by the shift
of their anchors (:mod:`~fastenough.renderer._scrolling`). Under a transform of
their own the transform is moved instead, so what is inside it is not touched.
The shift is a whole number of device pixels, so that what stays in the view is
the same pixels at every scroll position.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass

from .._scrolling import Anchor, BackgroundAnchor, chain_shift
from ..display_list import (
    DrawTextClip,
    PopScrolling,
    PopTransform,
    PushScrolling,
    PushTransform,
)
from ..fonts.truetype import VectorFont
from ..geometry import Rect
from ..vector.transform import Transform
from ._transform import _Map

__all__ = ["Scope", "device_shift", "resolve", "scopes", "with_shifts"]


def device_shift(shift: tuple[float, float], scale: float) -> tuple[int, int]:
    """``shift``, in CSS pixels, as whole device pixels."""
    return round(shift[0] * scale), round(shift[1] * scale)


def with_shifts(
    commands: Iterable, scroll_x: float, scroll_y: float
) -> Iterator[tuple[object, tuple[float, float]]]:
    """Each command with the CSS pixel shift it is drawn at."""
    shift = (0.0, 0.0)
    outer: list[tuple[float, float]] = []
    for command in commands:
        kind = type(command)
        if kind is PushScrolling:
            outer.append(shift)
            shift = command.anchor.shift(scroll_x, scroll_y, shift)
        elif kind is PopScrolling and outer:
            shift = outer.pop()
        yield command, shift


def resolve(
    commands: Iterable,
    scroll_x: float,
    scroll_y: float,
    scale: float = 1.0,
    tick: Callable[[], object] | None = None,
) -> list:
    """``commands`` at the scroll position, without the scrolling pairs.

    The commands are in device pixels, ``scale`` of them for each CSS pixel of
    the scroll position and of the anchors.
    """
    found: list = []
    turned = 0  # transforms open inside the innermost scope
    saved: list[int] = []
    mapping: _Map | None = None
    moves: dict[tuple[int, int], _Map | None] = {(0, 0): None}
    last = None
    for command, shift in with_shifts(commands, scroll_x, scroll_y):
        if tick is not None:
            tick()
        if shift is not last:
            last = shift
            key = device_shift(shift, scale)
            if key not in moves:
                moves[key] = _Map(Transform.translate(*key))
            mapping = moves[key]
        kind = type(command)
        if kind is PushScrolling:
            saved.append(turned)
            turned = 0
            continue
        if kind is PopScrolling:
            turned = saved.pop() if saved else 0
            continue
        if kind is PushTransform:
            if mapping is not None and not turned:
                m = command.matrix
                command = PushTransform(
                    Transform(m.a, m.b, m.c, m.d, m.e + mapping.e, m.f + mapping.f)
                )
            turned += 1
        elif kind is PopTransform:
            turned -= 1
        elif mapping is not None and not turned:
            command = mapping.apply(command)
        found.append(command)
    return found


@dataclass(slots=True)
class Scope:
    """What one anchor moves: the anchors from the outermost to it, and the
    page rectangle at scroll 0 that holds all it draws (``None``: unknown, so
    the whole view). What is in a scope inside it is that one's."""

    chain: tuple[Anchor, ...]
    area: tuple[float, float, float, float] | None
    empty: bool = True
    #: A fixed background: what it draws changes with every scroll, although
    #: its area moves only as the anchors around it (``chain``) do.
    background: bool = False

    def shift(self, scroll_x: float, scroll_y: float, scale: float) -> tuple[int, int]:
        """How far, in device pixels, the scope is drawn from its layout place."""
        return device_shift(chain_shift(self.chain, scroll_x, scroll_y), scale)

    def add(self, box: tuple[float, float, float, float] | None) -> None:
        if self.empty:
            self.area, self.empty = box, False
        elif self.area is not None and box is not None:
            a = self.area
            self.area = (
                min(a[0], box[0]),
                min(a[1], box[1]),
                max(a[2], box[2]),
                max(a[3], box[3]),
            )
        else:
            self.area = None


def scopes(
    commands: Iterable,
    bounds: list[tuple[float, float, float, float] | None],
    fonts: Mapping[str, VectorFont] | None = None,
) -> list[Scope]:
    """The scopes of ``commands``, whose ``bounds`` are those of
    :func:`~fastenough.renderer.backends._animation.command_bounds`."""
    from ._animation import _DRAWING, _mapped
    from .raster import _command_bounds

    found: list[Scope] = []
    open_: list[tuple[Scope, int]] = []  # with the transforms open before it
    matrices: list[Transform] = []
    for command, box in zip(commands, bounds, strict=True):
        kind = type(command)
        if kind is PushScrolling:
            outer = open_[-1][0].chain if open_ else ()
            scope = Scope((*outer, command.anchor), None)
            open_.append((scope, len(matrices)))
            found.append(scope)
            anchor = command.anchor
            if isinstance(anchor, BackgroundAnchor):
                # The image is drawn all over; only the box shows it.
                a = anchor.area
                scope.chain, scope.background = outer, True
                scope.area = None if a is None else (a.x, a.y, a.right, a.bottom)
                scope.empty = False
        elif kind is PopScrolling:
            if open_:
                open_.pop()
        elif kind is PushTransform:
            matrices.append(
                matrices[-1] @ command.matrix if matrices else command.matrix
            )
        elif kind is PopTransform:
            if matrices:
                matrices.pop()
        elif open_ and (kind in _DRAWING):
            scope = open_[-1][0]
            if scope.background:
                continue
            if matrices and box is None and kind is not DrawTextClip:
                box = _command_bounds(command, fonts)
            if matrices and box is not None:
                r = _mapped(
                    matrices[-1],
                    Rect(box[0], box[1], box[2] - box[0], box[3] - box[1]),
                )
                box = (r.x, r.y, r.right, r.bottom)
            scope.add(box)
    return [s for s in found if not s.empty]
