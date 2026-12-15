"""Affine transforms (step 6d).

:class:`Transform` is the six numbers of CSS ``matrix(a, b, c, d, e, f)``::

    x' = a * x + c * y + e
    y' = b * x + d * y + f

``first @ second`` is the CSS matrix product: ``second`` is applied to a point
first, then ``first`` (``translate(10px) rotate(5deg)`` is
``Transform.translate(10) @ Transform.rotate(5)``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = ["Transform"]


@dataclass(frozen=True, slots=True)
class Transform:
    """An immutable, hashable affine transform."""

    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    e: float = 0.0
    f: float = 0.0

    @staticmethod
    def identity() -> Transform:
        """The transform that moves nothing."""
        return IDENTITY

    @staticmethod
    def translate(tx: float, ty: float = 0.0) -> Transform:
        """A move by ``tx`` and ``ty``."""
        return Transform(1.0, 0.0, 0.0, 1.0, tx, ty)

    @staticmethod
    def scale(sx: float, sy: float | None = None) -> Transform:
        """A scale; ``sy`` defaults to ``sx``."""
        return Transform(sx, 0.0, 0.0, sx if sy is None else sy, 0.0, 0.0)

    @staticmethod
    def rotate(degrees: float, cx: float = 0.0, cy: float = 0.0) -> Transform:
        """A clockwise rotation (y points down) of ``degrees`` about ``(cx, cy)``.

        Multiples of 90 degrees are exact, so a quarter turn does not leave
        ``6e-17`` in the matrix.
        """
        if not math.isfinite(degrees):
            return Transform(math.nan, math.nan, math.nan, math.nan, 0.0, 0.0)
        turns = degrees % 360.0
        exact = {
            0.0: (1.0, 0.0),
            90.0: (0.0, 1.0),
            180.0: (-1.0, 0.0),
            270.0: (0.0, -1.0),
        }
        if turns in exact:
            cos, sin = exact[turns]
        else:
            radians = math.radians(degrees)
            cos, sin = math.cos(radians), math.sin(radians)
        e = cx - cos * cx + sin * cy
        f = cy - sin * cx - cos * cy
        return Transform(cos, sin, -sin, cos, e, f)

    @staticmethod
    def skew(x_degrees: float, y_degrees: float = 0.0) -> Transform:
        """A skew along x by ``x_degrees`` and along y by ``y_degrees``."""
        return Transform(
            1.0,
            math.tan(math.radians(y_degrees)),
            math.tan(math.radians(x_degrees)),
            1.0,
            0.0,
            0.0,
        )

    def __matmul__(self, other: Transform) -> Transform:
        if not isinstance(other, Transform):
            return NotImplemented
        return Transform(
            self.a * other.a + self.c * other.b,
            self.b * other.a + self.d * other.b,
            self.a * other.c + self.c * other.d,
            self.b * other.c + self.d * other.d,
            self.a * other.e + self.c * other.f + self.e,
            self.b * other.e + self.d * other.f + self.f,
        )

    def apply(self, x: float, y: float) -> tuple[float, float]:
        """Where the point ``(x, y)`` goes."""
        return (self.a * x + self.c * y + self.e, self.b * x + self.d * y + self.f)

    @property
    def determinant(self) -> float:
        """``a * d - b * c``: the factor areas change by, negative for a flip."""
        return self.a * self.d - self.b * self.c

    @property
    def is_finite(self) -> bool:
        """Whether all six numbers are finite."""
        return all(map(math.isfinite, (self.a, self.b, self.c, self.d, self.e, self.f)))

    def inverse(self) -> Transform | None:
        """The transform that undoes this one, or ``None`` if there is none.

        A singular, non-finite or numerically hopeless matrix has no inverse.
        """
        det = self.determinant
        if not math.isfinite(det) or det == 0.0:
            return None
        inv = Transform(
            self.d / det,
            -self.b / det,
            -self.c / det,
            self.a / det,
            (self.c * self.f - self.d * self.e) / det,
            (self.b * self.e - self.a * self.f) / det,
        )
        return inv if inv.is_finite else None


IDENTITY = Transform()
