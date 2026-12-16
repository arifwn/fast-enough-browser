"""``RasterBackend``: deterministic software rasterizer into an RGBA ``bytearray``.

Consumes a :class:`~fastenough.renderer.display_list.DisplayList` and writes
straight (non-premultiplied) 8-bit RGBA pixels into ``buf.rgba``.

Coordinate and rasterization rules:

- **Pixel snapping**: edge coordinates (after subtracting scroll ``offset``)
  are snapped with ``math.floor(v + 0.5)``.
- **Clipping**: every command is clipped to the intersection of the buffer
  bounds and the active :class:`PushClip` / :class:`PopClip` stack before any
  pixel loop runs, so off-screen boxes of arbitrary size (e.g. ``1e9px``)
  cost O(1).
- **Alpha blending**: opaque fills use ``bytearray`` slice assignment of a
  pre-built row pattern; translucent fills blend source-over in pure integer
  arithmetic with no floating point in per-pixel loops.
- **Borders**: square boxes whose sides are solid and whose adjacent sides
  have one colour are drawn as rectangles, top and bottom sides covering the
  corners. Every other border (other styles, two colours meeting at a corner,
  rounded corners) is built from coverage masks of the ``path_rasterizer``;
  ``backends/_borders.py`` describes what each style looks like.
- **Rounded corners**: a rounded ``FillRect`` is a filled path. An image with
  radii is drawn as usual and then taken back, in proportion to the missing
  coverage, on the pixels outside the rounded rectangle.
- **Gradients and shadows**: gradient pixels are computed, not resampled
  (``_gradients.py``); box and text shadows are blurred coverage masks
  (``_shadows.py``, ``_effects.py``), and ``background-clip: text`` takes the
  content back outside the glyphs (ADR 0024).
- **Text**: glyphs from the bundled Spleen bitmap font are blitted from cached
  per-row horizontal bit spans at the baseline, with synthetic bold (each row
  smeared right by one stroke width: one font pixel up to the 24px font, two
  at 32px, four at 64px) and synthetic italic (each glyph row
  ``r`` shifted right by ``((glyph.y_offset + glyph.height - r) // 4) * scale``,
  matching ``(ascent - row) // 4`` for full-height glyphs).
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from itertools import chain

from fastenough.utils.progress import _stride, _Work

from ..display_list import (
    RGBA,
    DisplayList,
    DrawBorder,
    DrawGradient,
    DrawImage,
    DrawLine,
    DrawPath,
    DrawShadow,
    DrawText,
    DrawTextClip,
    DrawTiledImage,
    FillCanvas,
    FillRect,
    PopClip,
    PushClip,
)
from ..fonts.bitmap import BitmapFont, BitmapGlyph, load_spleen_font, parse_font_key
from ..geometry import Radii, Rect, fit_radii
from ..images import Image
from ..images.scale import _resample_region
from ..vector import (
    BuiltinPathRasterizer,
    Mask,
    Path,
    PathRasterizer,
    Stroke,
    Transform,
    check_mask,
)
from ._borders import Painter, border_layers, normalize_side
from ._effects import Effects
from ._gradients import gradient_pixels

__all__ = ["RasterBackend"]

_NO_BORDER_STYLES = frozenset({"none", "hidden"})
_ZERO_WIDTH_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
_WIDE_EAST_ASIAN = frozenset({"W", "F"})
_GlyphSpans = tuple[tuple[tuple[int, int], ...], ...]
_GLYPH_SPAN_CACHE: dict[tuple[int, int, int, bool], _GlyphSpans] = {}


def _snap(v: float) -> int:
    return math.floor(v + 0.5)


def _glyph_spans(
    bundled_h: int,
    glyph: BitmapGlyph,
    scale: int,
    bold: bool,
) -> _GlyphSpans:
    """Return cached scaled horizontal ``(x0, x1)`` bit runs per glyph row."""
    cache_key = (bundled_h, glyph.encoding, scale, bold)
    cached = _GLYPH_SPAN_CACHE.get(cache_key)
    if cached is not None:
        return cached

    # Synthetic bold smears each glyph right by one stroke width, which in
    # Spleen grows with the size (1 font pixel up to 24px, 2 at 32px, 4 at
    # 64px), so bold stays visible on the large bundled sizes.
    smear = max(1, bundled_h // 16) if bold else 0
    ew = glyph.width + smear
    row_runs: list[tuple[tuple[int, int], ...]] = []
    for raw_bits in glyph.rows:
        bits = raw_bits
        for k in range(1, smear + 1):
            bits |= raw_bits << k
        if bits == 0:
            row_runs.append(())
            continue
        runs: list[tuple[int, int]] = []
        x = 0
        while x < ew:
            bit_pos = ew - 1 - x
            if (bits >> bit_pos) & 1:
                x0 = x
                x += 1
                while x < ew and ((bits >> (ew - 1 - x)) & 1):
                    x += 1
                runs.append((x0 * scale, x * scale))
            else:
                x += 1
        row_runs.append(tuple(runs))

    result = tuple(row_runs)
    _GLYPH_SPAN_CACHE[cache_key] = result
    return result


def _blit_row(
    dst: bytearray,
    d_start: int,
    row_slice: bytes | bytearray,
    rw: int,
    opaque_alpha: bytes,
) -> None:
    """Blit or source-over blend ``rw`` RGBA pixels from ``row_slice`` into ``dst``."""
    row_bytes = rw * 4
    if row_slice[3::4] == opaque_alpha:
        dst[d_start : d_start + row_bytes] = row_slice
        return
    for px in range(rw):
        sp = px * 4
        sa = row_slice[sp + 3]
        if sa == 0:
            continue
        dp = d_start + px * 4
        sr = row_slice[sp]
        sg = row_slice[sp + 1]
        sb = row_slice[sp + 2]
        if sa == 255:
            dst[dp] = sr
            dst[dp + 1] = sg
            dst[dp + 2] = sb
            dst[dp + 3] = 255
            continue
        da = dst[dp + 3]
        if da == 0:
            dst[dp] = sr
            dst[dp + 1] = sg
            dst[dp + 2] = sb
            dst[dp + 3] = sa
        elif da == 255:
            inv_sa = 255 - sa
            dst[dp] = (sr * sa + dst[dp] * inv_sa + 127) // 255
            dst[dp + 1] = (sg * sa + dst[dp + 1] * inv_sa + 127) // 255
            dst[dp + 2] = (sb * sa + dst[dp + 2] * inv_sa + 127) // 255
        else:
            inv_sa = 255 - sa
            da_inv = da * inv_sa
            sa_255 = sa * 255
            out_a_255 = sa_255 + da_inv
            half = out_a_255 >> 1
            dst[dp] = (sr * sa_255 + dst[dp] * da_inv + half) // out_a_255
            dst[dp + 1] = (sg * sa_255 + dst[dp + 1] * da_inv + half) // out_a_255
            dst[dp + 2] = (sb * sa_255 + dst[dp + 2] * da_inv + half) // out_a_255
            dst[dp + 3] = (out_a_255 + 127) // 255


def _mix_back(rgba: bytearray, start: int, cover: bytes, old: bytes) -> None:
    """Keep ``cover``/255 of what was drawn over ``old``, pixel by pixel."""
    for i, c in enumerate(cover):
        p = start + i * 4
        o = i * 4
        if c == 255:
            continue
        if c == 0:
            rgba[p : p + 4] = old[o : o + 4]
            continue
        keep = rgba[p + 3] * c
        back = old[o + 3] * (255 - c)
        alpha = keep + back
        if not alpha:
            rgba[p : p + 4] = old[o : o + 4]
            continue
        half = alpha // 2
        for k in range(3):
            rgba[p + k] = (rgba[p + k] * keep + old[o + k] * back + half) // alpha
        rgba[p + 3] = (alpha + 127) // 255


def _slices(display_list: DisplayList, work: _Work) -> Iterator[list[object]]:
    """The commands in pieces, with a report after each.

    Looping over them through ``chain`` costs nothing per command.
    """
    commands = list(display_list)
    size = _stride(32)
    for first in range(0, len(commands), size):
        part = commands[first : first + size]
        yield part
        work.step(first + len(part))


_DEFAULT_PATH_RASTERIZER: BuiltinPathRasterizer | None = None


def _default_path_rasterizer() -> BuiltinPathRasterizer:
    global _DEFAULT_PATH_RASTERIZER
    if _DEFAULT_PATH_RASTERIZER is None:
        _DEFAULT_PATH_RASTERIZER = BuiltinPathRasterizer()
    return _DEFAULT_PATH_RASTERIZER


def _blend_pixels(
    rgba: bytearray, idx: int, cover: bytes, sr: int, sg: int, sb: int, sa: int
) -> None:
    """Source-over blend colour ``(sr, sg, sb, sa)`` scaled by each coverage byte, from byte ``idx``."""
    for c in cover:
        if c:
            a = sa if c == 255 else (sa * c + 127) // 255
            if a:
                da = rgba[idx + 3]
                if a == 255:
                    rgba[idx] = sr
                    rgba[idx + 1] = sg
                    rgba[idx + 2] = sb
                    rgba[idx + 3] = 255
                elif da == 255:
                    inv = 255 - a
                    rgba[idx] = (sr * a + rgba[idx] * inv + 127) // 255
                    rgba[idx + 1] = (sg * a + rgba[idx + 1] * inv + 127) // 255
                    rgba[idx + 2] = (sb * a + rgba[idx + 2] * inv + 127) // 255
                elif da == 0:
                    rgba[idx] = sr
                    rgba[idx + 1] = sg
                    rgba[idx + 2] = sb
                    rgba[idx + 3] = a
                else:
                    da_inv = da * (255 - a)
                    out_a_255 = a * 255 + da_inv
                    half = out_a_255 >> 1
                    rgba[idx] = (sr * a * 255 + rgba[idx] * da_inv + half) // out_a_255
                    rgba[idx + 1] = (
                        sg * a * 255 + rgba[idx + 1] * da_inv + half
                    ) // out_a_255
                    rgba[idx + 2] = (
                        sb * a * 255 + rgba[idx + 2] * da_inv + half
                    ) // out_a_255
                    rgba[idx + 3] = (out_a_255 + 127) // 255
        idx += 4


class RasterBackend:
    """Software RGBA rasterizer consuming :class:`DisplayList`s."""

    __slots__ = ("height", "path_rasterizer", "rgba", "width")

    def __init__(
        self,
        width: int,
        height: int,
        background: RGBA = (255, 255, 255, 255),
        path_rasterizer: PathRasterizer | None = None,
    ) -> None:
        if width < 0 or height < 0:
            raise ValueError(
                f"RasterBackend dimensions must be >= 0, got {width}x{height}"
            )
        self.width = int(width)
        self.height = int(height)
        bg = bytes(background)
        if len(bg) != 4:
            raise ValueError(f"background must be a 4-tuple RGBA, got {background!r}")
        self.rgba = bytearray(bg * (self.width * self.height))
        #: Fills and strokes paths (ADR 0022); the built-in one, shared so that
        #: its mask cache serves every backend, unless the caller gives another.
        self.path_rasterizer: PathRasterizer = (
            path_rasterizer
            if path_rasterizer is not None
            else _default_path_rasterizer()
        )

    def to_image(self) -> Image:
        """Return a snapshot of the raster buffer as an immutable :class:`Image`."""
        return Image(self.width, self.height, bytes(self.rgba))

    def _fill_rect_clipped(
        self,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        color: RGBA,
        clip: tuple[int, int, int, int],
    ) -> None:
        cx0, cy0, cx1, cy1 = clip
        x0 = max(x0, cx0)
        y0 = max(y0, cy0)
        x1 = min(x1, cx1)
        y1 = min(y1, cy1)
        if x1 <= x0 or y1 <= y0:
            return

        sr, sg, sb, sa = color
        if sa <= 0:
            return

        rgba = self.rgba
        stride = self.width * 4
        span_px = x1 - x0

        if sa >= 255:
            row_bytes = bytes((sr, sg, sb, 255)) * span_px
            byte_len = span_px * 4
            row_offset = x0 * 4
            for y in range(y0, y1):
                start = y * stride + row_offset
                rgba[start : start + byte_len] = row_bytes
            return

        inv_sa = 255 - sa
        sr_sa = sr * sa
        sg_sa = sg * sa
        sb_sa = sb * sa
        sr_sa_255 = sr_sa * 255
        sg_sa_255 = sg_sa * 255
        sb_sa_255 = sb_sa * 255
        sa_255 = sa * 255

        for y in range(y0, y1):
            base = y * stride + x0 * 4
            end = base + span_px * 4
            idx = base
            while idx < end:
                da = rgba[idx + 3]
                if da == 255:
                    rgba[idx] = (sr_sa + rgba[idx] * inv_sa + 127) // 255
                    rgba[idx + 1] = (sg_sa + rgba[idx + 1] * inv_sa + 127) // 255
                    rgba[idx + 2] = (sb_sa + rgba[idx + 2] * inv_sa + 127) // 255
                elif da == 0:
                    rgba[idx] = sr
                    rgba[idx + 1] = sg
                    rgba[idx + 2] = sb
                    rgba[idx + 3] = sa
                else:
                    da_inv = da * inv_sa
                    out_a_255 = sa_255 + da_inv
                    half = out_a_255 >> 1
                    rgba[idx] = (sr_sa_255 + rgba[idx] * da_inv + half) // out_a_255
                    rgba[idx + 1] = (
                        sg_sa_255 + rgba[idx + 1] * da_inv + half
                    ) // out_a_255
                    rgba[idx + 2] = (
                        sb_sa_255 + rgba[idx + 2] * da_inv + half
                    ) // out_a_255
                    rgba[idx + 3] = (out_a_255 + 127) // 255
                idx += 4

    def _draw_text(
        self,
        cmd: DrawText,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        fonts: dict[int, BitmapFont],
    ) -> None:
        if cmd.color[3] <= 0 or not cmd.text:
            return
        bundled_h, scale = parse_font_key(cmd.font.key)
        font = fonts.get(bundled_h)
        if font is None:
            font = load_spleen_font(bundled_h)
            fonts[bundled_h] = font

        cx0, cy0, cx1, cy1 = clip
        if cx1 <= cx0 or cy1 <= cy0:
            return

        bx = _snap(cmd.origin.x - ox)
        by = _snap(cmd.origin.y - oy)
        if (
            by - (font.ascent + 2) * scale >= cy1
            or by + (font.descent + 2) * scale <= cy0
        ):
            return

        bold = cmd.font.weight >= 600
        italic = cmd.font.style in ("italic", "oblique")
        cursor_x = bx
        color = cmd.color
        default_glyph = font.replacement_glyph
        glyphs = font.glyphs
        # The integer 0 keeps the pen on whole pixels.
        spacing = cmd.letter_spacing or 0

        for ch in cmd.text:
            code = ord(ch)
            if code >= 0x7F or code < 0x20:
                if unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES:
                    continue
                is_wide = unicodedata.east_asian_width(ch) in _WIDE_EAST_ASIAN
            else:
                is_wide = False

            glyph = glyphs.get(code, default_glyph)
            adv = (2 * font.cell_width if is_wide else glyph.dwidth) * scale
            top_rel = glyph.y_offset + glyph.height
            gx_base = cursor_x + glyph.x_offset * scale
            if spacing:
                gx_base = _snap(gx_base)
            shear_max = (max(0, top_rel) // 4) * scale if italic else 0

            if gx_base + (glyph.width + 1) * scale + shear_max <= cx0:
                cursor_x += adv + spacing
                continue
            if gx_base - shear_max >= cx1:
                if spacing >= 0.0:
                    break
                cursor_x += adv + spacing
                continue

            row_spans = _glyph_spans(bundled_h, glyph, scale, bold)
            gy_top = by - top_rel * scale
            for r, spans in enumerate(row_spans):
                if not spans:
                    continue
                ry0 = gy_top + r * scale
                ry1 = ry0 + scale
                if ry1 <= cy0 or ry0 >= cy1:
                    continue
                shear = ((top_rel - r) // 4) * scale if italic else 0
                rx_base = gx_base + shear
                for sx0, sx1 in spans:
                    self._fill_rect_clipped(
                        rx_base + sx0, ry0, rx_base + sx1, ry1, color, clip
                    )
            cursor_x += adv + spacing

    def _draw_image(
        self,
        cmd: DrawImage,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        scale_cache: dict[tuple[int, int, int, tuple[int, int, int, int]], bytes],
        tick: Callable[[], object] | None = None,
    ) -> None:
        r = cmd.rect
        dx0 = _snap(r.x - ox)
        dy0 = _snap(r.y - oy)
        dx1 = _snap(r.right - ox)
        dy1 = _snap(r.bottom - oy)
        dw = dx1 - dx0
        dh = dy1 - dy0
        if dw <= 0 or dh <= 0:
            return

        cx0, cy0, cx1, cy1 = clip
        vx0 = max(dx0, cx0)
        vy0 = max(dy0, cy0)
        vx1 = min(dx1, cx1)
        vy1 = min(dy1, cy1)
        if vx1 <= vx0 or vy1 <= vy0:
            return

        img = cmd.image
        if img.width <= 0 or img.height <= 0:
            return
        if cmd.source_rect is not None:
            sr = cmd.source_rect
            sx0 = max(0, min(img.width, _snap(sr.x)))
            sy0 = max(0, min(img.height, _snap(sr.y)))
            sx1 = max(sx0, min(img.width, _snap(sr.right)))
            sy1 = max(sy0, min(img.height, _snap(sr.bottom)))
        else:
            sx0, sy0, sx1, sy1 = 0, 0, img.width, img.height
        sw = sx1 - sx0
        sh = sy1 - sy0
        if sw <= 0 or sh <= 0:
            return

        rx0 = vx0 - dx0
        ry0 = vy0 - dy0
        rw = vx1 - vx0
        rh = vy1 - vy0

        max_cache_pixels = max(65_536, self.width * self.height * 2)
        if dw * dh <= max_cache_pixels:
            ckey = (id(img), dw, dh, (sx0, sy0, sw, sh))
            full_scaled = scale_cache.get(ckey)
            if full_scaled is None:
                full_scaled = bytes(
                    _resample_region(
                        img.rgba,
                        img.width,
                        sx0,
                        sy0,
                        sw,
                        sh,
                        dw,
                        dh,
                        0,
                        0,
                        dw,
                        dh,
                        tick,
                    )
                )
                scale_cache[ckey] = full_scaled
            src_buf: bytes | bytearray = full_scaled
            src_stride = dw * 4
            src_x0 = rx0 * 4
            src_y0 = ry0
        else:
            src_buf = _resample_region(
                img.rgba,
                img.width,
                sx0,
                sy0,
                sw,
                sh,
                dw,
                dh,
                rx0,
                ry0,
                rw,
                rh,
                tick,
            )
            src_stride = rw * 4
            src_x0 = 0
            src_y0 = 0

        dst = self.rgba
        dst_stride = self.width * 4
        dst_x0 = vx0 * 4
        row_bytes = rw * 4
        opaque_alpha = b"\xff" * rw

        for row_i in range(rh):
            if tick is not None:
                tick()
            s_start = (src_y0 + row_i) * src_stride + src_x0
            s_end = s_start + row_bytes
            d_start = (vy0 + row_i) * dst_stride + dst_x0
            _blit_row(dst, d_start, src_buf[s_start:s_end], rw, opaque_alpha)

    def _draw_tiled_image(
        self,
        cmd: DrawTiledImage,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        scale_cache: dict[tuple[int, int, int, tuple[int, int, int, int]], bytes],
        tick: Callable[[], object] | None = None,
    ) -> None:
        """Tile an image or a gradient (the latter computed, not resampled)."""
        vx0, vy0, vx1, vy1 = clip
        if cmd.clip_rect is not None:
            cr = cmd.clip_rect
            vx0 = max(vx0, _snap(cr.x - ox))
            vy0 = max(vy0, _snap(cr.y - oy))
            vx1 = min(vx1, _snap(cr.right - ox))
            vy1 = min(vy1, _snap(cr.bottom - oy))
        if vx1 <= vx0 or vy1 <= vy0:
            return

        if cmd.tile_size.width <= 0.0 or cmd.tile_size.height <= 0.0:
            return
        tw = max(1, _snap(cmd.tile_size.width))
        th = max(1, _snap(cmd.tile_size.height))
        if type(cmd) is DrawGradient:
            gradient = cmd.gradient
            scale_x = tw / cmd.tile_size.width
            scale_y = th / cmd.tile_size.height
            if not (scale_x > 0.0 and scale_y > 0.0):
                return
            key = (gradient, tw, th, (scale_x, scale_y))

            def sample(x: int, y: int, w: int, h: int) -> bytes:
                return gradient_pixels(gradient, scale_x, scale_y, x, y, w, h, tick)

        else:
            img = cmd.image
            iw, ih = img.width, img.height
            if iw <= 0 or ih <= 0:
                return
            key = (id(img), tw, th, (0, 0, iw, ih))

            def sample(x: int, y: int, w: int, h: int) -> bytes:
                return bytes(
                    _resample_region(
                        img.rgba, iw, 0, 0, iw, ih, tw, th, x, y, w, h, tick
                    )
                )

        tx0 = _snap(cmd.origin.x - ox)
        ty0 = _snap(cmd.origin.y - oy)
        sx = max(0, _snap(cmd.spacing.width))
        sy = max(0, _snap(cmd.spacing.height))

        if not cmd.repeat_x:
            vx0 = max(vx0, tx0)
            vx1 = min(vx1, tx0 + tw)
        if not cmd.repeat_y:
            vy0 = max(vy0, ty0)
            vy1 = min(vy1, ty0 + th)
        if vx1 <= vx0 or vy1 <= vy0:
            return

        step_x = tw + sx
        step_y = th + sy
        vw = vx1 - vx0
        dst = self.rgba
        dst_stride = self.width * 4
        dst_x0 = vx0 * 4
        max_cache_pixels = max(65_536, self.width * self.height * 2)

        # A gradient that shows only in part is computed for that part.
        if tw * th <= max_cache_pixels and (
            type(cmd) is not DrawGradient
            or tw * th <= max(65_536, 4 * vw * (vy1 - vy0))
        ):
            scaled = scale_cache.get(key)
            if scaled is None:
                scaled = scale_cache[key] = sample(0, 0, tw, th)

            opaque_alpha = b"\xff" * vw
            row_strips: dict[int, tuple[bytes, bool]] = {}
            tile_stride = tw * 4
            gap_bytes = b"\x00" * (sx * 4) if sx > 0 else b""
            phase = (vx0 - tx0) % step_x if cmd.repeat_x else (vx0 - tx0)

            for y in range(vy0, vy1):
                if tick is not None:
                    tick()
                dy_mod = (y - ty0) % step_y if cmd.repeat_y else (y - ty0)
                if dy_mod >= th:
                    continue
                cached_row = row_strips.get(dy_mod)
                if cached_row is None:
                    t_start = dy_mod * tile_stride
                    tile_row = scaled[t_start : t_start + tile_stride]
                    if not cmd.repeat_x:
                        strip = tile_row[phase * 4 : (phase + vw) * 4]
                    else:
                        period = tile_row + gap_bytes
                        reps = (phase + vw + step_x - 1) // step_x
                        strip = (period * reps)[phase * 4 : (phase + vw) * 4]
                    cached_row = (strip, strip[3::4] == opaque_alpha)
                    row_strips[dy_mod] = cached_row
                strip, is_opaque = cached_row
                d_start = y * dst_stride + dst_x0
                if is_opaque:
                    dst[d_start : d_start + vw * 4] = strip
                else:
                    _blit_row(dst, d_start, strip, vw, opaque_alpha)
            return

        # Huge tile: resample only the visible sub-region(s).
        if cmd.repeat_x:
            kx_start = (vx0 - tx0) // step_x
            kx_end = (vx1 - 1 - tx0) // step_x
        else:
            kx_start = kx_end = 0
        if cmd.repeat_y:
            ky_start = (vy0 - ty0) // step_y
            ky_end = (vy1 - 1 - ty0) // step_y
        else:
            ky_start = ky_end = 0

        for ky in range(ky_start, ky_end + 1):
            tile_y0 = ty0 + ky * step_y
            iy0 = max(vy0, tile_y0)
            iy1 = min(vy1, tile_y0 + th)
            if iy1 <= iy0:
                continue
            rh = iy1 - iy0
            for kx in range(kx_start, kx_end + 1):
                tile_x0 = tx0 + kx * step_x
                ix0 = max(vx0, tile_x0)
                ix1 = min(vx1, tile_x0 + tw)
                if ix1 <= ix0:
                    continue
                rw = ix1 - ix0
                src_buf = sample(ix0 - tile_x0, iy0 - tile_y0, rw, rh)
                opaque_alpha = b"\xff" * rw
                src_stride = rw * 4
                row_bytes = rw * 4
                for row_i in range(rh):
                    if tick is not None:
                        tick()
                    s_start = row_i * src_stride
                    d_start = (iy0 + row_i) * dst_stride + ix0 * 4
                    _blit_row(
                        dst,
                        d_start,
                        src_buf[s_start : s_start + row_bytes],
                        rw,
                        opaque_alpha,
                    )

    def _draw_path(
        self,
        cmd: DrawPath,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> None:
        """Fill or stroke a path: ask the rasterizer for a mask, then blend it whole.

        The rasterizer may be cancelled through ``tick`` (the built-in one is),
        which leaves the buffer as it was. Once there is a mask nothing
        reports, so the buffer only ever gets whole masks.
        """
        color = cmd.color
        if color[3] <= 0 or clip[2] <= clip[0] or clip[3] <= clip[1]:
            return
        stroke = cmd.stroke
        if stroke is not None and not stroke.is_visible:
            return
        transform = Transform(1.0, 0.0, 0.0, 1.0, -ox, -oy) @ cmd.transform
        rasterizer = self.path_rasterizer
        kwargs = {}
        if work is not None:
            work.step()
            if getattr(rasterizer, "reports_progress", False):
                kwargs["tick"] = work.tick
        if stroke is None:
            mask = rasterizer.fill(cmd.path, transform, cmd.fill_rule, clip, **kwargs)
        else:
            mask = rasterizer.stroke(cmd.path, transform, stroke, clip, **kwargs)
        if work is not None:
            work.step()
        mask = check_mask(mask, clip)
        if mask is not None:
            self._blend_mask(mask, color, clip)

    def _blend_mask(
        self,
        mask,
        color: RGBA,
        clip: tuple[int, int, int, int],
        memo: dict[tuple, bytes] | None = None,
    ) -> None:
        """Source-over blend ``color`` through the coverage of ``mask``.

        Runs of constant coverage that repeat on consecutive rows become one
        :meth:`_fill_rect_clipped`, which for a fully covered run of an opaque
        colour is the existing slice assignment.
        """
        sr, sg, sb, sa = color
        rgba = self.rgba
        stride = self.width * 4
        mx, my = mask.x, mask.y
        open_runs: dict[tuple[int, int, int], int] = {}
        fill = self._fill_rect_clipped
        for ry, row in enumerate(mask.rows):
            y = my + ry
            here: set[tuple[int, int, int]] = set()
            for rx, n, cov in row or ():
                if type(cov) is int:
                    key = (mx + rx, n, cov)
                    here.add(key)
                    if key not in open_runs:
                        open_runs[key] = y
                elif memo is None:
                    _blend_pixels(rgba, y * stride + (mx + rx) * 4, cov, sr, sg, sb, sa)
                else:
                    start = y * stride + (mx + rx) * 4
                    end = start + n * 4
                    seen = (bytes(rgba[start:end]), cov, color)
                    done = memo.get(seen)
                    if done is None:
                        _blend_pixels(rgba, start, cov, sr, sg, sb, sa)
                        memo[seen] = bytes(rgba[start:end])
                    else:
                        rgba[start:end] = done
            if open_runs:
                for key in [k for k in open_runs if k not in here]:
                    self._fill_run(key, open_runs.pop(key), y, color, clip)
        end = my + len(mask.rows)
        for key, start in open_runs.items():
            self._fill_run(key, start, end, color, clip)
        del fill

    def _fill_run(
        self,
        key: tuple[int, int, int],
        y0: int,
        y1: int,
        color: RGBA,
        clip: tuple[int, int, int, int],
    ) -> None:
        x, n, cov = key
        sa = color[3] if cov == 255 else (color[3] * cov + 127) // 255
        if sa:
            self._fill_rect_clipped(
                x, y0, x + n, y1, (color[0], color[1], color[2], sa), clip
            )

    # -- borders and rounded corners ------------------------------------

    def _painter(
        self,
        x: int,
        y: int,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> Painter:
        """Masks of shapes on the box at ``(x, y)``, from the path rasterizer."""
        rasterizer = self.path_rasterizer
        kwargs = {}
        if work is not None and getattr(rasterizer, "reports_progress", False):
            kwargs["tick"] = work.tick

        def fill(
            path: Path, px: int, py: int, rule: str, stroke: Stroke | None
        ) -> Mask | None:
            if work is not None:
                work.tick()
            transform = Transform(1.0, 0.0, 0.0, 1.0, float(px), float(py))
            if stroke is None:
                mask = rasterizer.fill(path, transform, rule, clip, **kwargs)
            else:
                mask = rasterizer.stroke(path, transform, stroke, clip, **kwargs)
            return check_mask(mask, clip)

        return Painter(fill, x, y, clip, None if work is None else work.tick)

    def _draw_square_border(
        self,
        cmd: DrawBorder,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        colors: tuple[RGBA | None, ...],
    ) -> None:
        """A square border of solid sides as four rectangles."""
        r = cmd.rect
        x0 = _snap(r.x - ox)
        y0 = _snap(r.y - oy)
        x1 = _snap(r.right - ox)
        y1 = _snap(r.bottom - oy)
        wt = _snap(cmd.widths.top)
        wr = _snap(cmd.widths.right)
        wb = _snap(cmd.widths.bottom)
        wl = _snap(cmd.widths.left)
        ct, cr, cb, cl = colors
        st, sr, sb, sl = cmd.styles

        y_top_end = min(y1, y0 + wt)
        y_bot_start = max(y_top_end, y1 - wb)
        if wt > 0 and ct is not None and st not in _NO_BORDER_STYLES:
            self._fill_rect_clipped(x0, y0, x1, y_top_end, ct, clip)
        if wb > 0 and cb is not None and sb not in _NO_BORDER_STYLES:
            self._fill_rect_clipped(x0, y_bot_start, x1, y1, cb, clip)
        if wl > 0 and cl is not None and sl not in _NO_BORDER_STYLES:
            self._fill_rect_clipped(
                x0, y_top_end, min(x1, x0 + wl), y_bot_start, cl, clip
            )
        if wr > 0 and cr is not None and sr not in _NO_BORDER_STYLES:
            self._fill_rect_clipped(
                max(x0 + wl, x1 - wr), y_top_end, x1, y_bot_start, cr, clip
            )

    def _draw_border(
        self,
        cmd: DrawBorder,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> None:
        """A border with corners to join: other styles, two colours or radii."""
        r = cmd.rect
        x0 = _snap(r.x - ox)
        y0 = _snap(r.y - oy)
        x1 = _snap(r.right - ox)
        y1 = _snap(r.bottom - oy)
        inner = (
            max(clip[0], x0),
            max(clip[1], y0),
            min(clip[2], x1),
            min(clip[3], y1),
        )
        if inner[2] <= inner[0] or inner[3] <= inner[1]:
            return
        w, h = x1 - x0, y1 - y0
        e = cmd.widths
        widths = (_snap(e.top), _snap(e.right), _snap(e.bottom), _snap(e.left))
        radii = None if cmd.radii is None else fit_radii(cmd.radii, w, h)
        if radii is None:
            # Sides that come out solid, in one colour wherever two of them
            # meet, need no joins.
            colors = list(cmd.colors)
            for side, (style, color) in enumerate(
                zip(cmd.styles, cmd.colors, strict=True)
            ):
                if color is None or widths[side] <= 0 or style in _NO_BORDER_STYLES:
                    colors[side] = None
                    continue
                kind, shade, _ = normalize_side(style, widths[side], color, side)
                if kind != "solid":
                    break
                colors[side] = shade
            else:
                if all(
                    colors[a] == colors[b]
                    for a, b in ((0, 1), (1, 2), (2, 3), (3, 0))
                    if widths[a] > 0 and widths[b] > 0
                ):
                    self._draw_square_border(cmd, ox, oy, clip, tuple(colors))
                    return
        tick = None if work is None else work.tick
        layers = border_layers(
            w,
            h,
            widths,
            cmd.colors,
            cmd.styles,
            radii,
            self._painter(x0, y0, inner, work),
            (inner[0] - x0, inner[1] - y0, inner[2] - x0, inner[3] - y0),
            tick,
        )
        # Every mask is made by now, so the buffer gets all of the border.
        self._composite(layers, inner)

    def _composite(
        self, layers: list[tuple[RGBA, Mask]], clip: tuple[int, int, int, int]
    ) -> None:
        """Blend masks whose coverage adds up, such as the two sides of a corner.

        Where masks overlap, their coverage is summed before blending, so a
        seam lets no background through and a colour is not applied twice.
        """
        if len(layers) == 1:
            self._blend_mask(layers[0][1], layers[0][0], clip)
            return
        rows: dict[int, list] = {}
        for color, mask in layers:
            for ry, row in enumerate(mask.rows):
                if row:
                    runs = rows.setdefault(mask.y + ry, [])
                    for rx, n, cov in row:
                        runs.append((mask.x + rx, n, cov, color))
        rgba = self.rgba
        stride = self.width * 4
        for y, runs in rows.items():
            runs.sort(key=lambda run: run[0])
            first = 0
            while first < len(runs):
                start, end = runs[first][0], runs[first][0] + runs[first][1]
                last = first + 1
                while last < len(runs) and runs[last][0] < end:
                    end = max(end, runs[last][0] + runs[last][1])
                    last += 1
                if last == first + 1:
                    x, n, cov, color = runs[first]
                    if type(cov) is int:
                        self._fill_run((x, n, cov), y, y + 1, color, clip)
                    else:
                        _blend_pixels(rgba, y * stride + x * 4, cov, *color)
                else:
                    self._blend_sum(
                        y * stride + start * 4, start, end, runs[first:last]
                    )
                first = last

    def _blend_sum(self, index: int, start: int, end: int, runs: list) -> None:
        """Blend one stretch of a row where several runs add up."""
        sums = [[0, 0, 0, 0] for _ in range(end - start)]
        for x, n, cov, color in runs:
            r, g, b, a = color
            for i in range(n):
                c = cov if type(cov) is int else cov[i]
                weight = c * a
                total = sums[x - start + i]
                total[0] += weight * r
                total[1] += weight * g
                total[2] += weight * b
                total[3] += weight
        for offset, (r, g, b, a) in enumerate(sums):
            if a:
                half = a // 2
                _blend_pixels(
                    self.rgba,
                    index + offset * 4,
                    b"\xff",
                    (r + half) // a,
                    (g + half) // a,
                    (b + half) // a,
                    min(255, (a + 127) // 255),
                )

    def _rounded_mask(
        self,
        rect: Rect,
        radii: Radii,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> tuple[Mask | None, tuple[int, int, int, int]]:
        """The coverage of a rounded rectangle and its box inside ``clip``."""
        x0 = _snap(rect.x - ox)
        y0 = _snap(rect.y - oy)
        x1 = _snap(rect.right - ox)
        y1 = _snap(rect.bottom - oy)
        inner = (
            max(clip[0], x0),
            max(clip[1], y0),
            min(clip[2], x1),
            min(clip[3], y1),
        )
        if inner[2] <= inner[0] or inner[3] <= inner[1]:
            return None, (inner[0], inner[1], inner[0], inner[1])
        w, h = x1 - x0, y1 - y0
        painter = self._painter(x0, y0, inner, work)
        return painter.rounded(0, 0, w, h, fit_radii(radii, w, h)), inner

    def _fill_rounded(
        self,
        rect: Rect,
        radii: Radii,
        color: RGBA,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> None:
        if color[3] <= 0:
            return
        mask, inner = self._rounded_mask(rect, radii, ox, oy, clip, work)
        if mask is not None:
            self._blend_mask(mask, color, inner)

    @contextmanager
    def _rounded_clip(
        self,
        rect: Rect,
        radii: Radii,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> Iterator[tuple[int, int, int, int]]:
        """Clip what is drawn inside the block to a rounded rectangle.

        Yields the rectangle to clip to while drawing. The pixels that the
        curve leaves out, wholly or partly, are saved and mixed back.
        """
        mask, inner = self._rounded_mask(rect, radii, ox, oy, clip, work)
        rgba = self.rgba
        stride = self.width * 4
        saved: list[tuple[int, int | bytes, bytes]] = []
        x0, y0, x1, y1 = inner
        for y in range(y0, y1):
            row = None
            if mask is not None and mask.y <= y < mask.y + mask.height:
                row = mask.rows[y - mask.y]
            at = x0
            for rx, n, cov in row or ():
                x = mask.x + rx  # type: ignore[union-attr]
                if x > at:
                    start = y * stride + at * 4
                    saved.append((start, 0, bytes(rgba[start : start + (x - at) * 4])))
                if cov != 255:
                    start = y * stride + x * 4
                    part = cov if type(cov) is bytes else bytes((cov,)) * n
                    saved.append((start, part, bytes(rgba[start : start + n * 4])))
                at = x + n
            if x1 > at:
                start = y * stride + at * 4
                saved.append((start, 0, bytes(rgba[start : start + (x1 - at) * 4])))
        try:
            yield inner
        finally:
            for start, cov, old in saved:
                if type(cov) is int:
                    rgba[start : start + len(old)] = old
                else:
                    _mix_back(rgba, start, cov, old)

    def _draw_fill(
        self,
        cmd: FillRect,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> None:
        r = cmd.rect
        if cmd.radii is not None:
            self._fill_rounded(r, cmd.radii, cmd.color, ox, oy, clip, work)
            return
        self._fill_rect_clipped(
            _snap(r.x - ox),
            _snap(r.y - oy),
            _snap(r.right - ox),
            _snap(r.bottom - oy),
            cmd.color,
            clip,
        )

    def _draw_background(
        self,
        cmd: DrawTiledImage | DrawGradient,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        scale_cache: dict,
        work: _Work | None,
    ) -> None:
        tick = None if work is None else work.tick
        if cmd.radii is None or cmd.clip_rect is None:
            self._draw_tiled_image(cmd, ox, oy, clip, scale_cache, tick)
        else:
            with self._rounded_clip(
                cmd.clip_rect, cmd.radii, ox, oy, clip, work
            ) as inner:
                self._draw_tiled_image(cmd, ox, oy, inner, scale_cache, tick)

    def draw(
        self,
        display_list: DisplayList,
        offset: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """Replay ``display_list`` onto the buffer with scroll ``offset`` subtracted."""
        self._draw(display_list, offset, None)

    def _draw(
        self,
        display_list: DisplayList,
        offset: tuple[float, float],
        work: _Work | None,
    ) -> None:
        """:meth:`draw`, reporting the commands drawn to ``work``."""
        if self.width == 0 or self.height == 0:
            return
        ox = float(offset[0])
        oy = float(offset[1])
        clip_stack: list[tuple[int, int, int, int]] = [(0, 0, self.width, self.height)]
        fonts: dict[int, BitmapFont] = {}
        scale_cache: dict[tuple[int, int, int, tuple[int, int, int, int]], bytes] = {}

        tick = None
        commands: Iterable[object] = display_list
        if work is not None:
            tick = work.tick
            work.every(16)
            work.step(0, len(display_list))
            commands = chain.from_iterable(_slices(display_list, work))
        effects = Effects(self, work)

        def clipped_content(command: object, clip: tuple[int, int, int, int]) -> None:
            if isinstance(command, FillRect):
                self._draw_fill(command, ox, oy, clip, work)
            else:
                self._draw_background(command, ox, oy, clip, scale_cache, work)

        for cmd in commands:
            clip = clip_stack[-1]
            if isinstance(cmd, FillCanvas):
                self._fill_rect_clipped(0, 0, self.width, self.height, cmd.color, clip)
            elif isinstance(cmd, FillRect):
                self._draw_fill(cmd, ox, oy, clip, work)
            elif isinstance(cmd, DrawBorder):
                st, sr, sb, sl = cmd.styles
                ct, cr, cb, cl = cmd.colors
                if (
                    cmd.radii is None
                    and st == sr == sb == sl == "solid"
                    and ct == cr == cb == cl
                ):
                    self._draw_square_border(cmd, ox, oy, clip, cmd.colors)
                else:
                    self._draw_border(cmd, ox, oy, clip, work)
            elif isinstance(cmd, DrawLine):
                x0 = _snap(cmd.start.x - ox)
                x1 = _snap(cmd.end.x - ox)
                th = max(1, _snap(cmd.thickness))
                y0 = _snap(cmd.start.y - oy - th * 0.5)
                if cmd.shadows:
                    effects.line_shadows(cmd, ox, oy, clip)
                self._fill_rect_clipped(x0, y0, x1, y0 + th, cmd.color, clip)
            elif isinstance(cmd, DrawText):
                if cmd.shadows:
                    effects.text_shadows(cmd, ox, oy, clip, fonts)
                self._draw_text(cmd, ox, oy, clip, fonts)
            elif isinstance(cmd, DrawImage):
                if cmd.radii is None:
                    self._draw_image(cmd, ox, oy, clip, scale_cache, tick)
                else:
                    with self._rounded_clip(
                        cmd.clip_rect or cmd.rect, cmd.radii, ox, oy, clip, work
                    ) as inner:
                        self._draw_image(cmd, ox, oy, inner, scale_cache, tick)
            elif isinstance(cmd, DrawTiledImage | DrawGradient):
                self._draw_background(cmd, ox, oy, clip, scale_cache, work)
            elif isinstance(cmd, DrawShadow):
                effects.shadow(cmd, ox, oy, clip)
            elif isinstance(cmd, DrawTextClip):
                effects.text_clip(cmd, ox, oy, clip, fonts, clipped_content)
            elif isinstance(cmd, DrawPath):
                self._draw_path(cmd, ox, oy, clip, work)
            elif isinstance(cmd, PushClip):
                r = cmd.rect
                nx0 = max(clip[0], _snap(r.x - ox))
                ny0 = max(clip[1], _snap(r.y - oy))
                nx1 = min(clip[2], _snap(r.right - ox))
                ny1 = min(clip[3], _snap(r.bottom - oy))
                nx1 = max(nx1, nx0)
                ny1 = max(ny1, ny0)
                clip_stack.append((nx0, ny0, nx1, ny1))
            elif isinstance(cmd, PopClip):
                if len(clip_stack) > 1:
                    clip_stack.pop()
            else:
                raise TypeError(f"unknown display list command {type(cmd).__name__}")
