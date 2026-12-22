"""TrueType glyph rasterization and byte-budgeted mask cache (step 6g, ADR 0028)."""

from __future__ import annotations

import math
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from ..display_list import DrawText
from ..fonts.truetype._font import TrueTypeFont, VectorFont, lookup_font
from ..fonts.truetype._tables import FontError
from ..vector import Mask, Transform, check_mask

if TYPE_CHECKING:
    from .raster import RasterBackend

GLYPH_CACHE_BYTES = 8 * 1024 * 1024
_GLYPH_CACHE_MAX_PIXELS = 65_536
_ZERO_WIDTH_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
_EMPTY_MASK = Mask(0, 0, 0, 0, ())


class GlyphMaskCache:
    """Byte-budgeted LRU cache of rasterized TrueType glyph masks."""

    __slots__ = ("_cache", "_lock", "hits", "max_bytes", "misses", "size_bytes")

    def __init__(self, max_bytes: int = GLYPH_CACHE_BYTES) -> None:
        self.max_bytes = max_bytes
        self._cache: OrderedDict[tuple, Mask] = OrderedDict()
        self._lock = threading.Lock()
        self.size_bytes = 0
        self.hits = 0
        self.misses = 0

    def clear(self) -> None:
        """Remove all cached glyph masks."""
        with self._lock:
            self._cache.clear()
            self.size_bytes = 0

    def cache_info(self) -> tuple[int, int, int, int]:
        """Return ``(entries, bytes, hits, misses)``."""
        with self._lock:
            return len(self._cache), self.size_bytes, self.hits, self.misses

    def get(self, key: tuple) -> Mask | None:
        with self._lock:
            mask = self._cache.get(key)
            if mask is not None:
                self._cache.move_to_end(key)
                self.hits += 1
            else:
                self.misses += 1
            return mask

    def put(self, key: tuple, mask: Mask) -> None:
        if self.max_bytes <= 0 or mask.cost > self.max_bytes // 8:
            return
        with self._lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self.size_bytes -= old.cost
            self._cache[key] = mask
            self.size_bytes += mask.cost
            while self.size_bytes > self.max_bytes and self._cache:
                _, evicted = self._cache.popitem(last=False)
                self.size_bytes -= evicted.cost


_DEFAULT_GLYPH_CACHE = GlyphMaskCache(GLYPH_CACHE_BYTES)


def default_glyph_cache() -> GlyphMaskCache:
    """Return the shared default glyph mask cache."""
    return _DEFAULT_GLYPH_CACHE


def resolve_font_source(
    key: str, explicit_fonts: Mapping[str, VectorFont] | None = None
) -> VectorFont:
    """Find the :class:`VectorFont` for ``FontSpec.key``, or raise :class:`FontError`."""
    if explicit_fonts is not None:
        found = explicit_fonts.get(key)
        if found is not None:
            return found
    found = lookup_font(key)
    if found is not None:
        return found
    raise FontError(f"unknown font key {key!r}")


def tt_run_width(cmd: DrawText, font: VectorFont) -> float:
    """Return the advance width of a TrueType :class:`DrawText` run in CSS pixels."""
    if not cmd.text or cmd.font.size <= 0.0:
        return 0.0
    scale = cmd.font.size / font.units_per_em
    spacing = cmd.letter_spacing or 0.0
    has_kern = font.has_kerning
    prev_gid = -1
    total = 0.0
    for ch in cmd.text:
        code = ord(ch)
        is_zw = (code >= 0x7F or code < 0x20) and (
            unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES
        )
        gid = font.glyph_id(code)
        if is_zw and gid == 0:
            continue
        if has_kern and prev_gid >= 0:
            total += font.kerning(prev_gid, gid) * scale
        total += font.advance_width(gid) * scale
        if not is_zw:
            total += spacing
        prev_gid = gid
    return max(0.0, min(total, 1e7))


def tt_command_bounds(
    cmd: DrawText, font: VectorFont | None
) -> tuple[float, float, float, float]:
    """Conservative bounding box for a TrueType :class:`DrawText` command."""
    size = max(0.0, cmd.font.size)
    o = cmd.origin
    if font is None:
        advance = 2.0 * size + abs(cmd.letter_spacing or 0.0)
        width = len(cmd.text) * advance + size
        return (o.x - size, o.y - 2.0 * size, o.x + width, o.y + size)
    scale = size / font.units_per_em
    ascent = max(size, font.ascender * scale) + 4.0
    descent = max(size, -font.descender * scale) + 4.0
    width = tt_run_width(cmd, font) + size
    return (o.x - size, o.y - ascent, o.x + width, o.y + descent)


def draw_truetype_text(
    backend: RasterBackend,
    cmd: DrawText,
    ox: float,
    oy: float,
    clip: tuple[int, int, int, int],
    font: VectorFont,
    tick: Callable[[], object] | None = None,
) -> None:
    """Draw ``cmd`` using ``font`` outlines through ``backend.path_rasterizer``."""
    if cmd.color[3] <= 0 or not cmd.text:
        return
    size = cmd.font.size
    if not math.isfinite(size) or size <= 0.0:
        return
    cx0, cy0, cx1, cy1 = clip
    if cx1 <= cx0 or cy1 <= cy0:
        return

    scale = size / font.units_per_em
    pen_x = cmd.origin.x - ox
    baseline_y = cmd.origin.y - oy
    ascent_px = max(size, font.ascender * scale) + 2.0
    descent_px = max(size, -font.descender * scale) + 2.0
    if baseline_y - ascent_px >= cy1 or baseline_y + descent_px <= cy0:
        return

    spacing = cmd.letter_spacing or 0.0
    has_kern = font.has_kerning
    is_tt = isinstance(font, TrueTypeFont)
    ascii_gids, ascii_advs = font._ensure_ascii() if is_tt else (None, None)
    kern_pairs = font._kern_pairs if is_tt else None
    rasterizer = backend.path_rasterizer
    cache = backend._glyph_cache
    reports = bool(getattr(rasterizer, "reports_progress", False))
    color = cmd.color
    prev_gid = -1

    for ch in cmd.text:
        if tick is not None:
            tick()
        code = ord(ch)
        if code < 128 and ascii_gids is not None and ascii_advs is not None:
            is_zw = code < 0x20 and unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES
            gid = ascii_gids[code]
            if is_zw and gid == 0:
                continue
            if has_kern and prev_gid >= 0 and kern_pairs is not None:
                pen_x += kern_pairs.get((prev_gid << 16) | gid, 0) * scale
            adv_px = ascii_advs[code] * scale
        else:
            is_zw = (code >= 0x7F or code < 0x20) and (
                unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES
            )
            gid = font.glyph_id(code)
            if is_zw and gid == 0:
                continue
            if has_kern and prev_gid >= 0:
                pen_x += font.kerning(prev_gid, gid) * scale
            adv_px = font.advance_width(gid) * scale

        bounds = font.glyph_bounds(gid)
        if bounds is not None:
            min_x, min_y, max_x, max_y = bounds
            ix = math.floor(pen_x)
            iy = math.floor(baseline_y)
            qx = math.floor((pen_x - ix) * 4.0 + 0.5)
            qy = math.floor((baseline_y - iy) * 4.0 + 0.5)
            if qx >= 4:
                ix += 1
                qx = 0
            if qy >= 4:
                iy += 1
                qy = 0
            fx = qx * 0.25
            fy = qy * 0.25

            bx0 = math.floor(min_x * scale + fx) - 1
            by0 = math.floor(-max_y * scale + fy) - 1
            bx1 = math.ceil(max_x * scale + fx) + 1
            by1 = math.ceil(-min_y * scale + fy) + 1

            if bx1 + ix > cx0 and bx0 + ix < cx1 and by1 + iy > cy0 and by0 + iy < cy1:
                gw = bx1 - bx0
                gh = by1 - by0
                if gw * gh <= _GLYPH_CACHE_MAX_PIXELS and cache.max_bytes > 0:
                    ckey = (font.key, gid, size, qx, qy)
                    mask = cache.get(ckey)
                    if mask is None:
                        path = font.glyph_path(gid)
                        t = Transform(scale, 0.0, 0.0, -scale, fx, fy)
                        base_clip = (bx0, by0, bx1, by1)
                        if tick is not None and reports:
                            raw_mask = rasterizer.fill(
                                path, t, "nonzero", base_clip, tick=tick
                            )
                        else:
                            raw_mask = rasterizer.fill(path, t, "nonzero", base_clip)
                        mask = check_mask(raw_mask, base_clip)
                        cache.put(ckey, mask if mask is not None else _EMPTY_MASK)
                    if mask is not None and mask.width > 0 and mask.height > 0:
                        visible = mask.translated(ix, iy).cropped(cx0, cy0, cx1, cy1)
                        if visible is not None:
                            backend._blend_mask(visible, color, clip)
                else:
                    vis_clip = (
                        max(bx0, cx0 - ix),
                        max(by0, cy0 - iy),
                        min(bx1, cx1 - ix),
                        min(by1, cy1 - iy),
                    )
                    if vis_clip[2] > vis_clip[0] and vis_clip[3] > vis_clip[1]:
                        path = font.glyph_path(gid)
                        t = Transform(scale, 0.0, 0.0, -scale, fx, fy)
                        if tick is not None and reports:
                            raw_mask = rasterizer.fill(
                                path, t, "nonzero", vis_clip, tick=tick
                            )
                        else:
                            raw_mask = rasterizer.fill(path, t, "nonzero", vis_clip)
                        mask = check_mask(raw_mask, vis_clip)
                        if mask is not None:
                            backend._blend_mask(mask.translated(ix, iy), color, clip)

        pen_x += adv_px + (0.0 if is_zw else spacing)
        prev_gid = gid
