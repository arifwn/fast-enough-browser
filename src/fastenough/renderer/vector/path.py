"""Immutable paths and a builder for them (step 6d).

A :class:`Path` is a sequence of segments: move (``M``), line (``L``),
quadratic (``Q``), cubic (``C``) and close (``Z``). It is stored as a ``bytes``
of verbs and a ``tuple`` of coordinates, so it is hashable, cheap to keep and
fast to compare, which the mask cache relies on. Quadratics stay quadratics
(TrueType needs them); elliptical arcs are turned into cubics by the builder.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .transform import Transform

__all__ = ["Path", "PathBuilder"]

MOVE, LINE, QUAD, CUBIC, CLOSE = 0, 1, 2, 3, 4
_COORDS = (2, 2, 4, 6, 0)
_LETTERS = "MLQCZ"
#: The cubic control distance of a quarter circle, ``4/3 * (sqrt(2) - 1)``.
KAPPA = 0.5522847498307936


class Path:
    """An immutable, hashable path.

    ``verbs`` holds one byte per segment (0 move, 1 line, 2 quadratic, 3 cubic,
    4 close) and ``coords`` the numbers they use, in order: two for a move or a
    line, four for a quadratic, six for a cubic, none for a close. A path must
    start with a move; a segment after a close starts a new subpath at the
    point the closed one began at. Numbers need not be finite: a path with a
    NaN or an infinity draws nothing.
    """

    __slots__ = ("_finite", "_hash", "coords", "verbs")

    def __init__(
        self, verbs: bytes | Iterable[int] = b"", coords: Iterable[float] = ()
    ) -> None:
        verbs = bytes(verbs)
        coords = tuple(map(float, coords))
        need = 0
        for verb in verbs:
            if verb > CLOSE:
                raise ValueError(f"unknown path verb {verb}")
            need += _COORDS[verb]
        if need != len(coords):
            raise ValueError(f"path verbs need {need} numbers, got {len(coords)}")
        if verbs and verbs[0] != MOVE:
            raise ValueError("a path must start with a move")
        object.__setattr__(self, "verbs", verbs)
        object.__setattr__(self, "coords", coords)
        object.__setattr__(self, "_hash", None)
        object.__setattr__(self, "_finite", None)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("a Path is immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("a Path is immutable")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Path):
            return NotImplemented
        return self.verbs == other.verbs and self.coords == other.coords

    def __hash__(self) -> int:
        if self._hash is None:
            object.__setattr__(self, "_hash", hash((self.verbs, self.coords)))
        return self._hash  # type: ignore[return-value]

    def __len__(self) -> int:
        return len(self.verbs)

    def __bool__(self) -> bool:
        return bool(self.verbs)

    def __repr__(self) -> str:
        return f"Path({len(self.verbs)} segments)"

    @property
    def is_finite(self) -> bool:
        """Whether every number is finite (computed once)."""
        if self._finite is None:
            object.__setattr__(self, "_finite", all(map(math.isfinite, self.coords)))
        return self._finite  # type: ignore[return-value]

    def segments(self) -> Iterator[tuple[str, tuple[float, ...]]]:
        """Yield ``(letter, numbers)`` for each segment, with ``letter`` one of ``MLQCZ``."""
        coords = self.coords
        at = 0
        for verb in self.verbs:
            n = _COORDS[verb]
            yield _LETTERS[verb], coords[at : at + n]
            at += n

    def transformed(self, transform: Transform) -> Path:
        """This path with every point moved by ``transform``."""
        c = self.coords
        a, b, cc, d, e, f = (
            transform.a,
            transform.b,
            transform.c,
            transform.d,
            transform.e,
            transform.f,
        )
        out: list[float] = []
        for i in range(0, len(c), 2):
            x, y = c[i], c[i + 1]
            out.append(a * x + cc * y + e)
            out.append(b * x + d * y + f)
        return Path(self.verbs, out)

    @staticmethod
    def rect(
        x: float,
        y: float,
        width: float,
        height: float,
        rx: float = 0.0,
        ry: float | None = None,
    ) -> Path:
        """A rectangle; ``rx`` and ``ry`` round its corners (SVG ``rect`` rules).

        A negative size gives an empty path. A radius is clamped to half the
        side, ``ry`` defaults to ``rx``, and a zero radius leaves a corner square.
        """
        if not (width >= 0.0 and height >= 0.0):
            return Path()
        ry = rx if ry is None else ry
        rx = min(max(rx, 0.0), width / 2.0)
        ry = min(max(ry, 0.0), height / 2.0)
        builder = PathBuilder()
        if rx <= 0.0 or ry <= 0.0:
            builder.move_to(x, y).line_to(x + width, y).line_to(x + width, y + height)
            builder.line_to(x, y + height).close()
            return builder.build()
        right, bottom = x + width, y + height
        kx, ky = KAPPA * rx, KAPPA * ry
        builder.move_to(x + rx, y)
        builder.line_to(right - rx, y)
        builder.cubic_to(right - rx + kx, y, right, y + ry - ky, right, y + ry)
        builder.line_to(right, bottom - ry)
        builder.cubic_to(
            right, bottom - ry + ky, right - rx + kx, bottom, right - rx, bottom
        )
        builder.line_to(x + rx, bottom)
        builder.cubic_to(x + rx - kx, bottom, x, bottom - ry + ky, x, bottom - ry)
        builder.line_to(x, y + ry)
        builder.cubic_to(x, y + ry - ky, x + rx - kx, y, x + rx, y)

        return builder.close().build()

    @staticmethod
    def ellipse(cx: float, cy: float, rx: float, ry: float | None = None) -> Path:
        """An ellipse of four cubics, starting at its right end and going clockwise (y down)."""
        ry = rx if ry is None else ry
        if not (rx > 0.0 and ry > 0.0):
            return Path()
        kx, ky = KAPPA * rx, KAPPA * ry
        b = PathBuilder().move_to(cx + rx, cy)
        b.cubic_to(cx + rx, cy + ky, cx + kx, cy + ry, cx, cy + ry)
        b.cubic_to(cx - kx, cy + ry, cx - rx, cy + ky, cx - rx, cy)
        b.cubic_to(cx - rx, cy - ky, cx - kx, cy - ry, cx, cy - ry)
        b.cubic_to(cx + kx, cy - ry, cx + rx, cy - ky, cx + rx, cy)
        return b.close().build()

    @staticmethod
    def polygon(points: Sequence[tuple[float, float]], closed: bool = True) -> Path:
        """Straight lines through ``points``; closed unless ``closed`` is false."""
        if not points:
            return Path()
        b = PathBuilder().move_to(*points[0])
        for x, y in points[1:]:
            b.line_to(x, y)
        return (b.close() if closed else b).build()


class PathBuilder:
    """Collects segments and builds a :class:`Path`.

    Methods return the builder, so calls chain. ``line_to``, ``quad_to``,
    ``cubic_to`` and ``arc_to`` need a current point, which a move or a close
    sets; after a close they begin a new subpath at the closed one's start.
    """

    def __init__(self) -> None:
        self._verbs = bytearray()
        self._coords: list[float] = []
        self._cur: tuple[float, float] | None = None
        self._start: tuple[float, float] | None = None
        self._closed = False

    def _need_point(self) -> tuple[float, float]:
        if self._cur is None:
            raise ValueError("the path has no current point: start it with move_to")
        if self._closed:
            assert self._start is not None
            self._verbs.append(MOVE)
            self._coords.extend(self._start)
            self._closed = False
        return self._cur

    def move_to(self, x: float, y: float) -> PathBuilder:
        """Start a subpath at ``(x, y)``."""
        self._verbs.append(MOVE)
        self._coords += (float(x), float(y))
        self._cur = self._start = (float(x), float(y))
        self._closed = False
        return self

    def line_to(self, x: float, y: float) -> PathBuilder:
        """A straight line to ``(x, y)``."""
        self._need_point()
        self._verbs.append(LINE)
        self._coords += (float(x), float(y))
        self._cur = (float(x), float(y))
        return self

    def quad_to(self, x1: float, y1: float, x: float, y: float) -> PathBuilder:
        """A quadratic curve with control point ``(x1, y1)``."""
        self._need_point()
        self._verbs.append(QUAD)
        self._coords += (float(x1), float(y1), float(x), float(y))
        self._cur = (float(x), float(y))
        return self

    def cubic_to(
        self, x1: float, y1: float, x2: float, y2: float, x: float, y: float
    ) -> PathBuilder:
        """A cubic curve with control points ``(x1, y1)`` and ``(x2, y2)``."""
        self._need_point()
        self._verbs.append(CUBIC)
        self._coords += (float(x1), float(y1), float(x2), float(y2), float(x), float(y))
        self._cur = (float(x), float(y))
        return self

    def close(self) -> PathBuilder:
        """Close the subpath with a straight line to its start."""
        if self._cur is None:
            raise ValueError("the path has no current point: start it with move_to")
        if not self._closed:
            self._verbs.append(CLOSE)
            self._closed = True
            self._cur = self._start
        return self

    def arc_to(
        self,
        rx: float,
        ry: float,
        x_axis_rotation: float,
        large_arc: bool,
        sweep: bool,
        x: float,
        y: float,
    ) -> PathBuilder:
        """An elliptical arc in SVG's endpoint form, as cubics (SVG 2, implementation notes F.6).

        ``x_axis_rotation`` is in degrees. Equal endpoints draw nothing, a zero
        radius gives a line, and radii that are too small are scaled up until
        the arc reaches the endpoint. A non-finite number gives a line to the
        endpoint, which then draws nothing.
        """
        x1, y1 = self._need_point()
        x, y = float(x), float(y)
        values = (rx, ry, x_axis_rotation, x, y, x1, y1)
        if not all(map(math.isfinite, values)):
            return self.line_to(x, y)
        if x1 == x and y1 == y:
            return self
        rx, ry = abs(float(rx)), abs(float(ry))
        if rx == 0.0 or ry == 0.0:
            return self.line_to(x, y)
        phi = math.radians(x_axis_rotation % 360.0)
        cos_phi, sin_phi = math.cos(phi), math.sin(phi)
        dx2, dy2 = (x1 - x) / 2.0, (y1 - y) / 2.0
        x1p = cos_phi * dx2 + sin_phi * dy2
        y1p = -sin_phi * dx2 + cos_phi * dy2
        lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
        if lam > 1.0:
            scale = math.sqrt(lam)
            rx *= scale
            ry *= scale
        rx2, ry2 = rx * rx, ry * ry
        num = rx2 * ry2 - rx2 * y1p * y1p - ry2 * x1p * x1p
        den = rx2 * y1p * y1p + ry2 * x1p * x1p
        coef = math.sqrt(max(0.0, num / den)) if den > 0.0 else 0.0
        if bool(large_arc) == bool(sweep):
            coef = -coef
        cxp = coef * rx * y1p / ry
        cyp = -coef * ry * x1p / rx
        cx = cos_phi * cxp - sin_phi * cyp + (x1 + x) / 2.0
        cy = sin_phi * cxp + cos_phi * cyp + (y1 + y) / 2.0
        ux, uy = (x1p - cxp) / rx, (y1p - cyp) / ry
        vx, vy = (-x1p - cxp) / rx, (-y1p - cyp) / ry
        theta = math.atan2(uy, ux)
        delta = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        if not sweep and delta > 0.0:
            delta -= 2.0 * math.pi
        elif sweep and delta < 0.0:
            delta += 2.0 * math.pi
        pieces = max(1, math.ceil(abs(delta) / (math.pi / 2.0) - 1e-9))
        step = delta / pieces
        t = 4.0 / 3.0 * math.tan(step / 4.0)

        def point(
            angle: float, scale: float = 0.0, direction: float = 0.0
        ) -> tuple[float, float]:
            ca, sa = math.cos(angle), math.sin(angle)
            ex = ca - scale * sa * direction
            ey = sa + scale * ca * direction
            return (
                cx + rx * ex * cos_phi - ry * ey * sin_phi,
                cy + rx * ex * sin_phi + ry * ey * cos_phi,
            )

        for i in range(pieces):
            a0 = theta + i * step
            a1 = a0 + step
            c1 = point(a0, t, 1.0)
            c2 = point(a1, t, -1.0)
            end = (x, y) if i == pieces - 1 else point(a1)
            self.cubic_to(c1[0], c1[1], c2[0], c2[1], end[0], end[1])
        return self

    def rounded_rect(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        radii: tuple[
            tuple[float, float],
            tuple[float, float],
            tuple[float, float],
            tuple[float, float],
        ]
        | None,
    ) -> PathBuilder:
        """Add a closed clockwise rounded-rectangle subpath with per-corner ``radii``."""
        (tlh, tlv), (trh, trv), (brh, brv), (blh, blv) = radii or ((0.0, 0.0),) * 4
        right, bottom = x + width, y + height
        k = 1.0 - KAPPA
        self.move_to(x + tlh, y).line_to(right - trh, y)
        if trh:
            self.cubic_to(right - trh * k, y, right, y + trv * k, right, y + trv)
        self.line_to(right, bottom - brv)
        if brh:
            self.cubic_to(
                right, bottom - brv * k, right - brh * k, bottom, right - brh, bottom
            )
        self.line_to(x + blh, bottom)
        if blh:
            self.cubic_to(x + blh * k, bottom, x, bottom - blv * k, x, bottom - blv)
        self.line_to(x, y + tlv)
        if tlh:
            self.cubic_to(x, y + tlv * k, x + tlh * k, y, x + tlh, y)
        return self.close()

    def build(self) -> Path:
        """The path so far. The builder stays usable."""
        return Path(bytes(self._verbs), self._coords)
