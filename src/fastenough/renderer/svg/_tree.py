"""Iterative SVG render-tree builder from DOM and computed styles."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from fastenough import css
from fastenough.css import values
from fastenough.dom.nodes import Text

from .._transforms import HIDDEN, has_transform, style_matrix
from ..geometry import Rect
from ..vector.path import Path
from ..vector.transform import Transform
from ._clips import MAX_CLIP_CHAIN, SvgClipPathDef
from ._geometry import (
    SVG_NAMESPACE,
    XLINK_NAMESPACE,
    parse_points,
    parse_preserve_aspect_ratio,
    parse_svg_length_attr,
    parse_svg_length_list,
    parse_svg_rotate_list,
    parse_svg_text_length,
    parse_viewbox,
    svg_path_to_vector_path,
)
from ._gradients import SvgGradientDef, resolve_gradient_def

#: Maximum total ``<use>`` element instantiations per document.
MAX_USE_ELEMENTS = 4096

_SHAPE_TAGS = frozenset(
    {"rect", "circle", "ellipse", "line", "polyline", "polygon", "path"}
)
_VIEWPORT_TARGET_TAGS = frozenset({"symbol", "svg"})
_NON_RENDERED_TAGS = frozenset(
    {
        "defs",
        "symbol",
        "linearGradient",
        "radialGradient",
        "pattern",
        "clipPath",
        "mask",
        "filter",
        "marker",
        "title",
        "desc",
        "metadata",
        "style",
        "script",
        "animate",
        "animateMotion",
        "animateTransform",
        "set",
        "mpath",
        "view",
        "foreignObject",
        "tspan",
        "textPath",
        "image",
    }
)
_DEFAULT_TRANSFORM_ORIGIN = (
    values.Position(values.Percentage(50.0), values.Percentage(50.0)),
    0.0,
)
_PCT_100 = values.Percentage(100.0)


class _UseElement:
    """Lightweight ``SelectableElement`` proxy for ``<use>`` shadow-tree styling."""

    __slots__ = (
        "_children_cache",
        "_next",
        "_parent",
        "_prev",
        "_source",
    )

    def __init__(
        self,
        source: Any,
        parent: Any,
        prev_sibling: Any = None,
        next_sibling: Any = None,
    ) -> None:
        self._source = source
        self._parent = parent
        self._prev = prev_sibling
        self._next = next_sibling
        self._children_cache: tuple[_UseElement, ...] | None = None

    @property
    def local_name(self) -> str:
        return self._source.local_name

    @property
    def namespace_uri(self) -> str | None:
        return getattr(self._source, "namespace_uri", SVG_NAMESPACE)

    @property
    def parent_element(self) -> Any:
        return self._parent

    @property
    def previous_element_sibling(self) -> Any:
        return self._prev

    @property
    def next_element_sibling(self) -> Any:
        return self._next

    @property
    def attributes(self) -> Mapping[str, str]:
        return self._source.attributes

    @property
    def id(self) -> str:
        return getattr(self._source, "id", "")

    def get_attribute(self, name: str) -> str | None:
        return self._source.get_attribute(name)

    def get_attribute_ns(
        self, namespace_uri: str | None, local_name: str
    ) -> str | None:
        fn = getattr(self._source, "get_attribute_ns", None)
        if fn is None:
            return None
        return fn(namespace_uri, local_name)

    def has_attribute(self, name: str) -> bool:
        fn = getattr(self._source, "has_attribute", None)
        if fn is not None:
            return fn(name)
        return self._source.get_attribute(name) is not None

    def attribute_namespace_uri(self, name: str) -> str | None:
        fn = getattr(self._source, "attribute_namespace_uri", None)
        return None if fn is None else fn(name)

    def pseudo_class_state(self, name: str) -> bool | None:
        fn = getattr(self._source, "pseudo_class_state", None)
        return None if fn is None else fn(name)

    def element_children(self) -> Iterator[_UseElement]:
        if self._children_cache is None:
            raw_children = list(self._source.element_children())
            proxies = [_UseElement(child, self) for child in raw_children]
            for i, proxy in enumerate(proxies):
                if i > 0:
                    proxy._prev = proxies[i - 1]
                if i + 1 < len(proxies):
                    proxy._next = proxies[i + 1]
            self._children_cache = tuple(proxies)
        return iter(self._children_cache)


class SvgShape:
    """One rendered SVG shape node."""

    __slots__ = (
        "extra",
        "has_explicit_to",
        "kind",
        "style",
    )

    def __init__(
        self,
        kind: str,
        style: Mapping[str, Any],
        extra: Any,
        *,
        has_explicit_to: bool,
    ) -> None:
        self.kind = kind
        self.style = style
        self.extra = extra
        self.has_explicit_to = has_explicit_to


class SvgRasterImage:
    """An SVG ``<image>`` element holding a decoded raster or nested SVG image."""

    __slots__ = (
        "has_explicit_to",
        "image",
        "preserve_aspect_ratio",
        "style",
    )

    def __init__(
        self,
        style: Mapping[str, Any],
        *,
        image: Any,
        preserve_aspect_ratio: tuple[str, str],
        has_explicit_to: bool,
    ) -> None:
        self.style = style
        self.image = image
        self.preserve_aspect_ratio = preserve_aspect_ratio
        self.has_explicit_to = has_explicit_to


class SvgTextSpan:
    """One ``<tspan>`` node inside an :class:`SvgText` subtree."""

    __slots__ = (
        "children",
        "dx",
        "dy",
        "length_adjust",
        "rotate",
        "style",
        "text_length",
        "x",
        "y",
    )

    def __init__(
        self,
        style: Mapping[str, Any],
        *,
        x: tuple[Any, ...],
        y: tuple[Any, ...],
        dx: tuple[Any, ...],
        dy: tuple[Any, ...],
        rotate: tuple[float, ...],
        text_length: Any,
        length_adjust: str,
    ) -> None:
        self.style = style
        self.x = x
        self.y = y
        self.dx = dx
        self.dy = dy
        self.rotate = rotate
        self.text_length = text_length
        self.length_adjust = length_adjust
        self.children: list[str | SvgTextSpan] = []


class SvgText:
    """One rendered SVG ``<text>`` node."""

    __slots__ = (
        "children",
        "dx",
        "dy",
        "has_explicit_to",
        "length_adjust",
        "rotate",
        "style",
        "text_length",
        "x",
        "y",
    )

    def __init__(
        self,
        style: Mapping[str, Any],
        *,
        x: tuple[Any, ...],
        y: tuple[Any, ...],
        dx: tuple[Any, ...],
        dy: tuple[Any, ...],
        rotate: tuple[float, ...],
        text_length: Any,
        length_adjust: str,
        has_explicit_to: bool,
    ) -> None:
        self.style = style
        self.x = x
        self.y = y
        self.dx = dx
        self.dy = dy
        self.rotate = rotate
        self.text_length = text_length
        self.length_adjust = length_adjust
        self.has_explicit_to = has_explicit_to
        self.children: list[str | SvgTextSpan] = []


class SvgGroup:
    """An SVG container node (``<g>``, ``<a>``, or ``<use>`` wrapper)."""

    __slots__ = (
        "children",
        "has_explicit_to",
        "offset_x",
        "offset_y",
        "style",
    )

    def __init__(
        self,
        style: Mapping[str, Any],
        *,
        has_explicit_to: bool,
        offset_x: Any = 0.0,
        offset_y: Any = 0.0,
    ) -> None:
        self.style = style
        self.has_explicit_to = has_explicit_to
        self.offset_x = offset_x
        self.offset_y = offset_y
        self.children: list[
            SvgShape | SvgRasterImage | SvgText | SvgGroup | SvgViewport
        ] = []


class SvgViewport:
    """A nested SVG viewport (nested ``<svg>`` or instantiated ``<symbol>``)."""

    __slots__ = (
        "children",
        "clip_x",
        "clip_y",
        "has_explicit_to",
        "has_viewbox",
        "height",
        "preserve_aspect_ratio",
        "style",
        "viewbox",
        "width",
        "x",
        "y",
    )

    def __init__(
        self,
        style: Mapping[str, Any],
        *,
        x: Any,
        y: Any,
        width: Any,
        height: Any,
        has_viewbox: bool,
        viewbox: tuple[float, float, float, float] | None,
        preserve_aspect_ratio: tuple[str, str],
        clip_x: bool,
        clip_y: bool,
        has_explicit_to: bool,
    ) -> None:
        self.style = style
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.has_viewbox = has_viewbox
        self.viewbox = viewbox
        self.preserve_aspect_ratio = preserve_aspect_ratio
        self.clip_x = clip_x
        self.clip_y = clip_y
        self.has_explicit_to = has_explicit_to
        self.children: list[
            SvgShape | SvgRasterImage | SvgText | SvgGroup | SvgViewport
        ] = []


class SvgScene:
    """The built render tree for one inline ``<svg>`` root."""

    __slots__ = (
        "children",
        "clip_paths",
        "has_viewbox",
        "paint_servers",
        "preserve_aspect_ratio",
        "style",
        "viewbox",
    )

    def __init__(
        self,
        style: Mapping[str, Any],
        *,
        has_viewbox: bool,
        viewbox: tuple[float, float, float, float] | None,
        preserve_aspect_ratio: tuple[str, str],
    ) -> None:
        self.style = style
        self.has_viewbox = has_viewbox
        self.viewbox = viewbox
        self.preserve_aspect_ratio = preserve_aspect_ratio
        self.children: list[
            SvgShape | SvgRasterImage | SvgText | SvgGroup | SvgViewport
        ] = []
        self.paint_servers: dict[str, SvgGradientDef | None] = {}
        self.clip_paths: dict[str, SvgClipPathDef | None] = {}


def _collapsed_text(text: str | None) -> str:
    return " ".join(text.split()) if text else ""


def svg_accessible_name(svg_element: Any) -> str:
    """Accessible name of an inline ``<svg>``: ``aria-label`` or first child ``<title>``."""
    label = _collapsed_text(svg_element.get_attribute("aria-label"))
    if label:
        return label
    for child in svg_element.element_children():
        if (
            getattr(child, "local_name", None) == "title"
            and getattr(child, "namespace_uri", SVG_NAMESPACE) == SVG_NAMESPACE
        ):
            title = _collapsed_text(getattr(child, "text_content", None))
            if title:
                return title
            break
    return ""


def build_id_map(root: Any) -> dict[str, Any]:
    """Iteratively build a first-in-tree-order ``id -> Element`` map from ``root``."""
    id_map: dict[str, Any] = {}
    if root is None:
        return id_map
    stack = [root]
    while stack:
        el = stack.pop()
        eid = el.get_attribute("id")
        if eid and eid not in id_map:
            id_map[eid] = el
        children = list(el.element_children())
        if children:
            stack.extend(reversed(children))
    return id_map


def _document_root(element: Any) -> Any:
    cur = element
    while getattr(cur, "parent_element", None) is not None:
        cur = cur.parent_element
    return cur


def _has_explicit_transform_origin(
    resolver: css.StyleResolver, element: Any, style: Mapping[str, Any]
) -> bool:
    if not has_transform(style):
        return False
    if style["transform-origin"] != _DEFAULT_TRANSFORM_ORIGIN:
        return True
    return "transform-origin" in resolver.cascaded_values(element)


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


def _use_href(element: Any) -> str | None:
    stripped = _element_href(element)
    if stripped is None:
        return None
    if not stripped.startswith("#") or len(stripped) <= 1:
        return None
    return stripped[1:]


def _symbol_dim(
    use_val: Any,
    target_el: Any,
    target_style: Mapping[str, Any],
    attr: str,
) -> Any:
    if use_val != "auto":
        return use_val
    if target_style[attr] != "auto":
        return target_style[attr]
    if target_el.local_name == "symbol":
        parsed = parse_svg_length_attr(target_el.get_attribute(attr))
        if parsed is not None:
            return parsed
    return _PCT_100


def _shape_extra(
    tag: str,
    el: Any,
    style: Mapping[str, Any],
    path_cache: dict[int, Path],
    tick: Any,
) -> Any:
    if tag == "line":
        return (
            parse_svg_length_attr(el.get_attribute("x1")),
            parse_svg_length_attr(el.get_attribute("y1")),
            parse_svg_length_attr(el.get_attribute("x2")),
            parse_svg_length_attr(el.get_attribute("y2")),
        )
    if tag in ("polyline", "polygon"):
        return parse_points(el.get_attribute("points"))
    if tag == "path":
        d_val = style["d"]
        if d_val == "none":
            return Path()
        key = id(d_val)
        cached = path_cache.get(key)
        if cached is None:
            cached = svg_path_to_vector_path(d_val, tick=tick)
            path_cache[key] = cached
        return cached
    return None


def _is_svg_element(node: Any) -> bool:
    return getattr(node, "namespace_uri", None) == SVG_NAMESPACE


class SvgContext:
    """Shared per-document state across inline ``<svg>`` roots."""

    __slots__ = (
        "clip_cache",
        "gradient_cache",
        "id_map",
        "path_cache",
        "root",
        "use_budget",
    )

    def __init__(self, root: Any = None) -> None:
        self.root = root
        self.id_map: dict[str, Any] | None = None
        self.use_budget = [MAX_USE_ELEMENTS]
        self.path_cache: dict[int, Path] = {}
        self.gradient_cache: dict[str, SvgGradientDef | None] = {}
        self.clip_cache: dict[str, SvgClipPathDef | None] = {}


def _record_paint_servers(
    el_style: Mapping[str, Any],
    ensure_id_map: Callable[[], dict[str, Any]],
    resolver: css.StyleResolver,
    gradient_cache: dict[str, SvgGradientDef | None],
    paint_servers: dict[str, SvgGradientDef | None] | None,
    tick: Any,
) -> None:
    if paint_servers is None:
        return
    for prop in ("fill", "stroke"):
        pval = el_style[prop]
        if isinstance(pval, tuple):
            url_obj = pval[0]
            if (
                isinstance(url_obj, values.URL)
                and url_obj.value.startswith("#")
                and len(url_obj.value) > 1
            ):
                gid = url_obj.value[1:]
                if gid not in paint_servers:
                    paint_servers[gid] = resolve_gradient_def(
                        gid,
                        ensure_id_map(),
                        resolver,
                        gradient_cache,
                        tick,
                    )


def _iter_child_nodes(node: Any) -> Iterator[Any]:
    if isinstance(node, _UseElement):
        elem_map = {id(p._source): p for p in node.element_children()}
        for child in getattr(node._source, "child_nodes", ()):
            if isinstance(child, Text):
                yield child
            elif id(child) in elem_map:
                yield elem_map[id(child)]
        return
    yield from getattr(node, "child_nodes", ())


def _text_element_attrs(
    node: Any, tick: Any
) -> tuple[
    tuple[Any, ...],
    tuple[Any, ...],
    tuple[Any, ...],
    tuple[Any, ...],
    tuple[float, ...],
    Any,
    str,
]:
    x = parse_svg_length_list(node.get_attribute("x"), tick=tick)
    y = parse_svg_length_list(node.get_attribute("y"), tick=tick)
    dx = parse_svg_length_list(node.get_attribute("dx"), tick=tick)
    dy = parse_svg_length_list(node.get_attribute("dy"), tick=tick)
    rotate = parse_svg_rotate_list(node.get_attribute("rotate"), tick=tick)
    text_length = parse_svg_text_length(node.get_attribute("textLength"))
    raw_adj = node.get_attribute("lengthAdjust")
    length_adjust = "spacingAndGlyphs" if raw_adj == "spacingAndGlyphs" else "spacing"
    return x, y, dx, dy, rotate, text_length, length_adjust


def _build_svg_text(
    text_el: Any,
    text_style: Mapping[str, Any],
    resolver: css.StyleResolver,
    ensure_id_map: Callable[[], dict[str, Any]],
    gradient_cache: dict[str, SvgGradientDef | None],
    paint_servers: dict[str, SvgGradientDef | None] | None,
    on_clip_ref: Callable[[Any], None] | None,
    work: Any,
) -> SvgText:
    tick = None if work is None else work.tick
    x, y, dx, dy, rotate, tl, la = _text_element_attrs(text_el, tick)
    root = SvgText(
        text_style,
        x=x,
        y=y,
        dx=dx,
        dy=dy,
        rotate=rotate,
        text_length=tl,
        length_adjust=la,
        has_explicit_to=_has_explicit_transform_origin(resolver, text_el, text_style),
    )
    _record_paint_servers(
        text_style, ensure_id_map, resolver, gradient_cache, paint_servers, tick
    )
    stack: list[tuple[Any, SvgText | SvgTextSpan]] = [
        (child, root) for child in reversed(list(_iter_child_nodes(text_el)))
    ]
    while stack:
        child, parent = stack.pop()
        if isinstance(child, Text):
            if child.data:
                parent.children.append(child.data)
            continue
        if not _is_svg_element(child) or child.local_name != "tspan":
            continue
        if work is not None:
            work.advance()
        cstyle = resolver.computed_style(child)
        if cstyle["display"] == "none":
            continue
        if on_clip_ref is not None:
            on_clip_ref(cstyle["clip-path"])
        _record_paint_servers(
            cstyle, ensure_id_map, resolver, gradient_cache, paint_servers, tick
        )
        cx, cy, cdx, cdy, crot, ctl, cla = _text_element_attrs(child, tick)
        span = SvgTextSpan(
            cstyle,
            x=cx,
            y=cy,
            dx=cdx,
            dy=cdy,
            rotate=crot,
            text_length=ctl,
            length_adjust=cla,
        )
        parent.children.append(span)
        grand = list(_iter_child_nodes(child))
        for gc in reversed(grand):
            stack.append((gc, span))
    return root


def _populate_svg_container(
    initial_children: list[Any],
    root_container: Any,
    resolver: css.StyleResolver,
    ensure_id_map: Callable[[], dict[str, Any]],
    use_budget: list[int],
    path_cache: dict[int, Path],
    gradient_cache: dict[str, SvgGradientDef | None],
    paint_servers: dict[str, SvgGradientDef | None] | None,
    on_clip_ref: Callable[[Any], None] | None,
    image_loader: Callable[[str], Any] | None,
    work: Any,
    *,
    allow_direct_groups: bool,
) -> None:
    """Iteratively populate ``root_container`` with SVG nodes (shared by ``<svg>`` and ``<clipPath>``)."""
    active_use_targets: set[int] = set()
    tick = None if work is None else work.tick
    stack: list[Any] = [
        ("enter", child, root_container, None, allow_direct_groups)
        for child in reversed(initial_children)
    ]

    while stack:
        frame = stack.pop()
        if frame[0] == "pop_use":
            active_use_targets.discard(frame[1])
            continue

        _, node, parent_container, pop_id, allow_groups = frame
        if not _is_svg_element(node):
            continue

        if work is not None:
            work.advance()

        tag = node.local_name
        if tag in _NON_RENDERED_TAGS and not (
            (tag == "symbol" and pop_id is not None)
            or (tag == "image" and image_loader is not None)
        ):
            continue

        if not allow_groups and tag not in _SHAPE_TAGS and tag not in ("use", "text"):
            continue

        el_style = resolver.computed_style(node)
        if el_style["display"] == "none":
            continue

        if on_clip_ref is not None:
            on_clip_ref(el_style["clip-path"])

        if tag == "image":
            assert image_loader is not None
            if el_style["visibility"] == "visible":
                href = _element_href(node)
                if href:
                    loaded = image_loader(href)
                    if loaded is not None:
                        par = parse_preserve_aspect_ratio(
                            node.get_attribute("preserveAspectRatio")
                        )
                        parent_container.children.append(
                            SvgRasterImage(
                                el_style,
                                image=loaded,
                                preserve_aspect_ratio=par,
                                has_explicit_to=_has_explicit_transform_origin(
                                    resolver, node, el_style
                                ),
                            )
                        )
            continue

        if tag == "text":
            parent_container.children.append(
                _build_svg_text(
                    node,
                    el_style,
                    resolver,
                    ensure_id_map,
                    gradient_cache,
                    paint_servers,
                    on_clip_ref,
                    work,
                )
            )
            continue

        if tag in _SHAPE_TAGS:
            if el_style["visibility"] == "visible":
                _record_paint_servers(
                    el_style,
                    ensure_id_map,
                    resolver,
                    gradient_cache,
                    paint_servers,
                    tick,
                )
                extra = _shape_extra(tag, node, el_style, path_cache, tick)
                parent_container.children.append(
                    SvgShape(
                        tag,
                        el_style,
                        extra,
                        has_explicit_to=_has_explicit_transform_origin(
                            resolver, node, el_style
                        ),
                    )
                )
            continue

        if tag == "use":
            if use_budget[0] <= 0:
                continue
            target_id = _use_href(node)
            if target_id is None:
                continue
            target = ensure_id_map().get(target_id)
            if target is None or not _is_svg_element(target):
                continue
            target_tag = target.local_name
            if (
                target_tag in _NON_RENDERED_TAGS
                and target_tag not in _VIEWPORT_TARGET_TAGS
            ):
                continue
            tid = id(target)
            if tid in active_use_targets:
                continue
            use_budget[0] -= 1
            active_use_targets.add(tid)
            stack.append(("pop_use", tid))

            is_vp_target = target_tag in _VIEWPORT_TARGET_TAGS
            group = SvgGroup(
                el_style,
                has_explicit_to=_has_explicit_transform_origin(
                    resolver, node, el_style
                ),
                offset_x=0.0 if is_vp_target else el_style["x"],
                offset_y=0.0 if is_vp_target else el_style["y"],
            )
            parent_container.children.append(group)
            proxy = _UseElement(target, node)
            if is_vp_target:
                target_style = resolver.computed_style(proxy)
                if target_style["display"] == "none":
                    continue
                t_has_vb, t_vb = parse_viewbox(target.get_attribute("viewBox"))
                if t_has_vb and t_vb is None:
                    continue
                t_par = parse_preserve_aspect_ratio(
                    target.get_attribute("preserveAspectRatio")
                )
                ux = el_style["x"]
                uy = el_style["y"]
                uw = _symbol_dim(el_style["width"], target, target_style, "width")
                uh = _symbol_dim(el_style["height"], target, target_style, "height")
                if target_tag == "symbol":
                    cascaded = resolver.cascaded_values(proxy)
                    clip_x = (
                        target_style["overflow-x"] != "visible"
                        if "overflow-x" in cascaded
                        else True
                    )
                    clip_y = (
                        target_style["overflow-y"] != "visible"
                        if "overflow-y" in cascaded
                        else True
                    )
                else:
                    clip_x = target_style["overflow-x"] != "visible"
                    clip_y = target_style["overflow-y"] != "visible"
                vp = SvgViewport(
                    target_style,
                    x=ux,
                    y=uy,
                    width=uw,
                    height=uh,
                    has_viewbox=t_has_vb,
                    viewbox=t_vb,
                    preserve_aspect_ratio=t_par,
                    clip_x=clip_x,
                    clip_y=clip_y,
                    has_explicit_to=_has_explicit_transform_origin(
                        resolver, proxy, target_style
                    ),
                )
                group.children.append(vp)
                for child in reversed(list(proxy.element_children())):
                    stack.append(("enter", child, vp, None, True))
            else:
                stack.append(("enter", proxy, group, tid, True))
            continue

        if tag == "svg":
            t_has_vb, t_vb = parse_viewbox(node.get_attribute("viewBox"))
            if t_has_vb and t_vb is None:
                continue
            t_par = parse_preserve_aspect_ratio(
                node.get_attribute("preserveAspectRatio")
            )
            vp = SvgViewport(
                el_style,
                x=el_style["x"],
                y=el_style["y"],
                width=_PCT_100 if el_style["width"] == "auto" else el_style["width"],
                height=_PCT_100 if el_style["height"] == "auto" else el_style["height"],
                has_viewbox=t_has_vb,
                viewbox=t_vb,
                preserve_aspect_ratio=t_par,
                clip_x=el_style["overflow-x"] != "visible",
                clip_y=el_style["overflow-y"] != "visible",
                has_explicit_to=_has_explicit_transform_origin(
                    resolver, node, el_style
                ),
            )
            parent_container.children.append(vp)
            for child in reversed(list(node.element_children())):
                stack.append(("enter", child, vp, None, True))
            continue

        group = SvgGroup(
            el_style,
            has_explicit_to=_has_explicit_transform_origin(resolver, node, el_style),
        )
        parent_container.children.append(group)
        for child in reversed(list(node.element_children())):
            stack.append(("enter", child, group, None, True))


def resolve_clip_path_refs(
    initial_id: str,
    ensure_id_map: Callable[[], dict[str, Any]],
    resolver: css.StyleResolver,
    clip_cache: dict[str, SvgClipPathDef | None],
    use_budget: list[int],
    path_cache: dict[int, Path],
    dest: dict[str, SvgClipPathDef | None] | None = None,
    work: Any = None,
) -> None:
    """Iteratively resolve ``#initial_id`` (and chained ``clip-path``s) into ``clip_cache``."""
    pending: list[str] = [initial_id]
    steps = 0
    while pending and steps < MAX_CLIP_CHAIN:
        cid = pending.pop()
        if cid in clip_cache:
            if dest is not None and cid not in dest:
                dest[cid] = clip_cache[cid]
            continue
        steps += 1
        el = ensure_id_map().get(cid)
        if (
            el is None
            or getattr(el, "namespace_uri", None) != SVG_NAMESPACE
            or getattr(el, "local_name", None) != "clipPath"
        ):
            clip_cache[cid] = None
            if dest is not None:
                dest[cid] = None
            continue
        cstyle = resolver.computed_style(el)
        if cstyle["display"] == "none":
            clip_cache[cid] = None
            if dest is not None:
                dest[cid] = None
            continue

        raw_units = el.get_attribute("clipPathUnits")
        units = (
            "objectBoundingBox"
            if raw_units == "objectBoundingBox"
            else "userSpaceOnUse"
        )
        clip_t: Transform | None = None
        if has_transform(cstyle):
            clip_t = style_matrix(
                cstyle,
                Rect(0.0, 0.0, 1.0, 1.0),
                origin_zero=not _has_explicit_transform_origin(resolver, el, cstyle),
            )
            if clip_t is HIDDEN:
                clip_t = HIDDEN

        holder = SvgGroup(cstyle, has_explicit_to=False)
        _populate_svg_container(
            list(el.element_children()),
            holder,
            resolver,
            ensure_id_map,
            use_budget,
            path_cache,
            {},
            None,
            None,
            None,
            work,
            allow_direct_groups=False,
        )
        inner_clip = cstyle["clip-path"]
        cdef = SvgClipPathDef(
            units=units,
            transform=clip_t,
            children=tuple(holder.children),
            inner_clip=inner_clip,
            font_size=float(cstyle["font-size"]),
        )
        clip_cache[cid] = cdef
        if dest is not None:
            dest[cid] = cdef
        if (
            isinstance(inner_clip, values.URL)
            and inner_clip.value.startswith("#")
            and len(inner_clip.value) > 1
        ):
            pending.append(inner_clip.value[1:])


def build_svg_tree(
    svg_element: Any,
    resolver: css.StyleResolver,
    *,
    svg_style: Mapping[str, Any] | None = None,
    context: SvgContext | None = None,
    id_map: dict[str, Any] | None = None,
    use_budget: list[int] | None = None,
    path_cache: dict[int, Path] | None = None,
    image_loader: Callable[[str], Any] | None = None,
    work: Any = None,
) -> SvgScene:
    """Build an :class:`SvgScene` iteratively for an inline ``<svg>`` element."""
    root_style = (
        svg_style if svg_style is not None else resolver.computed_style(svg_element)
    )
    has_vb, vb = parse_viewbox(svg_element.get_attribute("viewBox"))
    par = parse_preserve_aspect_ratio(svg_element.get_attribute("preserveAspectRatio"))
    scene = SvgScene(
        root_style,
        has_viewbox=has_vb,
        viewbox=vb,
        preserve_aspect_ratio=par,
    )
    if has_vb and vb is None:
        return scene

    if context is not None:
        if use_budget is None:
            use_budget = context.use_budget
        if path_cache is None:
            path_cache = context.path_cache
        gradient_cache = context.gradient_cache
        clip_cache = context.clip_cache
    else:
        gradient_cache = {}
        clip_cache = {}
    if use_budget is None:
        use_budget = [MAX_USE_ELEMENTS]
    if path_cache is None:
        path_cache = {}
    doc_root = context.root if context is not None else None

    def ensure_id_map() -> dict[str, Any]:
        nonlocal id_map, doc_root
        if id_map is not None:
            return id_map
        if context is not None and context.id_map is not None:
            id_map = context.id_map
            return id_map
        if doc_root is None:
            doc_root = _document_root(svg_element)
        id_map = build_id_map(doc_root)
        if context is not None:
            context.id_map = id_map
        return id_map

    def record_clip(clip_val: Any) -> None:
        if (
            isinstance(clip_val, values.URL)
            and clip_val.value.startswith("#")
            and len(clip_val.value) > 1
        ):
            cid = clip_val.value[1:]
            if cid not in scene.clip_paths:
                resolve_clip_path_refs(
                    cid,
                    ensure_id_map,
                    resolver,
                    clip_cache,
                    use_budget,
                    path_cache,
                    scene.clip_paths,
                    work,
                )

    record_clip(root_style["clip-path"])
    _populate_svg_container(
        list(svg_element.element_children()),
        scene,
        resolver,
        ensure_id_map,
        use_budget,
        path_cache,
        gradient_cache,
        scene.paint_servers,
        record_clip,
        image_loader,
        work,
        allow_direct_groups=True,
    )
    return scene
