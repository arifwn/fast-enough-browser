"""What stays in the view while the page scrolls (scroll 2, ADR 0050).

Layout is made at scroll 0 and never again for a scroll. A box that does not
simply move with the page gets an *anchor*, which says how far it is from its
layout place at a scroll position: ``position: fixed``, ``position: sticky``
and ``background-attachment: fixed``. The display list brackets what an anchor
moves with :class:`~fastenough.renderer.display_list.PushScrolling`; painting,
hit testing and text mode apply the same :meth:`shift`.

``shift(scroll_x, scroll_y, outer)`` takes the scroll position and the shift of
the anchor around this one, ``(0, 0)`` if there is none, and returns how far in
page CSS pixels what it brackets is drawn from where layout put it. At scroll 0
it is ``(0, 0)`` with no anchor around it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .geometry import Rect

__all__ = [
    "VIEWPORT",
    "Anchor",
    "BackgroundAnchor",
    "StickyAnchor",
    "ViewportAnchor",
    "chain_shift",
]


@dataclass(frozen=True, slots=True)
class ViewportAnchor:
    """``position: fixed`` with the viewport as containing block: it moves with
    the scroll, whatever is around it."""

    def shift(
        self, scroll_x: float, scroll_y: float, outer: tuple[float, float]
    ) -> tuple[float, float]:
        return scroll_x, scroll_y


VIEWPORT = ViewportAnchor()


@dataclass(frozen=True, slots=True)
class BackgroundAnchor:
    """A ``background-attachment: fixed`` image: it moves with the scroll while
    the box that clips it does not. ``area`` is the box's painted area in page
    coordinates, ``None`` for the canvas."""

    area: Rect | None

    def shift(
        self, scroll_x: float, scroll_y: float, outer: tuple[float, float]
    ) -> tuple[float, float]:
        return scroll_x, scroll_y


@dataclass(frozen=True, slots=True)
class StickyAnchor:
    """``position: sticky`` against the viewport (CSS Position 3).

    ``box`` is the border box where it is in the flow, ``block`` the containing
    block less the box's margins, ``view`` the viewport at scroll 0, and the
    four insets are pixels, ``None`` for ``auto``.
    """

    box: Rect
    block: Rect
    view: Rect
    top: float | None
    right: float | None
    bottom: float | None
    left: float | None

    def offset(self, scroll_x: float, scroll_y: float) -> tuple[float, float]:
        """How far from its place in the flow the box is with the view moved by
        the scroll position. ``top`` and ``left`` win over their opposites."""
        box, block, view = self.box, self.block, self.view
        dx = _stick(
            box.x,
            box.right,
            block.x,
            block.right,
            view.x + scroll_x,
            view.right + scroll_x,
            self.left,
            self.right,
        )
        dy = _stick(
            box.y,
            box.bottom,
            block.y,
            block.bottom,
            view.y + scroll_y,
            view.bottom + scroll_y,
            self.top,
            self.bottom,
        )
        return dx, dy

    def shift(
        self, scroll_x: float, scroll_y: float, outer: tuple[float, float]
    ) -> tuple[float, float]:
        # Layout already holds the offset at scroll 0. What is around has moved
        # by ``outer``, so seen from the box the view moved that much less.
        x, y = self.offset(scroll_x - outer[0], scroll_y - outer[1])
        start_x, start_y = self.offset(0.0, 0.0)
        return outer[0] + x - start_x, outer[1] + y - start_y


def _stick(
    start: float,
    end: float,
    low: float,
    high: float,
    view_start: float,
    view_end: float,
    near: float | None,
    far: float | None,
) -> float:
    """One axis: from the far inset first, then the near one over it, never
    leaving the containing block ``low`` to ``high``."""
    moved = 0.0
    if far is not None:
        need = end - (view_end - far)
        if need > 0.0:
            moved = -min(need, max(0.0, start - low))
    if near is not None:
        need = view_start + near - (start + moved)
        if need > 0.0:
            moved += min(need, max(0.0, high - (end + moved)))
    return moved


Anchor = ViewportAnchor | BackgroundAnchor | StickyAnchor


def chain_shift(
    chain: Sequence[Anchor], scroll_x: float, scroll_y: float
) -> tuple[float, float]:
    """The shift of what is inside every anchor of ``chain``, outermost first."""
    shift = (0.0, 0.0)
    for anchor in chain:
        shift = anchor.shift(scroll_x, scroll_y, shift)
    return shift
