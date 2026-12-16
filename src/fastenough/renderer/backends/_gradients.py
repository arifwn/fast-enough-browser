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

__all__ = ["color_at", "gradient_pixels"]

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
        if a.hint is not None:
            h = (a.hint - a.offset) / span
            if h <= 0.0:
                p = 1.0
            elif h >= 1.0:
                p = 0.0
            elif p > 0.0:
                p **= math.log(0.5) / math.log(h)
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
