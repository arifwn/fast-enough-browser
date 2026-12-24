"""Paint an :class:`SvgScene` into a :class:`DisplayList` command list."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from fastenough.css import values

from .._transforms import HIDDEN, has_transform, style_matrix
from ..display_list import (
    RGBA,
    DisplayCommand,
    DrawImage,
    DrawPath,
    FillRect,
    PathGradient,
    PopClip,
    PopGroup,
    PopPathClip,
    PopTransform,
    PushClip,
    PushGroup,
    PushTransform,
    channel_byte,
    color_to_rgba,
)
from ..geometry import NaturalSize, Radii, Rect
from ..vector.path import Path
from ..vector.stroke import Stroke, stroke_reach
from ..vector.transform import Transform
from ._clips import emit_clip_path
from ._geometry import (
    build_shape_path,
    normalized_diagonal,
    path_bounds,
    resolve_length,
    viewbox_matrix,
)
from ._gradients import SvgGradientDef, instantiate_path_gradient
from ._text import emit_svg_text, text_fill_bbox
from ._tree import SvgGroup, SvgRasterImage, SvgScene, SvgShape, SvgText, SvgViewport

_UNCLIPPED_BOUND = 1e9
_HUGE_COORD = 1e15


def _resolve_paint(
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


def _stroke_from_style(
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


def _shape_path(
    shape: SvgShape,
    user_vw: float,
    user_vh: float,
    diag: float,
    root_fs: float,
) -> Path:
    """Build the local-space ``vector.Path`` for ``shape``."""
    return build_shape_path(
        shape.kind, shape.style, shape.extra, user_vw, user_vh, diag, root_fs
    )


def _shape_stroke_bbox(
    shape: SvgShape, path: Path, style: Mapping[str, Any], diag: float, root_fs: float
) -> Rect:
    """Return the stroke-expanded bounding box of ``path``."""
    b = path_bounds(path)
    if b is None:
        return Rect(0.0, 0.0, 0.0, 0.0)
    bx, by, bw, bh = b
    if style["stroke"] != "none":
        stroke = _stroke_from_style(style, diag, root_fs)
        if stroke is not None:
            reach = (
                1.0
                if shape.kind in ("rect", "circle", "ellipse")
                else stroke_reach(stroke)
            )
            pad = min(1e12, stroke.width * 0.5 * reach)
            return Rect(bx - pad, by - pad, bw + 2.0 * pad, bh + 2.0 * pad)
    return Rect(bx, by, bw, bh)


def _paint_order(style: Mapping[str, Any]) -> tuple[str, ...]:
    po = style["paint-order"]
    if po == "normal":
        return ("fill", "stroke")
    order = tuple(k for k in po if k in ("fill", "stroke"))
    for k in ("fill", "stroke"):
        if k not in order:
            order = (*order, k)
    return order


def _clip_rect(rect: Rect, clip_x: bool, clip_y: bool) -> Rect | None:
    if not clip_x and not clip_y:
        return None
    if clip_x and clip_y:
        return rect
    x0 = rect.x if clip_x else -_UNCLIPPED_BOUND
    y0 = rect.y if clip_y else -_UNCLIPPED_BOUND
    x1 = rect.right if clip_x else _UNCLIPPED_BOUND
    y1 = rect.bottom if clip_y else _UNCLIPPED_BOUND
    return Rect(x0, y0, x1 - x0, y1 - y0)


def _node_transform(
    style: Mapping[str, Any],
    has_explicit_to: bool,
    ref_box: Rect,
) -> Transform | None:
    if not has_transform(style):
        return None
    return style_matrix(style, ref_box, origin_zero=not has_explicit_to)


def _transform_rect(rect: Rect, m: Transform) -> Rect:
    x0 = y0 = math.inf
    x1 = y1 = -math.inf
    for px in (rect.x, rect.right):
        for py in (rect.y, rect.bottom):
            tx, ty = m.apply(px, py)
            if math.isfinite(tx) and math.isfinite(ty):
                x0 = min(x0, tx)
                y0 = min(y0, ty)
                x1 = max(x1, tx)
                y1 = max(y1, ty)
    if not math.isfinite(x0):
        return Rect(0.0, 0.0, 0.0, 0.0)
    return Rect(x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0))


def _container_fill_bbox(
    container: SvgGroup | SvgViewport | SvgScene,
    user_vw: float,
    user_vh: float,
    diag: float,
    root_fs: float,
    *,
    include_stroke: bool = False,
    measurer: Any = None,
) -> Rect:
    """Iteratively compute the fill (or stroke) bounding box of a container."""
    x0 = y0 = math.inf
    x1 = y1 = -math.inf
    stack: list[tuple[Any, Transform, float, float, float]] = [
        (child, Transform(), user_vw, user_vh, diag)
        for child in reversed(container.children)
    ]
    while stack:
        node, ctm, uvw, uvh, ud = stack.pop()
        if isinstance(node, SvgText):
            if measurer is None:
                from ..fonts.bitmap import BitmapFontMeasurer

                measurer = BitmapFontMeasurer()
            tb = text_fill_bbox(node, uvw, uvh, root_fs, measurer)
            if tb.width <= 0.0 and tb.height <= 0.0:
                continue
            local_t = _node_transform(
                node.style,
                node.has_explicit_to,
                tb
                if node.style["transform-box"] != "view-box"
                else Rect(0.0, 0.0, uvw, uvh),
            )
            if local_t is HIDDEN:
                continue
            t = ctm if local_t is None else ctm @ local_t
            for px in (tb.x, tb.right):
                for py in (tb.y, tb.bottom):
                    tx, ty = t.apply(px, py)
                    if math.isfinite(tx) and math.isfinite(ty):
                        x0 = min(x0, tx)
                        y0 = min(y0, ty)
                        x1 = max(x1, tx)
                        y1 = max(y1, ty)
            continue
        if isinstance(node, SvgShape):
            p = _shape_path(node, uvw, uvh, ud, root_fs)
            b = path_bounds(p)
            if b is None:
                continue
            bx, by, bw, bh = b
            local_t = _node_transform(
                node.style,
                node.has_explicit_to,
                Rect(bx, by, bw, bh)
                if node.style["transform-box"] != "view-box"
                else Rect(0.0, 0.0, uvw, uvh),
            )
            if local_t is HIDDEN:
                continue
            if include_stroke:
                sb = _shape_stroke_bbox(node, p, node.style, ud, root_fs)
                bx, by, bw, bh = sb.x, sb.y, sb.width, sb.height
            t = ctm if local_t is None else ctm @ local_t
            for px in (bx, bx + bw):
                for py in (by, by + bh):
                    tx, ty = t.apply(px, py)
                    if math.isfinite(tx) and math.isfinite(ty):
                        x0 = min(x0, tx)
                        y0 = min(y0, ty)
                        x1 = max(x1, tx)
                        y1 = max(y1, ty)
        elif isinstance(node, SvgGroup):
            fs = float(node.style["font-size"])
            ox = resolve_length(
                node.offset_x, uvw, font_size=fs, root_font_size=root_fs
            )
            oy = resolve_length(
                node.offset_y, uvh, font_size=fs, root_font_size=root_fs
            )
            local_t = _node_transform(
                node.style, node.has_explicit_to, Rect(0.0, 0.0, uvw, uvh)
            )
            if local_t is HIDDEN:
                continue
            t = ctm if local_t is None else ctm @ local_t
            if ox or oy:
                t = t @ Transform.translate(ox, oy)
            for child in reversed(node.children):
                stack.append((child, t, uvw, uvh, ud))
        elif isinstance(node, SvgViewport):
            fs = float(node.style["font-size"])
            vx = resolve_length(node.x, uvw, font_size=fs, root_font_size=root_fs)
            vy = resolve_length(node.y, uvh, font_size=fs, root_font_size=root_fs)
            vw = resolve_length(node.width, uvw, font_size=fs, root_font_size=root_fs)
            vh = resolve_length(node.height, uvh, font_size=fs, root_font_size=root_fs)
            if vw <= 0.0 or vh <= 0.0:
                continue
            vb = node.viewbox
            vb_m = viewbox_matrix(vx, vy, vw, vh, vb, node.preserve_aspect_ratio)
            t = ctm @ vb_m
            n_uvw, n_uvh = (vb[2], vb[3]) if vb is not None else (vw, vh)
            n_ud = normalized_diagonal(n_uvw, n_uvh)
            for child in reversed(node.children):
                stack.append((child, t, n_uvw, n_uvh, n_ud))
    if not math.isfinite(x0):
        return Rect(0.0, 0.0, 0.0, 0.0)
    return Rect(x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0))


def _is_axis_aligned_positive(t: Transform) -> bool:
    return (
        t.b == 0.0
        and t.c == 0.0
        and t.a > 0.0
        and t.d > 0.0
        and all(map(math.isfinite, (t.a, t.d, t.e, t.f)))
        and abs(t.e) < _HUGE_COORD
        and abs(t.f) < _HUGE_COORD
    )


def _image_natural_dims(img: Any) -> tuple[float, float] | None:
    """Return ``(w, h)`` for a nested raster or SVG ``<image>`` payload."""
    natural = getattr(img, "natural", None)
    if natural is not None:
        nw, nh, ratio = natural.width, natural.height, natural.ratio
        if nw is not None and nh is not None:
            return (float(nw), float(nh))
        if nw is not None:
            return (float(nw), float(nw) / ratio if ratio else 150.0)
        if nh is not None:
            return (float(nh) * ratio if ratio else 300.0, float(nh))
        if ratio is not None:
            return (
                (300.0, 300.0 / ratio)
                if 300.0 / 150.0 <= ratio
                else (150.0 * ratio, 150.0)
            )
        return (300.0, 150.0)
    w = getattr(img, "width", 0)
    h = getattr(img, "height", 0)
    if w > 0 and h > 0:
        return (float(w), float(h))
    return None


def _emit_raster_image(
    commands: list[DisplayCommand],
    node: SvgRasterImage,
    ctm: Transform,
    cur_vb: Rect,
    uvw: float,
    uvh: float,
    diag: float,
    root_fs: float,
    clip_paths: Mapping[str, Any] | None,
) -> None:
    istyle = node.style
    opacity = float(istyle["opacity"])
    if opacity <= 0.0:
        return
    dims = _image_natural_dims(node.image)
    if dims is None or dims[0] <= 0.0 or dims[1] <= 0.0:
        return
    nat_w, nat_h = dims
    fs = float(istyle["font-size"])
    ix = resolve_length(istyle["x"], uvw, font_size=fs, root_font_size=root_fs)
    iy = resolve_length(istyle["y"], uvh, font_size=fs, root_font_size=root_fs)
    raw_w = istyle["width"]
    raw_h = istyle["height"]
    if raw_w == "auto" and raw_h == "auto":
        iw, ih = nat_w, nat_h
    elif raw_w == "auto":
        ih = resolve_length(raw_h, uvh, font_size=fs, root_font_size=root_fs)
        iw = ih * (nat_w / nat_h)
    elif raw_h == "auto":
        iw = resolve_length(raw_w, uvw, font_size=fs, root_font_size=root_fs)
        ih = iw * (nat_h / nat_w)
    else:
        iw = resolve_length(raw_w, uvw, font_size=fs, root_font_size=root_fs)
        ih = resolve_length(raw_h, uvh, font_size=fs, root_font_size=root_fs)
    if iw <= 0.0 or ih <= 0.0:
        return

    if has_transform(istyle):
        ref = Rect(ix, iy, iw, ih) if istyle["transform-box"] != "view-box" else cur_vb
        local_t = _node_transform(istyle, node.has_explicit_to, ref)
        if local_t is HIDDEN:
            return
        node_ctm = ctm if local_t is None else ctm @ local_t
    else:
        node_ctm = ctm
    if not node_ctm.is_finite or node_ctm.inverse() is None:
        return

    vb_m = viewbox_matrix(
        ix, iy, iw, ih, (0.0, 0.0, nat_w, nat_h), node.preserve_aspect_ratio
    )
    img_ctm = node_ctm @ vb_m
    if not img_ctm.is_finite:
        return

    pushed_group = False
    if opacity < 1.0:
        commands.append(PushGroup(opacity))
        pushed_group = True

    img_box = Rect(ix, iy, iw, ih)
    n_clips = emit_clip_path(
        commands,
        istyle["clip-path"],
        clip_paths,
        node_ctm,
        istyle,
        lambda: img_box,
        lambda: img_box,
        cur_vb,
        uvw,
        uvh,
        diag,
        root_fs,
    )

    if _is_axis_aligned_positive(node_ctm) and _is_axis_aligned_positive(img_ctm):
        clip_r = Rect(
            node_ctm.a * ix + node_ctm.e,
            node_ctm.d * iy + node_ctm.f,
            node_ctm.a * iw,
            node_ctm.d * ih,
        )
        dest_r = Rect(
            img_ctm.e,
            img_ctm.f,
            img_ctm.a * nat_w,
            img_ctm.d * nat_h,
        )
        need_clip = (
            istyle["overflow-x"] != "visible" or istyle["overflow-y"] != "visible"
        )
        if need_clip:
            commands.append(PushClip(clip_r))
        commands.append(DrawImage(dest_r, node.image))
        if need_clip:
            commands.append(PopClip())
    else:
        commands.append(PushTransform(node_ctm))
        need_clip = (
            istyle["overflow-x"] != "visible" or istyle["overflow-y"] != "visible"
        )
        if need_clip:
            commands.append(PushClip(Rect(ix, iy, iw, ih)))
        dest_local = Rect(
            vb_m.e,
            vb_m.f,
            vb_m.a * nat_w,
            vb_m.d * nat_h,
        )
        commands.append(DrawImage(dest_local, node.image))
        if need_clip:
            commands.append(PopClip())
        commands.append(PopTransform())

    for _ in range(n_clips):
        commands.append(PopPathClip())
    if pushed_group:
        commands.append(PopGroup())


def paint_svg(
    commands: list[DisplayCommand],
    scene: SvgScene,
    content_box: Rect,
    *,
    style: Mapping[str, Any] | None = None,
    content_radii: Radii | None = None,
    standalone: bool = False,
    natural_size: NaturalSize | None = None,
    measurer: Any = None,
    work: Any = None,
) -> None:
    """Emit display-list commands for ``scene`` inside ``content_box``."""
    vw = content_box.width
    vh = content_box.height
    if vw <= 0.0 or vh <= 0.0:
        return
    if scene.has_viewbox and scene.viewbox is None:
        return

    outer_style = style if style is not None else scene.style
    if standalone:
        bg = color_to_rgba(outer_style["background-color"])
        if bg is not None:
            commands.append(FillRect(content_box, bg))
    root_opacity = float(outer_style["opacity"])
    if root_opacity <= 0.0:
        return

    pushed_outer_clip = False
    if not standalone:
        clip_x = outer_style["overflow-x"] != "visible"
        clip_y = outer_style["overflow-y"] != "visible"
        outer_clip = _clip_rect(content_box, clip_x, clip_y)
        if outer_clip is not None:
            if content_radii is not None:
                commands.append(PushClip(content_box, radii=content_radii))
            else:
                commands.append(PushClip(outer_clip))
            pushed_outer_clip = True

    pushed_root_group = False
    if standalone and root_opacity < 1.0:
        commands.append(PushGroup(root_opacity))
        pushed_root_group = True

    vx = content_box.x
    vy = content_box.y
    root_fs = float(outer_style.get("_root_font_size", outer_style["font-size"]))
    vb = scene.viewbox
    if vb is not None:
        vb_ctm = viewbox_matrix(vx, vy, vw, vh, vb, scene.preserve_aspect_ratio)
        vb_rect = Rect(vb[0], vb[1], vb[2], vb[3])
        user_vw, user_vh = vb[2], vb[3]
    elif standalone and natural_size is not None:
        # Standalone SVG without viewBox: explicit root width/height scale
        # to the concrete viewport; missing axes stay 1:1 CSS px (Chrome 158).
        sx = (
            vw / natural_size.width
            if natural_size.width is not None and natural_size.width > 0.0
            else 1.0
        )
        sy = (
            vh / natural_size.height
            if natural_size.height is not None and natural_size.height > 0.0
            else 1.0
        )
        vb_ctm = Transform(sx, 0.0, 0.0, sy, vx, vy)
        user_vw = (
            natural_size.width
            if natural_size.width is not None and natural_size.width > 0.0
            else vw
        )
        user_vh = (
            natural_size.height
            if natural_size.height is not None and natural_size.height > 0.0
            else vh
        )
        vb_rect = Rect(0.0, 0.0, user_vw, user_vh)
    else:
        vb_ctm = viewbox_matrix(vx, vy, vw, vh, None, scene.preserve_aspect_ratio)
        vb_rect = Rect(0.0, 0.0, vw, vh)
        user_vw, user_vh = vw, vh
    diag = normalized_diagonal(user_vw, user_vh)
    host_offset = Transform.translate(vx, vy)
    host_offset_inv = Transform.translate(-vx, -vy)

    # Frame kinds:
    # ("node", node, ctm, pushed_ctm, vb_rect, user_vw, user_vh, diag)
    # ("pop_clip",)
    # ("pop_path_clip",)
    # ("pop_group",)
    # ("pop_transform",)
    paint_servers = scene.paint_servers
    clip_paths = scene.clip_paths
    root_clips = 0
    if standalone and outer_style["clip-path"] != "none":
        root_clips = emit_clip_path(
            commands,
            outer_style["clip-path"],
            clip_paths,
            vb_ctm,
            outer_style,
            lambda: _container_fill_bbox(
                scene, user_vw, user_vh, diag, root_fs, measurer=measurer
            ),
            lambda: _container_fill_bbox(
                scene,
                user_vw,
                user_vh,
                diag,
                root_fs,
                include_stroke=True,
                measurer=measurer,
            ),
            vb_rect,
            user_vw,
            user_vh,
            diag,
            root_fs,
        )
    stack: list[Any] = [
        ("node", child, vb_ctm, None, vb_rect, user_vw, user_vh, diag)
        for child in reversed(scene.children)
    ]
    emitted = 0

    while stack:
        frame = stack.pop()
        kind = frame[0]
        if kind == "pop_clip":
            commands.append(PopClip())
            continue
        if kind == "pop_path_clip":
            commands.append(PopPathClip())
            continue
        if kind == "pop_group":
            commands.append(PopGroup())
            continue
        if kind == "pop_transform":
            commands.append(PopTransform())
            continue

        _, node, ctm, pushed_ctm, cur_vb, uvw, uvh, ud = frame
        emitted += 1
        if work is not None:
            work.tick()

        if isinstance(node, SvgRasterImage):
            _emit_raster_image(
                commands, node, ctm, cur_vb, uvw, uvh, ud, root_fs, clip_paths
            )
            continue

        if isinstance(node, SvgText):
            text_measurer = measurer
            if text_measurer is None:
                from ..fonts.bitmap import BitmapFontMeasurer

                text_measurer = BitmapFontMeasurer()
            emit_svg_text(
                commands,
                node,
                ctm,
                cur_vb,
                uvw,
                uvh,
                ud,
                root_fs,
                text_measurer,
                paint_servers=paint_servers,
                clip_paths=clip_paths,
                work=work,
            )
            continue

        if isinstance(node, SvgShape):
            path = _shape_path(node, uvw, uvh, ud, root_fs)
            if not path or not path.is_finite:
                continue
            sstyle = node.style
            shape_opacity = float(sstyle["opacity"])
            if shape_opacity <= 0.0:
                continue
            if has_transform(sstyle):
                if sstyle["transform-box"] != "view-box":
                    bbox = path_bounds(path)
                    ref = Rect(*bbox) if bbox is not None else Rect(0.0, 0.0, 0.0, 0.0)
                else:
                    ref = cur_vb
                local_t = _node_transform(sstyle, node.has_explicit_to, ref)
                if local_t is HIDDEN:
                    continue
                shape_ctm = ctm if local_t is None else ctm @ local_t
            else:
                shape_ctm = ctm

            if not shape_ctm.is_finite or shape_ctm.inverse() is None:
                continue
            if any(
                abs(v) >= _HUGE_COORD
                for v in (
                    shape_ctm.a,
                    shape_ctm.b,
                    shape_ctm.c,
                    shape_ctm.d,
                    shape_ctm.e,
                    shape_ctm.f,
                )
            ):
                continue

            el_color = sstyle["color"]
            bbox = (
                path_bounds(path)
                if (
                    isinstance(sstyle["fill"], tuple)
                    or isinstance(sstyle["stroke"], tuple)
                )
                else None
            )
            fill_spec_full = (
                None
                if node.kind == "line"
                else _resolve_paint(
                    sstyle["fill"],
                    el_color,
                    float(sstyle["fill-opacity"]),
                    paint_servers,
                    bbox,
                    uvw,
                    uvh,
                    ud,
                    root_fs,
                )
            )
            stroke_spec_full = _resolve_paint(
                sstyle["stroke"],
                el_color,
                float(sstyle["stroke-opacity"]),
                paint_servers,
                bbox,
                uvw,
                uvh,
                ud,
                root_fs,
            )
            stroke_obj = (
                None
                if stroke_spec_full is None
                else _stroke_from_style(sstyle, ud, root_fs)
            )
            if stroke_obj is None:
                stroke_spec_full = None
            if fill_spec_full is None and stroke_spec_full is None:
                continue

            def _shape_fill_box(b_cached=bbox, p_cur=path) -> Rect:
                if b_cached is not None:
                    return Rect(*b_cached)
                b = path_bounds(p_cur)
                return Rect(*b) if b is not None else Rect(0.0, 0.0, 0.0, 0.0)

            n_clips = emit_clip_path(
                commands,
                sstyle["clip-path"],
                clip_paths,
                shape_ctm,
                sstyle,
                _shape_fill_box,
                lambda n_cur=node, p_cur=path, st_cur=sstyle, d_cur=ud: (
                    _shape_stroke_bbox(n_cur, p_cur, st_cur, d_cur, root_fs)
                ),
                cur_vb,
                uvw,
                uvh,
                ud,
                root_fs,
            )

            both = fill_spec_full is not None and stroke_spec_full is not None
            use_group = both and 0.0 < shape_opacity < 1.0
            if use_group:
                fill_spec = fill_spec_full
                stroke_spec = stroke_spec_full
                commands.append(PushGroup(shape_opacity))
            elif shape_opacity >= 1.0:
                fill_spec = fill_spec_full
                stroke_spec = stroke_spec_full
            else:
                fill_spec = (
                    None
                    if fill_spec_full is None
                    else _resolve_paint(
                        sstyle["fill"],
                        el_color,
                        float(sstyle["fill-opacity"]) * shape_opacity,
                        paint_servers,
                        bbox,
                        uvw,
                        uvh,
                        ud,
                        root_fs,
                    )
                )
                stroke_spec = (
                    None
                    if stroke_spec_full is None
                    else _resolve_paint(
                        sstyle["stroke"],
                        el_color,
                        float(sstyle["stroke-opacity"]) * shape_opacity,
                        paint_servers,
                        bbox,
                        uvw,
                        uvh,
                        ud,
                        root_fs,
                    )
                )

            fill_rule = sstyle["fill-rule"]
            non_scaling = sstyle["vector-effect"] == "non-scaling-stroke"
            for stage in _paint_order(sstyle):
                if stage == "fill" and fill_spec is not None:
                    commands.append(
                        DrawPath(
                            path=path,
                            transform=shape_ctm,
                            color=fill_spec[0],
                            fill_rule=fill_rule,
                            gradient=fill_spec[1],
                        )
                    )
                elif (
                    stage == "stroke"
                    and stroke_spec is not None
                    and stroke_obj is not None
                ):
                    stroke_rgba, stroke_grad = stroke_spec
                    if non_scaling:
                        if pushed_ctm is None:
                            to_host = host_offset_inv @ shape_ctm
                            ns_path = path.transformed(to_host)
                            ns_ctm = host_offset
                        else:
                            full_ctm = pushed_ctm @ shape_ctm
                            to_host = host_offset_inv @ full_ctm
                            ns_path = path.transformed(to_host)
                            pushed_inv = pushed_ctm.inverse()
                            ns_ctm = (
                                host_offset
                                if pushed_inv is None
                                else pushed_inv @ host_offset
                            )
                        if ns_path.is_finite:
                            ns_grad = (
                                None
                                if stroke_grad is None
                                else replace(
                                    stroke_grad,
                                    transform=to_host @ stroke_grad.transform,
                                )
                            )
                            commands.append(
                                DrawPath(
                                    path=ns_path,
                                    transform=ns_ctm,
                                    color=stroke_rgba,
                                    stroke=stroke_obj,
                                    gradient=ns_grad,
                                )
                            )
                    else:
                        commands.append(
                            DrawPath(
                                path=path,
                                transform=shape_ctm,
                                color=stroke_rgba,
                                stroke=stroke_obj,
                                gradient=stroke_grad,
                            )
                        )
            if use_group:
                commands.append(PopGroup())
            for _ in range(n_clips):
                commands.append(PopPathClip())
            continue

        if isinstance(node, SvgGroup):
            gstyle = node.style
            g_opacity = float(gstyle["opacity"])
            if g_opacity <= 0.0:
                continue
            if has_transform(gstyle):
                ref = (
                    _container_fill_bbox(node, uvw, uvh, ud, root_fs, measurer=measurer)
                    if gstyle["transform-box"] != "view-box"
                    else cur_vb
                )
                local_t = _node_transform(gstyle, node.has_explicit_to, ref)
                if local_t is HIDDEN:
                    continue
                next_ctm = ctm if local_t is None else ctm @ local_t
            else:
                next_ctm = ctm
            if not next_ctm.is_finite or next_ctm.inverse() is None:
                continue
            fs = float(gstyle["font-size"])
            ox = resolve_length(
                node.offset_x, uvw, font_size=fs, root_font_size=root_fs
            )
            oy = resolve_length(
                node.offset_y, uvh, font_size=fs, root_font_size=root_fs
            )
            if ox or oy:
                next_ctm = next_ctm @ Transform.translate(ox, oy)
                if not next_ctm.is_finite or next_ctm.inverse() is None:
                    continue
            if g_opacity < 1.0:
                commands.append(PushGroup(g_opacity))
                stack.append(("pop_group",))
            n_clips = emit_clip_path(
                commands,
                gstyle["clip-path"],
                clip_paths,
                next_ctm,
                gstyle,
                lambda n=node, w=uvw, h=uvh, d=ud, m=measurer: _container_fill_bbox(
                    n, w, h, d, root_fs, measurer=m
                ),
                lambda n=node, w=uvw, h=uvh, d=ud, m=measurer: _container_fill_bbox(
                    n, w, h, d, root_fs, include_stroke=True, measurer=m
                ),
                cur_vb,
                uvw,
                uvh,
                ud,
                root_fs,
            )
            for _ in range(n_clips):
                stack.append(("pop_path_clip",))
            for child in reversed(node.children):
                stack.append(
                    ("node", child, next_ctm, pushed_ctm, cur_vb, uvw, uvh, ud)
                )
            continue

        if isinstance(node, SvgViewport):
            vstyle = node.style
            if vstyle["display"] == "none":
                continue
            vp_opacity = float(vstyle["opacity"])
            if vp_opacity <= 0.0:
                continue
            fs = float(vstyle["font-size"])
            nvx = resolve_length(node.x, uvw, font_size=fs, root_font_size=root_fs)
            nvy = resolve_length(node.y, uvh, font_size=fs, root_font_size=root_fs)
            nvw = resolve_length(node.width, uvw, font_size=fs, root_font_size=root_fs)
            nvh = resolve_length(node.height, uvh, font_size=fs, root_font_size=root_fs)
            if nvw <= 0.0 or nvh <= 0.0:
                continue
            if node.has_viewbox and node.viewbox is None:
                continue
            if has_transform(vstyle):
                ref = (
                    _container_fill_bbox(node, uvw, uvh, ud, root_fs, measurer=measurer)
                    if vstyle["transform-box"] != "view-box"
                    else cur_vb
                )
                local_t = _node_transform(vstyle, node.has_explicit_to, ref)
                if local_t is HIDDEN:
                    continue
                vp_ctm = ctm if local_t is None else ctm @ local_t
            else:
                vp_ctm = ctm
            if not vp_ctm.is_finite or vp_ctm.inverse() is None:
                continue

            local_clip = _clip_rect(Rect(nvx, nvy, nvw, nvh), node.clip_x, node.clip_y)
            child_ctm = vp_ctm
            child_pushed = pushed_ctm
            if local_clip is not None:
                if pushed_ctm is None and _is_axis_aligned_positive(vp_ctm):
                    mapped_clip = Rect(
                        vp_ctm.a * local_clip.x + vp_ctm.e,
                        vp_ctm.d * local_clip.y + vp_ctm.f,
                        vp_ctm.a * local_clip.width,
                        vp_ctm.d * local_clip.height,
                    )
                    commands.append(PushClip(mapped_clip))
                    stack.append(("pop_clip",))
                else:
                    commands.append(PushTransform(vp_ctm))
                    stack.append(("pop_transform",))
                    commands.append(PushClip(local_clip))
                    stack.append(("pop_clip",))
                    child_pushed = vp_ctm if pushed_ctm is None else pushed_ctm @ vp_ctm
                    child_ctm = Transform()

            if vp_opacity < 1.0:
                commands.append(PushGroup(vp_opacity))
                stack.append(("pop_group",))

            nvb = node.viewbox
            vb_m = viewbox_matrix(nvx, nvy, nvw, nvh, nvb, node.preserve_aspect_ratio)
            if nvb is not None:
                next_vb = Rect(nvb[0], nvb[1], nvb[2], nvb[3])
                next_uvw, next_uvh = nvb[2], nvb[3]
            else:
                next_vb = Rect(0.0, 0.0, nvw, nvh)
                next_uvw, next_uvh = nvw, nvh
            next_ud = normalized_diagonal(next_uvw, next_uvh)

            vp_box = Rect(nvx, nvy, nvw, nvh)

            def _vp_bbox(
                *,
                include_stroke: bool = False,
                _n: SvgViewport = node,
                _m: Transform = vb_m,
                _w: float = next_uvw,
                _h: float = next_uvh,
                _d: float = next_ud,
                _meas: Any = measurer,
            ) -> Rect:
                inner = _container_fill_bbox(
                    _n,
                    _w,
                    _h,
                    _d,
                    root_fs,
                    include_stroke=include_stroke,
                    measurer=_meas,
                )
                return _transform_rect(inner, _m)

            n_clips = emit_clip_path(
                commands,
                vstyle["clip-path"],
                clip_paths,
                child_ctm,
                vstyle,
                lambda: _vp_bbox(include_stroke=False),
                lambda: _vp_bbox(include_stroke=True),
                vp_box,
                nvw,
                nvh,
                normalized_diagonal(nvw, nvh),
                root_fs,
            )
            for _ in range(n_clips):
                stack.append(("pop_path_clip",))

            child_ctm = child_ctm @ vb_m
            for child in reversed(node.children):
                stack.append(
                    (
                        "node",
                        child,
                        child_ctm,
                        child_pushed,
                        next_vb,
                        next_uvw,
                        next_uvh,
                        next_ud,
                    )
                )

    for _ in range(root_clips):
        commands.append(PopPathClip())
    if pushed_root_group:
        commands.append(PopGroup())
    if pushed_outer_clip:
        commands.append(PopClip())
