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
- **Borders**: each visible side is drawn as a rectangle; top and bottom sides
  cover the corners, and left and right sides span between them. Non-solid
  border styles (``double``, ``dashed``, ``dotted``, ``groove``, ``ridge``,
  ``inset``, ``outset``) are currently drawn solid.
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

from ..display_list import (
    RGBA,
    DisplayList,
    DrawBorder,
    DrawImage,
    DrawLine,
    DrawText,
    FillCanvas,
    FillRect,
    PopClip,
    PushClip,
)
from ..fonts.bitmap import BitmapFont, BitmapGlyph, load_spleen_font, parse_font_key
from ..images import Image
from ..images.scale import _resample_region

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


class RasterBackend:
    """Software RGBA rasterizer consuming :class:`DisplayList`s."""

    __slots__ = ("height", "rgba", "width")

    def __init__(
        self,
        width: int,
        height: int,
        background: RGBA = (255, 255, 255, 255),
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
            shear_max = (max(0, top_rel) // 4) * scale if italic else 0

            if gx_base + (glyph.width + 1) * scale + shear_max <= cx0:
                cursor_x += adv
                continue
            if gx_base - shear_max >= cx1:
                break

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
            cursor_x += adv

    def _draw_image(
        self,
        cmd: DrawImage,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        scale_cache: dict[tuple[int, int, int, tuple[int, int, int, int]], bytes],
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
                        img.rgba, img.width, sx0, sy0, sw, sh, dw, dh, 0, 0, dw, dh
                    )
                )
                scale_cache[ckey] = full_scaled
            src_buf: bytes | bytearray = full_scaled
            src_stride = dw * 4
            src_x0 = rx0 * 4
            src_y0 = ry0
        else:
            src_buf = _resample_region(
                img.rgba, img.width, sx0, sy0, sw, sh, dw, dh, rx0, ry0, rw, rh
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
            s_start = (src_y0 + row_i) * src_stride + src_x0
            s_end = s_start + row_bytes
            d_start = (vy0 + row_i) * dst_stride + dst_x0
            row_slice = src_buf[s_start:s_end]
            if row_slice[3::4] == opaque_alpha:
                dst[d_start : d_start + row_bytes] = row_slice
                continue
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
                    dst[dp + 1] = (
                        sg * sa_255 + dst[dp + 1] * da_inv + half
                    ) // out_a_255
                    dst[dp + 2] = (
                        sb * sa_255 + dst[dp + 2] * da_inv + half
                    ) // out_a_255
                    dst[dp + 3] = (out_a_255 + 127) // 255

    def draw(
        self,
        display_list: DisplayList,
        offset: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """Replay ``display_list`` onto the buffer with scroll ``offset`` subtracted."""
        if self.width == 0 or self.height == 0:
            return
        ox = float(offset[0])
        oy = float(offset[1])
        clip_stack: list[tuple[int, int, int, int]] = [(0, 0, self.width, self.height)]
        fonts: dict[int, BitmapFont] = {}
        scale_cache: dict[tuple[int, int, int, tuple[int, int, int, int]], bytes] = {}

        for cmd in display_list:
            clip = clip_stack[-1]
            if isinstance(cmd, FillCanvas):
                self._fill_rect_clipped(0, 0, self.width, self.height, cmd.color, clip)
            elif isinstance(cmd, FillRect):
                r = cmd.rect
                self._fill_rect_clipped(
                    _snap(r.x - ox),
                    _snap(r.y - oy),
                    _snap(r.right - ox),
                    _snap(r.bottom - oy),
                    cmd.color,
                    clip,
                )
            elif isinstance(cmd, DrawBorder):
                r = cmd.rect
                x0 = _snap(r.x - ox)
                y0 = _snap(r.y - oy)
                x1 = _snap(r.right - ox)
                y1 = _snap(r.bottom - oy)
                wt = _snap(cmd.widths.top)
                wr = _snap(cmd.widths.right)
                wb = _snap(cmd.widths.bottom)
                wl = _snap(cmd.widths.left)
                ct, cr, cb, cl = cmd.colors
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
            elif isinstance(cmd, DrawLine):
                x0 = _snap(cmd.start.x - ox)
                x1 = _snap(cmd.end.x - ox)
                th = max(1, _snap(cmd.thickness))
                y0 = _snap(cmd.start.y - oy - th * 0.5)
                self._fill_rect_clipped(x0, y0, x1, y0 + th, cmd.color, clip)
            elif isinstance(cmd, DrawText):
                self._draw_text(cmd, ox, oy, clip, fonts)
            elif isinstance(cmd, DrawImage):
                self._draw_image(cmd, ox, oy, clip, scale_cache)
            elif isinstance(cmd, PushClip):
                r = cmd.rect
                nx0 = max(clip[0], _snap(r.x - ox))
                ny0 = max(clip[1], _snap(r.y - oy))
                nx1 = min(clip[2], _snap(r.right - ox))
                ny1 = min(clip[3], _snap(r.bottom - oy))
                nx1 = max(nx1, nx0)
                ny1 = max(ny1, ny0)
                clip_stack.append((nx0, ny0, nx1, ny1))
            elif isinstance(cmd, PopClip) and len(clip_stack) > 1:
                clip_stack.pop()
