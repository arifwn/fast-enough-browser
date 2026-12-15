"""The path rasterizer protocol and the built-in one (step 6d, ADR 0022).

A :class:`PathRasterizer` turns a path into a coverage :class:`Mask` and knows
nothing of display lists, colours or buffers. ``RasterBackend`` takes one
(``path_rasterizer=``) so that a user can replace this pure Python part by a
native library under the rule of ADR 0019: the replacement is called as it is,
its answer is checked (:func:`check_mask`) and its failure is never covered by
falling back to the built-in.

Mask cache of the built-in
--------------------------
A mask is cached by path, the four numbers of the linear part of the
transform, the position of the shape *within* a pixel, and the fill rule or
stroke. Where the shape is on the page does not matter: the whole-pixel part
of the translation is taken off before the lookup and put back on the result,
so one icon placed fifty times is computed once.

The fractional part of the translation is rounded to ``subpixel`` steps per
pixel (default 256, the grid the filler rounds every coordinate to anyway), and
the shape is rasterized *at the rounded position*, whether or not the cache
holds it. So the cache never moves a shape: the pixels do not depend on what
was drawn before, and the same drawing gives the same pixels with the cache off
(``cache_bytes=0``). Text drawn later may pass ``subpixel=4`` to trade a shift
of at most 1/8 pixel for many more hits. Masks of shapes over 65,536 pixels
(256 x 256) or over an eighth of the cache are not stored, and the cache holds
``cache_bytes`` in total (least recently used first out).
"""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Protocol, runtime_checkable

from .fill import TOLERANCE, EdgeBuilder, fill_edges, fill_path
from .mask import Mask
from .path import Path
from .stroke import Stroke, stroke_edges, stroke_reach
from .transform import Transform

__all__ = [
    "BuiltinPathRasterizer",
    "PathRasterizer",
    "PathRasterizerError",
    "check_mask",
]

_CACHE_PIXELS = 65_536
Clip = tuple[int, int, int, int]
Tick = Callable[[], object]


class PathRasterizerError(ValueError):
    """A path rasterizer returned something that is not a mask for the clip it was given."""


@runtime_checkable
class PathRasterizer(Protocol):
    """Fills and strokes paths into coverage masks.

    ``clip`` is ``(x0, y0, x1, y1)`` in device pixels, ``transform`` maps path
    coordinates to device pixels, and the result is ``None`` (nothing is
    covered) or a :class:`Mask` that lies inside ``clip``. ``fill_rule`` is
    ``"nonzero"`` or ``"evenodd"``; open subpaths are closed. A stroke is
    computed in path space, then transformed (SVG 2). A rasterizer need not
    report progress; if it has the attribute ``reports_progress`` set to true
    its two methods also accept a ``tick`` keyword, a callable to call now and
    then, which may raise to cancel.
    """

    def fill(
        self, path: Path, transform: Transform, fill_rule: str, clip: Clip
    ) -> Mask | None: ...

    def stroke(
        self, path: Path, transform: Transform, stroke: Stroke, clip: Clip
    ) -> Mask | None: ...


def check_mask(mask: object, clip: Clip) -> Mask | None:
    """``mask`` if it is ``None`` or a well formed :class:`Mask` inside ``clip``; else raise :class:`PathRasterizerError`."""
    if mask is None:
        return None
    if not isinstance(mask, Mask):
        raise PathRasterizerError(
            f"a path rasterizer must return a Mask or None, got {type(mask).__name__}"
        )
    for name in ("x", "y", "width", "height"):
        if type(getattr(mask, name)) is not int:
            raise PathRasterizerError(
                f"mask.{name} must be an int, got {getattr(mask, name)!r}"
            )
    x, y, w, h = mask.x, mask.y, mask.width, mask.height
    if w < 0 or h < 0:
        raise PathRasterizerError(f"mask has a negative size {w}x{h}")
    if len(mask.rows) != h:
        raise PathRasterizerError(
            f"mask is {h} rows high but has {len(mask.rows)} rows"
        )
    if (
        w
        and h
        and not (
            clip[0] <= x and clip[1] <= y and x + w <= clip[2] and y + h <= clip[3]
        )
    ):
        raise PathRasterizerError(
            f"mask {w}x{h} at ({x}, {y}) is outside the clip {clip}"
        )
    for ry, row in enumerate(mask.rows):
        if row is None:
            continue
        at = 0
        for run in row:
            try:
                rx, n, cov = run
            except (TypeError, ValueError):
                raise PathRasterizerError(f"row {ry} has a bad run {run!r}") from None
            if (
                type(rx) is not int
                or type(n) is not int
                or rx < at
                or n <= 0
                or rx + n > w
            ):
                raise PathRasterizerError(
                    f"row {ry} has a run {(rx, n)} that is out of order or outside the mask"
                )
            if type(cov) is int:
                if not 0 <= cov <= 255:
                    raise PathRasterizerError(
                        f"row {ry} has coverage {cov}, not in 0..255"
                    )
            elif type(cov) is bytes:
                if len(cov) != n:
                    raise PathRasterizerError(
                        f"row {ry} has a run of {n} pixels with {len(cov)} coverage bytes"
                    )
            else:
                raise PathRasterizerError(
                    f"row {ry} has a run with coverage of type {type(cov).__name__}"
                )
            at = rx + n
    return mask


class BuiltinPathRasterizer:
    """The pure Python rasterizer: :mod:`.fill` and :mod:`.stroke` with a mask cache."""

    reports_progress = True

    def __init__(self, cache_bytes: int = 8 * 1024 * 1024, subpixel: int = 256) -> None:
        if not (1 <= subpixel <= 256 and 256 % subpixel == 0):
            raise ValueError("subpixel must divide 256")
        self.cache_bytes = cache_bytes
        self.subpixel = subpixel
        self._cache: OrderedDict[tuple, Mask] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def clear_cache(self) -> None:
        """Forget every cached mask."""
        with self._lock:
            self._cache.clear()
            self._size = 0

    def cache_info(self) -> tuple[int, int, int, int]:
        """``(entries, bytes, hits, misses)``."""
        with self._lock:
            return len(self._cache), self._size, self.hits, self.misses

    def fill(
        self,
        path: Path,
        transform: Transform,
        fill_rule: str,
        clip: Clip,
        tick: Tick | None = None,
    ) -> Mask | None:
        if fill_rule not in ("nonzero", "evenodd"):
            raise ValueError(
                f"fill_rule must be 'nonzero' or 'evenodd', got {fill_rule!r}"
            )
        return self._run(path, transform, fill_rule, None, clip, tick)

    def stroke(
        self,
        path: Path,
        transform: Transform,
        stroke: Stroke,
        clip: Clip,
        tick: Tick | None = None,
    ) -> Mask | None:
        return self._run(path, transform, None, stroke, clip, tick)

    # ------------------------------------------------------------------
    def _run(
        self,
        path: Path,
        t: Transform,
        rule: str | None,
        stroke: Stroke | None,
        clip: Clip,
        tick: Tick | None,
    ) -> Mask | None:
        cx0, cy0, cx1, cy1 = clip
        if (
            cx1 <= cx0
            or cy1 <= cy0
            or not path
            or not path.is_finite
            or not t.is_finite
        ):
            return None
        if stroke is not None and not stroke.is_visible:
            return None
        a, b, c, d = t.a, t.b, t.c, t.d
        det = a * d - b * c
        scale = math.hypot(math.hypot(a, b), math.hypot(c, d))
        if (
            not math.isfinite(det)
            or det == 0.0
            or not math.isfinite(scale)
            or scale == 0.0
        ):
            return None
        ei, fi = math.floor(t.e), math.floor(t.f)
        k = 256 // self.subpixel
        qe = math.floor((t.e - ei) * self.subpixel + 0.5) * k
        qf = math.floor((t.f - fi) * self.subpixel + 0.5) * k
        if qe >= 256:
            ei, qe = ei + 1, 0
        if qf >= 256:
            fi, qf = fi + 1, 0
        key = (path, a, b, c, d, qe, qf, rule, stroke)
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                self.hits += 1
        if hit is not None:
            return hit.translated(ei, fi).cropped(cx0, cy0, cx1, cy1)

        # Where the shape is, in "base" space: the device with ``ei, fi`` taken off.
        lx0, ly0, lx1, ly1 = cx0 - ei, cy0 - fi, cx1 - ei, cy1 - fi
        co = path.coords
        xs, ys = co[0::2], co[1::2]
        px = [a * x + c * y for x, y in zip(xs, ys, strict=True)]
        py = [b * x + d * y for x, y in zip(xs, ys, strict=True)]
        bx0, bx1 = min(px) + qe / 256.0, max(px) + qe / 256.0
        by0, by1 = min(py) + qf / 256.0, max(py) + qf / 256.0
        pad = 1.0 / 128.0
        reach = 0.0
        hw = 0.0
        if stroke is not None:
            hw = stroke.width / 2.0
            reach = hw * stroke_reach(stroke) * scale + 0.5
        bounds = (
            bx0 - reach - pad,
            by0 - reach - pad,
            bx1 + reach + pad,
            by1 + reach + pad,
        )
        if not all(map(math.isfinite, bounds)):
            return None
        big = float(1 << 40)
        full = (
            math.floor(max(bounds[0], -big)),
            math.floor(max(bounds[1], -big)),
            math.ceil(min(bounds[2], big)),
            math.ceil(min(bounds[3], big)),
        )
        if full[2] <= lx0 or full[0] >= lx1 or full[3] <= ly0 or full[1] >= ly1:
            return None
        width, height = full[2] - full[0], full[3] - full[1]
        cacheable = (
            width * height <= _CACHE_PIXELS
            and self.cache_bytes > 0
            and full[2] > full[0]
            and full[3] > full[1]
        )
        if cacheable:
            region = full
        else:
            region = (
                max(full[0], lx0),
                max(full[1], ly0),
                min(full[2], lx1),
                min(full[3], ly1),
            )

        mask = self._compute(
            path, a, b, c, d, qe, qf, rule, stroke, region, scale, hw, reach, tick
        )
        if cacheable:
            if mask is not None and mask.cost <= self.cache_bytes // 8:
                self._store(key, mask)
            else:
                self._store(key, None)
            self.misses += 1
        if mask is None:
            return None
        return mask.translated(ei, fi).cropped(cx0, cy0, cx1, cy1)

    def _store(self, key: tuple, mask: Mask | None) -> None:
        if mask is None:
            return
        with self._lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self._size -= old.cost
            self._cache[key] = mask
            self._size += mask.cost
            while self._size > self.cache_bytes and self._cache:
                _, evicted = self._cache.popitem(last=False)
                self._size -= evicted.cost

    @staticmethod
    def _compute(
        path: Path,
        a: float,
        b: float,
        c: float,
        d: float,
        qe: int,
        qf: int,
        rule: str | None,
        stroke: Stroke | None,
        region: tuple[int, int, int, int],
        scale: float,
        hw: float,
        reach: float,
        tick: Tick | None,
    ) -> Mask | None:
        x0, y0, x1, y1 = region
        if rule is not None:
            return fill_path(path, a, b, c, d, qe, qf, region, rule == "evenodd", tick)
        assert stroke is not None
        inv = Transform(a, b, c, d, qe / 256.0, qf / 256.0).inverse()
        if inv is None:
            return None
        corners = [inv.apply(x, y) for x in (x0, x1) for y in (y0, y1)]
        margin = hw * stroke_reach(stroke) + TOLERANCE / scale
        box = (
            min(p[0] for p in corners) - margin,
            min(p[1] for p in corners) - margin,
            max(p[0] for p in corners) + margin,
            max(p[1] for p in corners) + margin,
        )
        w, h = x1 - x0, y1 - y0
        eb = EdgeBuilder(w, h)
        stroke_edges(
            path,
            a,
            b,
            c,
            d,
            qe - x0 * 256,
            qf - y0 * 256,
            eb,
            stroke,
            TOLERANCE / scale,
            box,
            tick,
        )
        return fill_edges(eb, x0, y0, w, h, False, tick)
