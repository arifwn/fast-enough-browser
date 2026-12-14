"""Deterministic integer RGBA image cropping and scaling."""

from __future__ import annotations

import math
from collections.abc import Callable

from ..geometry import Rect
from . import Image

__all__ = ["scale_image"]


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
    tick: Callable[[], object] | None = None,
) -> bytearray:
    """Resample ``(rx0, ry0, rw, rh)`` of ``(dw, dh)`` from ``src_rgba`` in integers.

    ``tick`` is called for every output row that takes time.
    """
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
            if tick is not None:
                tick()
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
            if tick is not None:
                tick()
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
        if tick is not None:
            tick()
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


def _resolve_source_rect(image: Image, source: Rect) -> tuple[int, int, int, int]:
    """Snap and clamp ``source`` to ``(sx0, sy0, sx1, sy1)`` in image pixels."""
    if source.width <= 0.0 or source.height <= 0.0:
        raise ValueError(
            f"source rect must have positive width and height, got {source!r}"
        )
    if source.x >= image.width or source.right <= 0.0:
        raise ValueError(f"source rect {source!r} is outside image bounds")
    if source.y >= image.height or source.bottom <= 0.0:
        raise ValueError(f"source rect {source!r} is outside image bounds")

    sx0 = max(0, min(image.width, math.floor(source.x + 0.5)))
    sy0 = max(0, min(image.height, math.floor(source.y + 0.5)))
    sx1 = max(sx0, min(image.width, math.floor(source.right + 0.5)))
    sy1 = max(sy0, min(image.height, math.floor(source.bottom + 0.5)))

    if sx1 == sx0:
        if sx0 >= image.width:
            sx0 = image.width - 1
            sx1 = image.width
        else:
            sx1 = sx0 + 1
    if sy1 == sy0:
        if sy0 >= image.height:
            sy0 = image.height - 1
            sy1 = image.height
        else:
            sy1 = sy0 + 1

    return sx0, sy0, sx1, sy1


def scale_image(
    image: Image,
    width: int,
    height: int,
    *,
    source: Rect | None = None,
) -> Image:
    """Crop ``source`` (or the full ``image``) and scale it to ``width`` x ``height``.

    Uses a deterministic integer box filter when shrinking and bilinear
    interpolation when enlarging.
    """
    if width < 0 or height < 0:
        raise ValueError(f"target dimensions must be >= 0, got {width}x{height}")
    if width == 0 or height == 0:
        return Image(width, height, b"")
    if image.width <= 0 or image.height <= 0:
        raise ValueError(
            f"source image must be non-empty, got {image.width}x{image.height}"
        )

    if source is None:
        sx0, sy0, sx1, sy1 = 0, 0, image.width, image.height
    else:
        sx0, sy0, sx1, sy1 = _resolve_source_rect(image, source)

    sw = sx1 - sx0
    sh = sy1 - sy0
    if (
        sx0 == 0
        and sy0 == 0
        and sw == image.width
        and sh == image.height
        and width == image.width
        and height == image.height
    ):
        return image

    out = _resample_region(
        image.rgba, image.width, sx0, sy0, sw, sh, width, height, 0, 0, width, height
    )
    return Image(width, height, bytes(out))
