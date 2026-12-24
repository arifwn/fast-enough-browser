"""SVG ``<linearGradient>`` and ``<radialGradient>`` resolution (step 6i-1)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from fastenough import css
from fastenough.css import values

from ..display_list import (
    RGBA,
    GradientStop,
    PathGradient,
    channel_byte,
    color_to_rgba,
)
from ..vector.stroke import Stroke
from ..vector.transform import Transform
from ._geometry import (
    SVG_NAMESPACE,
    XLINK_NAMESPACE,
    parse_stop_offset,
    parse_svg_length_attr,
    parse_svg_transform,
    resolve_length,
)

#: Maximum ``href`` chain length followed when resolving an SVG gradient.
MAX_GRADIENT_CHAIN = 4096

_GRADIENT_TAGS = frozenset({"linearGradient", "radialGradient"})
_LINEAR_ATTRS = ("x1", "y1", "x2", "y2")
_RADIAL_ATTRS = ("cx", "cy", "r", "fx", "fy", "fr")
_VALID_UNITS = frozenset({"objectBoundingBox", "userSpaceOnUse"})
_VALID_SPREAD = frozenset({"pad", "reflect", "repeat"})


@dataclass(frozen=True, slots=True)
class SvgGradientDef:
    """Resolved, uninstantiated SVG gradient element with inherited stops."""

    kind: str
    units: str
    transform: Transform
    spread: str
    space: str
    attrs: Mapping[str, Any]
    font_size: float
    stops: tuple[GradientStop, ...]


def _element_href(element: Any) -> str | None:
    href = element.get_attribute("href")
    if href is None:
        fn = getattr(element, "get_attribute_ns", None)
        if fn is not None:
            href = fn(XLINK_NAMESPACE, "href")
        if href is None:
            href = element.get_attribute("xlink:href")
    if href is None:
        return None
    return href.strip(" \t\r\n\f")


def _color_to_space(
    color_val: Any, space: str
) -> tuple[tuple[float | None, ...], float]:
    """Convert a computed CSS color to ``space`` channels in ``0..1`` and alpha."""
    if isinstance(color_val, values.Color):
        if space == "srgb":
            return (
                color_val.r / 255.0,
                color_val.g / 255.0,
                color_val.b / 255.0,
            ), color_val.alpha
        converted = values.convert_color(color_val, space)
    elif isinstance(color_val, values.ColorFunction):
        converted = values.convert_color(color_val, space)
    else:
        return (0.0, 0.0, 0.0), 0.0
    if isinstance(converted, values.Color):
        return (
            converted.r / 255.0,
            converted.g / 255.0,
            converted.b / 255.0,
        ), converted.alpha
    alpha = 0.0 if converted.alpha is None else float(converted.alpha)
    return converted.channels, alpha


def _collect_stops(
    grad_el: Any,
    resolver: css.StyleResolver,
    space: str,
    tick: Callable[[], object] | None,
) -> tuple[GradientStop, ...]:
    stops: list[GradientStop] = []
    prev_offset = 0.0
    for idx, child in enumerate(grad_el.element_children()):
        if tick is not None and not idx & 63:
            tick()
        if (
            getattr(child, "namespace_uri", None) != SVG_NAMESPACE
            or getattr(child, "local_name", None) != "stop"
        ):
            continue
        offset = parse_stop_offset(child.get_attribute("offset"))
        offset = max(offset, prev_offset)
        prev_offset = offset
        sstyle = resolver.computed_style(child)
        stop_col = sstyle["stop-color"]
        if stop_col == "currentcolor":
            stop_col = sstyle["color"]
        channels, color_alpha = _color_to_space(stop_col, space)
        stop_op = float(sstyle["stop-opacity"])
        alpha = max(0.0, min(1.0, color_alpha * stop_op))
        stops.append(GradientStop(offset, channels, alpha))
    return tuple(stops)


def resolve_gradient_def(
    target_id: str,
    id_map: Mapping[str, Any],
    resolver: css.StyleResolver,
    cache: dict[str, SvgGradientDef | None],
    tick: Callable[[], object] | None = None,
) -> SvgGradientDef | None:
    """Resolve ``#target_id`` to an :class:`SvgGradientDef` or ``None``."""
    if target_id in cache:
        return cache[target_id]
    el = id_map.get(target_id)
    if (
        el is None
        or getattr(el, "namespace_uri", None) != SVG_NAMESPACE
        or getattr(el, "local_name", None) not in _GRADIENT_TAGS
    ):
        cache[target_id] = None
        return None

    chain: list[Any] = []
    visited: set[int] = set()
    cur: Any = el
    while cur is not None and len(chain) < MAX_GRADIENT_CHAIN:
        cid = id(cur)
        if cid in visited:
            break
        visited.add(cid)
        chain.append(cur)
        if tick is not None and not len(chain) & 63:
            tick()
        href = _element_href(cur)
        if not href or not href.startswith("#") or len(href) <= 1:
            break
        nxt = id_map.get(href[1:])
        if (
            nxt is None
            or getattr(nxt, "namespace_uri", None) != SVG_NAMESPACE
            or getattr(nxt, "local_name", None) not in _GRADIENT_TAGS
        ):
            break
        cur = nxt

    kind = "linear" if el.local_name == "linearGradient" else "radial"
    units = "objectBoundingBox"
    for node in chain:
        raw_u = node.get_attribute("gradientUnits")
        if raw_u in _VALID_UNITS:
            units = raw_u
            break

    spread = "pad"
    for node in chain:
        raw_s = node.get_attribute("spreadMethod")
        if raw_s in _VALID_SPREAD:
            spread = raw_s
            break

    transform = Transform()
    for node in chain:
        raw_t = node.get_attribute("gradientTransform")
        if raw_t is not None:
            parsed_t = parse_svg_transform(raw_t)
            if parsed_t is not None:
                transform = parsed_t
                break

    attr_names = _LINEAR_ATTRS if kind == "linear" else _RADIAL_ATTRS
    attrs: dict[str, Any] = {}
    for name in attr_names:
        val = None
        for node in chain:
            parsed = parse_svg_length_attr(node.get_attribute(name))
            if parsed is not None:
                val = parsed
                break
        attrs[name] = val

    grad_style = resolver.computed_style(el)
    space = (
        "srgb-linear" if grad_style["color-interpolation"] == "linearrgb" else "srgb"
    )
    font_size = float(grad_style["font-size"])

    stops: tuple[GradientStop, ...] = ()
    for node in chain:
        if any(
            getattr(c, "namespace_uri", None) == SVG_NAMESPACE
            and getattr(c, "local_name", None) == "stop"
            for c in node.element_children()
        ):
            stops = _collect_stops(node, resolver, space, tick)
            break

    gdef = SvgGradientDef(
        kind=kind,
        units=units,
        transform=transform,
        spread=spread,
        space=space,
        attrs=attrs,
        font_size=font_size,
        stops=stops,
    )
    cache[target_id] = gdef
    return gdef


def instantiate_path_gradient(
    gdef: SvgGradientDef,
    bbox: tuple[float, float, float, float] | None,
    user_vw: float,
    user_vh: float,
    diag: float,
    root_fs: float,
    opacity: float,
) -> PathGradient | str | None:
    """Instantiate ``gdef`` for a shape, returning ``PathGradient``, ``"none"``, or ``None``.

    Returns:
    - ``"none"`` when the gradient paints nothing (zero stops or zero opacity;
      fallback colour is NOT used).
    - ``None`` when coordinate space collapses (zero-width/height
      ``objectBoundingBox`` or non-invertible ``gradientTransform``; caller
      uses the paint fallback colour).
    """
    if not gdef.stops or opacity <= 0.0:
        return "none"
    if gdef.units == "objectBoundingBox":
        if bbox is None or bbox[2] <= 0.0 or bbox[3] <= 0.0:
            return None
        bx, by, bw, bh = bbox
        grad_to_shape = Transform(bw, 0.0, 0.0, bh, bx, by) @ gdef.transform
        basis_x = basis_y = basis_r = 1.0
        default_x2 = 1.0
        default_cx = default_cy = default_r = 0.5
    else:
        grad_to_shape = gdef.transform
        basis_x, basis_y, basis_r = user_vw, user_vh, diag
        default_x2 = user_vw
        default_cx = 0.5 * user_vw
        default_cy = 0.5 * user_vh
        default_r = 0.5 * diag

    if not grad_to_shape.is_finite or grad_to_shape.inverse() is None:
        return None

    fs = gdef.font_size
    attrs = gdef.attrs
    if gdef.kind == "linear":
        x1 = (
            0.0
            if attrs["x1"] is None
            else resolve_length(
                attrs["x1"], basis_x, font_size=fs, root_font_size=root_fs
            )
        )
        y1 = (
            0.0
            if attrs["y1"] is None
            else resolve_length(
                attrs["y1"], basis_y, font_size=fs, root_font_size=root_fs
            )
        )
        x2 = (
            default_x2
            if attrs["x2"] is None
            else resolve_length(
                attrs["x2"], basis_x, font_size=fs, root_font_size=root_fs
            )
        )
        y2 = (
            0.0
            if attrs["y2"] is None
            else resolve_length(
                attrs["y2"], basis_y, font_size=fs, root_font_size=root_fs
            )
        )
        if not all(map(math.isfinite, (x1, y1, x2, y2))):
            return None
        geom: tuple[float, ...] = (x1, y1, x2, y2)
    else:
        cx = (
            default_cx
            if attrs["cx"] is None
            else resolve_length(
                attrs["cx"], basis_x, font_size=fs, root_font_size=root_fs
            )
        )
        cy = (
            default_cy
            if attrs["cy"] is None
            else resolve_length(
                attrs["cy"], basis_y, font_size=fs, root_font_size=root_fs
            )
        )
        r = (
            default_r
            if attrs["r"] is None
            else resolve_length(
                attrs["r"], basis_r, font_size=fs, root_font_size=root_fs
            )
        )
        fx = (
            cx
            if attrs["fx"] is None
            else resolve_length(
                attrs["fx"], basis_x, font_size=fs, root_font_size=root_fs
            )
        )
        fy = (
            cy
            if attrs["fy"] is None
            else resolve_length(
                attrs["fy"], basis_y, font_size=fs, root_font_size=root_fs
            )
        )
        fr = (
            0.0
            if attrs["fr"] is None
            else resolve_length(
                attrs["fr"], basis_r, font_size=fs, root_font_size=root_fs
            )
        )
        if not all(map(math.isfinite, (cx, cy, r, fx, fy, fr))):
            return None
        r = max(0.0, r)
        fr = max(0.0, fr)
        geom = (cx, cy, r, fx, fy, fr)

    return PathGradient(
        kind=gdef.kind,
        geometry=geom,
        stops=gdef.stops,
        transform=grad_to_shape,
        spread=gdef.spread,
        space=gdef.space,
        opacity=min(1.0, opacity),
    )


def resolve_svg_paint(
    paint_val: Any,
    element_color: Any,
    opacity: float,
    paint_servers: Mapping[str, SvgGradientDef | None] | None = None,
    bbox: tuple[float, float, float, float] | None = None,
    user_vw: float = 0.0,
    user_vh: float = 0.0,
    diag: float = 0.0,
    root_fs: float = 16.0,
) -> tuple[RGBA, PathGradient | None] | None:
    """Resolve an SVG ``fill`` or ``stroke`` paint + opacity to ``(RGBA, PathGradient | None)``."""
    if opacity <= 0.0:
        return None
    if isinstance(paint_val, tuple):
        url_obj, fallback = paint_val
        if (
            paint_servers is not None
            and isinstance(url_obj, values.URL)
            and url_obj.value.startswith("#")
            and len(url_obj.value) > 1
        ):
            gdef = paint_servers.get(url_obj.value[1:])
            if gdef is not None:
                pg = instantiate_path_gradient(
                    gdef, bbox, user_vw, user_vh, diag, root_fs, opacity
                )
                if pg == "none":
                    return None
                if isinstance(pg, PathGradient):
                    return ((0, 0, 0, 0), pg)
        paint_val = fallback
    if paint_val is None or paint_val in ("none", "context-fill", "context-stroke"):
        return None
    if paint_val == "currentcolor":
        paint_val = element_color
    rgba = color_to_rgba(paint_val)
    if rgba is None:
        return None
    if opacity >= 1.0:
        return (rgba, None)
    alpha = channel_byte(rgba[3] * opacity)
    if alpha == 0:
        return None
    return ((rgba[0], rgba[1], rgba[2], alpha), None)


def stroke_from_style(
    style: Mapping[str, Any], diag: float, root_fs: float
) -> Stroke | None:
    """Build a :class:`Stroke` from computed SVG stroke properties, or ``None``."""
    fs = float(style["font-size"])
    width = resolve_length(
        style["stroke-width"], diag, font_size=fs, root_font_size=root_fs
    )
    if not math.isfinite(width) or width <= 0.0:
        return None
    join = style["stroke-linejoin"]
    if join in ("miter-clip", "arcs"):
        join = "miter"
    cap = style["stroke-linecap"]
    miter_limit = float(style["stroke-miterlimit"])
    raw_dash = style["stroke-dasharray"]
    dashes: tuple[float, ...] = ()
    if raw_dash != "none" and raw_dash:
        dashes = tuple(
            resolve_length(item, diag, font_size=fs, root_font_size=root_fs)
            for item in raw_dash
        )
    offset = resolve_length(
        style["stroke-dashoffset"], diag, font_size=fs, root_font_size=root_fs
    )
    return Stroke(
        width=width,
        join=join,
        cap=cap,
        miter_limit=miter_limit,
        dashes=dashes,
        dash_offset=offset,
    )


def svg_paint_order(style: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the ``("fill", "stroke")`` order for ``style["paint-order"]``."""
    po = style["paint-order"]
    if po == "normal":
        return ("fill", "stroke")
    order = tuple(k for k in po if k in ("fill", "stroke"))
    for k in ("fill", "stroke"):
        if k not in order:
            order = (*order, k)
    return order
