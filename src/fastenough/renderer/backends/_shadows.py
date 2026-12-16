"""Blurred coverage for ``box-shadow`` and ``text-shadow`` (6d-2b).

What Google Chrome 158.0.8127.107 draws, measured from headless screenshots:

- A blur of radius ``b`` is a Gaussian with a standard deviation of ``b / 2``,
  but never more than 128px (a radius of 1000px and one of 1e9px look the
  same). Chrome's small blurs are a level or two wider than the exact one.
- A spread grows the corner radius ``r`` of an outer shadow by
  ``spread * (1 + (r / spread - 1) ** 3)`` where ``r`` is smaller than the
  spread, and by the spread otherwise (CSS Backgrounds 3 §6.1); square
  corners stay square. The hole of an inset shadow has radius ``r - spread``.
- An outer shadow is not drawn inside the border box.
- ``text-shadow`` covers glyphs, underlines, overlines, line-throughs and the
  ellipsis of ``text-overflow``, each just below what casts it, and is painted
  for transparent text too.

The blur is separable. A row of coverage is one big integer with a lane per
pixel, so that a horizontal pass is one multiplication and a vertical pass a
sum, both done in C. Wide blurs are computed at a reduced size and scaled up.
A box is shrunk to its corners first: the straight stretches of its edges are
all alike, so one column (and row) stands for each.
"""

from __future__ import annotations

import itertools
import math
from bisect import bisect_right
from collections.abc import Callable, Sequence
from operator import add

__all__ = [
    "MAX_SIGMA",
    "blur_coverage",
    "blur_rows",
    "box_coverage",
    "radius_after_spread",
]

MAX_SIGMA = 128.0
#: A blur wider than this is computed at a reduced size.
_FULL_SIGMA = 8.0
_LANE = 6  # bytes


def radius_after_spread(radius: float, spread: float) -> float:
    """A corner radius of the shape grown by ``spread`` (negative shrinks)."""
    if radius <= 0.0:
        return 0.0
    if spread > radius:
        ratio = radius / spread
        return radius + spread * (1.0 + (ratio - 1.0) ** 3)
    return max(0.0, radius + spread)


def _kernel(sigma: float) -> list[int]:
    """Weights of the pixels ``-R`` to ``R``, adding up to 65536."""
    reach = max(1, math.ceil(3.0 * sigma))
    scale = 1.0 / (sigma * math.sqrt(2.0))
    cdf = [math.erf((k - 0.5) * scale) for k in range(-reach, reach + 2)]
    total = cdf[-1] - cdf[0]
    weights = [int((b - a) / total * 65536.0 + 0.5) for a, b in itertools.pairwise(cdf)]
    weights[reach] += 65536 - sum(weights)
    return weights


def blur_rows(
    rows: Sequence[bytes],
    sigma: float,
    tick: Callable[[], object] | None = None,
) -> list[bytes]:
    """Coverage ``rows`` (all one width) blurred; outside them is uncovered."""
    if sigma <= 0.0 or not rows or not rows[0]:
        return list(rows)
    weights = _kernel(sigma)
    reach = len(weights) // 2
    width, height = len(rows[0]), len(rows)
    size = _LANE * width
    mask = (1 << (8 * size)) - 1
    kernel = 0
    for k, w in enumerate(weights):
        kernel |= w << (8 * _LANE * k)
    lanes = bytearray(size)
    seen: dict[bytes, int] = {}
    across: list[int] = []
    for row in rows:
        value = seen.get(row)
        if value is None:
            if tick is not None:
                tick()
            lanes[0::_LANE] = row
            product = int.from_bytes(lanes, "little") * kernel
            value = seen[row] = (product >> (8 * _LANE * reach)) & mask
        across.append(value)
    half = 0
    for i in range(width):
        half |= 1 << (8 * _LANE * i + 31)
    out: list[bytes] = []
    previous: tuple[list[int], bytes] | None = None
    for y in range(height):
        lo, hi = max(0, y - reach), min(height, y + reach + 1)
        window = across[lo:hi]
        # The same rows under the same weights give the same row.
        full = hi - lo == len(weights)
        if full and previous is not None and window == previous[0]:
            out.append(previous[1])
            continue
        if tick is not None:
            tick()
        total = half
        offset = lo - y + reach
        for i, value in enumerate(window):
            if value:
                total += value * weights[offset + i]
        result = total.to_bytes(size + _LANE, "little")[4:size:_LANE]
        out.append(result)
        previous = (window, result) if full else None
    return out


class _Axis:
    """The coordinates of one axis that a blurred box has to be computed at.

    ``lo`` to ``hi`` is the window wanted, ``edges`` the stretches that are
    not uniform along the axis (the two ends of the box, corners included).
    """

    __slots__ = ("intervals", "size", "starts")

    def __init__(
        self, lo: int, hi: int, edges: Sequence[tuple[int, int]], reach: int
    ) -> None:
        low, high = lo - reach, hi + reach
        wanted = [(low, lo + reach + 1), (hi - reach - 1, high)]
        wanted += [(a - 2 * reach - 1, b + 2 * reach + 1) for a, b in edges]
        merged: list[list[int]] = []
        for a, b in sorted((max(a, low), min(b, high)) for a, b in wanted):
            if b <= a:
                continue
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        self.intervals = merged
        self.starts: list[int] = []
        size = 0
        for a, b in merged:
            self.starts.append(size)
            size += b - a
        self.size = size

    def compress(self, value: int) -> int:
        """Where a coordinate lands once the gaps are taken out."""
        first = self.intervals[0][0]
        if value < first:
            return value - first
        total = 0
        for a, b in self.intervals:
            total += max(0, min(value, b) - a)
        return total + max(0, value - self.intervals[-1][1])

    def index(self, value: int, reach: int) -> int:
        """The computed position that has the value of ``value``."""
        i = max(0, bisect_right(self.intervals, [value, math.inf]) - 1)
        a, b = self.intervals[i]
        if i + 1 < len(self.intervals) and value >= b - reach:
            value = b - reach - 1
        return self.starts[i] + max(0, min(value, b - 1) - a)


#: ``shape(x0, y0, x1, y1, radii, width, height)``: rows of coverage of the
#: rounded rectangle on a canvas of that size.
Shape = Callable[..., "list[bytes]"]


def box_coverage(
    window: tuple[int, int, int, int],
    rect: tuple[int, int, int, int],
    radii: Sequence[tuple[float, float]] | None,
    sigma: float,
    shape: Shape,
    tick: Callable[[], object] | None = None,
) -> list[bytes]:
    """The coverage over ``window`` of the rounded ``rect`` blurred by ``sigma``."""
    wx0, wy0, wx1, wy1 = window
    width, height = wx1 - wx0, wy1 - wy0
    if width <= 0 or height <= 0:
        return []
    x0, y0, x1, y1 = rect
    if x1 <= x0 or y1 <= y0:
        return [bytes(width)] * height
    sigma = min(sigma, MAX_SIGMA)
    reach = max(1, math.ceil(3.0 * sigma)) if sigma > 0.0 else 0
    if radii is None:
        corners = ((0.0, 0.0),) * 4
    else:
        corners = tuple(radii)
    tl, tr, br, bl = corners
    left = math.ceil(max(tl[0], bl[0]))
    right = math.ceil(max(tr[0], br[0]))
    top = math.ceil(max(tl[1], tr[1]))
    bottom = math.ceil(max(bl[1], br[1]))
    xa = _Axis(wx0, wx1, ((x0, x0 + left), (x1 - right, x1)), reach)
    ya = _Axis(wy0, wy1, ((y0, y0 + top), (y1 - bottom, y1)), reach)
    cx0, cx1 = xa.compress(x0), xa.compress(x1)
    cy0, cy1 = ya.compress(y0), ya.compress(y1)
    columns = [xa.index(x, reach) for x in range(wx0, wx1)]
    lines = [ya.index(y, reach) for y in range(wy0, wy1)]
    k = max(1, math.ceil(sigma / _FULL_SIGMA))
    if k == 1:
        rows = shape(cx0, cy0, cx1, cy1, radii, xa.size, ya.size)
        rows = blur_rows(rows, sigma, tick)
        done: dict[int, bytes] = {}
        result = []
        for j in lines:
            line = done.get(j)
            if line is None:
                row = rows[j]
                line = done[j] = bytes([row[i] for i in columns])
            result.append(line)
        return result
    small = None
    if radii is not None:
        small = tuple((h / k, v / k) for h, v in radii)
    cw, ch = xa.size // k + 2, ya.size // k + 2
    coarse = shape(cx0 / k, cy0 / k, cx1 / k, cy1 / k, small, cw, ch)
    coarse = blur_rows(coarse, sigma / k, tick)
    return _upsample(coarse, k, columns, lines, tick)


def _upsample(
    coarse: list[bytes],
    k: int,
    columns: Sequence[int],
    lines: Sequence[int],
    tick: Callable[[], object] | None,
) -> list[bytes]:
    """Bilinear samples, at the full size positions, of rows ``k`` times smaller."""
    cw, ch = len(coarse[0]), len(coarse)

    def at(position: int, limit: int) -> tuple[int, int]:
        # The coarse pixel before the centre of ``position``, and the weight
        # of the one after it in 256ths.
        u = (position + 0.5) / k - 0.5
        i = max(0, min(limit - 2, math.floor(u)))
        return i, max(0, min(256, int((u - i) * 256.0 + 0.5)))

    across = [at(i, cw) for i in columns]
    done: dict[int, bytes] = {}
    result = []
    for j in lines:
        line = done.get(j)
        if line is None:
            if tick is not None:
                tick()
            i, f = at(j, ch)
            mixed = [
                a * (256 - f) + b * f
                for a, b in zip(coarse[i], coarse[i + 1], strict=True)
            ]
            line = done[j] = bytes(
                [
                    (mixed[i] * (256 - g) + mixed[i + 1] * g + 32768) >> 16
                    for i, g in across
                ]
            )
        result.append(line)
    return result


def blur_coverage(
    rows: list[bytes],
    sigma: float,
    tick: Callable[[], object] | None = None,
) -> list[bytes]:
    """:func:`blur_rows` for any ``sigma``: a wide blur works on averaged blocks."""
    k = max(1, math.ceil(sigma / _FULL_SIGMA))
    if k == 1 or not rows or not rows[0]:
        return blur_rows(rows, sigma, tick)
    width, height = len(rows[0]), len(rows)
    cw, ch = width // k + 2, height // k + 2
    area = k * k
    coarse = []
    narrow: dict[bytes, list[int]] = {}
    for j in range(ch):
        if tick is not None:
            tick()
        sums = [0] * cw
        for row in rows[j * k : (j + 1) * k]:
            part = narrow.get(row)
            if part is None:
                part = narrow[row] = [sum(row[i * k : (i + 1) * k]) for i in range(cw)]
            sums = list(map(add, sums, part))
        coarse.append(bytes([(v + area // 2) // area for v in sums]))
    coarse = blur_rows(coarse, sigma / k, tick)
    return _upsample(coarse, k, range(width), range(height), tick)
