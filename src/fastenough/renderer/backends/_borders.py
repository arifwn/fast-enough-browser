"""Border geometry: what a ``DrawBorder`` covers, in coloured coverage masks (6d-2a).

The rules below are what Google Chrome 158.0.8127.107 draws, measured from
headless screenshots, where CSS Backgrounds 3 leaves them to the user agent.
All widths are whole pixels (the backend snaps them).

**Shades** (``inset``, ``outset``, ``groove``, ``ridge``). A colour is *dark*
when its relative luminance is at most that of ``rgb(32, 32, 32)``. *Light*
scales the colour so that its largest channel grows by 0.33 (black gives
``rgb(84, 84, 84)``), *Dark* so that it shrinks by 0.33 (white gives
``rgb(171, 171, 171)``); channels are ``floor(value * 255.9999)`` and alpha is
kept. ``inset`` paints top and left Dark and right and bottom Light, or, for a
dark colour, top and left Light and the others Light twice. ``outset`` swaps
the sides.

**groove and ridge** are two bands. In a ``groove`` the outer band is shaded as
``inset`` and the inner one as ``outset``; ``ridge`` is the reverse. The split
is ``ceil(width / 2)`` from the low-coordinate edge of each side, so the outer
band is ``ceil`` on the top and left and ``floor`` on the right and bottom.
A 1px side is solid in the unshaded colour.

**double** is two bands of ``(width + 1) // 3`` with a gap between them; below
3px it is solid.

**dashed**: each side of a square box is a line of its own, running the whole
side. A dash is ``2 * width`` with a gap of ``width`` from 3px up, else
``3 * width`` with a gap of ``2 * width``. A side of at most two dashes is
solid; one too short for two dashes and a gap has two dashes of
``(length - gap) / 2``. Otherwise the dash stays and the gap changes so that a
dash starts and ends the side: the number of dashes is the one whose gap is
closest to the usual one.

**dotted** above 3px: round dots, the first and last centred half a width from
the ends, the gap chosen as for dashes with a dash and gap of one width. Up to
3px: square dots, one at each end and others every ``2 * width``; what is left
over is split between the first and the last gap, after adding one more dot
when the left over is at least a width. At 3px a left over of exactly 3 makes
the two end dots 4px long instead. A side of at most two widths is solid (7px at width 3).

**Corners**. Two sides meet on the line from the outer corner to the inner
corner, which on a rounded corner is followed to the chord of the inner curve.
The pieces of the two sides are anti-aliased so that their coverage adds up to
the whole, so no background shows through the seam and a translucent colour is
not doubled.

**Rounded borders**: the area between the outer and the inner rounded
rectangle, whose radii are the outer ones less the border widths. ``double``,
``groove`` and ``ridge`` are two such rings. ``dashed`` and ``dotted`` stroke
the line in the middle of the border as one closed path, clockwise from where
the top left curve ends; the number of dashes is chosen for the closed length.
A dashed or dotted side whose inner edge does not curve at either end (the
radii there are no larger than the border widths) is drawn as on a square box
instead and cut to the outer curve, so its corners keep their dashes.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from ..display_list import RGBA
from ..geometry import Radii, shrink_radii
from ..vector import Mask, Path, PathBuilder, Stroke
from ..vector.path import KAPPA
from ._masks import intersect, subtract

__all__ = ["Painter", "border_layers", "shade_color"]

TOP, RIGHT, BOTTOM, LEFT = 0, 1, 2, 3
#: Rounded rectangles no larger than this are filled as one path.
_WHOLE_PIXELS = 4096

_DARK_LUMINANCE = 0.0145
_SCALE = 255.9999


def _linear(c: int) -> float:
    v = c / 255.0
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _is_dark(c: RGBA) -> bool:
    lum = 0.2126 * _linear(c[0]) + 0.7152 * _linear(c[1]) + 0.0722 * _linear(c[2])
    return lum <= _DARK_LUMINANCE


def _scaled(c: RGBA, amount: float) -> RGBA:
    v = max(c[:3]) / 255.0
    if amount > 0.0:
        if v == 0.0:
            return (84, 84, 84, c[3])
        mult = min(1.0, v + amount) / v
    else:
        if v == 0.0:
            return c
        mult = max(0.0, (v + amount) / v)
    r, g, b = (math.floor(x / 255.0 * mult * _SCALE) for x in c[:3])
    return (min(255, r), min(255, g), min(255, b), c[3])


def _light(c: RGBA) -> RGBA:
    return _scaled(c, 0.33)


def _dark(c: RGBA) -> RGBA:
    if c[:3] == (255, 255, 255):
        return (171, 171, 171, c[3])
    return _scaled(c, -0.33)


def shade_color(color: RGBA, side: int, inset: bool) -> RGBA:
    """The shade of ``color`` on ``side`` of an ``inset`` (or ``outset``) border."""
    darkened = (side in (TOP, LEFT)) == inset
    if _is_dark(color):
        return _light(color) if darkened else _light(_light(color))
    return _dark(color) if darkened else _light(color)


def normalize_side(
    style: str, width: int, color: RGBA, side: int
) -> tuple[str, RGBA, RGBA]:
    """``(kind, colour, second colour)``, with the trivial cases made ``solid``.

    ``kind`` is ``solid``, ``double``, ``bands`` (outer colour, inner colour),
    ``dotted`` or ``dashed``.
    """
    if style == "inset" or style == "outset":
        c = shade_color(color, side, style == "inset")
        return "solid", c, c
    if style == "groove" or style == "ridge":
        if width < 2:
            return "solid", color, color
        outer = shade_color(color, side, style == "groove")
        inner = shade_color(color, side, style != "groove")
        return "bands", outer, inner
    if style == "double":
        return ("solid" if width < 3 else "double"), color, color
    if style == "dotted" or style == "dashed":
        return style, color, color
    return "solid", color, color


def _bands(kind: str, width: int, side: int) -> list[tuple[int, int]]:
    """``(outer depth, inner depth)`` of each band of a side."""
    if kind == "double":
        stripe = (width + 1) // 3
        return [(0, stripe), (width - stripe, width)]
    if kind == "bands":
        split = (width + 1) // 2 if side in (TOP, LEFT) else width // 2
        return [(0, split), (split, width)]
    return [(0, width)]


def select_gap(length: float, dash: float, gap: float, closed: bool) -> float:
    """The gap that fits a whole number of dashes of ``dash`` into ``length``.

    Of the two nearest counts, the one whose gap is closest to ``gap``.
    ``inf`` when only one dash fits.
    """
    available = length if closed else length + gap
    low = math.floor(available / (dash + gap))
    high = low + 1
    low_gaps = low if closed else low - 1
    high_gaps = high if closed else high - 1
    low_gap = (length - low * dash) / low_gaps if low_gaps > 0 else math.inf
    if high_gaps <= 0:
        return low_gap
    high_gap = (length - high * dash) / high_gaps
    if high_gap <= 0.0 or abs(low_gap - gap) < abs(high_gap - gap):
        return low_gap
    return high_gap


def _dash_sizes(width: float) -> tuple[float, float]:
    return (2 * width, width) if width >= 3 else (3 * width, 2 * width)


# ----------------------------------------------------------------------
# Paths


def _polygons_path(polygons: list[list[tuple[float, float]]]) -> Path:
    builder = PathBuilder()
    for poly in polygons:
        builder.move_to(*poly[0])
        for point in poly[1:]:
            builder.line_to(*point)
        builder.close()
    return builder.build()


def _add_rounded_rect(
    builder: PathBuilder,
    x: float,
    y: float,
    w: float,
    h: float,
    radii: Radii | None,
) -> None:
    """Add a closed clockwise subpath that starts where the top left curve ends."""
    (tlh, tlv), (trh, trv), (brh, brv), (blh, blv) = radii or ((0.0, 0.0),) * 4
    right, bottom = x + w, y + h
    k = 1.0 - KAPPA
    builder.move_to(x + tlh, y).line_to(right - trh, y)
    if trh:
        builder.cubic_to(right - trh * k, y, right, y + trv * k, right, y + trv)
    builder.line_to(right, bottom - brv)
    if brh:
        builder.cubic_to(
            right, bottom - brv * k, right - brh * k, bottom, right - brh, bottom
        )
    builder.line_to(x + blh, bottom)
    if blh:
        builder.cubic_to(x + blh * k, bottom, x, bottom - blv * k, x, bottom - blv)
    builder.line_to(x, y + tlv)
    if tlh:
        builder.cubic_to(x, y + tlv * k, x + tlh * k, y, x + tlh, y)
    builder.close()


class Painter:
    """Masks of shapes on a box whose top left pixel is at ``(x, y)``.

    ``fill`` asks the path rasterizer for the mask of a path, filled or
    stroked, moved by a number of whole pixels; ``clip`` is the part of the
    device that is wanted.
    """

    def __init__(
        self,
        fill: Callable[[Path, float, float, str, Stroke | None], Mask | None],
        x: int,
        y: int,
        clip: tuple[int, int, int, int],
        tick: Callable[[], object] | None = None,
    ) -> None:
        self._fill = fill
        self.x = x
        self.y = y
        self.clip = clip
        self.tick = tick

    def __call__(
        self, path: Path, rule: str = "nonzero", stroke: Stroke | None = None
    ) -> Mask | None:
        return self._fill(path, self.x, self.y, rule, stroke)

    def rounded(
        self, left: int, top: int, w: int, h: int, radii: Radii | None
    ) -> Mask | None:
        """A rounded rectangle at ``(left, top)`` in the box.

        Only the corners of a large one go through the rasterizer, each as a
        small path that depends on its radius alone, so boxes of all sizes
        share them; the rest is runs of full coverage.
        """
        if w <= 0 or h <= 0:
            return None
        x, y = self.x + left, self.y + top
        cx0, cy0, cx1, cy1 = self.clip
        x0, y0 = max(cx0, x), max(cy0, y)
        x1, y1 = min(cx1, x + w), min(cy1, y + h)
        if x1 <= x0 or y1 <= y0:
            return None
        corners = radii or ((0.0, 0.0),) * 4
        sizes = [(math.ceil(rx), math.ceil(ry)) for rx, ry in corners]
        (tlw, tlh), (trw, trh), (brw, brh), (blw, blh) = sizes
        if w * h <= _WHOLE_PIXELS or (
            max(tlw + trw, blw + brw) > w or max(tlh + blh, trh + brh) > h
        ):
            builder = PathBuilder()
            _add_rounded_rect(builder, 0.0, 0.0, w, h, radii)
            return self._fill(builder.build(), x, y, "nonzero", None)
        at = ((0, 0), (w - trw, 0), (w - brw, h - brh), (0, h - blh))
        masks = [
            None
            if not sizes[i][0]
            else self._fill(
                _corner_path(i, corners[i], sizes[i]),
                x + at[i][0],
                y + at[i][1],
                "nonzero",
                None,
            )
            for i in range(4)
        ]
        rows: list[tuple | None] = []
        for py in range(y0, y1):
            if self.tick is not None and not py & 255:
                self.tick()
            row = py - y
            west = 0 if row < tlh else (3 if row >= h - blh else None)
            east = 1 if row < trh else (2 if row >= h - brh else None)
            start = x if west is None else x + sizes[west][0]
            end = x + w if east is None else x + w - sizes[east][0]
            runs: list[tuple] = []
            if west is not None:
                _add_runs(runs, masks[west], py, x0)
            lo, hi = max(start, x0), min(end, x1)
            if hi > lo:
                runs.append((lo - x0, hi - lo, 255))
            if east is not None:
                _add_runs(runs, masks[east], py, x0)
            rows.append(tuple(runs) or None)
        return Mask(x0, y0, x1 - x0, y1 - y0, rows)


def _add_runs(runs: list, mask: Mask | None, y: int, x0: int) -> None:
    if mask is not None and mask.y <= y < mask.y + mask.height:
        for x, n, cov in mask.rows[y - mask.y] or ():
            runs.append((mask.x + x - x0, n, cov))


def _corner_path(
    corner: int, radius: tuple[float, float], size: tuple[int, int]
) -> Path:
    """One rounded corner in a tile of ``size``, the pixels its curve touches.

    ``corner`` counts clockwise from the top left. The top left shape is
    mirrored into the other places.
    """
    (rx, ry), (w, h) = radius, size
    kx, ky = rx * (1.0 - KAPPA), ry * (1.0 - KAPPA)
    points = [(0.0, ry), (0.0, ky), (kx, 0.0), (rx, 0.0), (w, 0.0), (w, h), (0.0, h)]
    if corner in (1, 2):
        points = [(w - x, y) for x, y in points]
    if corner in (2, 3):
        points = [(x, h - y) for x, y in points]
    builder = PathBuilder().move_to(*points[0])
    builder.cubic_to(*points[1], *points[2], *points[3])
    for point in points[4:]:
        builder.line_to(*point)
    return builder.close().build()


def _ring(
    paint: Painter,
    w: int,
    h: int,
    radii: Radii | None,
    outer: tuple[int, int, int, int],
    inner: tuple[int, int, int, int],
    tick: Callable[[], object] | None,
) -> Mask | None:
    """The area between the curves ``outer`` and ``inner`` pixels inside the box."""
    masks = []
    for top, right, bottom, left in (outer, inner):
        shrunk = shrink_radii(radii, top, right, bottom, left)
        masks.append(
            paint.rounded(left, top, w - left - right, h - top - bottom, shrunk)
        )
    return None if masks[0] is None else subtract(masks[0], masks[1], tick)


def _side_polygons(
    w: int, h: int, widths: tuple[int, int, int, int], radii: Radii | None
) -> list[list[tuple[float, float]]]:
    """The part of the box that belongs to each side (top, right, bottom, left).

    Each is bounded by the box edge and by the lines from the outer corners to
    the inner ones; together they cover everything a border can.
    """
    top, right, bottom, left = widths
    inner = shrink_radii(radii, top, right, bottom, left)
    fit = math.inf
    if left + right > 0:
        fit = min(fit, w / (left + right))
    if top + bottom > 0:
        fit = min(fit, h / (top + bottom))
    points = []
    corners = (
        (0.0, 0.0, 1.0, 1.0, left, top),
        (float(w), 0.0, -1.0, 1.0, right, top),
        (float(w), float(h), -1.0, -1.0, right, bottom),
        (0.0, float(h), 1.0, -1.0, left, bottom),
    )
    for i, (cx, cy, sx, sy, dx, dy) in enumerate(corners):
        t = 1.0
        if inner is not None and inner[i][0] > 0.0 and (dx or dy):
            rx, ry = inner[i]
            t = 1.0 + 1.0 / (dx / rx + dy / ry)
        t = min(t, fit)
        points.append(((cx, cy), (cx + sx * dx * t, cy + sy * dy * t)))
    (o_tl, q_tl), (o_tr, q_tr), (o_br, q_br), (o_bl, q_bl) = points
    return [
        [o_tl, o_tr, q_tr, q_tl],
        [o_tr, o_br, q_br, q_tr],
        [o_br, o_bl, q_bl, q_br],
        [o_bl, o_tl, q_tl, q_bl],
    ]


def _clip_polygon(
    subject: list[tuple[float, float]], clip: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    """``subject`` cut to the convex, clockwise polygon ``clip`` (Sutherland-Hodgman)."""
    out = subject
    for i, (ax, ay) in enumerate(clip):
        bx, by = clip[(i + 1) % len(clip)]
        ex, ey = bx - ax, by - ay
        if not out or (ex == 0.0 and ey == 0.0):
            continue
        source, out = out, []
        prev = source[-1]
        prev_side = ex * (prev[1] - ay) - ey * (prev[0] - ax)
        for point in source:
            side = ex * (point[1] - ay) - ey * (point[0] - ax)
            if (side >= 0.0) != (prev_side >= 0.0):
                f = prev_side / (prev_side - side)
                out.append(
                    (
                        prev[0] + (point[0] - prev[0]) * f,
                        prev[1] + (point[1] - prev[1]) * f,
                    )
                )
            if side >= 0.0:
                out.append(point)
            prev, prev_side = point, side
    return out


def _rect_points(x0: float, y0: float, x1: float, y1: float) -> list:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


# ----------------------------------------------------------------------
# Square boxes


def _square_layers(
    w: int,
    h: int,
    widths: tuple[int, int, int, int],
    sides: list[tuple[str, RGBA, RGBA] | None],
    paint: Painter,
    window: tuple[int, int, int, int],
    tick: Callable[[], object] | None,
) -> list[tuple[RGBA, Mask]]:
    trapezoids = _side_polygons(w, h, widths, None)
    by_color: dict[RGBA, list] = {}
    layers: list[tuple[RGBA, Mask]] = []
    for side, info in enumerate(sides):
        if info is None:
            continue
        kind, color, second = info
        width = widths[side]
        if _is_short(kind, side, w, h, width):
            kind = "solid"
        if kind in ("solid", "double", "bands"):
            for index, (a, b) in enumerate(_bands(kind, width, side)):
                if b <= a:
                    continue
                # A neighbour drawn in the same way sets where the band ends.
                ends = []
                for other in (LEFT, RIGHT) if side in (TOP, BOTTOM) else (TOP, BOTTOM):
                    neighbour = sides[other]
                    depth = 0
                    if neighbour is not None and neighbour[0] == kind:
                        depth = _bands(kind, widths[other], other)[index][0]
                    ends.append(depth)
                low, high = ends
                rect = _side_rect(side, w, h, a, b, low, high)
                poly = _clip_polygon(rect, trapezoids[side])
                if len(poly) >= 3:
                    by_color.setdefault(color if index == 0 else second, []).append(
                        poly
                    )
        elif kind == "dotted" and width <= 3:
            by_color.setdefault(color, []).extend(
                _square_dot_polygons(side, w, h, width, window, trapezoids[side])
            )
        else:
            mask = _line_in(kind, side, w, h, width, paint, trapezoids[side], tick)
            if mask is not None:
                layers.append((color, mask))
    for color, polygons in by_color.items():
        mask = paint(_polygons_path(polygons), "nonzero", None)
        if mask is not None:
            layers.append((color, mask))
    return layers


def _is_short(kind: str, side: int, w: int, h: int, width: int) -> bool:
    """Whether a dashed or dotted side is too short for its pattern, so solid."""
    length = w if side in (TOP, BOTTOM) else h
    return (kind == "dashed" and length <= 2 * _dash_sizes(width)[0]) or (
        kind == "dotted" and width <= 3 and length <= 2 * width + (width == 3)
    )


def _square_dot_polygons(
    side: int,
    w: int,
    h: int,
    width: int,
    window: tuple[int, int, int, int],
    trapezoid: list[tuple[float, float]],
) -> list[list[tuple[float, float]]]:
    """The visible square dots of a thin dotted side, cut to its ``trapezoid``."""
    polygons = []
    for rect in _square_dots(side, w, h, width, window):
        poly = _clip_polygon(rect, trapezoid)
        if len(poly) >= 3:
            polygons.append(poly)
    return polygons


def _line_in(
    kind: str,
    side: int,
    w: int,
    h: int,
    width: int,
    paint: Painter,
    trapezoid: list[tuple[float, float]],
    tick: Callable[[], object] | None,
) -> Mask | None:
    """The dashes or round dots of a side, cut to its ``trapezoid``."""
    mask = _line_mask(kind, side, w, h, width, paint)
    if mask is None:
        return None
    clip = paint(_polygons_path([trapezoid]), "nonzero", None)
    return None if clip is None else intersect(mask, clip, tick)


def _side_rect(
    side: int, w: int, h: int, a: int, b: int, low: int, high: int
) -> list[tuple[float, float]]:
    """The band from depth ``a`` to ``b`` of a side, ``low`` and ``high`` short of its ends."""
    if side == TOP:
        return _rect_points(low, a, w - high, min(b, h))
    if side == BOTTOM:
        return _rect_points(low, max(0, h - b), w - high, h - a)
    if side == LEFT:
        return _rect_points(a, low, min(b, w), h - high)
    return _rect_points(max(0, w - b), low, w - a, h - high)


def _square_dots(
    side: int, w: int, h: int, width: int, window: tuple[int, int, int, int]
) -> list[list[tuple[float, float]]]:
    """The square dots of a side that can be seen in ``window``."""
    horizontal = side in (TOP, BOTTOM)
    length = w if horizontal else h
    spare = length - width
    count = spare // (2 * width) + 1
    rest = spare - 2 * width * (count - 1)
    end = width
    if width == 3 and rest == 3:
        # Chrome's one exception: the end dots grow by a pixel instead.
        end = 4
        first_extra = 1
    else:
        if rest >= width:
            count += 1
            rest -= 2 * width
        first_extra = (rest + 1) // 2 if rest >= 0 else -((-rest + 1) // 2)
    last = length - end
    lo, hi = (window[0], window[2]) if horizontal else (window[1], window[3])
    step = 2 * width
    start = max(1, (lo - width - first_extra) // step - 1)
    stop = min(count - 1, (hi - first_extra) // step + 2)
    dots = [(0, end)]
    dots.extend((first_extra + step * k, width) for k in range(start, stop))
    if count > 1:
        dots.append((last, end))
    out = []
    for at, size in dots:
        if at + size <= lo or at >= hi:
            continue
        if side == TOP:
            out.append(_rect_points(at, 0, at + size, width))
        elif side == BOTTOM:
            out.append(_rect_points(at, h - width, at + size, h))
        elif side == LEFT:
            out.append(_rect_points(0, at, width, at + size))
        else:
            out.append(_rect_points(w - width, at, w, at + size))
    return out


def _line_mask(
    kind: str, side: int, w: int, h: int, width: int, paint: Painter
) -> Mask | None:
    """Dashes or round dots along the middle of one side of a square box."""
    horizontal = side in (TOP, BOTTOM)
    length = w if horizontal else h
    middle = width / 2.0
    across = middle if side in (TOP, LEFT) else (h if horizontal else w) - middle

    def line(start: float, end: float) -> Path:
        builder = PathBuilder()
        if horizontal:
            builder.move_to(start, across).line_to(end, across)
        else:
            builder.move_to(across, start).line_to(across, end)
        return builder.build()

    if kind == "dashed":
        dash, gap = _dash_sizes(width)
        if length <= 2 * dash + gap:
            dash = (length - gap) / 2.0
        else:
            gap = select_gap(length, dash, gap, closed=False)
        return paint(
            line(0.0, length), "nonzero", Stroke(width=width, dashes=(dash, gap))
        )
    gap = select_gap(length, width, width, closed=False) if length >= 2 * width else 0
    if length < 2 * width or not math.isfinite(gap):
        cx, cy = (middle, across) if horizontal else (across, middle)
        return paint(Path.ellipse(cx, cy, middle), "nonzero", None)
    return paint(
        line(middle, length - middle + 1e-6),
        "nonzero",
        Stroke(width=width, cap="round", dashes=(0.0, width + gap)),
    )


# ----------------------------------------------------------------------
# Rounded boxes


#: A quarter arc measured as four chords, as Chrome's path measure does,
#: against its true length.
_CHORDS = math.sin(math.pi / 16.0) / (math.pi / 16.0)


def _ellipse_quarter(a: float, b: float) -> float:
    """The length Chrome measures for a quarter of an ellipse.

    Ramanujan's approximation, shortened as four chords would be.
    """
    if a <= 0.0 or b <= 0.0:
        return 0.0
    q = ((a - b) / (a + b)) ** 2
    arc = math.pi / 4.0 * (a + b) * (1.0 + 3.0 * q / (10.0 + math.sqrt(4.0 - 3.0 * q)))
    return arc * _CHORDS


def _closed_length(w: float, h: float, radii: Radii | None) -> float:
    corners = radii or ((0.0, 0.0),) * 4
    total = 2.0 * (w + h)
    for rx, ry in corners:
        total += _ellipse_quarter(rx, ry) - rx - ry
    return total


def _rounded_layers(
    w: int,
    h: int,
    widths: tuple[int, int, int, int],
    sides: list[tuple[str, RGBA, RGBA] | None],
    radii: Radii,
    paint: Painter,
    window: tuple[int, int, int, int],
    tick: Callable[[], object] | None,
) -> list[tuple[RGBA, Mask]]:
    polygons = _side_polygons(w, h, widths, radii)
    visible = [i for i in range(4) if sides[i] is not None]
    curves = shrink_radii(radii, *widths) or ((0.0, 0.0),) * 4
    groups: dict[tuple, list[int]] = {}
    layers: list[tuple[RGBA, Mask]] = []
    outline: list[Mask | None] = []
    for side in visible:
        kind, color, second = sides[side]  # type: ignore[misc]
        if kind in ("dotted", "dashed"):
            if curves[side][0] or curves[(side + 1) % 4][0]:
                groups.setdefault((color, kind, widths[side]), []).append(side)
                continue
            # A side whose inner edge does not curve is drawn as on a square
            # box and cut to the outer curve, as Chrome does.
            width = widths[side]
            if _is_short(kind, side, w, h, width):
                mask = paint(_polygons_path([polygons[side]]), "nonzero", None)
            elif kind == "dotted" and width <= 3:
                dots = _square_dot_polygons(side, w, h, width, window, polygons[side])
                mask = paint(_polygons_path(dots), "nonzero", None) if dots else None
            else:
                mask = _line_in(kind, side, w, h, width, paint, polygons[side], tick)
            if mask is not None:
                if not outline:
                    outline.append(paint.rounded(0, 0, w, h, radii))
                mask = None if outline[0] is None else intersect(mask, outline[0], tick)
            if mask is not None:
                layers.append((color, mask))
            continue
        count = len(_bands(kind, widths[side], side))
        for index in range(count):
            # Every side of the ring as this side would draw it.
            outer, inner = zip(
                *(_bands(kind, widths[k], k)[index] for k in range(4)), strict=True
            )
            key = (color if index == 0 else second, "ring", outer, inner)
            groups.setdefault(key, []).append(side)

    whole = len([i for i in range(4) if widths[i] > 0])
    for key, members in groups.items():
        color, kind = key[0], key[1]
        if kind == "ring":
            mask = _ring(paint, w, h, radii, key[2], key[3], tick)
        else:
            mask = _dash_mask(kind, key[2], w, h, widths, radii, paint, tick)
        if mask is None:
            continue
        if len(members) < whole:
            clip = paint(
                _polygons_path([polygons[i] for i in members]), "nonzero", None
            )
            if clip is None:
                continue
            mask = intersect(mask, clip, tick)
            if mask is None:
                continue
        layers.append((color, mask))
    return layers


def _dash_mask(
    kind: str,
    width: int,
    w: int,
    h: int,
    widths: tuple[int, int, int, int],
    radii: Radii,
    paint: Painter,
    tick: Callable[[], object] | None,
) -> Mask | None:
    """The dashes or dots of a rounded border, ``width`` wide, all the way round."""
    top, right, bottom, left = (v / 2.0 for v in widths)
    mw, mh = w - left - right, h - top - bottom
    if mw <= 0.0 or mh <= 0.0:
        return _ring(paint, w, h, radii, (0, 0, 0, 0), widths, tick)
    middle = shrink_radii(radii, top, right, bottom, left)
    builder = PathBuilder()
    _add_rounded_rect(builder, left, top, mw, mh, middle)
    path = builder.build()
    length = _closed_length(mw, mh, middle)
    cap = "butt"
    if kind == "dashed":
        dash, gap = _dash_sizes(width)
        gap = select_gap(length, dash, gap, closed=True)
    else:
        dash = float(width)
        gap = select_gap(length, dash, dash, closed=True)
        if width > 3:
            cap, dash, gap = "round", 0.0, dash + gap
    if not math.isfinite(gap) or gap < 0.0:
        stroke = Stroke(width=width)
    else:
        stroke = Stroke(width=width, cap=cap, dashes=(dash, gap))
    mask = paint(path, "nonzero", stroke)
    if mask is None or len(set(widths)) == 1:
        return mask
    ring = _ring(paint, w, h, radii, (0, 0, 0, 0), widths, tick)
    return None if ring is None else intersect(mask, ring, tick)


def border_layers(
    w: int,
    h: int,
    widths: tuple[int, int, int, int],
    colors: tuple[RGBA | None, ...],
    styles: tuple[str, str, str, str],
    radii: Radii | None,
    paint: Painter,
    window: tuple[int, int, int, int],
    tick: Callable[[], object] | None = None,
) -> list[tuple[RGBA, Mask]]:
    """The coloured masks of a border on a ``w`` by ``h`` box at the origin.

    ``paint`` fills or strokes a path in box coordinates, and ``window`` is the
    part of them that can be seen. The coverage of different masks adds up, so
    they are to be composited together.
    """
    sides: list[tuple[str, RGBA, RGBA] | None] = []
    for side in range(4):
        color, style = colors[side], styles[side]
        if widths[side] <= 0 or color is None or style in ("none", "hidden"):
            sides.append(None)
        else:
            sides.append(normalize_side(style, widths[side], color, side))
    if radii is None:
        return _square_layers(w, h, widths, sides, paint, window, tick)
    return _rounded_layers(w, h, widths, sides, radii, paint, window, tick)
