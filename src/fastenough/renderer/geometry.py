"""Geometry value types shared by layout, paint and the backends.

Coordinates are CSS pixels as ``float``, with the origin at the top left of the
initial containing block. All types are immutable and hashable.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeAlias

__all__ = ["Edges", "NaturalSize", "Point", "Radii", "Rect", "Size"]

#: Corner radii ``(horizontal, vertical)`` in CSS pixels, clockwise from the
#: top left: top-left, top-right, bottom-right, bottom-left. A corner with a
#: zero in either direction is square.
Radii: TypeAlias = tuple[
    tuple[float, float],
    tuple[float, float],
    tuple[float, float],
    tuple[float, float],
]


@dataclass(frozen=True, slots=True)
class Point:
    """A 2D point in CSS pixels."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class Size:
    """A 2D size in CSS pixels."""

    width: float
    height: float


@dataclass(frozen=True, slots=True)
class NaturalSize:
    """The natural size of a replaced element's content (CSS Images 3 §4).

    ``width`` and ``height`` are in CSS pixels and ``ratio`` is width over
    height. Each is ``None`` where the content has none, which is not the same
    as a default size: an SVG image can have only a ratio.
    """

    width: float | None
    height: float | None
    ratio: float | None


@dataclass(frozen=True, slots=True)
class Edges:
    """Box edge sizes (top, right, bottom, left) in CSS pixels."""

    top: float = 0.0
    right: float = 0.0
    bottom: float = 0.0
    left: float = 0.0

    @property
    def horizontal(self) -> float:
        """Total horizontal edge size (``left + right``)."""
        return self.left + self.right

    @property
    def vertical(self) -> float:
        """Total vertical edge size (``top + bottom``)."""
        return self.top + self.bottom


@dataclass(frozen=True, slots=True)
class Rect:
    """An axis-aligned rectangle in CSS pixels."""

    x: float
    y: float
    width: float
    height: float

    @property
    def left(self) -> float:
        """The left x-coordinate."""
        return self.x

    @property
    def top(self) -> float:
        """The top y-coordinate."""
        return self.y

    @property
    def right(self) -> float:
        """The right x-coordinate (``x + width``)."""
        return self.x + self.width

    @property
    def bottom(self) -> float:
        """The bottom y-coordinate (``y + height``)."""
        return self.y + self.height

    @property
    def origin(self) -> Point:
        """The top-left corner as a :class:`Point`."""
        return Point(self.x, self.y)

    @property
    def size(self) -> Size:
        """The dimensions as a :class:`Size`."""
        return Size(self.width, self.height)

    def expand(self, edges: Edges) -> Rect:
        """Return a rectangle expanded outward by ``edges``."""
        return Rect(
            self.x - edges.left,
            self.y - edges.top,
            self.width + edges.horizontal,
            self.height + edges.vertical,
        )

    def inset(self, edges: Edges) -> Rect:
        """Return a rectangle inset inward by ``edges``, clamped to non-negative size."""
        return Rect(
            self.x + edges.left,
            self.y + edges.top,
            max(0.0, self.width - edges.horizontal),
            max(0.0, self.height - edges.vertical),
        )


def _corner(h: float, v: float) -> tuple[float, float]:
    return (h, v) if h > 0.0 and v > 0.0 else (0.0, 0.0)


def fit_radii(radii: Radii, width: float, height: float) -> Radii | None:
    """Radii as used on a box of ``width`` by ``height`` (CSS Backgrounds 3 §5.5).

    When the radii on a side add up to more than the side, all of them are
    reduced by the same factor. ``None`` when every corner is square.
    """
    tl, tr, br, bl = (_corner(h, v) for h, v in radii)
    factor = 1.0
    for side, total in (
        (width, tl[0] + tr[0]),
        (width, bl[0] + br[0]),
        (height, tl[1] + bl[1]),
        (height, tr[1] + br[1]),
    ):
        if total > side:
            factor = min(factor, max(0.0, side) / total)
    out = tuple(_corner(h * factor, v * factor) for h, v in (tl, tr, br, bl))
    if all(h == 0.0 for h, _ in out):
        return None
    return out  # type: ignore[return-value]


def shrink_radii(
    radii: Radii | None, top: float, right: float, bottom: float, left: float
) -> Radii | None:
    """The radii of the curve ``top``, ``right``, ``bottom``, ``left`` inside ``radii``.

    This gives the inner edge of a border or padding (CSS Backgrounds 3 §5.2):
    each radius less the thickness next to it, never below zero.
    """
    if radii is None:
        return None
    tl, tr, br, bl = radii
    out = (
        _corner(tl[0] - left, tl[1] - top),
        _corner(tr[0] - right, tr[1] - top),
        _corner(br[0] - right, br[1] - bottom),
        _corner(bl[0] - left, bl[1] - bottom),
    )
    if all(h == 0.0 for h, _ in out):
        return None
    return out


def _grown(radius: float, spread: float) -> float:
    if radius <= 0.0:
        return 0.0
    if spread > radius:
        ratio = radius / spread
        return radius + spread * (1.0 + (ratio - 1.0) ** 3)
    return radius + spread


def grow_radii(radii: Radii | None, spread: float) -> Radii | None:
    """``radii`` of a shape grown by ``spread`` on every side (CSS Backgrounds 3
    §6.1, which Chrome also uses for ``overflow-clip-margin``): a corner with a
    radius less than ``spread`` grows by less than ``spread``, and a square
    corner stays square."""
    if radii is None or spread <= 0.0:
        return radii
    return tuple(  # type: ignore[return-value]
        _corner(_grown(h, spread), _grown(v, spread))
        if h > 0.0 and v > 0.0
        else (0.0, 0.0)
        for h, v in radii
    )
