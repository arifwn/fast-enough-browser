"""The anti-aliased scanline filler (step 6d).

Method
------
The shape is flattened to line edges in device space, then every pixel row is
filled in one of two ways, both measuring coverage as the area of the pixel
that is inside the shape:

* **Exact bands.** A row is cut at the heights where an edge starts or ends
  inside it (up to six; a row with more is sampled whole, see below). In a band
  every active edge crosses the band completely, and if no two edges cross
  inside it the band is a stack of trapezoids. The
  edges are sorted by x, the fill rule decides at each edge whether the inside
  starts or ends there, and the area right of an edge in each pixel (the
  accumulation-buffer formula of font-rs, times the height of the band) is
  added with a plus sign where the inside starts and a minus sign where it
  ends. Because the sign follows the
  winding of the *sorted edges*, overlapping contours, opposite directions and
  ``evenodd`` are right inside a pixel too. Large shapes are almost entirely
  made of such rows, which is what makes them fast.
* **Sampled rows and bands.** A band in which edges cross, and a row with many
  vertices, are sampled at 16 sub-scanlines a row, at ``(k + 0.5) / 16``. On
  each the crossings are sorted and the winding rule applied exactly, and the
  covered stretches add their *exact* horizontal coverage (the same formula
  for a vertical edge), a sixteenth each. The vertical error is at most 1/32
  for a horizontal edge and less for other slopes; together with the
  flattening tolerance of 0.02 px the coverage of a pixel stays within 1/16
  of the exact area.

The "sum signed areas and clamp" trick is not used: it is wrong where contours
of opposite direction overlap and for ``evenodd``. Both methods above are
deterministic: device coordinates are rounded to a 1/256 pixel grid after the
transform, and everything after that is IEEE addition, multiplication,
division and square root, so every platform gives the same pixels.

Rows are encoded sparsely (:mod:`.mask`), so a large solid area costs a few
numbers per row. Edges live in ``array`` columns, so a path of a million
segments stays near 40 bytes per edge.
"""

from __future__ import annotations

import itertools
import math
from array import array
from collections.abc import Callable

from .mask import Mask, Run
from .path import CLOSE, LINE, MOVE, QUAD, Path

__all__ = ["MAX_EDGES", "MAX_WORK", "TOLERANCE", "fill_path"]

#: Flattening tolerance in device pixels.
TOLERANCE = 0.02
#: Edges kept per shape; more are dropped (the shape is drawn incomplete).
MAX_EDGES = 1_500_000
#: Work one shape may take, counted as edge-crossings evaluated (one per active
#: edge in a simple row, one per active edge and sub-scanline in others). A shape
#: that needs more is cut off at the row where this runs out, so that a hostile
#: path costs seconds, not hours, and the same on every machine.
MAX_WORK = 3_000_000
#: Segments one curve is flattened to, at most.
MAX_CURVE_SEGMENTS = 4096
#: Device coordinates are clamped to this many pixels from the origin.
COORD_LIMIT = float(1 << 30)
GRID = 256.0
_SUB = 16
_OFFS = tuple((k + 0.5) / _SUB for k in range(_SUB))
_WEIGHT = 1.0 / _SUB
_PIECE = 32
#: A row with more heights than this where an edge starts or ends is sampled whole.
_MAX_HEIGHTS = 6

Tick = Callable[[], object]


class EdgeBuilder:
    """Edges of line segments, clipped to ``[0, w] x [0, h]`` (the mask rectangle).

    Parts above, below, left and right of the rectangle are cut off; parts to
    the left and right become vertical edges on its sides, which keeps the
    winding of the rows inside it.
    """

    __slots__ = ("dr", "full", "h", "sl", "w", "xt", "yb", "yt")

    def __init__(self, w: int, h: int) -> None:
        self.w = float(w)
        self.h = float(h)
        self.yt = array("d")
        self.yb = array("d")
        self.xt = array("d")
        self.sl = array("d")
        self.dr = array("b")
        self.full = False

    def _add(self, y0: float, y1: float, x: float, slope: float, d: int) -> None:
        if len(self.yt) >= MAX_EDGES:
            self.full = True
            return
        self.yt.append(y0)
        self.yb.append(y1)
        self.xt.append(x)
        self.sl.append(slope)
        self.dr.append(d)

    def line(self, x0: float, y0: float, x1: float, y1: float) -> None:
        """Add the segment from ``(x0, y0)`` to ``(x1, y1)``."""
        if y0 == y1:
            return
        if y0 < y1:
            d = 1
        else:
            d = -1
            x0, y0, x1, y1 = x1, y1, x0, y0
        h = self.h
        if y1 <= 0.0 or y0 >= h:
            return
        slope = (x1 - x0) / (y1 - y0)
        if y0 < 0.0:
            x0 -= y0 * slope
            y0 = 0.0
        if y1 > h:
            x1 = x0 + (h - y0) * slope
            y1 = h
        w = self.w
        if x0 <= 0.0 and x1 <= 0.0:
            self._add(y0, y1, 0.0, 0.0, d)
        elif x0 >= w and x1 >= w:
            self._add(y0, y1, w, 0.0, d)
        elif 0.0 <= x0 <= w and 0.0 <= x1 <= w:
            self._add(y0, y1, x0, slope, d)
        else:
            ys = [y0]
            for bound in (0.0, w):
                if (x0 - bound) * (x1 - bound) < 0.0:
                    ys.append(y0 + (bound - x0) / slope)
            ys.append(y1)
            ys.sort()
            for ya, yb in itertools.pairwise(ys):
                if yb <= ya:
                    continue
                xa = x0 + (ya - y0) * slope
                xb = x0 + (yb - y0) * slope
                mid = 0.5 * (xa + xb)
                if mid <= 0.0:
                    self._add(ya, yb, 0.0, 0.0, d)
                elif mid >= w:
                    self._add(ya, yb, w, 0.0, d)
                else:
                    self._add(ya, yb, min(max(xa, 0.0), w), slope, d)


def curve_segments(m: float, factor: float, tol: float) -> int:
    """How many lines a curve whose second difference is at most ``m`` needs (``factor`` is 0.75 for a cubic, 0.25 for a quadratic)."""
    if not m > 0.0:
        return 1
    n = math.sqrt(factor * m / tol)
    return 1 if n <= 1.0 else min(MAX_CURVE_SEGMENTS, math.ceil(n))


def _outside(
    box: tuple[float, float, float, float], xs: tuple[float, ...], ys: tuple[float, ...]
) -> bool:
    bx0, by0, bx1, by1 = box
    return max(xs) <= bx0 or min(xs) >= bx1 or max(ys) <= by0 or min(ys) >= by1


def flatten_cubic(
    line: Callable[[float, float, float, float], object],
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    x3: float,
    y3: float,
    tol: float,
    box: tuple[float, float, float, float] | None,
) -> None:
    """Emit lines for a cubic from ``p0`` to ``p3``.

    The number of lines comes from a formula on the second differences of the
    control points (no recursion). A curve of more than 32 lines is cut into
    pieces first, and a piece whose control hull lies outside ``box`` becomes
    one chord: it cannot show, and its winding is the same.
    """
    m = max(
        math.hypot(x0 - 2 * x1 + x2, y0 - 2 * y1 + y2),
        math.hypot(x1 - 2 * x2 + x3, y1 - 2 * y2 + y3),
    )
    n = curve_segments(m, 0.75, tol)
    if n == 1:
        line(x0, y0, x3, y3)
        return
    cx, cy = x0, y0
    pieces = 1 if box is None or n <= _PIECE else -(-n // _PIECE)
    per = -(-n // pieces)
    for j in range(pieces):
        ta, tb = j / pieces, (j + 1) / pieces
        if pieces > 1:
            # Hermite control points of the piece, to test it against the box.
            ma, mb = 1.0 - ta, 1.0 - tb
            pax, pay = _cubic_at(x0, y0, x1, y1, x2, y2, x3, y3, ta)
            pbx, pby = _cubic_at(x0, y0, x1, y1, x2, y2, x3, y3, tb)
            dax, day = _cubic_d(x0, y0, x1, y1, x2, y2, x3, y3, ta)
            dbx, dby = _cubic_d(x0, y0, x1, y1, x2, y2, x3, y3, tb)
            k = (tb - ta) / 3.0
            hx = (pax, pax + k * dax, pbx - k * dbx, pbx)
            hy = (pay, pay + k * day, pby - k * dby, pby)
            del ma, mb
            if _outside(box, hx, hy):  # type: ignore[arg-type]
                ex, ey = (x3, y3) if j == pieces - 1 else (pbx, pby)
                line(cx, cy, ex, ey)
                cx, cy = ex, ey
                continue
        for i in range(1, per + 1):
            if j == pieces - 1 and i == per:
                px, py = x3, y3
            else:
                px, py = _cubic_at(
                    x0, y0, x1, y1, x2, y2, x3, y3, ta + (tb - ta) * i / per
                )
            line(cx, cy, px, py)
            cx, cy = px, py


def _cubic_at(x0, y0, x1, y1, x2, y2, x3, y3, t):
    mt = 1.0 - t
    a, b, c, d = mt * mt * mt, 3.0 * mt * mt * t, 3.0 * mt * t * t, t * t * t
    return (a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3)


def _cubic_d(x0, y0, x1, y1, x2, y2, x3, y3, t):
    mt = 1.0 - t
    a, b, c = 3.0 * mt * mt, 6.0 * mt * t, 3.0 * t * t
    return (
        a * (x1 - x0) + b * (x2 - x1) + c * (x3 - x2),
        a * (y1 - y0) + b * (y2 - y1) + c * (y3 - y2),
    )


def flatten_quad(
    line: Callable[[float, float, float, float], object],
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    tol: float,
    box: tuple[float, float, float, float] | None,
) -> None:
    """Emit lines for a quadratic from ``p0`` to ``p2`` (see :func:`flatten_cubic`)."""
    m = math.hypot(x0 - 2 * x1 + x2, y0 - 2 * y1 + y2)
    n = curve_segments(m, 0.25, tol)
    if n == 1:
        line(x0, y0, x2, y2)
        return
    if n > _PIECE and box is not None:
        flatten_cubic(
            line,
            x0,
            y0,
            x0 + (x1 - x0) * 2 / 3,
            y0 + (y1 - y0) * 2 / 3,
            x2 + (x1 - x2) * 2 / 3,
            y2 + (y1 - y2) * 2 / 3,
            x2,
            y2,
            tol,
            box,
        )
        return
    cx, cy = x0, y0
    for i in range(1, n):
        t = i / n
        mt = 1.0 - t
        a, b, c = mt * mt, 2.0 * mt * t, t * t
        px, py = a * x0 + b * x1 + c * x2, a * y0 + b * y1 + c * y2
        line(cx, cy, px, py)
        cx, cy = px, py
    line(cx, cy, x2, y2)


def to_device(
    path: Path, a: float, b: float, c: float, d: float, ex: int, ey: int
) -> tuple[list[float], list[float]]:
    """The path's points in device pixels, rounded to the 1/256 grid.

    ``ex`` and ``ey`` are the translation in 1/256 pixels (an integer, so the
    sum is exact). A coordinate is clamped to :data:`COORD_LIMIT` pixels.
    """
    co = path.coords
    xs, ys = co[0::2], co[1::2]
    lim = COORD_LIMIT
    floor = math.floor
    inv = 1.0 / GRID
    X = [
        (floor(min(max(a * x + c * y, -lim), lim) * GRID + 0.5) + ex) * inv
        for x, y in zip(xs, ys, strict=True)
    ]
    Y = [
        (floor(min(max(b * x + d * y, -lim), lim) * GRID + 0.5) + ey) * inv
        for x, y in zip(xs, ys, strict=True)
    ]
    return X, Y


def walk_edges(
    path: Path,
    X: list[float],
    Y: list[float],
    eb: EdgeBuilder,
    tol: float,
    tick: Tick | None,
) -> None:
    """Feed every segment of ``path`` (already in device points ``X``, ``Y``) to ``eb``, closing open subpaths."""
    line = eb.line
    box = (0.0, 0.0, eb.w, eb.h)
    k = 0
    cx = cy = sx = sy = 0.0
    for i, v in enumerate(path.verbs):
        if tick is not None and not i & 1023:
            tick()
        if v == LINE:
            nx, ny = X[k], Y[k]
            k += 1
            line(cx, cy, nx, ny)
            cx, cy = nx, ny
        elif v == MOVE:
            line(cx, cy, sx, sy)
            cx, cy = sx, sy = X[k], Y[k]
            k += 1
        elif v == CLOSE:
            line(cx, cy, sx, sy)
            cx, cy = sx, sy
        elif v == QUAD:
            nx, ny = X[k + 1], Y[k + 1]
            flatten_quad(line, cx, cy, X[k], Y[k], nx, ny, tol, box)
            k += 2
            cx, cy = nx, ny
        else:
            nx, ny = X[k + 2], Y[k + 2]
            flatten_cubic(
                line, cx, cy, X[k], Y[k], X[k + 1], Y[k + 1], nx, ny, tol, box
            )
            k += 3
            cx, cy = nx, ny
        if eb.full:
            return
    line(cx, cy, sx, sy)


def _acc_edge(acc: dict[int, float], xa: float, xb: float, s: float) -> None:
    """Add the area right of an edge that crosses a whole row from ``xa`` to ``xb``, with sign ``s``."""
    if xa > xb:
        xa, xb = xb, xa
    x0i = int(xa)
    x1i = int(xb)
    if x1i < xb:
        x1i += 1
    get = acc.get
    if x1i <= x0i + 1:
        xmf = 0.5 * (xa + xb) - x0i
        acc[x0i] = get(x0i, 0.0) + s - s * xmf
        if xmf:
            acc[x0i + 1] = get(x0i + 1, 0.0) + s * xmf
        return
    sdx = 1.0 / (xb - xa)
    x0f = xa - x0i
    a0 = 0.5 * sdx * (1.0 - x0f) * (1.0 - x0f)
    x1f = xb - x1i + 1.0
    am = 0.5 * sdx * x1f * x1f
    acc[x0i] = get(x0i, 0.0) + s * a0
    if x1i == x0i + 2:
        acc[x0i + 1] = get(x0i + 1, 0.0) + s * (1.0 - a0 - am)
    else:
        a1 = sdx * (1.5 - x0f)
        acc[x0i + 1] = get(x0i + 1, 0.0) + s * (a1 - a0)
        step = s * sdx
        for xi in range(x0i + 2, x1i - 1):
            acc[xi] = get(xi, 0.0) + step
        a2 = a1 + (x1i - x0i - 3) * sdx
        acc[x1i - 1] = get(x1i - 1, 0.0) + s * (1.0 - a2 - am)
    acc[x1i] = get(x1i, 0.0) + s * am


def _band_exact(
    band: list[tuple],
    ya: float,
    yb: float,
    acc: dict[int, float],
    evenodd: bool,
    wf: float,
) -> bool:
    """Fill a band that every edge in ``band`` crosses completely, if no two cross inside it.

    Returns ``False`` (and adds nothing) if some pair crosses.
    """
    xs = []
    for yt, _yb, x0, s, d in band:
        xa = x0 + (ya - yt) * s
        xb = x0 + (yb - yt) * s
        xs.append((xa + xb, xa, xb, d))
    xs.sort()
    pa = pb = -math.inf
    for _m, xa, xb, _d in xs:
        if xa < pa or xb < pb:
            return False
        pa, pb = xa, xb
    h = yb - ya
    w = 0
    inside = False
    for _m, xa, xb, d in xs:
        if evenodd:
            now = not inside
        else:
            w += d
            now = w != 0
        if now != inside:
            _acc_edge(
                acc, min(max(xa, 0.0), wf), min(max(xb, 0.0), wf), h if now else -h
            )
            inside = now
    return True


def _band_samples(
    band: list[tuple],
    ya: float,
    yb: float,
    acc: dict[int, float],
    evenodd: bool,
    wf: float,
) -> int:
    """Fill a band in which edges cross by sampling it (about 16 samples a row, at least one)."""
    h = yb - ya
    n = max(1, math.ceil(h * _SUB - 1e-9))
    weight = h / n
    get = acc.get
    for j in range(n):
        y = ya + (j + 0.5) * weight
        xs = [(x0 + (y - yt) * s, d) for yt, _yb, x0, s, d in band]
        xs.sort()
        w = 0
        inside = False
        for x, d in xs:
            if evenodd:
                now = not inside
            else:
                w += d
                now = w != 0
            if now == inside:
                continue
            inside = now
            x = min(max(x, 0.0), wf)
            i = int(x)
            f = x - i
            v = weight if now else -weight
            acc[i] = get(i, 0.0) + v - v * f
            if f:
                acc[i + 1] = get(i + 1, 0.0) + v * f
    return n * len(band)


def _row(
    active: list[tuple], row_top: float, acc: dict[int, float], evenodd: bool, wf: float
) -> int:
    """Fill one row; returns the work done.

    The row is cut at the heights where an edge starts or ends inside it. In each
    band the edges all cross the band, and if none of them cross each other the
    band is computed exactly; a band with crossing edges is sampled. A row with
    many such heights is sampled as a whole (:func:`_sub_row`), which keeps the
    cost of a dense path linear.
    """
    row_bot = row_top + 1.0
    heights: set[float] = set()
    for e in active:
        if e[0] > row_top:
            heights.add(e[0])
        if e[1] < row_bot:
            heights.add(e[1])
        if len(heights) > _MAX_HEIGHTS:
            return _sub_row(active, row_top, acc, evenodd, wf)
    bounds = [row_top, *sorted(heights), row_bot]
    work = 0
    for ya, yb in itertools.pairwise(bounds):
        if not yb > ya:
            continue
        band = [e for e in active if e[0] <= ya and e[1] >= yb]
        if not band:
            continue
        work += len(band)
        if not _band_exact(band, ya, yb, acc, evenodd, wf):
            work += _band_samples(band, ya, yb, acc, evenodd, wf)
    return work


def _sub_row(
    active: list[tuple], row_top: float, acc: dict[int, float], evenodd: bool, wf: float
) -> int:
    """Fill a row with 16 sub-scanlines of exact horizontal coverage; returns the work done."""
    full: list[tuple[float, float, int]] = []
    buckets: list[list[tuple[float, int]]] = [[] for _ in range(_SUB)]
    ceil = math.ceil
    work = 0
    for yt, yb, x0, s, d in active:
        xr = x0 + (row_top - yt) * s
        klo = ceil((yt - row_top) * _SUB - 0.5)
        khi = ceil((yb - row_top) * _SUB - 0.5)
        if klo <= 0 and khi >= _SUB:
            full.append((xr, s, d))
        elif klo < khi:
            for k in range(max(klo, 0), min(khi, _SUB)):
                buckets[k].append((xr + s * _OFFS[k], d))
                work += 1
    work += _SUB * len(full)
    get = acc.get
    for k in range(_SUB):
        off = _OFFS[k]
        xs = buckets[k]
        if full:
            xs += [(xr + s * off, d) for xr, s, d in full]
        if not xs:
            continue
        xs.sort()
        w = 0
        inside = False
        for x, d in xs:
            if evenodd:
                now = not inside
            else:
                w += d
                now = w != 0
            if now == inside:
                continue
            inside = now
            if x < 0.0:
                x = 0.0
            elif x > wf:
                x = wf
            i = int(x)
            f = x - i
            if now:
                acc[i] = get(i, 0.0) + _WEIGHT - _WEIGHT * f
                if f:
                    acc[i + 1] = get(i + 1, 0.0) + _WEIGHT * f
            else:
                acc[i] = get(i, 0.0) - _WEIGHT + _WEIGHT * f
                if f:
                    acc[i + 1] = get(i + 1, 0.0) - _WEIGHT * f
    return work


def _encode(acc: dict[int, float], w: int) -> tuple[Run, ...] | None:
    runs: list[Run] = []
    buf = bytearray()
    buf_x = 0
    cs = 0.0
    keys = sorted(acc)
    count = len(keys)
    for idx, j in enumerate(keys):
        cs += acc[j]
        if j >= w:
            break
        nxt = keys[idx + 1] if idx + 1 < count else w
        nxt = min(nxt, w)
        c = int(cs * 255.0 + 0.5)
        if c <= 0:
            c = 0
        elif c > 255:
            c = 255
        n = nxt - j
        if c == 0:
            if buf:
                runs.append((buf_x, len(buf), bytes(buf)))
                buf = bytearray()
            continue
        if n >= 8:
            if buf:
                runs.append((buf_x, len(buf), bytes(buf)))
                buf = bytearray()
            runs.append((j, n, c))
        else:
            if buf and buf_x + len(buf) != j:
                runs.append((buf_x, len(buf), bytes(buf)))
                buf = bytearray()
            if not buf:
                buf_x = j
            buf += bytes((c,)) * n
    if buf:
        runs.append((buf_x, len(buf), bytes(buf)))
    return tuple(runs) if runs else None


def fill_edges(
    eb: EdgeBuilder,
    x: int,
    y: int,
    width: int,
    height: int,
    evenodd: bool,
    tick: Tick | None,
) -> Mask | None:
    """The coverage mask of the edges in ``eb``, placed at ``(x, y)``; ``None`` if nothing is covered."""
    yt, yb, xt, sl, dr = eb.yt, eb.yb, eb.xt, eb.sl, eb.dr
    n = len(yt)
    if n == 0:
        return None
    order = sorted(range(n), key=yt.__getitem__)
    active: list[tuple] = []
    ptr = 0
    rows: list[tuple[Run, ...] | None] = []
    wf = float(width)
    work = 0
    for row in range(height):
        if work > MAX_WORK:
            rows.extend([None] * (height - row))
            break
        if tick is not None:
            tick()
        row_top = float(row)
        row_bot = row_top + 1.0
        while ptr < n:
            i = order[ptr]
            if yt[i] >= row_bot:
                break
            active.append((yt[i], yb[i], xt[i], sl[i], dr[i]))
            ptr += 1
        if active:
            active = [e for e in active if e[1] > row_top]
        if not active:
            rows.append(None)
            continue
        acc: dict[int, float] = {}
        work += _row(active, row_top, acc, evenodd, wf)
        rows.append(_encode(acc, width))
    first = 0
    while first < height and rows[first] is None:
        first += 1
    if first == height:
        return None
    last = height
    while rows[last - 1] is None:
        last -= 1
    kept = rows[first:last]
    left = min(r[0][0] for r in kept if r)
    right = max(r[-1][0] + r[-1][1] for r in kept if r)
    if left or right != width:
        kept = [
            tuple((rx - left, n, c) for rx, n, c in r) if r and left else r
            for r in kept
        ]
    return Mask(x + left, y + first, right - left, last - first, kept)


def fill_path(
    path: Path,
    a: float,
    b: float,
    c: float,
    d: float,
    ex: int,
    ey: int,
    region: tuple[int, int, int, int],
    evenodd: bool,
    tick: Tick | None = None,
    tol: float = TOLERANCE,
) -> Mask | None:
    """Fill ``path`` into the pixel rectangle ``region`` (``x0, y0, x1, y1``).

    ``(a, b, c, d)`` is the linear part and ``(ex, ey)`` the translation in
    1/256 pixels. The path must be finite, which the caller checks.
    """
    x0, y0, x1, y1 = region
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return None
    X, Y = to_device(path, a, b, c, d, ex - x0 * 256, ey - y0 * 256)
    eb = EdgeBuilder(w, h)
    walk_edges(path, X, Y, eb, tol, tick)
    return fill_edges(eb, x0, y0, w, h, evenodd, tick)
