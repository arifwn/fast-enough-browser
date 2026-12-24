"""SVG ``<clipPath>`` and CSS ``clip-path`` basic-shape resolution (step 6i-1)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from fastenough.css import values
from fastenough.css._svg_path import parse_path

from .._transforms import HIDDEN, has_transform, style_matrix
from ..display_list import DisplayCommand, PushPathClip
from ..geometry import Radii, Rect, fit_radii
from ..vector.path import Path, PathBuilder
from ..vector.transform import Transform
from ._geometry import (
    build_shape_path,
    circle_path,
    ellipse_path,
    normalized_diagonal,
    path_bounds,
    poly_path,
    resolve_length,
    svg_path_to_vector_path,
    viewbox_matrix,
)

#: Maximum chained ``clip-path`` references followed from one element.
MAX_CLIP_CHAIN = 4096

_BASIC_SHAPE_TYPES = (
    values.InsetShape,
    values.CircleShape,
    values.EllipseShape,
    values.PolygonShape,
    values.PathShape,
)


@dataclass(frozen=True, slots=True)
class SvgClipPathDef:
    """Parsed ``<clipPath>`` definition ready to instantiate against a target."""

    units: str
    transform: Transform | None
    children: tuple[Any, ...]
    inner_clip: Any
    font_size: float


def basic_shape_to_path(
    shape_val: Any,
    ref_box: Rect,
    *,
    font_size: float = 16.0,
    root_font_size: float = 16.0,
) -> tuple[Path, str] | None:
    """Convert a CSS basic shape or box keyword to ``(Path, fill_rule)``."""
    shape = (
        shape_val.shape if isinstance(shape_val, values.BasicShapeBox) else shape_val
    )
    rx, ry, rw, rh = ref_box.x, ref_box.y, ref_box.width, ref_box.height
    if not all(map(math.isfinite, (rx, ry, rw, rh))) or rw < 0.0 or rh < 0.0:
        return (Path(), "nonzero")

    if isinstance(shape, str):
        if shape == "none":
            return None
        return (
            (Path.rect(rx, ry, rw, rh), "nonzero")
            if rw > 0.0 and rh > 0.0
            else (Path(), "nonzero")
        )

    if isinstance(shape, values.InsetShape):
        t = resolve_length(
            shape.top, rh, font_size=font_size, root_font_size=root_font_size
        )
        r = resolve_length(
            shape.right, rw, font_size=font_size, root_font_size=root_font_size
        )
        b = resolve_length(
            shape.bottom, rh, font_size=font_size, root_font_size=root_font_size
        )
        l = resolve_length(
            shape.left, rw, font_size=font_size, root_font_size=root_font_size
        )
        x0 = rx + l
        y0 = ry + t
        iw = rw - l - r
        ih = rh - t - b
        if not (math.isfinite(iw) and math.isfinite(ih)) or iw <= 0.0 or ih <= 0.0:
            return (Path(), "nonzero")
        if shape.radii is None:
            return (Path.rect(x0, y0, iw, ih), "nonzero")
        resolved: list[tuple[float, float]] = []
        for rh_v, rv_v in shape.radii:
            ch = max(
                0.0,
                resolve_length(
                    rh_v, iw, font_size=font_size, root_font_size=root_font_size
                ),
            )
            cv = max(
                0.0,
                resolve_length(
                    rv_v, ih, font_size=font_size, root_font_size=root_font_size
                ),
            )
            resolved.append((ch, cv))
        radii: Radii = (resolved[0], resolved[1], resolved[2], resolved[3])
        fitted = fit_radii(radii, iw, ih)
        if fitted is None:
            return (Path.rect(x0, y0, iw, ih), "nonzero")
        return (PathBuilder().rounded_rect(x0, y0, iw, ih, fitted).build(), "nonzero")

    if isinstance(shape, values.CircleShape):
        cx = rx + resolve_length(
            shape.position.x, rw, font_size=font_size, root_font_size=root_font_size
        )
        cy = ry + resolve_length(
            shape.position.y, rh, font_size=font_size, root_font_size=root_font_size
        )
        rad_v = shape.radius
        if rad_v == "closest-side":
            rad = min(abs(cx - rx), abs(rx + rw - cx), abs(cy - ry), abs(ry + rh - cy))
        elif rad_v == "farthest-side":
            rad = max(abs(cx - rx), abs(rx + rw - cx), abs(cy - ry), abs(ry + rh - cy))
        else:
            rad = resolve_length(
                rad_v,
                normalized_diagonal(rw, rh),
                font_size=font_size,
                root_font_size=root_font_size,
            )
        return (circle_path(cx, cy, rad), "nonzero")

    if isinstance(shape, values.EllipseShape):
        cx = rx + resolve_length(
            shape.position.x, rw, font_size=font_size, root_font_size=root_font_size
        )
        cy = ry + resolve_length(
            shape.position.y, rh, font_size=font_size, root_font_size=root_font_size
        )
        rx_v, ry_v = shape.rx, shape.ry
        if rx_v == "closest-side":
            erx = min(abs(cx - rx), abs(rx + rw - cx))
        elif rx_v == "farthest-side":
            erx = max(abs(cx - rx), abs(rx + rw - cx))
        else:
            erx = resolve_length(
                rx_v, rw, font_size=font_size, root_font_size=root_font_size
            )
        if ry_v == "closest-side":
            ery = min(abs(cy - ry), abs(ry + rh - cy))
        elif ry_v == "farthest-side":
            ery = max(abs(cy - ry), abs(ry + rh - cy))
        else:
            ery = resolve_length(
                ry_v, rh, font_size=font_size, root_font_size=root_font_size
            )
        return (ellipse_path(cx, cy, erx, ery), "nonzero")

    if isinstance(shape, values.PolygonShape):
        pts = [
            (
                rx
                + resolve_length(
                    px_v, rw, font_size=font_size, root_font_size=root_font_size
                ),
                ry
                + resolve_length(
                    py_v, rh, font_size=font_size, root_font_size=root_font_size
                ),
            )
            for px_v, py_v in shape.points
        ]
        return (poly_path(pts, closed=True), shape.fill_rule)

    if isinstance(shape, values.PathShape):
        parsed = parse_path(shape.path, partial=False)
        if parsed is None:
            return (Path(), shape.fill_rule)
        p = svg_path_to_vector_path(parsed)
        if (rx != 0.0 or ry != 0.0) and p:
            p = p.transformed(Transform.translate(rx, ry))
        return (p, shape.fill_rule)

    return None


def _clip_node_transform(
    style: Mapping[str, Any], has_explicit_to: bool, ref_box: Rect
) -> Transform | None:
    if not has_transform(style):
        return None
    return style_matrix(style, ref_box, origin_zero=not has_explicit_to)


def _flatten_clip_children(
    children: tuple[Any, ...],
    base_ctm: Transform,
    user_vw: float,
    user_vh: float,
    diag: float,
    root_fs: float,
    measurer: Any = None,
) -> list[tuple[Path, Transform, str]]:
    """Iteratively flatten ``SvgClipPathDef.children`` into ``(Path, Transform, rule)`` tuples."""
    out: list[tuple[Path, Transform, str]] = []
    stack: list[tuple[Any, Transform, float, float, float]] = [
        (child, base_ctm, user_vw, user_vh, diag) for child in reversed(children)
    ]
    while stack:
        node, ctm, uvw, uvh, ud = stack.pop()
        if hasattr(node, "kind"):
            path = build_shape_path(
                node.kind, node.style, node.extra, uvw, uvh, ud, root_fs
            )
            if not path or not path.is_finite:
                continue
            sstyle = node.style
            if has_transform(sstyle):
                bbox = path_bounds(path)
                ref = Rect(*bbox) if bbox is not None else Rect(0.0, 0.0, 0.0, 0.0)
                local_t = _clip_node_transform(sstyle, node.has_explicit_to, ref)
                if local_t is HIDDEN:
                    continue
                shape_ctm = ctm if local_t is None else ctm @ local_t
            else:
                shape_ctm = ctm
            if not shape_ctm.is_finite:
                continue
            out.append((path, shape_ctm, sstyle["clip-rule"]))
        elif hasattr(node, "text_length"):
            from ._text import flatten_svg_text_paths

            if measurer is None:
                from ..fonts.bitmap import BitmapFontMeasurer

                measurer = BitmapFontMeasurer()
            out.extend(
                flatten_svg_text_paths(
                    node,
                    ctm,
                    Rect(0.0, 0.0, uvw, uvh),
                    uvw,
                    uvh,
                    root_fs,
                    measurer,
                )
            )
        elif hasattr(node, "viewbox"):
            vstyle = node.style
            if vstyle["display"] == "none":
                continue
            fs = float(vstyle["font-size"])
            nvx = resolve_length(node.x, uvw, font_size=fs, root_font_size=root_fs)
            nvy = resolve_length(node.y, uvh, font_size=fs, root_font_size=root_fs)
            nvw = resolve_length(node.width, uvw, font_size=fs, root_font_size=root_fs)
            nvh = resolve_length(node.height, uvh, font_size=fs, root_font_size=root_fs)
            if nvw <= 0.0 or nvh <= 0.0 or (node.has_viewbox and node.viewbox is None):
                continue
            local_t = _clip_node_transform(
                vstyle, node.has_explicit_to, Rect(0.0, 0.0, uvw, uvh)
            )
            if local_t is HIDDEN:
                continue
            vp_ctm = ctm if local_t is None else ctm @ local_t
            nvb = node.viewbox
            vb_m = viewbox_matrix(nvx, nvy, nvw, nvh, nvb, node.preserve_aspect_ratio)
            next_ctm = vp_ctm @ vb_m
            n_uvw, n_uvh = (nvb[2], nvb[3]) if nvb is not None else (nvw, nvh)
            n_ud = normalized_diagonal(n_uvw, n_uvh)
            for child in reversed(node.children):
                stack.append((child, next_ctm, n_uvw, n_uvh, n_ud))
        elif hasattr(node, "children"):
            gstyle = node.style
            local_t = _clip_node_transform(
                gstyle, node.has_explicit_to, Rect(0.0, 0.0, uvw, uvh)
            )
            if local_t is HIDDEN:
                continue
            next_ctm = ctm if local_t is None else ctm @ local_t
            fs = float(gstyle["font-size"])
            ox = resolve_length(
                node.offset_x, uvw, font_size=fs, root_font_size=root_fs
            )
            oy = resolve_length(
                node.offset_y, uvh, font_size=fs, root_font_size=root_fs
            )
            if ox or oy:
                next_ctm = next_ctm @ Transform.translate(ox, oy)
            for child in reversed(node.children):
                stack.append((child, next_ctm, uvw, uvh, ud))
    return out


def emit_clip_path(
    commands: list[DisplayCommand],
    clip_val: Any,
    clip_defs: Mapping[str, SvgClipPathDef | None] | None,
    ctm: Transform,
    element_style: Mapping[str, Any],
    fill_bbox_fn: Callable[[], Rect],
    stroke_bbox_fn: Callable[[], Rect],
    cur_vb: Rect,
    user_vw: float,
    user_vh: float,
    diag: float,
    root_fs: float,
    *,
    measurer: Any = None,
) -> int:
    """Emit ``PushPathClip`` command(s) for ``clip_val`` and return count pushed."""
    if clip_val == "none" or clip_val is None:
        return 0

    pushed = 0
    visited: set[int] = set()
    cur: Any = clip_val
    # Lazy bbox evaluation: ``objectBoundingBox`` clips or ``fill-box``/``stroke-box`` only.
    cached_fill: Rect | None = None
    cached_stroke: Rect | None = None

    while cur is not None and cur != "none" and pushed < MAX_CLIP_CHAIN:
        if isinstance(cur, values.URL):
            if (
                clip_defs is None
                or not cur.value.startswith("#")
                or len(cur.value) <= 1
            ):
                break
            cdef = clip_defs.get(cur.value[1:])
            if cdef is None:
                break
            cid = id(cdef)
            if cid in visited:
                break
            visited.add(cid)
            if cdef.transform is HIDDEN:
                commands.append(PushPathClip(()))
                pushed += 1
                break
            clip_t = ctm if cdef.transform is None else ctm @ cdef.transform
            if cdef.units == "objectBoundingBox":
                if cached_fill is None:
                    cached_fill = fill_bbox_fn()
                if cached_fill.width <= 0.0 or cached_fill.height <= 0.0:
                    commands.append(PushPathClip(()))
                    pushed += 1
                    cur = cdef.inner_clip
                    continue
                obb_m = Transform(
                    cached_fill.width,
                    0.0,
                    0.0,
                    cached_fill.height,
                    cached_fill.x,
                    cached_fill.y,
                )
                base_ctm = clip_t @ obb_m
                c_uvw, c_uvh, c_ud = 1.0, 1.0, 1.0
            else:
                base_ctm = clip_t
                c_uvw, c_uvh, c_ud = user_vw, user_vh, diag
            paths = _flatten_clip_children(
                cdef.children,
                base_ctm,
                c_uvw,
                c_uvh,
                c_ud,
                root_fs,
                measurer=measurer,
            )
            commands.append(PushPathClip(tuple(paths)))
            pushed += 1
            cur = cdef.inner_clip
            continue

        # CSS basic shape or geometry-box keyword.
        box_kw = (
            cur.box
            if isinstance(cur, values.BasicShapeBox)
            else (cur if isinstance(cur, str) else None)
        )
        if box_kw == "fill-box":
            if cached_fill is None:
                cached_fill = fill_bbox_fn()
            ref_box = cached_fill
        elif box_kw == "view-box":
            ref_box = cur_vb
        else:
            if cached_stroke is None:
                cached_stroke = stroke_bbox_fn()
            ref_box = cached_stroke
        res = basic_shape_to_path(
            cur,
            ref_box,
            font_size=float(element_style["font-size"]),
            root_font_size=root_fs,
        )
        if res is not None:
            p, rule = res
            commands.append(
                PushPathClip(((p, ctm, rule),) if p and p.is_finite else ())
            )
            pushed += 1
        break

    return pushed
