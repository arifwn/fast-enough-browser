"""Geometry value types shared by layout, paint and the backends.

Coordinates are CSS pixels as ``float``, with the origin at the top left of the
initial containing block. All types are immutable and hashable.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Edges", "NaturalSize", "Point", "Rect", "Size"]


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
