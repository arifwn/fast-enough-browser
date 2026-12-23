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

from ..display_list import Gradient, channel_byte

__all__ = ["color_at", "gradient_pixels", "gradient_tiled_pixels"]

#: Most entries of a colour ramp.
_RAMP = 16384


def _sampler(gradient: Gradient) -> Callable[[float], bytes]:
    """The colour, as straight RGBA bytes, at an offset on the gradient line."""
    stops = gradient.stops
    offsets = [stop.offset for stop in stops]
    space, hue = gradient.space, gradient.hue
    first, last = offsets[0], offsets[-1]
    period = last - first
    repeating = gradient.repeating and period > 0.0
    memo: dict[tuple[int, int], bytes] = {}

    def convert(channels: tuple, alpha: float | None) -> bytes:
        a = 0.0 if alpha is None else alpha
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
