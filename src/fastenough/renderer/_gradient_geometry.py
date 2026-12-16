"""Computed CSS gradients resolved to :class:`~.display_list.Gradient` (6d-2b).

The geometry and the stop fixup are CSS Images 4 §3. Where it leaves a choice,
this is what Google Chrome 158.0.8127.107 draws, measured from headless
screenshots:

- Colours interpolate premultiplied, in ``srgb`` when every stop is a legacy
  colour and in ``oklab`` otherwise, unless ``in <space>`` says.
- A radial gradient whose ending shape has a zero width or height (``0px``,
  ``closest-side`` with the centre on a side) paints the last stop's colour.
  Repeating, it paints the average colour of one period when every stop is
  placed by percentage (or not at all), else the last colour.
- A repeating gradient whose first and last stops are at one place paints the
  last colour. A tiny but non-zero period is sampled at pixel centres like any
  other (it aliases, it is not averaged).
- Chrome dithers gradients; this engine does not.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

from fastenough.css import values

from .display_list import Gradient, GradientStop

__all__ = ["resolve_gradient"]

GRADIENT_TYPES = (values.LinearGradient, values.RadialGradient, values.ConicGradient)
#: Offsets are kept inside this, so that no arithmetic on them overflows.
_LIMIT = 1e12


def _length(value: Any, basis: float) -> float:
    if isinstance(value, values.Percentage):
        return value.value / 100.0 * basis
    if isinstance(value, values.Calc):
        return float(value.resolve(basis))
    return float(value)


def _position(position: Any, width: float, height: float) -> tuple[float, float]:
    if position is None:
        return width / 2.0, height / 2.0
    return _length(position.x, width), _length(position.y, height)


def _space(value: Any) -> tuple[str, str]:
    """The interpolation space and hue method of a gradient value."""
    if value.interpolation is not None:
        words = value.interpolation.split()
        hue = words[2] if len(words) > 2 else "shorter"
        return words[1], hue
    for stop in value.stops:
        if isinstance(stop, values.ColorStop) and not isinstance(
            stop.color, values.Color
        ):
            return "oklab", "shorter"
    return "srgb", "shorter"


def _stops(value: Any, space: str, line: float) -> list[GradientStop]:
    """The fixed up stops; positions are fractions of ``line`` (CSS Images 4
    §3.5.3). ``line`` is 0 for a conic gradient, whose positions are degrees."""
    # (colour or None for a hint, position or None), in order.
    items: list[list[Any]] = []
    for stop in value.stops:
        if isinstance(stop, values.ColorStop):
            color = stop.color
            if not isinstance(color, values.Color | values.ColorFunction):
                color = values.Color(0.0, 0.0, 0.0, 0.0)
            for position in stop.positions or (None,):
                items.append([color, position])
        else:
            items.append([None, stop.position])

    for item in items:
        position = item[1]
        if position is None:
            continue
        if line:
            offset = _length(position, line) / line
        elif isinstance(position, values.Percentage):
            offset = position.value / 100.0
        else:
            offset = _length(position, 360.0) / 360.0
        item[1] = max(-_LIMIT, min(_LIMIT, offset)) if not math.isnan(offset) else 0.0

    if items[0][1] is None:
        items[0][1] = 0.0
    if items[-1][1] is None:
        items[-1][1] = 1.0
    # A position never goes back.
    highest = -math.inf
    for item in items:
        if item[1] is not None:
            highest = item[1] = max(highest, item[1])
    # Stops without one are spread evenly between their neighbours.
    at = 0
    while at < len(items):
        if items[at][1] is not None:
            at += 1
            continue
        end = at
        while items[end][1] is None:
            end += 1
        start, stop_at = items[at - 1][1], items[end][1]
        step = (stop_at - start) / (end - at + 1)
        for i in range(at, end):
            items[i][1] = start + step * (i - at + 1)
        at = end

    result: list[GradientStop] = []
    for color, offset in items:
        if color is None:
            if result:
                last = result[-1]
                result[-1] = GradientStop(
                    last.offset, last.channels, last.alpha, offset
                )
            continue
        channels, alpha = values.color_channels(color, space)
        result.append(GradientStop(offset, channels, alpha))  # type: ignore[arg-type]
    return result


def _average(stops: list[GradientStop], space: str, hue: str) -> GradientStop:
    """The average colour over one period, each segment by its length."""
    period = stops[-1].offset - stops[0].offset
    sums = [0.0, 0.0, 0.0, 0.0]
    for a, b in itertools.pairwise(stops):
        weight = (b.offset - a.offset) / period
        if weight <= 0.0:
            continue
        channels, alpha = values.interpolate_colors(
            (a.channels, a.alpha), (b.channels, b.alpha), 0.5, space, hue
        )
        alpha = 1.0 if alpha is None else alpha
        for i in range(3):
            sums[i] += (channels[i] or 0.0) * alpha * weight
        sums[3] += alpha * weight
    alpha = sums[3]
    color = tuple(v / alpha if alpha else 0.0 for v in sums[:3])
    return GradientStop(0.0, color, alpha)  # type: ignore[arg-type]


def _solid(kind: str, stop: GradientStop, space: str) -> Gradient:
    geometry = {"linear": (0.0, 0.0, 0.0, 1.0), "radial": (0.0, 0.0, 1.0, 1.0)}
    return Gradient(
        kind,
        geometry.get(kind, (0.0, 0.0, 0.0)),
        (GradientStop(0.0, stop.channels, stop.alpha),),
        space,
    )


def _linear_direction(value: Any, width: float, height: float) -> tuple[float, float]:
    direction = value.direction
    if isinstance(direction, str):
        words = direction.split()[1:]
        x = -1.0 if "left" in words else 1.0 if "right" in words else 0.0
        y = -1.0 if "top" in words else 1.0 if "bottom" in words else 0.0
        if x and y:
            # "Magic corners": the middle of the line runs through the two
            # other corners.
            x, y = x * height, y * width
        norm = math.hypot(x, y)
        return x / norm, y / norm
    degrees = 180.0 if direction is None else _length(direction, 0.0) % 360.0
    # Exact for the quarter turns, so that those stay axis aligned.
    exact = {0.0: (0.0, -1.0), 90.0: (1.0, 0.0), 180.0: (0.0, 1.0), 270.0: (-1.0, 0.0)}
    if degrees in exact:
        return exact[degrees]
    angle = math.radians(degrees)
    return math.sin(angle), -math.cos(angle)


def _radii(
    value: Any, cx: float, cy: float, width: float, height: float
) -> tuple[float, float]:
    size = value.size
    shape = value.shape
    if isinstance(size, tuple):
        if len(size) == 1:
            radius = max(0.0, _length(size[0], width))
            return radius, radius
        return max(0.0, _length(size[0], width)), max(0.0, _length(size[1], height))
    keyword = size or "farthest-corner"
    pick = min if keyword.startswith("closest") else max
    dx = pick(abs(cx), abs(width - cx))
    dy = pick(abs(cy), abs(height - cy))
    corner = keyword.endswith("corner")
    if shape == "circle":
        if corner:
            radius = math.hypot(dx, dy)
        else:
            radius = pick(abs(cx), abs(width - cx), abs(cy), abs(height - cy))
        return radius, radius
    if corner:
        # The shape of the "side" ellipse, scaled to pass through the corner.
        return dx * math.sqrt(2.0), dy * math.sqrt(2.0)
    return dx, dy


def resolve_gradient(value: Any, width: float, height: float) -> Gradient:
    """``value``, a computed CSS gradient, in a tile ``width`` by ``height``."""
    space, hue = _space(value)
    repeating = value.repeating
    if isinstance(value, values.LinearGradient):
        kind = "linear"
        dx, dy = _linear_direction(value, width, height)
        line = abs(width * dx) + abs(height * dy)
        cx, cy = width / 2.0, height / 2.0
        geometry: tuple[float, ...] = (
            cx - dx * line / 2.0,
            cy - dy * line / 2.0,
            cx + dx * line / 2.0,
            cy + dy * line / 2.0,
        )
    elif isinstance(value, values.RadialGradient):
        kind = "radial"
        cx, cy = _position(value.position, width, height)
        rx, ry = _radii(value, cx, cy, width, height)
        line = rx
        geometry = (cx, cy, rx, ry)
        if rx <= 1e-6 or ry <= 1e-6:
            percent = not any(
                not isinstance(p, values.Percentage)
                for stop in value.stops
                for p in (
                    stop.positions
                    if isinstance(stop, values.ColorStop)
                    else (stop.position,)
                )
            )
            stops = _stops(value, space, 1.0)
            if repeating and percent and stops[-1].offset > stops[0].offset:
                return _solid(kind, _average(stops, space, hue), space)
            return _solid(kind, stops[-1], space)
    else:
        kind = "conic"
        cx, cy = _position(value.position, width, height)
        angle = 0.0 if value.angle is None else _length(value.angle, 360.0)
        line = 0.0
        geometry = (cx, cy, angle % 360.0)
    stops = _stops(value, space, line)
    if len(stops) == 1 or (
        repeating and not stops[-1].offset - stops[0].offset > 1e-12
    ):
        return _solid(kind, stops[-1], space)
    return Gradient(kind, geometry, tuple(stops), space, hue, repeating)
