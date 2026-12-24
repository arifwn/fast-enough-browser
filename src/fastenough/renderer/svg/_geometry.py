"""SVG geometry helpers: viewBox, preserveAspectRatio, lengths, points, and shape paths."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from fastenough.css import properties, values
from fastenough.css._svg_path import SVGPath

from ..vector.path import Path, PathBuilder
from ..vector.transform import Transform

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"

_SPACE = " \t\r\n\f"
_NUMBER_RE = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?")
_PLAIN_NUMBER_RE = re.compile(
    r"[ \t\r\n\f]*[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?[ \t\r\n\f]*"
)

_ALIGN_FACTORS: dict[str, tuple[float, float]] = {
    "xMinYMin": (0.0, 0.0),
    "xMidYMin": (0.5, 0.0),
    "xMaxYMin": (1.0, 0.0),
    "xMinYMid": (0.0, 0.5),
    "xMidYMid": (0.5, 0.5),
    "xMaxYMid": (1.0, 0.5),
    "xMinYMax": (0.0, 1.0),
    "xMidYMax": (0.5, 1.0),
    "xMaxYMax": (1.0, 1.0),
}
_DEFAULT_PAR = ("xMidYMid", "meet")
_SQRT2 = math.sqrt(2.0)
_ABS_UNIT_PX: dict[str, float] = {
    "px": 1.0,
    "cm": 96.0 / 2.54,
    "mm": 96.0 / 25.4,
    "q": 96.0 / 101.6,
    "in": 96.0,
    "pc": 16.0,
    "pt": 96.0 / 72.0,
}


def parse_number_list(
    raw: str | None,
    *,
    allow_trailing_comma: bool = False,
    tick: Callable[[], object] | None = None,
) -> tuple[list[float], bool]:
    """Parse SVG comma/whitespace-separated numbers.

    Returns ``(numbers, syntax_error)``. A trailing comma is accepted only when
    ``allow_trailing_comma`` is true.
    """
    if not raw:
        return [], False
    pos = 0
    n = len(raw)
    numbers: list[float] = []
    while pos < n and raw[pos] in _SPACE:
        pos += 1
    if pos == n:
        return [], False
    while pos < n:
        if tick is not None and not len(numbers) & 1023:
            tick()
        match = _NUMBER_RE.match(raw, pos)
        if match is None:
            return [], True
        val = float(match.group())
        if not math.isfinite(val):
            return [], True
        numbers.append(val)
        pos = match.end()
        had_space = False
        while pos < n and raw[pos] in _SPACE:
            had_space = True
            pos += 1
        if pos == n:
            break
        if raw[pos] == ",":
            pos += 1
            while pos < n and raw[pos] in _SPACE:
                pos += 1
            if pos == n:
                return (numbers, False) if allow_trailing_comma else ([], True)
        elif not had_space and raw[pos] not in "+-.":
            # Two numbers without a separator (e.g. ``10px`` vs ``10-20``).
            return [], True
    return numbers, False


def parse_viewbox(
    raw: str | None,
) -> tuple[bool, tuple[float, float, float, float] | None]:
    """Parse an SVG ``viewBox`` attribute.

    Returns ``(is_valid, rect)``:
    - ``(False, None)`` when absent, syntactically invalid, or negative width/height
      (Chrome ignores the ``viewBox`` attribute).
    - ``(True, None)`` when syntactically valid with zero width or height
      (Chrome disables rendering of the viewport).
    - ``(True, (min_x, min_y, width, height))`` when positive and finite.
    """
    if raw is None:
        return False, None
    nums, err = parse_number_list(raw)
    if err or len(nums) != 4:
        return False, None
    min_x, min_y, width, height = nums
    if width < 0.0 or height < 0.0:
        return False, None
    if width == 0.0 or height == 0.0:
        return True, None
    return True, (min_x, min_y, width, height)


def svg_viewbox_ratio(raw: str | None) -> float | None:
    """Return the positive finite ``width / height`` of a ``viewBox``, else ``None``."""
    valid, vb = parse_viewbox(raw)
    if not valid or vb is None:
        return None
    ratio = vb[2] / vb[3]
    return ratio if 0.0 < ratio < math.inf else None


def parse_preserve_aspect_ratio(raw: str | None) -> tuple[str, str]:
    """Parse ``preserveAspectRatio`` (case-sensitive) into ``(align, meet_or_slice)``."""
    if not raw:
        return _DEFAULT_PAR
    parts = [part for part in re.split(r"[ \t\r\n\f]+", raw.strip(_SPACE)) if part]
    if not parts:
        return _DEFAULT_PAR
    idx = 0
    if parts[0] == "defer":
        idx = 1
    if idx >= len(parts):
        return _DEFAULT_PAR
    align = parts[idx]
    if align != "none" and align not in _ALIGN_FACTORS:
        return _DEFAULT_PAR
    idx += 1
    if idx == len(parts):
        return (align, "meet")
    if idx == len(parts) - 1 and parts[idx] in ("meet", "slice"):
        return (align, parts[idx])
    return _DEFAULT_PAR


def viewbox_matrix(
    vx: float,
    vy: float,
    vw: float,
    vh: float,
    viewbox: tuple[float, float, float, float] | None,
    par: tuple[str, str] = _DEFAULT_PAR,
) -> Transform:
    """Return the ``Transform`` mapping ``viewBox`` into ``(vx, vy, vw, vh)``."""
    if viewbox is None:
        return Transform.translate(vx, vy)
    vb_x, vb_y, vb_w, vb_h = viewbox
    if vb_w <= 0.0 or vb_h <= 0.0 or vw <= 0.0 or vh <= 0.0:
        return Transform.translate(vx, vy)
    sx = vw / vb_w
    sy = vh / vb_h
    align, meet_or_slice = par
    if align == "none":
        return Transform(sx, 0.0, 0.0, sy, vx - vb_x * sx, vy - vb_y * sy)
    scale = min(sx, sy) if meet_or_slice == "meet" else max(sx, sy)
    ax, ay = _ALIGN_FACTORS[align]
    tx = vx + (vw - vb_w * scale) * ax - vb_x * scale
    ty = vy + (vh - vb_h * scale) * ay - vb_y * scale
    return Transform(scale, 0.0, 0.0, scale, tx, ty)


def parse_points(raw: str | None) -> tuple[tuple[float, float], ...]:
    """Parse ``points`` for ``<polyline>``/``<polygon>`` using the SVG number grammar.

    Matches Chrome 158: syntax errors return ``()``, while a trailing comma or
    odd trailing coordinate keeps the complete coordinate pairs before it.
    """
    if not raw:
        return ()
    nums, err = parse_number_list(raw, allow_trailing_comma=True)
    if err or len(nums) < 2:
        return ()
    even = len(nums) - (len(nums) % 2)
    return tuple((nums[i], nums[i + 1]) for i in range(0, even, 2))


def parse_svg_length_attr(raw: str | None) -> Any:
    """Parse an SVG length-or-percentage attribute (e.g. ``x1``, ``width``)."""
    if raw is None:
        return None
    if _PLAIN_NUMBER_RE.fullmatch(raw):
        val = float(raw.strip(_SPACE))
        return val if math.isfinite(val) else None
    parsed = properties.parse_declaration("x", raw)
    if parsed is None:
        return None
    return parsed.get("x")


def parse_svg_length_list(
    raw: str | None, *, tick: Callable[[], object] | None = None
) -> tuple[Any, ...]:
    """Parse an SVG ``<list-of-lengths>`` attribute (``x``, ``y``, ``dx``, ``dy``).

    Rejects the whole list (returning ``()``) if any item is invalid, matching
    Chrome 158.
    """
    if not raw:
        return ()
    nums, err = parse_number_list(raw, allow_trailing_comma=False, tick=tick)
    if not err:
        return tuple(nums)
    # Slow path for units, percentages, or calc().
    out: list[Any] = []
    pos = 0
    n = len(raw)
    while pos < n and raw[pos] in _SPACE:
        pos += 1
    while pos < n:
        if tick is not None and not len(out) & 1023:
            tick()
        start = pos
        depth = 0
        while pos < n:
            ch = raw[pos]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth > 0:
                    depth -= 1
            elif depth == 0 and (ch in _SPACE or ch == ","):
                break
            pos += 1
        token = raw[start:pos]
        if not token:
            return ()
        val = parse_svg_length_attr(token)
        if val is None:
            return ()
        out.append(val)
        saw_space = False
        while pos < n and raw[pos] in _SPACE:
            saw_space = True
            pos += 1
        if pos == n:
            break
        if raw[pos] == ",":
            pos += 1
            while pos < n and raw[pos] in _SPACE:
                pos += 1
            if pos == n:
                return ()
        elif not saw_space:
            return ()
    return tuple(out)


def parse_svg_rotate_list(
    raw: str | None, *, tick: Callable[[], object] | None = None
) -> tuple[float, ...]:
    """Parse an SVG ``rotate`` number list (returning ``()`` on any syntax error)."""
    if not raw:
        return ()
    nums, err = parse_number_list(raw, allow_trailing_comma=False, tick=tick)
    return () if err else tuple(nums)


def parse_svg_text_length(raw: str | None) -> Any:
    """Parse a non-negative SVG ``textLength`` attribute, else ``None``."""
    val = parse_svg_length_attr(raw)
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val) if val >= 0.0 else None
    if isinstance(val, (values.Length, values.Percentage)):
        return val if val.value >= 0.0 else None
    return val


def resolve_length(
    val: Any,
    basis: float,
    *,
    font_size: float = 16.0,
    root_font_size: float = 16.0,
) -> float:
    """Resolve a computed or parsed SVG length-percentage against ``basis``."""
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, values.Percentage):
        return val.value * basis / 100.0
    if isinstance(val, values.Calc):
        return float(val.resolve(basis))
    if isinstance(val, values.Length):
        unit = val.unit
        num = val.value
        if unit == "px":
            return float(num)
        if unit == "em":
            return float(num * font_size)
        if unit == "rem":
            return float(num * root_font_size)
        if unit in ("ex", "cap"):
            return float(num * font_size * 0.5)
        if unit == "ch":
            return float(num * font_size * 0.5)
        if unit == "ic":
            return float(num * font_size)
        if unit == "rex":
            return float(num * root_font_size * 0.5)
        if unit == "rch":
            return float(num * root_font_size * 0.5)
        if unit == "ric":
            return float(num * root_font_size)
        factor = _ABS_UNIT_PX.get(unit.lower())
        if factor is not None:
            return float(num * factor)
        return float(num)
    return 0.0


def normalized_diagonal(vw: float, vh: float) -> float:
    """SVG normalized viewport diagonal ``hypot(vw, vh) / sqrt(2)``."""
    return math.hypot(vw, vh) / _SQRT2


def _resolve_radii(rx: float | str, ry: float | str) -> tuple[float, float] | None:
    """Resolve SVG 2 ``rx``/``ry`` ``auto`` and negative-value fallback rules."""
    rx_auto = rx == "auto"
    ry_auto = ry == "auto"
    rx_f = 0.0 if rx_auto else float(rx)
    ry_f = 0.0 if ry_auto else float(ry)
    if not (math.isfinite(rx_f) and math.isfinite(ry_f)):
        return None
    if not rx_auto and rx_f < 0.0:
        rx_auto = True
    if not ry_auto and ry_f < 0.0:
        ry_auto = True
    if rx_auto and ry_auto:
        return (0.0, 0.0)
    if rx_auto:
        return (max(0.0, ry_f), max(0.0, ry_f))
    if ry_auto:
        return (max(0.0, rx_f), max(0.0, rx_f))
    return (rx_f, ry_f)


def rect_path(
    x: float,
    y: float,
    width: float,
    height: float,
    rx: float | str,
    ry: float | str,
) -> Path:
    """Build a ``Path`` for an SVG ``<rect>`` with SVG 2 ``rx``/``ry`` auto rules."""
    if not (
        math.isfinite(x)
        and math.isfinite(y)
        and math.isfinite(width)
        and math.isfinite(height)
    ):
        return Path()
    if width <= 0.0 or height <= 0.0:
        return Path()
    radii = _resolve_radii(rx, ry)
    if radii is None:
        return Path()
    return Path.rect(x, y, width, height, radii[0], radii[1])


def circle_path(cx: float, cy: float, r: float) -> Path:
    """Build a ``Path`` for an SVG ``<circle>``."""
    if not (math.isfinite(cx) and math.isfinite(cy) and math.isfinite(r)) or r <= 0.0:
        return Path()
    return Path.ellipse(cx, cy, r, r)


def ellipse_path(cx: float, cy: float, rx: float | str, ry: float | str) -> Path:
    """Build a ``Path`` for an SVG ``<ellipse>``."""
    if not (math.isfinite(cx) and math.isfinite(cy)):
        return Path()
    radii = _resolve_radii(rx, ry)
    if radii is None or radii[0] <= 0.0 or radii[1] <= 0.0:
        return Path()
    return Path.ellipse(cx, cy, radii[0], radii[1])


def line_path(x1: float, y1: float, x2: float, y2: float) -> Path:
    """Build a ``Path`` for an SVG ``<line>``."""
    if not (
        math.isfinite(x1)
        and math.isfinite(y1)
        and math.isfinite(x2)
        and math.isfinite(y2)
    ):
        return Path()
    return PathBuilder().move_to(x1, y1).line_to(x2, y2).build()


def poly_path(points: Sequence[tuple[float, float]], *, closed: bool) -> Path:
    """Build a ``Path`` for an SVG ``<polyline>`` or ``<polygon>``."""
    if not points:
        return Path()
    return Path.polygon(points, closed=closed)


def svg_path_to_vector_path(
    svg_path: SVGPath, tick: Callable[[], object] | None = None
) -> Path:
    """Convert a parsed ``css._svg_path.SVGPath`` to a ``renderer.vector.Path``."""
    commands = svg_path.commands
    if not commands:
        return Path()
    builder = PathBuilder()
    cx = cy = sx = sy = 0.0
    prev_cmd = ""
    prev_ctrl: tuple[float, float] = (0.0, 0.0)
    for idx, (cmd, args) in enumerate(commands):
        if tick is not None and not idx & 1023:
            tick()
        if cmd == "M":
            cx, cy = args
            sx, sy = cx, cy
            builder.move_to(cx, cy)
            prev_ctrl = (cx, cy)
        elif cmd == "L":
            cx, cy = args
            builder.line_to(cx, cy)
            prev_ctrl = (cx, cy)
        elif cmd == "H":
            cx = args[0]
            builder.line_to(cx, cy)
            prev_ctrl = (cx, cy)
        elif cmd == "V":
            cy = args[0]
            builder.line_to(cx, cy)
            prev_ctrl = (cx, cy)
        elif cmd == "C":
            x1, y1, x2, y2, x, y = args
            builder.cubic_to(x1, y1, x2, y2, x, y)
            prev_ctrl = (x2, y2)
            cx, cy = x, y
        elif cmd == "S":
            if prev_cmd in ("C", "S"):
                x1 = 2.0 * cx - prev_ctrl[0]
                y1 = 2.0 * cy - prev_ctrl[1]
            else:
                x1, y1 = cx, cy
            x2, y2, x, y = args
            builder.cubic_to(x1, y1, x2, y2, x, y)
            prev_ctrl = (x2, y2)
            cx, cy = x, y
        elif cmd == "Q":
            x1, y1, x, y = args
            builder.quad_to(x1, y1, x, y)
            prev_ctrl = (x1, y1)
            cx, cy = x, y
        elif cmd == "T":
            if prev_cmd in ("Q", "T"):
                x1 = 2.0 * cx - prev_ctrl[0]
                y1 = 2.0 * cy - prev_ctrl[1]
            else:
                x1, y1 = cx, cy
            x, y = args
            builder.quad_to(x1, y1, x, y)
            prev_ctrl = (x1, y1)
            cx, cy = x, y
        elif cmd == "A":
            rx, ry, rot, large, sweep, x, y = args
            builder.arc_to(rx, ry, rot, bool(large), bool(sweep), x, y)
            cx, cy = x, y
            prev_ctrl = (cx, cy)
        elif cmd == "Z":
            builder.close()
            cx, cy = sx, sy
            prev_ctrl = (cx, cy)
        prev_cmd = cmd
    return builder.build()


def path_bounds(path: Path) -> tuple[float, float, float, float] | None:
    """Return ``(min_x, min_y, width, height)`` of ``path.coords``, else ``None``."""
    co = path.coords
    if not co or not path.is_finite:
        return None
    xs = co[0::2]
    ys = co[1::2]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    return (x0, y0, x1 - x0, y1 - y0)


_TRANSFORM_NAME_RE = re.compile(r"[A-Za-z]+")
_TRANSFORM_COUNTS: dict[str, tuple[int, ...]] = {
    "matrix": (6,),
    "translate": (1, 2),
    "scale": (1, 2),
    "rotate": (1, 3),
    "skewX": (1,),
    "skewY": (1,),
}


def parse_svg_transform(raw: str | None) -> Transform | None:
    """Parse an SVG ``transform`` / ``gradientTransform`` list to a :class:`Transform`.

    Returns ``None`` when absent or syntactically invalid (Chrome ignores invalid
    ``gradientTransform`` attributes).
    """
    if not raw:
        return None
    pos = 0
    n = len(raw)
    result = Transform()
    found = False
    while True:
        while pos < n and raw[pos] in _SPACE:
            pos += 1
        if pos == n:
            return result if found else None
        if raw[pos] == "," and found:
            pos += 1
            while pos < n and raw[pos] in _SPACE:
                pos += 1
        match = _TRANSFORM_NAME_RE.match(raw, pos)
        if match is None:
            return None
        name = match.group()
        counts = _TRANSFORM_COUNTS.get(name)
        if counts is None:
            return None
        pos = match.end()
        while pos < n and raw[pos] in _SPACE:
            pos += 1
        if pos == n or raw[pos] != "(":
            return None
        pos += 1
        args: list[float] = []
        while True:
            begin = pos
            while pos < n and raw[pos] in _SPACE:
                pos += 1
            separated = pos > begin
            if pos < n and raw[pos] == ")":
                pos += 1
                break
            if args and pos < n and raw[pos] == ",":
                pos += 1
                while pos < n and raw[pos] in _SPACE:
                    pos += 1
            elif args and not separated:
                return None
            num_m = _NUMBER_RE.match(raw, pos)
            if num_m is None:
                return None
            val = float(num_m.group())
            if not math.isfinite(val):
                return None
            args.append(val)
            pos = num_m.end()
        if len(args) not in counts:
            return None
        found = True
        if name == "matrix":
            step = Transform(args[0], args[1], args[2], args[3], args[4], args[5])
        elif name == "translate":
            step = Transform.translate(args[0], args[1] if len(args) > 1 else 0.0)
        elif name == "scale":
            sx = args[0]
            step = Transform.scale(sx, args[1] if len(args) > 1 else sx)
        elif name == "rotate":
            if len(args) == 3:
                step = (
                    Transform.translate(args[1], args[2])
                    @ Transform.rotate(args[0])
                    @ Transform.translate(-args[1], -args[2])
                )
            else:
                step = Transform.rotate(args[0])
        elif name == "skewX":
            step = Transform.skew(args[0], 0.0)
        else:
            step = Transform.skew(0.0, args[0])
        result = result @ step


def parse_stop_offset(raw: str | None) -> float:
    """Parse an SVG ``<stop offset>`` number or percentage, clamped to ``[0, 1]``."""
    if not raw:
        return 0.0
    stripped = raw.strip(_SPACE)
    if not stripped:
        return 0.0
    is_pct = stripped.endswith("%")
    num_str = stripped[:-1] if is_pct else stripped
    if not _PLAIN_NUMBER_RE.fullmatch(num_str):
        return 0.0
    val = float(num_str)
    if not math.isfinite(val):
        return 0.0
    if is_pct:
        val *= 0.01
    return 0.0 if val <= 0.0 else (min(1.0, val))


def build_shape_path(
    kind: str,
    style: Mapping[str, Any],
    extra: Any,
    user_vw: float,
    user_vh: float,
    diag: float,
    root_fs: float,
) -> Path:
    """Build the local-space :class:`Path` for an SVG shape element."""
    if kind == "path":
        return extra
    if kind in ("polyline", "polygon"):
        return poly_path(extra, closed=(kind == "polygon"))
    fs = float(style["font-size"])
    if kind == "line":
        x1_r, y1_r, x2_r, y2_r = extra
        x1 = (
            0.0
            if x1_r is None
            else resolve_length(x1_r, user_vw, font_size=fs, root_font_size=root_fs)
        )
        y1 = (
            0.0
            if y1_r is None
            else resolve_length(y1_r, user_vh, font_size=fs, root_font_size=root_fs)
        )
        x2 = (
            0.0
            if x2_r is None
            else resolve_length(x2_r, user_vw, font_size=fs, root_font_size=root_fs)
        )
        y2 = (
            0.0
            if y2_r is None
            else resolve_length(y2_r, user_vh, font_size=fs, root_font_size=root_fs)
        )
        return line_path(x1, y1, x2, y2)
    if kind == "rect":
        w_val = style["width"]
        h_val = style["height"]
        if w_val == "auto" or h_val == "auto":
            return Path()
        x = resolve_length(style["x"], user_vw, font_size=fs, root_font_size=root_fs)
        y = resolve_length(style["y"], user_vh, font_size=fs, root_font_size=root_fs)
        w = resolve_length(w_val, user_vw, font_size=fs, root_font_size=root_fs)
        h = resolve_length(h_val, user_vh, font_size=fs, root_font_size=root_fs)
        rx_val = style["rx"]
        ry_val = style["ry"]
        rx: float | str = (
            "auto"
            if rx_val == "auto"
            else resolve_length(rx_val, user_vw, font_size=fs, root_font_size=root_fs)
        )
        ry: float | str = (
            "auto"
            if ry_val == "auto"
            else resolve_length(ry_val, user_vh, font_size=fs, root_font_size=root_fs)
        )
        return rect_path(x, y, w, h, rx, ry)
    if kind == "circle":
        cx = resolve_length(style["cx"], user_vw, font_size=fs, root_font_size=root_fs)
        cy = resolve_length(style["cy"], user_vh, font_size=fs, root_font_size=root_fs)
        r = resolve_length(style["r"], diag, font_size=fs, root_font_size=root_fs)
        return circle_path(cx, cy, r)
    if kind == "ellipse":
        cx = resolve_length(style["cx"], user_vw, font_size=fs, root_font_size=root_fs)
        cy = resolve_length(style["cy"], user_vh, font_size=fs, root_font_size=root_fs)
        rx_val = style["rx"]
        ry_val = style["ry"]
        rx = (
            "auto"
            if rx_val == "auto"
            else resolve_length(rx_val, user_vw, font_size=fs, root_font_size=root_fs)
        )
        ry = (
            "auto"
            if ry_val == "auto"
            else resolve_length(ry_val, user_vh, font_size=fs, root_font_size=root_fs)
        )
        return ellipse_path(cx, cy, rx, ry)
    return Path()
