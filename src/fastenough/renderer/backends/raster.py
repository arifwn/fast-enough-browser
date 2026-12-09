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


def _resample_region(
    src_rgba: bytes,
    img_w: int,
    sx0: int,
    sy0: int,
    sw: int,
    sh: int,
    dw: int,
    dh: int,
    rx0: int,
    ry0: int,
    rw: int,
    rh: int,
) -> bytearray:
    """Resample ``(rx0, ry0, rw, rh)`` of ``(dw, dh)`` from ``src_rgba`` in integers."""
    out = bytearray(rw * rh * 4)
    src_stride = img_w * 4
    dst_stride = rw * 4

    if dw == sw and dh == sh:
        copy_len = rw * 4
        x_off = (sx0 + rx0) * 4
        for ry in range(rh):
            s_off = (sy0 + ry0 + ry) * src_stride + x_off
            d_off = ry * dst_stride
            out[d_off : d_off + copy_len] = src_rgba[s_off : s_off + copy_len]
        return out

    # Precompute X-axis sampling plan.
    shrink_x = dw < sw
    if shrink_x:
        x_ranges: list[tuple[int, int]] = []
        for dx in range(rx0, rx0 + rw):
            xs = (dx * sw) // dw
            xe = ((dx + 1) * sw + dw - 1) // dw
            if xe <= xs:
                xe = xs + 1
            xe = min(xe, sw)
            x_ranges.append((sx0 + xs, sx0 + xe))
    else:
        x_bilin: list[tuple[int, int, int]] = []
        max_u = (sw - 1) * 256
        for dx in range(rx0, rx0 + rw):
            u = ((2 * dx + 1) * sw * 256) // (2 * dw) - 128
            if u < 0:
                u = 0
            elif u > max_u:
                u = max_u
            ix0 = u >> 8
            ix1 = ix0 + 1 if ix0 + 1 < sw else ix0
            x_bilin.append((sx0 + ix0, sx0 + ix1, u & 255))

    shrink_y = dh < sh
    if shrink_y:
        y_ranges: list[tuple[int, int]] = []
        for dy in range(ry0, ry0 + rh):
            ys = (dy * sh) // dh
            ye = ((dy + 1) * sh + dh - 1) // dh
            if ye <= ys:
                ye = ys + 1
            ye = min(ye, sh)
            y_ranges.append((sy0 + ys, sy0 + ye))
    else:
        y_bilin: list[tuple[int, int, int]] = []
        max_v = (sh - 1) * 256
        for dy in range(ry0, ry0 + rh):
            v = ((2 * dy + 1) * sh * 256) // (2 * dh) - 128
            if v < 0:
                v = 0
            elif v > max_v:
                v = max_v
            iy0 = v >> 8
            iy1 = iy0 + 1 if iy0 + 1 < sh else iy0
            y_bilin.append((sy0 + iy0, sy0 + iy1, v & 255))

    # Fast path: 2D box filter (both axes shrinking).
    if shrink_x and shrink_y:
        for ry, (ys, ye) in enumerate(y_ranges):
            d_off = ry * dst_stride
            for rx, (xs, xe) in enumerate(x_ranges):
                r_acc = g_acc = b_acc = a_acc = 0
                cnt = (ye - ys) * (xe - xs)
                for sy in range(ys, ye):
                    row_base = sy * src_stride
                    for sx in range(xs, xe):
                        p = row_base + sx * 4
                        a = src_rgba[p + 3]
                        if a:
                            r_acc += src_rgba[p] * a
                            g_acc += src_rgba[p + 1] * a
                            b_acc += src_rgba[p + 2] * a
                            a_acc += a
                dp = d_off + rx * 4
                if a_acc == 0:
                    continue
                out_a = (a_acc + (cnt >> 1)) // cnt
                half_a = a_acc >> 1
                r = (r_acc + half_a) // a_acc
                g = (g_acc + half_a) // a_acc
                b = (b_acc + half_a) // a_acc
                out[dp] = min(r, 255)
                out[dp + 1] = min(g, 255)
                out[dp + 2] = min(b, 255)
                out[dp + 3] = min(out_a, 255)
        return out

    # Fast path: 2D bilinear (both axes enlarging or 1:1).
    if not shrink_x and not shrink_y:
        for ry, (iy0, iy1, fy) in enumerate(y_bilin):
            ify = 256 - fy
            row0 = iy0 * src_stride
            row1 = iy1 * src_stride
            d_off = ry * dst_stride
            for rx, (ix0, ix1, fx) in enumerate(x_bilin):
                ifx = 256 - fx
                w00 = ifx * ify
                w10 = fx * ify
                w01 = ifx * fy
                w11 = fx * fy
                p00 = row0 + ix0 * 4
                p10 = row0 + ix1 * 4
                p01 = row1 + ix0 * 4
                p11 = row1 + ix1 * 4
                a00 = src_rgba[p00 + 3] * w00
                a10 = src_rgba[p10 + 3] * w10
                a01 = src_rgba[p01 + 3] * w01
                a11 = src_rgba[p11 + 3] * w11
                a_acc = a00 + a10 + a01 + a11
                dp = d_off + rx * 4
                if a_acc == 0:
                    continue
                r_acc = (
                    src_rgba[p00] * a00
                    + src_rgba[p10] * a10
                    + src_rgba[p01] * a01
                    + src_rgba[p11] * a11
                )
                g_acc = (
                    src_rgba[p00 + 1] * a00
                    + src_rgba[p10 + 1] * a10
                    + src_rgba[p01 + 1] * a01
                    + src_rgba[p11 + 1] * a11
                )
                b_acc = (
                    src_rgba[p00 + 2] * a00
                    + src_rgba[p10 + 2] * a10
                    + src_rgba[p01 + 2] * a01
                    + src_rgba[p11 + 2] * a11
                )
                out_a = (a_acc + 32768) >> 16
                half_a = a_acc >> 1
                r = (r_acc + half_a) // a_acc
                g = (g_acc + half_a) // a_acc
                b = (b_acc + half_a) // a_acc
                out[dp] = min(r, 255)
                out[dp + 1] = min(g, 255)
                out[dp + 2] = min(b, 255)
                out[dp + 3] = min(out_a, 255)
        return out

    # Mixed axes: one shrinks (box), one enlarges (bilinear).
    for ry in range(rh):
        d_off = ry * dst_stride
        if shrink_y:
            ys, ye = y_ranges[ry]
            y_pairs = [(sy, 1) for sy in range(ys, ye)]
            y_den = ye - ys
        else:
            iy0, iy1, fy = y_bilin[ry]
            y_pairs = [(iy0, 256 - fy), (iy1, fy)]
            y_den = 256
        for rx in range(rw):
            if shrink_x:
                xs, xe = x_ranges[rx]
                x_pairs = [(sx, 1) for sx in range(xs, xe)]
                x_den = xe - xs
            else:
                ix0, ix1, fx = x_bilin[rx]
                x_pairs = [(ix0, 256 - fx), (ix1, fx)]
                x_den = 256
            total_w = x_den * y_den
            r_acc = g_acc = b_acc = a_acc = 0
            for sy, wy in y_pairs:
                row_base = sy * src_stride
                for sx, wx in x_pairs:
                    w = wx * wy
                    p = row_base + sx * 4
                    wa = src_rgba[p + 3] * w
                    if wa:
                        r_acc += src_rgba[p] * wa
                        g_acc += src_rgba[p + 1] * wa
                        b_acc += src_rgba[p + 2] * wa
                        a_acc += wa
            dp = d_off + rx * 4
            if a_acc == 0:
                continue
            out_a = (a_acc + (total_w >> 1)) // total_w
            half_a = a_acc >> 1
            r = (r_acc + half_a) // a_acc
            g = (g_acc + half_a) // a_acc
            b = (b_acc + half_a) // a_acc
            out[dp] = min(r, 255)
            out[dp + 1] = min(g, 255)
            out[dp + 2] = min(b, 255)
            out[dp + 3] = min(out_a, 255)
    return out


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
