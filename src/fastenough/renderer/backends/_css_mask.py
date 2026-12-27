"""The coverage of a CSS mask (CSS Masking 1 §5 to §7, ADR 0052).

A masked box is drawn into a layer of its own and the layer's alpha is
multiplied by the coverage that :meth:`MaskPainter.coverage` computes: each
mask layer is drawn on transparent black by the code that draws backgrounds,
its alpha (or luminance) is read, and the layers are combined from the bottom
one up.

Measured on Chrome 158.0.8127.107:

- ``luminance`` is ``0.2126 R + 0.7152 G + 0.0722 B`` of the sRGB values as
  they are (not linearized), times alpha; ``match-source`` is alpha for both
  images and gradients.
- The layers are composited Porter-Duff on coverage, the top one first: each
  layer's operator combines it with the result of those below it
  (``add``: source over, ``subtract``: source out, ``intersect``: source in,
  ``exclude``: xor). The bottom layer's operator does nothing.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from functools import lru_cache

from ..display_list import DrawGradient, DrawTiledImage, MaskLayer, PushMask

__all__ = ["MASK_BUDGET", "MaskPainter", "mask_extent", "multiply", "scale_alpha"]

#: Pixels times mask layers computed in one draw, at most. A mask past it is
#: not applied: its content is drawn as it is.
MASK_BUDGET = 32_000_000

#: A tile of at most this many pixels is scaled once and then copied, whatever
#: the size of the region being drawn, so that a part drawn again is the same
#: pixels as in the whole.
_TILE_LIMIT = 1 << 20
#: Coverage of at most this many pixels is remembered (equal icons).
_CACHED_PIXELS = 1 << 16
_CACHE_BYTES = 8 << 20
#: Pixels combined between progress reports.
_CHUNK = 1 << 16

_Box = tuple[float, float, float, float]
_EMPTY: _Box = (0.0, 0.0, 0.0, 0.0)


def _meet(a: _Box | None, b: _Box | None) -> _Box | None:
    """The intersection of two extents; ``None`` is the whole plane."""
    if a is None:
        return b
    if b is None:
        return a
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else _EMPTY


def _join(a: _Box | None, b: _Box | None) -> _Box | None:
    if a is None or b is None:
        return None
    if a == _EMPTY:
        return b
    if b == _EMPTY:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _layer_extent(layer: MaskLayer) -> _Box | None:
    cmd = layer.image
    if cmd is None:
        return _EMPTY
    area: _Box | None = None
    if cmd.clip_rect is not None:
        r = cmd.clip_rect
        area = (r.x, r.y, r.right, r.bottom)
    # Past any page, but a number: it may become the layer's bounds.
    far = 1e9
    x0, x1, y0, y1 = -far, far, -far, far
    if not cmd.repeat_x:
        x0, x1 = cmd.origin.x, cmd.origin.x + cmd.tile_size.width
    if not cmd.repeat_y:
        y0, y1 = cmd.origin.y, cmd.origin.y + cmd.tile_size.height
    if cmd.repeat_x and cmd.repeat_y:
        return area
    return _meet(area, (x0, y0, x1, y1))


def mask_extent(cmd: PushMask) -> _Box | None:
    """The page rectangle outside which the mask keeps nothing (``None``:
    there is none)."""
    found: _Box | None = _EMPTY
    for layer in reversed(cmd.layers):
        own = _layer_extent(layer)
        if layer is cmd.layers[-1] or layer.composite == "subtract":
            found = own
        elif layer.composite == "intersect":
            found = _meet(found, own)
        else:
            found = _join(found, own)
    return found


def _operator(name: str, s: int, d: int) -> int:
    if name == "add":
        return s + d - (s * d + 127) // 255
    if name == "subtract":
        return (s * (255 - d) + 127) // 255
    if name == "intersect":
        return (s * d + 127) // 255
    return (s * (255 - d) + d * (255 - s) + 127) // 255


@lru_cache(maxsize=4)
def _table(name: str) -> bytes:
    """``_operator`` for every pair, at index ``s | d << 8``."""
    return bytes(_operator(name, s, d) for d in range(256) for s in range(256))


def _combine(
    name: str, source: bytes, below: bytes, tick: Callable[[], object] | None
) -> bytes:
    """``source`` composited with ``below`` (equal lengths of coverage)."""
    size = len(source)
    empty = bytes(size)
    # Most of an icon's box is either inside or outside: skip the loop.
    if source == empty:
        return empty if name in ("subtract", "intersect") else below
    if below == empty:
        return empty if name == "intersect" else source
    table = _table(name)
    pairs = bytearray(size * 2)
    low = 0 if sys.byteorder == "little" else 1
    pairs[low::2] = source
    pairs[1 - low :: 2] = below
    index = memoryview(pairs).cast("H")
    out = bytearray(size)
    for start in range(0, size, _CHUNK):
        if tick is not None:
            tick()
        out[start : start + _CHUNK] = bytes(
            map(table.__getitem__, index[start : start + _CHUNK])
        )
    return bytes(out)


def multiply(alpha: bytes, coverage: bytes, work) -> bytes:
    """The alpha of a layer under a mask: ``alpha`` times ``coverage``."""
    if coverage == b"\xff" * len(coverage):
        return alpha
    return _combine("intersect", alpha, coverage, None if work is None else work.tick)


def scale_alpha(coverage: bytes, alpha: int) -> bytes:
    """``coverage`` of a fill whose colour has ``alpha``."""
    if alpha == 255:
        return coverage
    return coverage.translate(bytes((c * alpha + 127) // 255 for c in range(256)))


def _luminance(pixels: bytes, tick: Callable[[], object] | None) -> bytes:
    out = bytearray(len(pixels) // 4)
    memo: dict[bytes, int] = {}
    for i in range(len(out)):
        if tick is not None and not i & (_CHUNK - 1):
            tick()
        px = pixels[i * 4 : i * 4 + 4]
        value = memo.get(px)
        if value is None:
            r, g, b, a = px
            light = (2126 * r + 7152 * g + 722 * b + 5000) // 10000
            value = (light * a + 127) // 255
            if len(memo) < 1 << 16:
                memo[px] = value
        out[i] = value
    return bytes(out)


class MaskPainter:
    """The masks of one draw of a ``RasterBackend``: its budget and cache."""

    __slots__ = (
        "_backend",
        "_cache",
        "_held",
        "_scaled",
        "_spent",
        "_tables",
        "_work",
    )

    def __init__(self, backend, scale_cache: dict, work) -> None:
        self._backend = backend
        self._scaled = scale_cache
        self._work = work
        self._cache: dict[tuple, bytes] = {}
        self._held = 0
        self._spent = 0
        self._tables: dict[tuple, tuple[bytes, ...]] = {}

    def afford(self, cmd: PushMask, pixels: int) -> bool:
        """Take ``cmd`` over ``pixels`` from the budget, if it is there."""
        cost = pixels * max(1, sum(layer.image is not None for layer in cmd.layers))
        if self._spent + cost > MASK_BUDGET:
            return False
        self._spent += cost
        return True

    def fill_flat(
        self,
        color: tuple[int, int, int, int],
        cover: bytes,
        region: tuple[int, int, int, int],
        total: int,
    ) -> bool:
        """Blend ``color`` under ``cover`` over ``region`` if that is one opaque
        colour, as an icon's surroundings usually are: a table for each channel
        then does what blending pixel by pixel would. ``total`` is the alpha of
        the groups around. Returns ``False``, having drawn nothing, if not.
        """
        x0, y0, x1, y1 = region
        width = x1 - x0
        buffer = self._backend.rgba
        stride = self._backend.width * 4
        first = bytes(buffer[y0 * stride + x0 * 4 : y0 * stride + x0 * 4 + 4])
        if first[3] != 255:
            return False
        flat = first * width
        starts = range(y0 * stride + x0 * 4, y1 * stride + x0 * 4, stride)
        if any(buffer[at : at + width * 4] != flat for at in starts):
            return False
        tables = self._tables.get((color, first, total))
        if tables is None:
            source = color[3]
            alphas = [
                ((v * source + 127) // 255 * total + 127) // 255 for v in range(256)
            ]
            tables = tuple(
                bytes(
                    (color[k] * a + first[k] * (255 - a) + 127) // 255 for a in alphas
                )
                for k in range(3)
            )
            if len(self._tables) < 256:
                self._tables[color, first, total] = tables
        out = bytearray(flat * (y1 - y0))
        for k in range(3):
            out[k::4] = cover.translate(tables[k])
        for row, at in enumerate(starts):
            buffer[at : at + width * 4] = out[row * width * 4 : (row + 1) * width * 4]
        return True

    def coverage(
        self,
        cmd: PushMask,
        region: tuple[int, int, int, int],
        ox: float,
        oy: float,
    ) -> bytes:
        """One byte for each pixel of ``region`` (in the buffer drawn on, at
        the scroll offset ``(ox, oy)``), row by row."""
        x0, y0, x1, y1 = region
        width, height = x1 - x0, y1 - y0
        left, top = ox + x0, oy + y0
        key = None
        if width * height <= _CACHED_PIXELS:
            key = (width, height, *(_key(layer, left, top) for layer in cmd.layers))
            found = self._cache.get(key)
            if found is not None:
                return found
        tick = None if self._work is None else self._work.tick
        below: bytes | None = None
        for layer in reversed(cmd.layers):
            if tick is not None:
                tick()
            if layer.composite == "intersect" and below == bytes(width * height):
                continue
            own = self._layer(layer, width, height, left, top, tick)
            below = (
                own if below is None else _combine(layer.composite, own, below, tick)
            )
        result = bytes(width * height) if below is None else below
        if key is not None and self._held + len(result) <= _CACHE_BYTES:
            self._held += len(result)
            self._cache[key] = result
        return result

    def _layer(
        self,
        layer: MaskLayer,
        width: int,
        height: int,
        left: float,
        top: float,
        tick: Callable[[], object] | None,
    ) -> bytes:
        cmd = layer.image
        if cmd is None:
            return bytes(width * height)
        backend = self._backend
        saved = backend.rgba, backend.width, backend.height
        backend.rgba = bytearray(width * height * 4)
        backend.width, backend.height = width, height
        # Large scaled tiles are not kept: ten thousand of them would be.
        small = cmd.tile_size.width * cmd.tile_size.height <= _CACHED_PIXELS
        try:
            backend._draw_background(
                cmd,
                left,
                top,
                (0, 0, width, height),
                self._scaled if small else {},
                self._work,
                _TILE_LIMIT,
            )
            pixels = backend.rgba
        finally:
            backend.rgba, backend.width, backend.height = saved
        if layer.mode == "luminance":
            return _luminance(bytes(pixels), tick)
        return bytes(pixels[3::4])


def _key(layer: MaskLayer, left: float, top: float) -> tuple:
    """What the coverage of a layer depends on, relative to the region."""
    cmd = layer.image
    if cmd is None:
        return (layer.composite,)
    if type(cmd) is DrawTiledImage:
        picture: object = id(cmd.image)
    else:
        assert type(cmd) is DrawGradient
        picture = cmd.gradient
    r = cmd.clip_rect
    clip = (
        None
        if r is None
        else (
            round(r.x - left, 6),
            round(r.y - top, 6),
            round(r.width, 6),
            round(r.height, 6),
        )
    )
    return (
        layer.composite,
        layer.mode,
        picture,
        clip,
        round(cmd.origin.x - left, 6),
        round(cmd.origin.y - top, 6),
        cmd.tile_size,
        cmd.spacing,
        cmd.repeat_x,
        cmd.repeat_y,
        cmd.radii,
    )
