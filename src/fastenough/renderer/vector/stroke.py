"""Strokes (step 6d): the shape of a stroke as a union of convex pieces.

:class:`Stroke` holds the SVG 2 stroke properties. :func:`stroke_edges` turns
a path into edges following "Computing the shape of the stroke":

* The path is flattened in its **own space** (tolerance divided by the scale
  of the transform), the stroke outline is built there, and only then
  transformed, so a non-uniform scale gives a stroke of uneven width.
* The outline is the **union of pieces**: a rectangle for every flattened
  line, a wedge (bevel, miter or round) at every corner, and a cap at every
  open end. Each piece is a convex polygon given the same orientation, and
  all of them are filled together with the non-zero rule. A union has no
  holes where the stroke overlaps itself or a sharp curve folds back, and
  overlapping pieces blend once, because they are one mask.
* Joins apply to **real corners** only. A vertex that the flattener made
  inside a curve gets a round wedge of as many steps as the tolerance needs,
  whatever ``join`` says, so a thick curve is smooth.
* Closed subpaths join at their start and have no caps. A subpath of zero
  length draws a dot (round caps) or a square (square caps), a lone move
  draws nothing.
* Dashes restart for each subpath. Only the part of the path near the clip is
  dashed (the dash phase jumps over the rest by arithmetic), at most
  :data:`MAX_DASHES` dashes are made, and a pattern that would need more in
  view is drawn solid, which is what a dash too small to see looks like.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass

from .fill import COORD_LIMIT, GRID, EdgeBuilder, flatten_cubic, flatten_quad
from .path import CLOSE, LINE, MOVE, QUAD, Path

__all__ = ["MAX_DASHES", "Stroke", "stroke_edges", "stroke_reach"]

#: Dashes made for one stroke, at most.
MAX_DASHES = 100_000
#: Values of a dash list used (more are ignored).
MAX_DASH_VALUES = 1024
#: Steps of the arc of one round join or cap, at most.
MAX_ARC_STEPS = 256
_JOINS = ("miter", "round", "bevel")
_CAPS = ("butt", "round", "square")
_SQRT2 = math.sqrt(2.0)
_MAX_MITER_REACH = 1e9

Tick = Callable[[], object]
Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class Stroke:
    """How a path is stroked (SVG 2 ``stroke-*`` properties).

    ``dashes`` alternates on and off lengths; an odd count is repeated once, a
    negative value or a sum of zero means no dashes, and ``dash_offset`` (any
    sign) says where in the pattern the stroke starts. A width that is not
    positive, or not finite, draws nothing.
    """

    width: float = 1.0
    join: str = "miter"
    cap: str = "butt"
    miter_limit: float = 4.0
    dashes: tuple[float, ...] = ()
    dash_offset: float = 0.0

    def __post_init__(self) -> None:
        if self.join not in _JOINS:
            raise ValueError(f"join must be one of {_JOINS}, got {self.join!r}")
        if self.cap not in _CAPS:
            raise ValueError(f"cap must be one of {_CAPS}, got {self.cap!r}")
        object.__setattr__(self, "dashes", tuple(float(v) for v in self.dashes))

    @property
    def is_visible(self) -> bool:
        """Whether the stroke can draw anything (a positive, finite width)."""
        return math.isfinite(self.width) and self.width > 0.0

    def dash_pattern(self) -> tuple[float, ...] | None:
        """The usable dash list (doubled if odd), or ``None`` for a solid stroke."""
        d = self.dashes[:MAX_DASH_VALUES]
        if not d or not all(math.isfinite(v) and v >= 0.0 for v in d):
            return None
        if len(d) % 2:
            d = d + d
        try:
            total = math.fsum(d)
        except (
            OverflowError
        ):  # the sum is past the float range: one dash covers any path
            return None
        if not total > 0.0 or not math.isfinite(total):
            return None
        return d


def stroke_reach(stroke: Stroke) -> float:
    """The farthest a stroke reaches from the path, in units of the half width."""
    reach = 1.0
    if stroke.cap == "square":
        reach = _SQRT2
    if stroke.join == "miter":
        # A miter tip is at most about 1.4e8 half widths away (1 + dot >= 2**-53
        # in ``join``), so a larger or infinite limit reaches no farther; NaN
        # (never a miter) falls to 1.
        reach = max(reach, max(1.0, min(stroke.miter_limit, _MAX_MITER_REACH)))
    return reach


class _Sub:
    __slots__ = ("closed", "drawn", "pts", "smooth")

    def __init__(self, pt: Point) -> None:
        self.pts: list[Point] = [pt]
        self.smooth: list[bool] = [False]
        self.closed = False
        self.drawn = False


def _flatten(
    path: Path,
    tol: float,
    box: tuple[float, float, float, float] | None,
    tick: Tick | None,
) -> list[_Sub]:
    """The subpaths of ``path`` as polylines; vertices inside curves are marked smooth."""
    subs: list[_Sub] = []
    co = path.coords
    k = 0
    cur: _Sub | None = None
    start: Point = (0.0, 0.0)
    for i, v in enumerate(path.verbs):
        if tick is not None and not i & 1023:
            tick()
        if v == MOVE:
            start = (co[k], co[k + 1])
            k += 2
            cur = _Sub(start)
            subs.append(cur)
            continue
        if cur is None or cur.closed:
            cur = _Sub(start)
            subs.append(cur)
        pts, smooth = cur.pts, cur.smooth
        if v == CLOSE:
            cur.closed = True
            cur.drawn = True
            continue
        cur.drawn = True

        def add(_x0: float, _y0: float, x1: float, y1: float) -> None:
            if (x1, y1) != pts[-1]:  # noqa: B023
                pts.append((x1, y1))  # noqa: B023
                smooth.append(True)  # noqa: B023

        x0, y0 = pts[-1]
        before = len(pts)
        if v == LINE:
            add(x0, y0, co[k], co[k + 1])
            k += 2
        else:
            if v == QUAD:
                ctrl = [(x0, y0), (co[k], co[k + 1]), (co[k + 2], co[k + 3])]
                flatten_quad(
                    add, x0, y0, co[k], co[k + 1], co[k + 2], co[k + 3], tol, box
                )
                k += 4
            else:
                ctrl = [
                    (x0, y0),
                    (co[k], co[k + 1]),
                    (co[k + 2], co[k + 3]),
                    (co[k + 4], co[k + 5]),
                ]
                flatten_cubic(
                    add,
                    x0,
                    y0,
                    co[k],
                    co[k + 1],
                    co[k + 2],
                    co[k + 3],
                    co[k + 4],
                    co[k + 5],
                    tol,
                    box,
                )
                k += 6
            if len(pts) > before:
                # The corners at a curve's ends use its tangents, not the first and last chord.
                t_start, t_end = _tangents(ctrl)
                old = smooth[before - 1]
                if t_start:
                    smooth[before - 1] = (
                        old[0] if isinstance(old, tuple) else None,
                        t_start,
                    )
                smooth[-1] = (t_end, None) if t_end else False
        if len(pts) > before and smooth[-1] is True:
            smooth[-1] = False
    return subs


def _unit(x0: float, y0: float, x1: float, y1: float) -> Point | None:
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    return (dx / length, dy / length) if length > 0.0 else None


def _tangents(pts: list[tuple[float, float]]) -> tuple[Point | None, Point | None]:
    """The start and end tangent of a curve from its control points (``pts[0]`` to ``pts[-1]``)."""
    start = end = None
    for q in pts[1:]:
        start = _unit(pts[0][0], pts[0][1], q[0], q[1])
        if start:
            break
    for q in reversed(pts[:-1]):
        end = _unit(q[0], q[1], pts[-1][0], pts[-1][1])
        if end:
            break
    return start, end


def _clip_segment(
    a: Point, b: Point, box: tuple[float, float, float, float]
) -> tuple[float, float] | None:
    """The parameters of the part of the segment ``a``-``b`` inside ``box`` (Liang-Barsky)."""
    t0, t1 = 0.0, 1.0
    for p, q, lo, hi in ((a[0], b[0], box[0], box[2]), (a[1], b[1], box[1], box[3])):
        d = q - p
        if d == 0.0:
            if p < lo or p > hi:
                return None
            continue
        ta, tb = (lo - p) / d, (hi - p) / d
        if ta > tb:
            ta, tb = tb, ta
        t0, t1 = max(t0, ta), min(t1, tb)
        if t0 > t1:
            return None
    return t0, t1


class _Stroker:
    def __init__(
        self,
        eb: EdgeBuilder,
        a: float,
        b: float,
        c: float,
        d: float,
        ex: int,
        ey: int,
        stroke: Stroke,
        tol: float,
        box: tuple[float, float, float, float] | None,
        tick: Tick | None,
    ) -> None:
        self.eb = eb
        self.a, self.b, self.c, self.d = a, b, c, d
        self.ex, self.ey = ex, ey
        self.stroke = stroke
        self.hw = stroke.width / 2.0
        self.tol = tol
        self.box = box
        self.tick = tick
        self.count = 0

    # --- emitting -------------------------------------------------------
    def emit(self, poly: list[Point]) -> None:
        """Add one convex piece, given the same orientation as all others.

        Once the edge builder is full (``MAX_EDGES``) nothing more is added, so a
        hostile path stops costing work there instead of computing pieces that
        would be dropped one edge at a time.
        """
        n = len(poly)
        if n < 3 or self.eb.full:
            return
        area = 0.0
        px, py = poly[-1]
        for x, y in poly:
            area += px * y - x * py
            px, py = x, y
        if area == 0.0 or math.isnan(area):
            return
        if area < 0.0:
            poly = poly[::-1]
        a, b, c, d, ex, ey = self.a, self.b, self.c, self.d, self.ex, self.ey
        lim, floor, inv = COORD_LIMIT, math.floor, 1.0 / GRID
        dev = [
            (
                (floor(min(max(a * x + c * y, -lim), lim) * GRID + 0.5) + ex) * inv,
                (floor(min(max(b * x + d * y, -lim), lim) * GRID + 0.5) + ey) * inv,
            )
            for x, y in poly
        ]
        line = self.eb.line
        qx, qy = dev[-1]
        for x, y in dev:
            line(qx, qy, x, y)
            qx, qy = x, y

    def _arc(
        self, cx: float, cy: float, vx: float, vy: float, angle: float
    ) -> list[Point]:
        """Points on the circle round ``(cx, cy)`` from offset ``(vx, vy)`` turning by ``angle`` (signed), ends included."""
        hw = self.hw
        step = math.pi if self.tol >= hw else 2.0 * math.acos(1.0 - self.tol / hw)
        n = max(1, min(MAX_ARC_STEPS, math.ceil(abs(angle) / step)))
        da = angle / n
        cs, sn = math.cos(da), math.sin(da)
        out = [(cx + vx, cy + vy)]
        for _ in range(n):
            vx, vy = vx * cs - vy * sn, vx * sn + vy * cs
            out.append((cx + vx, cy + vy))
        return out

    # --- pieces ---------------------------------------------------------
    def dot(self, p: Point, d: Point) -> None:
        """A zero-length subpath, drawn by its caps; ``d`` says which way a square points."""
        cap, hw = self.stroke.cap, self.hw
        if cap == "round":
            arc = self._arc(p[0], p[1], hw, 0.0, 2.0 * math.pi)
            self.emit(arc[:-1])
        elif cap == "square":
            nx, ny = -d[1] * hw, d[0] * hw
            fx, fy = d[0] * hw, d[1] * hw
            x, y = p
            self.emit(
                [
                    (x - fx + nx, y - fy + ny),
                    (x + fx + nx, y + fy + ny),
                    (x + fx - nx, y + fy - ny),
                    (x - fx - nx, y - fy - ny),
                ]
            )

    def cap(self, p: Point, d: Point) -> None:
        """A cap at ``p``, where the line ends going in direction ``d``."""
        hw, cap = self.hw, self.stroke.cap
        x, y = p
        nx, ny = -d[1] * hw, d[0] * hw
        if cap == "square":
            fx, fy = d[0] * hw, d[1] * hw
            self.emit(
                [
                    (x + nx, y + ny),
                    (x + nx + fx, y + ny + fy),
                    (x - nx + fx, y - ny + fy),
                    (x - nx, y - ny),
                ]
            )
        elif cap == "round":
            self.emit(self._arc(x, y, nx, ny, -math.pi))

    def join(self, p: Point, c0: Point, c1: Point, smooth: bool | tuple) -> None:
        """The wedge at the corner ``p``; ``c0`` and ``c1`` are the chord directions in and out.

        At a real vertex that ends a curve, ``smooth`` is a tuple holding the curve's true tangents,
        which decide the shape of the join (a miter tip points along them); the chord
        offsets are added to the wedge so that it meets the pieces of the lines.
        """
        g0, g1 = c0, c1
        if isinstance(smooth, tuple):
            g0 = smooth[0] or c0
            g1 = smooth[1] or c1
        cross = g0[0] * g1[1] - g0[1] * g1[0]
        dot = g0[0] * g1[0] + g0[1] * g1[1]
        if cross == 0.0 and dot > 0.0 and g0 == c0 and g1 == c1:
            return
        hw = self.hw
        s = -hw if cross > 0.0 else hw
        x, y = p
        a = (x - g0[1] * s, y + g0[0] * s)
        b = (x - g1[1] * s, y + g1[0] * s)
        pre = [] if g0 == c0 else [(x - c0[1] * s, y + c0[0] * s)]
        post = [] if g1 == c1 else [(x - c1[1] * s, y + c1[0] * s)]
        kind = "round" if smooth is True else self.stroke.join
        if kind == "miter":
            limit = self.stroke.miter_limit
            if (
                limit >= 1.0
                and 1.0 + dot > 0.0
                and (1.0 + dot) * 0.5 * limit * limit >= 1.0
            ):
                k = 1.0 / (1.0 + dot)
                tip = (x + (a[0] - x + b[0] - x) * k, y + (a[1] - y + b[1] - y) * k)
                self.emit([p, *pre, a, tip, b, *post])
                return
            kind = "bevel"
        if kind == "bevel":
            self.emit([p, *pre, a, b, *post])
            return
        angle = math.atan2(abs(cross), dot)
        arc = self._arc(x, y, a[0] - x, a[1] - y, angle if cross > 0.0 else -angle)
        self.emit([p, *pre, *arc, *post])

    # --- polylines ------------------------------------------------------
    def polyline(
        self,
        pts: list[Point],
        smooth: list[bool],
        closed: bool,
        dot_dir: Point = (1.0, 0.0),
    ) -> None:
        """Stroke the polyline ``pts`` (no repeated points) with joins and caps."""
        n = len(pts)
        if n == 1:
            self.dot(pts[0], dot_dir)
            return
        hw, box, tick, eb = self.hw, self.box, self.tick, self.eb
        count = n if closed else n - 1
        dirs: list[Point | None] = []
        emit = self.emit
        for i in range(count):
            if not i & 255:
                if eb.full:
                    return
                if tick is not None:
                    tick()
            p, q = pts[i], pts[(i + 1) % n]
            dx, dy = q[0] - p[0], q[1] - p[1]
            length = math.hypot(dx, dy)
            if length == 0.0:
                dirs.append(None)
                continue
            d = (dx / length, dy / length)
            dirs.append(d)
            if box is not None and (
                max(p[0], q[0]) < box[0]
                or min(p[0], q[0]) > box[2]
                or max(p[1], q[1]) < box[1]
                or min(p[1], q[1]) > box[3]
            ):
                continue
            nx, ny = -d[1] * hw, d[0] * hw
            emit(
                [
                    (p[0] - nx, p[1] - ny),
                    (q[0] - nx, q[1] - ny),
                    (q[0] + nx, q[1] + ny),
                    (p[0] + nx, p[1] + ny),
                ]
            )
        join = self.join
        rng = range(n) if closed else range(1, n - 1)
        for i in rng:
            if not i & 255:
                if eb.full:
                    return
                if tick is not None:
                    tick()
            d0, d1 = dirs[i - 1], dirs[i % count]
            if d0 is None or d1 is None:
                continue
            p = pts[i]
            if box is not None and not (
                box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]
            ):
                continue
            join(p, d0, d1, smooth[i])
        if not closed:
            first, last = dirs[0], dirs[-1]
            s0, s1 = smooth[0], smooth[-1]
            if isinstance(s0, tuple) and s0[1]:
                first = s0[1]
            if isinstance(s1, tuple) and s1[0]:
                last = s1[0]
            if first is not None:
                self.cap(pts[0], (-first[0], -first[1]))
            if last is not None:
                self.cap(pts[-1], last)

    # --- dashes ---------------------------------------------------------
    def dashes(
        self, pts: list[Point], smooth: list[bool], closed: bool, dl: tuple[float, ...]
    ) -> bool:
        """Stroke the dashes of a polyline. ``False`` means too many dashes: stroke it solid instead."""
        seq = [*pts, pts[0]] if closed else pts
        sm = [*smooth, smooth[0]] if closed else smooth
        box = self.box
        period = math.fsum(dl)
        cum = [0.0]
        for v in dl:
            cum.append(cum[-1] + v)
        segs: list[tuple[Point, Point, float, float, float]] = []
        visible = 0.0
        for i in range(len(seq) - 1):
            p, q = seq[i], seq[i + 1]
            length = math.hypot(q[0] - p[0], q[1] - p[1])
            span = (0.0, 1.0) if box is None else _clip_segment(p, q, box)
            if span is None:
                span = (1.0, 0.0)
            else:
                visible += (span[1] - span[0]) * length
            segs.append((p, q, length, span[0], span[1]))
        if visible / period * (len(dl) / 2.0) > MAX_DASHES:
            return False

        offset = self.stroke.dash_offset
        phase = (offset % period) if math.isfinite(offset) else 0.0

        def locate(ph: float) -> tuple[int, float]:
            i = min(bisect_right(cum, ph) - 1, len(dl) - 1)
            # A zero-length element that ends at ``ph`` has not been drawn yet.
            while i > 0 and cum[i] == ph and dl[i - 1] == 0.0:
                i -= 1
            return i, max(cum[i + 1] - ph, 0.0)

        idx, remain = locate(phase)
        state = {"idx": idx, "remain": remain}
        out: list[tuple[list[Point], list[bool], Point | None]] = []
        cur: list | None = None  # [pts, smooth]
        first: list | None = None
        culled = False
        n_dl = len(dl)

        def finish() -> None:
            nonlocal cur
            if cur is not None:
                out.append((cur[0], cur[1], None))
                cur = None

        def skip(dist: float) -> None:
            nonlocal culled
            finish()
            culled = True
            ph = cum[state["idx"] + 1] - state["remain"]
            ph = (ph + dist) % period
            state["idx"], state["remain"] = locate(ph)

        for i, (p, q, length, t0, t1) in enumerate(segs):
            if length == 0.0:
                continue
            if t0 > t1:
                skip(length)
                continue
            if self.tick is not None and not i & 255:
                self.tick()
            d = ((q[0] - p[0]) / length, (q[1] - p[1]) / length)
            s, e = t0 * length, t1 * length
            if s > 0.0:
                skip(s)
            dist = s

            def at(dd: float) -> Point:
                return q if dd >= length else (p[0] + d[0] * dd, p[1] + d[1] * dd)  # noqa: B023

            guard = 0
            while dist < e:
                guard += 1
                if guard > 4 * MAX_DASHES + 8 * n_dl or len(out) > MAX_DASHES:
                    return True
                idx, remain = state["idx"], state["remain"]
                on = idx % 2 == 0
                if remain <= 0.0:
                    if on and dl[idx] == 0.0:
                        finish()
                        out.append(([at(dist)], [False], d))
                    state["idx"] = (idx + 1) % n_dl
                    state["remain"] = dl[state["idx"]]
                    continue
                step = min(remain, e - dist)
                end = e if step == e - dist else dist + step
                if on:
                    if cur is None:
                        cur = [[at(dist)], [False]]
                        if first is None and not culled and i == 0 and dist == 0.0:
                            first = cur
                    pt = at(end)
                    if pt != cur[0][-1]:
                        cur[0].append(pt)
                        cur[1].append(False)
                dist = end
                state["remain"] = remain - step
                if state["remain"] <= 0.0:
                    if on:
                        finish()
                    state["idx"] = (idx + 1) % n_dl
                    state["remain"] = dl[state["idx"]]
            if t1 < 1.0:
                skip(length - e)
            elif cur is not None and len(cur[0]) > 1:
                cur[1][-1] = sm[i + 1]
        if cur is not None:
            if (
                closed
                and first is not None
                and cur is not first
                and out
                and out[0][0] is first[0]
            ):
                head = out.pop(0)
                cur[0].extend(head[0][1:])
                cur[1][-1] = smooth[0]
                cur[1].extend(head[1][1:])
                finish()
            elif closed and first is not None and cur is first:
                cur[0].pop()
                cur[1].pop()
                out.append((cur[0], cur[1], "closed"))  # type: ignore[arg-type]
                cur = None
            else:
                finish()
        for k, (dpts, dsm, extra) in enumerate(out):
            if not k & 255:
                if self.eb.full:
                    return True
                if self.tick is not None:
                    self.tick()
            if extra == "closed":
                self.polyline(dpts, dsm, True)
            elif len(dpts) == 1:
                # Only a zero-length element of the pattern makes a dot; a dash
                # that a rounding error left with no length is nothing.
                if extra is not None:
                    self.polyline(dpts, dsm, False, extra)
            else:
                self.polyline(dpts, dsm, False)
        return True

    def run(self, subs: list[_Sub]) -> None:
        dl = self.stroke.dash_pattern()
        tick = self.tick
        for k, sub in enumerate(subs):
            if self.eb.full:
                return
            if tick is not None and not k & 255:
                tick()
            if not sub.drawn:
                continue
            pts, smooth = sub.pts, sub.smooth
            closed = sub.closed
            if closed and len(pts) > 1 and pts[-1] == pts[0]:
                pts.pop()
                last = smooth.pop()
                if isinstance(last, tuple) and last[0]:
                    first = smooth[0]
                    smooth[0] = (
                        last[0],
                        first[1] if isinstance(first, tuple) else None,
                    )
            if len(pts) == 1:
                self.dot(pts[0], (1.0, 0.0))
                continue
            if dl is not None and self.dashes(pts, smooth, closed, dl):
                continue
            self.polyline(pts, smooth, closed)


def stroke_edges(
    path: Path,
    a: float,
    b: float,
    c: float,
    d: float,
    ex: int,
    ey: int,
    eb: EdgeBuilder,
    stroke: Stroke,
    tol: float,
    user_box: tuple[float, float, float, float] | None,
    tick: Tick | None = None,
) -> None:
    """Add the edges of ``path`` stroked with ``stroke`` to ``eb``.

    ``(a, b, c, d, ex, ey)`` is the transform (translation in 1/256 pixels),
    ``tol`` the flattening tolerance in the path's own units and ``user_box``
    the part of path space that can reach the clip, already grown by the reach
    of the stroke (``None`` for no limit).
    """
    stroker = _Stroker(eb, a, b, c, d, ex, ey, stroke, tol, user_box, tick)
    stroker.run(_flatten(path, tol, user_box, tick))
