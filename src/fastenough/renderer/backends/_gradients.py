"""Pixels of a :class:`~..display_list.Gradient` (6d-2b).

Each pixel takes the colour at its centre, as Chrome does (hard stops are not
anti-aliased). Chrome also dithers; this does not, so the two differ by one or
two levels of noise. A gradient along an axis is computed for one row or one
column and copied. Any other one is read from a ramp of colours built once
for the range of the gradient line that the pixels asked for reach, so a
gradient a billion pixels long is as exact where it shows as a short one.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable

from fastenough.css import values

from ..display_list import Gradient, PathGradient, channel_byte

__all__ = [
    "blend_path_gradient_mask",
    "color_at",
    "gradient_pixels",
    "gradient_tiled_pixels",
    "path_gradient_solid",
]

#: Most entries of a colour ramp.
_RAMP = 16384


def _sampler(gradient: Gradient | PathGradient) -> Callable[[float], bytes]:
    """The colour, as straight RGBA bytes, at an offset on the gradient line."""
    stops = gradient.stops
    offsets = [stop.offset for stop in stops]
    space = gradient.space
    hue = getattr(gradient, "hue", "shorter")
    opacity = getattr(gradient, "opacity", 1.0)
    first, last = offsets[0], offsets[-1]
    period = last - first
    repeating = getattr(gradient, "repeating", False) and period > 0.0
    memo: dict[tuple[int, int], bytes] = {}

    def convert(channels: tuple, alpha: float | None) -> bytes:
        a = (0.0 if alpha is None else alpha) * opacity
        if space == "srgb":
            r, g, b = (255.0 * (v or 0.0) for v in channels)
        else:
            color = values.convert_color(
                values.ColorFunction(space, channels, a), "srgb"
            )
            if isinstance(color, values.Color):
                r, g, b = color.r, color.g, color.b
            else:
                r, g, b = (255.0 * (v or 0.0) for v in color.channels)
        return bytes(
            (channel_byte(r), channel_byte(g), channel_byte(b), channel_byte(a * 255.0))
        )

    def stop_color(i: int) -> bytes:
        color = memo.get((i, -1))
        if color is None:
            color = memo[i, -1] = convert(stops[i].channels, stops[i].alpha)
        return color

    def sample(t: float) -> bytes:
        if repeating:
            t = first + (t - first) % period
        i = bisect_right(offsets, t) - 1
        if i < 0:
            return stop_color(0)
        if i >= len(stops) - 1:
            return stop_color(len(stops) - 1)
        a, b = stops[i], stops[i + 1]
        span = b.offset - a.offset
        p = (t - a.offset) / span
        # 1/4096 of a segment is well below a colour level.
        key = (i, int(p * 4096.0 + 0.5))
        color = memo.get(key)
        if color is None:
            channels, alpha = values.interpolate_colors(
                (a.channels, a.alpha),
                (b.channels, b.alpha),
                key[1] / 4096.0,
                space,
                hue,
            )
            color = convert(channels, alpha)
            if len(memo) < 1 << 16:
                memo[key] = color
        return color

    return sample


def color_at(gradient: Gradient, offset: float) -> bytes:
    """The straight RGBA colour at ``offset`` on the gradient line."""
    return _sampler(gradient)(offset)


def _ramp(
    gradient: Gradient, lo: float, hi: float, pixels: float
) -> tuple[list[bytes], float, float]:
    """``(table, lo, scale)``: offset ``t`` is at ``int((t - lo) * scale) + 1``,
    and the two ends of the table are the colours outside ``lo`` to ``hi``."""
    sample = _sampler(gradient)
    first, last = gradient.stops[0].offset, gradient.stops[-1].offset
    if gradient.repeating:
        lo, hi = first, last
    else:
        lo, hi = max(lo, first), min(hi, last)
    if not hi > lo:
        # All of it is on one side of the stops, or at one place.
        # A step at ``lo``.
        return [sample(lo - 1e-9), sample(lo)], lo, 1e30
    size = max(2, int(min(_RAMP, pixels * (hi - lo) * 4.0 + 2.0)))
    step = (hi - lo) / size
    table = [sample(lo - 1e-9)]
    table.extend(sample(lo + (i + 0.5) * step) for i in range(size))
    table.append(sample(hi))
    return table, lo, size / (hi - lo)


def gradient_pixels(
    gradient: Gradient,
    scale_x: float,
    scale_y: float,
    x0: int,
    y0: int,
    width: int,
    height: int,
    tick: Callable[[], object] | None = None,
) -> bytes:
    """``width * height`` RGBA pixels of the tile, starting at pixel ``(x0, y0)``.

    ``scale_x`` and ``scale_y`` are device pixels per CSS pixel of the tile.
    """
    if width <= 0 or height <= 0:
        return b""
    if len(gradient.stops) == 1:
        return _sampler(gradient)(0.0) * (width * height)
    xs = [(x0 + i + 0.5) / scale_x for i in range(width)]
    ys = [(y0 + j + 0.5) / scale_y for j in range(height)]
    rows: list[bytes] = []
    kind = gradient.kind
    if kind == "linear":
        ax, ay, bx, by = gradient.geometry
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        if not 0.0 < length2 < math.inf:
            return _sampler(gradient)(gradient.stops[-1].offset) * (width * height)
        kx, ky = dx / length2, dy / length2
        if ky == 0.0 or kx == 0.0:
            sample = _sampler(gradient)
            if ky == 0.0:
                row = b"".join([sample((x - ax) * kx) for x in xs])
                return row * height
            for j, y in enumerate(ys):
                if tick is not None and not j & 63:
                    tick()
                rows.append(sample((y - ay) * ky) * width)
            return b"".join(rows)
        corners = [
            (x - ax) * kx + (y - ay) * ky
            for x in (xs[0], xs[-1])
            for y in (ys[0], ys[-1])
        ]
        table, lo, scale = _ramp(
            gradient, min(corners), max(corners), math.sqrt(length2) * scale_x
        )
        top = len(table) - 1
        period = gradient.stops[-1].offset - lo
        for j, y in enumerate(ys):
            if tick is not None and not j & 15:
                tick()
            if gradient.repeating:
                t0 = (y - ay) * ky - ax * kx - lo
                rows.append(
                    b"".join(
                        [
                            table[min(top - 1, int((t0 + x * kx) % period * scale) + 1)]
                            for x in xs
                        ]
                    )
                )
                continue
            base = ((y - ay) * ky - ax * kx - lo) * scale
            k = kx * scale
            rows.append(
                b"".join(
                    [
                        table[top]
                        if (v := base + x * k) >= top - 1
                        else table[0 if v < 0.0 else int(v) + 1]
                        for x in xs
                    ]
                )
            )
        return b"".join(rows)
    if kind == "radial":
        cx, cy, rx, ry = gradient.geometry
        u2 = [((x - cx) / rx) ** 2 for x in xs]
        v2 = [((y - cy) / ry) ** 2 for y in ys]
        far = math.sqrt(max(u2[0], u2[-1]) + max(v2[0], v2[-1]))
        table, lo, scale = _ramp(gradient, 0.0, far, rx * scale_x)
        repeat = gradient.repeating
        top = len(table) - 1
        sqrt = math.sqrt
        period = gradient.stops[-1].offset - lo
        cache: dict[float, bytes] = {}
        for j, v in enumerate(v2):
            if tick is not None and not j & 15:
                tick()
            row = cache.get(v)
            if row is None:
                if repeat:
                    row = b"".join(
                        [
                            table[
                                min(
                                    top - 1,
                                    int((sqrt(u + v) - lo) % period * scale) + 1,
                                )
                            ]
                            for u in u2
                        ]
                    )
                else:
                    row = b"".join(
                        [
                            table[top]
                            if (i := (sqrt(u + v) - lo) * scale) >= top - 1
                            else table[0 if i < 0.0 else int(i) + 1]
                            for u in u2
                        ]
                    )
                cache[v] = row
            rows.append(row)
        return b"".join(rows)
    cx, cy, degrees = gradient.geometry
    far = math.hypot(
        max(abs(xs[0] - cx), abs(xs[-1] - cx)), max(abs(ys[0] - cy), abs(ys[-1] - cy))
    )
    table, lo, scale = _ramp(gradient, 0.0, 1.0, min(far * scale_x * 6.3, 4096.0))
    repeat = gradient.repeating
    period = gradient.stops[-1].offset - lo
    top = len(table) - 1
    atan2 = math.atan2
    turn = 1.0 / math.tau
    start = degrees / 360.0
    dxs = [x - cx for x in xs]
    for j, y in enumerate(ys):
        if tick is not None and not j & 15:
            tick()
        up = cy - y
        if repeat:
            row = b"".join(
                [
                    table[
                        min(
                            top - 1,
                            int(
                                ((atan2(d, up) * turn - start) % 1.0 - lo)
                                % period
                                * scale
                            )
                            + 1,
                        )
                    ]
                    for d in dxs
                ]
            )
        else:
            row = b"".join(
                [
                    table[top]
                    if (i := ((atan2(d, up) * turn - start) % 1.0 - lo) * scale)
                    >= top - 1
                    else table[0 if i < 0.0 else int(i) + 1]
                    for d in dxs
                ]
            )
        rows.append(row)
    return b"".join(rows)


def _axis_tile_spans(
    p: int, f0: float, ft: float, fs: float, rep: bool
) -> tuple[tuple[float, float, float], ...]:
    """Return ``((u0, u1, weight), ...)`` intervals in ``[0, ft)`` for pixel ``[p, p + 1)``."""
    if not rep:
        a = max(float(p), f0)
        b = min(float(p + 1), f0 + ft)
        if b <= a:
            return ()
        return ((a - f0, b - f0, b - a),)
    d0 = p - f0
    if fs == 0.0:
        if ft >= 1.0:
            m = d0 % ft
            if m + 1.0 <= ft:
                return ((m, m + 1.0, 1.0),)
            w1 = ft - m
            return ((m, ft, w1), (0.0, 1.0 - w1, 1.0 - w1))
        return tuple(((u := (d0 + (k + 0.5) * 0.25) % ft), u, 0.25) for k in range(4))
    step = ft + fs
    k0 = math.floor(d0 / step)
    k1 = math.floor((d0 + 1.0 - 1e-12) / step)
    out: list[tuple[float, float, float]] = []
    for k in range(k0, k1 + 1):
        a = max(d0, k * step) - k * step
        b = min(d0 + 1.0, k * step + ft) - k * step
        if b > a:
            out.append((a, b, b - a))
    return tuple(out)


def _sample_1d_spans(
    spans_list: list[tuple[tuple[float, float, float], ...]],
    sample: Callable[[float], bytes],
    origin: float,
    inv_len: float,
) -> list[tuple[float, float, float, float] | None]:
    """Sample a 1D axis-aligned gradient over per-pixel spans with AA at hard stops."""
    cols: list[tuple[float, float, float, float] | None] = []
    for sp in spans_list:
        if not sp:
            cols.append(None)
            continue
        r_a = g_a = b_a = a_a = 0.0
        for u0, u1, wt in sp:
            if u1 <= u0:
                c = sample((u0 - origin) * inv_len)
                ca = c[3] * wt
                if ca:
                    r_a += c[0] * ca
                    g_a += c[1] * ca
                    b_a += c[2] * ca
                    a_a += ca
                continue
            c0 = sample((u0 - origin) * inv_len)
            c1 = sample((u1 - 1e-6 - origin) * inv_len)
            if c0 == c1:
                ca = c0[3] * wt
                if ca:
                    r_a += c0[0] * ca
                    g_a += c0[1] * ca
                    b_a += c0[2] * ca
                    a_a += ca
            elif max(abs(c0[i] - c1[i]) for i in range(4)) <= 4:
                cm = sample((0.5 * (u0 + u1) - origin) * inv_len)
                ca = cm[3] * wt
                if ca:
                    r_a += cm[0] * ca
                    g_a += cm[1] * ca
                    b_a += cm[2] * ca
                    a_a += ca
            else:
                sw = wt * 0.125
                step = (u1 - u0) * 0.125
                for k in range(8):
                    ck = sample((u0 + (k + 0.5) * step - origin) * inv_len)
                    ca = ck[3] * sw
                    if ca:
                        r_a += ck[0] * ca
                        g_a += ck[1] * ca
                        b_a += ck[2] * ca
                        a_a += ca
        if a_a > 0.0:
            cols.append((r_a / a_a, g_a / a_a, b_a / a_a, a_a))
        else:
            cols.append(None)
    return cols


def gradient_tiled_pixels(
    gradient: Gradient,
    fx0: float,
    fy0: float,
    ftw: float,
    fth: float,
    fsx: float,
    fsy: float,
    repeat_x: bool,
    repeat_y: bool,
    vx0: int,
    vy0: int,
    vx1: int,
    vy1: int,
    tick: Callable[[], object] | None = None,
) -> bytes:
    """RGBA pixels for ``[vx0, vx1) x [vy0, vy1)`` of a fractional gradient tile."""
    w = vx1 - vx0
    h = vy1 - vy0
    if w <= 0 or h <= 0 or ftw <= 0.0 or fth <= 0.0:
        return b""

    x_spans = [_axis_tile_spans(px, fx0, ftw, fsx, repeat_x) for px in range(vx0, vx1)]
    y_spans = [_axis_tile_spans(py, fy0, fth, fsy, repeat_y) for py in range(vy0, vy1)]

    if len(gradient.stops) == 1:
        solid = _sampler(gradient)(0.0)
        return _blend_uniform_tiled(solid, x_spans, y_spans, w, h, tick)

    kind = gradient.kind
    repeat = gradient.repeating
    if kind == "linear":
        ax, ay, bx, by = gradient.geometry
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        if not 0.0 < length2 < math.inf:
            solid = _sampler(gradient)(gradient.stops[-1].offset)
            return _blend_uniform_tiled(solid, x_spans, y_spans, w, h, tick)
        kx, ky = dx / length2, dy / length2
        if ky == 0.0:
            row_cols = _sample_1d_spans(x_spans, _sampler(gradient), ax, kx)
            out = bytearray(w * h * 4)
            row_stride = w * 4
            for ry, ysp in enumerate(y_spans):
                if tick is not None and not ry & 63:
                    tick()
                if not ysp:
                    continue
                wy = sum(wt for _, _, wt in ysp)
                row_off = ry * row_stride
                for rx, col in enumerate(row_cols):
                    if col is None:
                        continue
                    dp = row_off + rx * 4
                    out[dp] = min(255, int(col[0] + 0.5))
                    out[dp + 1] = min(255, int(col[1] + 0.5))
                    out[dp + 2] = min(255, int(col[2] + 0.5))
                    out[dp + 3] = min(255, int(col[3] * wy + 0.5))
            return bytes(out)
        if kx == 0.0:
            col_cols = _sample_1d_spans(y_spans, _sampler(gradient), ay, ky)
            xcov = [sum(wt for _, _, wt in xsp) for xsp in x_spans]
            out = bytearray(w * h * 4)
            row_stride = w * 4
            for ry, col in enumerate(col_cols):
                if tick is not None and not ry & 63:
                    tick()
                if col is None:
                    continue
                r, g, b, a = col
                ri = min(255, int(r + 0.5))
                gi = min(255, int(g + 0.5))
                bi = min(255, int(b + 0.5))
                row_off = ry * row_stride
                for rx, wx in enumerate(xcov):
                    if wx <= 0.0:
                        continue
                    dp = row_off + rx * 4
                    out[dp] = ri
                    out[dp + 1] = gi
                    out[dp + 2] = bi
                    out[dp + 3] = min(255, int(a * wx + 0.5))
            return bytes(out)

        corners = [
            (u - ax) * kx + (v - ay) * ky for u in (0.0, ftw) for v in (0.0, fth)
        ]
        table, lo, scale = _ramp(
            gradient, min(corners), max(corners), math.sqrt(length2)
        )
        top = len(table) - 1
        period = gradient.stops[-1].offset - lo
        if repeat:

            def eval_pt(u: float, v: float) -> bytes:
                t = (u - ax) * kx + (v - ay) * ky
                return table[min(top - 1, int((t - lo) % period * scale) + 1)]

        else:

            def eval_pt(u: float, v: float) -> bytes:
                idx = ((u - ax) * kx + (v - ay) * ky - lo) * scale
                if idx >= top - 1:
                    return table[top]
                return table[0 if idx < 0.0 else int(idx) + 1]

    elif kind == "radial":
        cx, cy, rx, ry = gradient.geometry
        far = math.hypot(
            max(abs(cx), abs(ftw - cx)) / rx,
            max(abs(cy), abs(fth - cy)) / ry,
        )
        table, lo, scale = _ramp(gradient, 0.0, far, max(rx, ry))
        top = len(table) - 1
        period = gradient.stops[-1].offset - lo
        inv_rx2 = 1.0 / (rx * rx)
        inv_ry2 = 1.0 / (ry * ry)
        sqrt = math.sqrt
        if repeat:

            def eval_pt(u: float, v: float) -> bytes:
                d = sqrt((u - cx) ** 2 * inv_rx2 + (v - cy) ** 2 * inv_ry2)
                return table[min(top - 1, int((d - lo) % period * scale) + 1)]

        else:

            def eval_pt(u: float, v: float) -> bytes:
                idx = (
                    sqrt((u - cx) ** 2 * inv_rx2 + (v - cy) ** 2 * inv_ry2) - lo
                ) * scale
                if idx >= top - 1:
                    return table[top]
                return table[0 if idx < 0.0 else int(idx) + 1]

    else:
        cx, cy, degrees = gradient.geometry
        far = max(ftw, fth)
        table, lo, scale = _ramp(gradient, 0.0, 1.0, min(far * 6.3, 4096.0))
        top = len(table) - 1
        period = gradient.stops[-1].offset - lo
        atan2 = math.atan2
        turn = 1.0 / math.tau
        start = degrees / 360.0
        if repeat:

            def eval_pt(u: float, v: float) -> bytes:
                t = (atan2(u - cx, cy - v) * turn - start) % 1.0
                return table[min(top - 1, int((t - lo) % period * scale) + 1)]

        else:

            def eval_pt(u: float, v: float) -> bytes:
                idx = (((atan2(u - cx, cy - v) * turn - start) % 1.0) - lo) * scale
                if idx >= top - 1:
                    return table[top]
                return table[0 if idx < 0.0 else int(idx) + 1]

    out = bytearray(w * h * 4)
    row_stride = w * 4
    for ry, ysp in enumerate(y_spans):
        if tick is not None and not ry & 15:
            tick()
        if not ysp:
            continue
        row_off = ry * row_stride
        full_y = len(ysp) == 1 and ysp[0][2] == 1.0 and ysp[0][1] > ysp[0][0]
        for rx, xsp in enumerate(x_spans):
            if not xsp:
                continue
            dp = row_off + rx * 4
            if full_y and len(xsp) == 1 and xsp[0][2] == 1.0 and xsp[0][1] > xsp[0][0]:
                u0, u1, _ = xsp[0]
                v0, v1, _ = ysp[0]
                c00 = eval_pt(u0 + 0.05, v0 + 0.05)
                c10 = eval_pt(u1 - 0.05, v0 + 0.05)
                c01 = eval_pt(u0 + 0.05, v1 - 0.05)
                c11 = eval_pt(u1 - 0.05, v1 - 0.05)
                if c00 == c10 == c01 == c11:
                    out[dp : dp + 4] = c00
                    continue
                if (
                    max(
                        max(abs(c00[i] - c11[i]) for i in range(4)),
                        max(abs(c10[i] - c01[i]) for i in range(4)),
                    )
                    <= 6
                ):
                    out[dp : dp + 4] = eval_pt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
                    continue
                r_a = g_a = b_a = a_a = 0.0
                for sy in range(4):
                    vv = v0 + (sy + 0.5) * 0.25
                    for sx in range(4):
                        c = eval_pt(u0 + (sx + 0.5) * 0.25, vv)
                        ca = c[3]
                        if ca:
                            r_a += c[0] * ca
                            g_a += c[1] * ca
                            b_a += c[2] * ca
                            a_a += ca
                if a_a > 0.0:
                    out[dp] = min(255, int(r_a / a_a + 0.5))
                    out[dp + 1] = min(255, int(g_a / a_a + 0.5))
                    out[dp + 2] = min(255, int(b_a / a_a + 0.5))
                    out[dp + 3] = min(255, int(a_a * 0.0625 + 0.5))
            else:
                _accum_grad_pixel(out, dp, eval_pt, xsp, ysp)
    return bytes(out)


def _blend_uniform_tiled(
    solid: bytes,
    x_spans: list[tuple[tuple[float, float, float], ...]],
    y_spans: list[tuple[tuple[float, float, float], ...]],
    w: int,
    h: int,
    tick: Callable[[], object] | None,
) -> bytes:
    """Fill fractional-coverage tiled pixels for a single-colour gradient."""
    sr, sg, sb, sa = solid
    if sa == 0:
        return b"\x00" * (w * h * 4)
    xcov = [sum(wt for _, _, wt in xsp) for xsp in x_spans]
    ycov = [sum(wt for _, _, wt in ysp) for ysp in y_spans]
    out = bytearray(w * h * 4)
    row_stride = w * 4
    for ry, wy in enumerate(ycov):
        if tick is not None and not ry & 63:
            tick()
        if wy <= 0.0:
            continue
        row_off = ry * row_stride
        for rx, wx in enumerate(xcov):
            if wx <= 0.0:
                continue
            dp = row_off + rx * 4
            out[dp] = sr
            out[dp + 1] = sg
            out[dp + 2] = sb
            out[dp + 3] = min(255, int(sa * wx * wy + 0.5))
    return bytes(out)


def _accum_grad_pixel(
    out: bytearray,
    dp: int,
    eval_pt: Callable[[float, float], bytes],
    xsp: tuple[tuple[float, float, float], ...],
    ysp: tuple[tuple[float, float, float], ...],
) -> None:
    r_a = g_a = b_a = a_a = 0.0
    for v0, v1, wy in ysp:
        vy_span = v1 - v0
        for u0, u1, wx in xsp:
            ux_span = u1 - u0
            wxy = wx * wy
            if ux_span <= 0.0 or vy_span <= 0.0:
                c = eval_pt(u0, v0)
                ca = c[3] * wxy
                if ca:
                    r_a += c[0] * ca
                    g_a += c[1] * ca
                    b_a += c[2] * ca
                    a_a += ca
                continue
            c00 = eval_pt(u0 + 0.01 * ux_span, v0 + 0.01 * vy_span)
            c11 = eval_pt(u1 - 0.01 * ux_span, v1 - 0.01 * vy_span)
            if c00 == c11:
                ca = c00[3] * wxy
                if ca:
                    r_a += c00[0] * ca
                    g_a += c00[1] * ca
                    b_a += c00[2] * ca
                    a_a += ca
            else:
                sw = wxy * 0.0625
                for sy in range(4):
                    vv = v0 + (sy + 0.5) * 0.25 * vy_span
                    for sx in range(4):
                        c = eval_pt(u0 + (sx + 0.5) * 0.25 * ux_span, vv)
                        ca = c[3] * sw
                        if ca:
                            r_a += c[0] * ca
                            g_a += c[1] * ca
                            b_a += c[2] * ca
                            a_a += ca
    if a_a > 0.0:
        out[dp] = min(255, int(r_a / a_a + 0.5))
        out[dp + 1] = min(255, int(g_a / a_a + 0.5))
        out[dp + 2] = min(255, int(b_a / a_a + 0.5))
        out[dp + 3] = min(255, int(a_a + 0.5))


def _srgb_linear_channel(v: float) -> float:
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    if v <= 0.0031308:
        return 12.92 * v
    return 1.055 * (v ** (1.0 / 2.4)) - 0.055


def _svg_sampler(pg: PathGradient) -> Callable[[float], bytes]:
    """The colour, as straight RGBA bytes, at an offset on an SVG gradient.

    SVG interpolates stop colour channels unpremultiplied in ``pg.space``
    (``srgb`` or ``srgb-linear``) and interpolates stop alpha linearly.
    """
    stops = pg.stops
    offsets = [stop.offset for stop in stops]
    is_linear = pg.space == "srgb-linear"
    opacity = pg.opacity

    def pack(channels: tuple[float | None, ...], alpha: float) -> bytes:
        r = float(channels[0] or 0.0)
        g = float(channels[1] or 0.0)
        b = float(channels[2] or 0.0)
        if is_linear:
            r = _srgb_linear_channel(r)
            g = _srgb_linear_channel(g)
            b = _srgb_linear_channel(b)
        return bytes(
            (
                channel_byte(r * 255.0),
                channel_byte(g * 255.0),
                channel_byte(b * 255.0),
                channel_byte(alpha * opacity * 255.0),
            )
        )

    def stop_rgba(i: int) -> bytes:
        s = stops[i]
        return pack(s.channels, 1.0 if s.alpha is None else float(s.alpha))

    def sample(t: float) -> bytes:
        i = bisect_right(offsets, t) - 1
        if i < 0:
            return stop_rgba(0)
        if i >= len(stops) - 1:
            return stop_rgba(len(stops) - 1)
        a, b = stops[i], stops[i + 1]
        span = b.offset - a.offset
        if span <= 0.0:
            return stop_rgba(i + 1)
        p = (t - a.offset) / span
        ac, bc = a.channels, b.channels
        r = float(ac[0] or 0.0) + p * (float(bc[0] or 0.0) - float(ac[0] or 0.0))
        g = float(ac[1] or 0.0) + p * (float(bc[1] or 0.0) - float(ac[1] or 0.0))
        bl = float(ac[2] or 0.0) + p * (float(bc[2] or 0.0) - float(ac[2] or 0.0))
        aa = 1.0 if a.alpha is None else float(a.alpha)
        ba = 1.0 if b.alpha is None else float(b.alpha)
        return pack((r, g, bl), aa + p * (ba - aa))

    return sample


def path_gradient_solid(pg: PathGradient) -> tuple[int, int, int, int] | None:
    """Return an RGBA tuple if ``pg`` collapses to a single solid colour, else ``None``."""
    stops = pg.stops
    if not stops or pg.opacity <= 0.0:
        return (0, 0, 0, 0)
    if len(stops) == 1:
        c = _svg_sampler(pg)(0.0)
        return (c[0], c[1], c[2], c[3])
    if pg.kind == "linear":
        x1, y1, x2, y2 = pg.geometry
        dx, dy = x2 - x1, y2 - y1
        if not 0.0 < (dx * dx + dy * dy) < math.inf:
            c = _svg_sampler(pg)(stops[-1].offset)
            return (c[0], c[1], c[2], c[3])
    elif pg.kind == "radial":
        _, _, r, _, _, fr = pg.geometry
        if r <= 0.0 and fr <= 0.0:
            c = _svg_sampler(pg)(stops[-1].offset)
            return (c[0], c[1], c[2], c[3])
    return None


def _path_gradient_ramp(
    pg: PathGradient,
    ramp_cache: dict[tuple[int, str, float], tuple[bytes, bytes, list[bytes], int]]
    | None,
    tick: Callable[[], object] | None,
) -> tuple[bytes, bytes, list[bytes], int]:
    key = (id(pg.stops), pg.space, pg.opacity)
    if ramp_cache is not None:
        cached = ramp_cache.get(key)
        if cached is not None:
            return cached
    sample = _svg_sampler(pg)
    size = min(_RAMP, max(1024, len(pg.stops) * 2))
    inv_size = 1.0 / size
    c_lo = sample(0.0)
    c_hi = sample(1.0)
    table: list[bytes] = []
    for i in range(size):
        if tick is not None and not i & 255:
            tick()
        table.append(sample((i + 0.5) * inv_size))
    entry = (c_lo, c_hi, table, size)
    if ramp_cache is not None and len(ramp_cache) < 256:
        ramp_cache[key] = entry
    return entry


def _blend_pixel_cov(rgba: bytearray, dp: int, col: bytes, cov: int) -> None:
    sa = col[3]
    if sa == 0:
        return
    a = sa if cov == 255 else (sa * cov + 127) // 255
    if a == 0:
        return
    sr, sg, sb = col[0], col[1], col[2]
    da = rgba[dp + 3]
    if a == 255:
        rgba[dp] = sr
        rgba[dp + 1] = sg
        rgba[dp + 2] = sb
        rgba[dp + 3] = 255
    elif da == 255:
        inv = 255 - a
        rgba[dp] = (sr * a + rgba[dp] * inv + 127) // 255
        rgba[dp + 1] = (sg * a + rgba[dp + 1] * inv + 127) // 255
        rgba[dp + 2] = (sb * a + rgba[dp + 2] * inv + 127) // 255
    elif da == 0:
        rgba[dp] = sr
        rgba[dp + 1] = sg
        rgba[dp + 2] = sb
        rgba[dp + 3] = a
    else:
        da_inv = da * (255 - a)
        out_a_255 = a * 255 + da_inv
        half = out_a_255 >> 1
        rgba[dp] = (sr * a * 255 + rgba[dp] * da_inv + half) // out_a_255
        rgba[dp + 1] = (sg * a * 255 + rgba[dp + 1] * da_inv + half) // out_a_255
        rgba[dp + 2] = (sb * a * 255 + rgba[dp + 2] * da_inv + half) // out_a_255
        rgba[dp + 3] = (out_a_255 + 127) // 255


def blend_path_gradient_mask(
    rgba: bytearray,
    stride: int,
    mask: object,
    pg: PathGradient,
    buf_to_grad: object,
    ramp_cache: dict[tuple[int, str, float], tuple[bytes, bytes, list[bytes], int]]
    | None = None,
    tick: Callable[[], object] | None = None,
) -> None:
    """Source-over blend ``pg`` through ``mask`` into ``rgba``.

    The colour ramp is built before ``rgba`` is modified, so cancellation during
    ramp construction leaves ``rgba`` untouched.
    """
    c_lo, c_hi, table, size = _path_gradient_ramp(pg, ramp_cache, tick)
    spread = pg.spread
    last_idx = size - 1

    def lookup(t: float) -> bytes:
        if spread == "pad":
            if t <= 0.0:
                return c_lo
            if t >= 1.0:
                return c_hi
            return table[min(last_idx, int(t * size))]
        if spread == "repeat":
            u = t % 1.0
            return table[min(last_idx, int(u * size))]
        m = t % 2.0
        u = m if m <= 1.0 else 2.0 - m
        return table[min(last_idx, int(u * size))]

    inv_a = buf_to_grad.a  # type: ignore[attr-defined]
    inv_b = buf_to_grad.b  # type: ignore[attr-defined]
    inv_c = buf_to_grad.c  # type: ignore[attr-defined]
    inv_d = buf_to_grad.d  # type: ignore[attr-defined]
    inv_e = buf_to_grad.e  # type: ignore[attr-defined]
    inv_f = buf_to_grad.f  # type: ignore[attr-defined]

    mx: int = mask.x  # type: ignore[attr-defined]
    my: int = mask.y  # type: ignore[attr-defined]
    rows = mask.rows  # type: ignore[attr-defined]

    if pg.kind == "linear":
        x1, y1, x2, y2 = pg.geometry
        dx, dy = x2 - x1, y2 - y1
        inv_len2 = 1.0 / (dx * dx + dy * dy)
        dt_dx = (inv_a * dx + inv_b * dy) * inv_len2
        dt_dy = (inv_c * dx + inv_d * dy) * inv_len2
        t_base = ((inv_e - x1) * dx + (inv_f - y1) * dy) * inv_len2
        for ry, row in enumerate(rows):
            if not row:
                continue
            y = my + ry
            t_row = t_base + (y + 0.5) * dt_dy
            row_off = y * stride
            for rx, n, cov in row:
                t = t_row + (mx + rx + 0.5) * dt_dx
                dp = row_off + (mx + rx) * 4
                if type(cov) is int:
                    if cov <= 0:
                        continue
                    for _ in range(n):
                        _blend_pixel_cov(rgba, dp, lookup(t), cov)
                        t += dt_dx
                        dp += 4
                else:
                    for c in cov:
                        if c:
                            _blend_pixel_cov(rgba, dp, lookup(t), c)
                        t += dt_dx
                        dp += 4
        return

    cx, cy, r, fx, fy, fr = pg.geometry
    centered = fx == cx and fy == cy and fr == 0.0
    hypot = math.hypot
    sqrt = math.sqrt
    if centered:
        inv_r = 1.0 / r
        for ry, row in enumerate(rows):
            if not row:
                continue
            y = my + ry
            yc = y + 0.5
            gx_row = yc * inv_c + inv_e
            gy_row = yc * inv_d + inv_f
            row_off = y * stride
            for rx, n, cov in row:
                xc = mx + rx + 0.5
                gx = xc * inv_a + gx_row
                gy = xc * inv_b + gy_row
                dp = row_off + (mx + rx) * 4
                if type(cov) is int:
                    if cov <= 0:
                        continue
                    for _ in range(n):
                        _blend_pixel_cov(
                            rgba, dp, lookup(hypot(gx - cx, gy - cy) * inv_r), cov
                        )
                        gx += inv_a
                        gy += inv_b
                        dp += 4
                else:
                    for c in cov:
                        if c:
                            _blend_pixel_cov(
                                rgba, dp, lookup(hypot(gx - cx, gy - cy) * inv_r), c
                            )
                        gx += inv_a
                        gy += inv_b
                        dp += 4
        return

    dx = cx - fx
    dy = cy - fy
    dr = r - fr
    a_coef = dx * dx + dy * dy - dr * dr
    near_zero_a = abs(a_coef) < 1e-12
    fr2 = fr * fr
    fr_dr = fr * dr

    def radial_t(gx: float, gy: float) -> float | None:
        px_g = gx - fx
        py_g = gy - fy
        b_coef = px_g * dx + py_g * dy + fr_dr
        c_coef = px_g * px_g + py_g * py_g - fr2
        if near_zero_a:
            if abs(b_coef) < 1e-12:
                return None
            t = 0.5 * c_coef / b_coef
            return t if fr + t * dr >= -1e-9 else None
        disc = b_coef * b_coef - a_coef * c_coef
        if disc < 0.0:
            return None
        sq = sqrt(disc)
        t1 = (b_coef + sq) / a_coef
        t2 = (b_coef - sq) / a_coef
        v1 = fr + t1 * dr >= -1e-9
        v2 = fr + t2 * dr >= -1e-9
        if v1 and v2:
            return max(t1, t2)
        if v1:
            return t1
        if v2:
            return t2
        return None

    for ry, row in enumerate(rows):
        if not row:
            continue
        y = my + ry
        yc = y + 0.5
        gx_row = yc * inv_c + inv_e
        gy_row = yc * inv_d + inv_f
        row_off = y * stride
        for rx, n, cov in row:
            xc = mx + rx + 0.5
            gx = xc * inv_a + gx_row
            gy = xc * inv_b + gy_row
            dp = row_off + (mx + rx) * 4
            if type(cov) is int:
                if cov <= 0:
                    continue
                for _ in range(n):
                    t = radial_t(gx, gy)
                    if t is not None:
                        _blend_pixel_cov(rgba, dp, lookup(t), cov)
                    gx += inv_a
                    gy += inv_b
                    dp += 4
            else:
                for c in cov:
                    if c:
                        t = radial_t(gx, gy)
                        if t is not None:
                            _blend_pixel_cov(rgba, dp, lookup(t), c)
                    gx += inv_a
                    gy += inv_b
                    dp += 4
