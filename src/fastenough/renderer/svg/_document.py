"""Standalone SVG XML front end, isolated styling, and draw-size rasterization (ADR 0032)."""

from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import Callable
from typing import Any
from xml.parsers import expat

from fastenough import css
from fastenough.css.media import MediaContext
from fastenough.css.stylesheet import MediaRule
from fastenough.dom.nodes import Document, Element, Text
from fastenough.utils.progress import ProgressEvent, _Reporter, _reporter, _Work
from fastenough.utils.resource import Resource

from .._data_url import parse_data_url, parse_data_url_with_header
from .._svg import _MAX_EXPANSION, _length, _view_box_ratio, svg_natural_size
from ..display_list import DisplayCommand, DisplayList
from ..geometry import NaturalSize, Rect
from ..images import ImageDecodeError, ImageLoadError, decode_image
from ..vector.rasterizer import BuiltinPathRasterizer, PathRasterizer
from ._geometry import SVG_NAMESPACE, XLINK_NAMESPACE, parse_preserve_aspect_ratio
from ._paint import paint_svg
from ._tree import SvgContext, SvgScene, build_svg_tree

__all__ = [
    "DEFAULT_RASTER_CACHE_BYTES",
    "SvgImage",
    "is_svg_bytes",
    "parse_svg_document",
    "parse_svg_xml",
]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
_PARSE_CHUNK = 65_536
_MAX_NESTED_SVG_DEPTH = 4
#: Maximum cached raster bytes per :class:`SvgImage` (16 MiB).
DEFAULT_RASTER_CACHE_BYTES = 16 * 1024 * 1024


def is_svg_bytes(data: bytes) -> bool:
    """Whether ``data`` begins with an SVG-namespace ``<svg>`` root element."""
    return svg_natural_size(data) is not None


def _attach_node(parent: Document | Element, child: Element | Text) -> None:
    """Append a fresh detached node to ``parent`` in O(1) without observer overhead."""
    child.parent = parent
    child._index = len(parent.child_nodes)
    parent.child_nodes.append(child)


def parse_svg_xml(
    data: bytes,
    *,
    work: _Work | None = None,
) -> Document:
    """Parse standalone SVG XML bytes into an isolated :class:`dom.Document`.

    Enforces the entity-expansion limits of :mod:`fastenough.renderer._svg`
    across the whole input: parameter entities, external entities, nested
    entity references, and any entity whose expansion budget exceeds 1 MiB are
    refused with :class:`ImageDecodeError`.
    """
    head = data[:256]
    if not (
        head.startswith((b"\xff\xfe", b"\xfe\xff"))
        or head.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<")
    ):
        raise ImageDecodeError("SVG document does not start with XML markup")

    references = data.count(b"&")
    doc = Document()
    doc.mode = "no-quirks"
    stack: list[Document | Element] = [doc]
    text_chunks: list[str] = []

    def _flush_text() -> None:
        if not text_chunks:
            return
        parent = stack[-1]
        if isinstance(parent, Element):
            _attach_node(parent, Text("".join(text_chunks)))
        text_chunks.clear()

    def xml_decl(version: str | None, encoding: str | None, standalone: int) -> None:
        if encoding:
            doc.character_set = encoding

    def entity_decl(
        name: str,
        is_parameter: int,
        value: str | None,
        base: str | None,
        system_id: str | None,
        public_id: str | None,
        notation_name: str | None,
    ) -> None:
        if (
            is_parameter
            or value is None
            or system_id is not None
            or public_id is not None
            or "&" in value
            or len(value) * references > _MAX_EXPANSION
        ):
            raise ImageDecodeError("disallowed or oversized XML entity in SVG")

    def start_element(name: str, attrs: dict[str, str]) -> None:
        _flush_text()
        if " " in name:
            ns_uri, _, local = name.rpartition(" ")
        else:
            ns_uri, local = "", name
        if not local or ":" in local:
            raise ImageDecodeError(f"invalid SVG XML element name {name!r}")
        el = Element(local, namespace_uri=ns_uri or None)
        for attr_key, attr_val in attrs.items():
            if " " in attr_key:
                ans, _, alocal = attr_key.rpartition(" ")
                qname = f"xlink:{alocal}" if ans == XLINK_NAMESPACE else alocal
                el.set_attribute_ns(ans, qname, attr_val)
            elif el.namespace_uri == _HTML_NAMESPACE:
                el._attributes[attr_key.lower()] = attr_val
            else:
                el._attributes[attr_key] = attr_val
        _attach_node(stack[-1], el)
        stack.append(el)

    def end_element(name: str) -> None:
        _flush_text()
        if len(stack) > 1:
            stack.pop()

    def char_data(chunk: str) -> None:
        if len(stack) > 1:
            text_chunks.append(chunk)

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.XmlDeclHandler = xml_decl
    parser.EntityDeclHandler = entity_decl
    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CharacterDataHandler = char_data

    total = len(data)
    offset = 0
    while offset < total:
        end = min(total, offset + _PARSE_CHUNK)
        try:
            parser.Parse(data[offset:end], end == total)
        except ImageDecodeError:
            raise
        except (expat.ExpatError, ValueError, LookupError) as error:
            if work is not None:
                work._reporter.check(error)
            raise ImageDecodeError(f"invalid SVG XML: {error}") from error
        offset = end
        if work is not None:
            work.step(offset, total)
    if total == 0:
        try:
            parser.Parse(b"", True)
        except ImageDecodeError:
            raise
        except (expat.ExpatError, ValueError, LookupError) as error:
            if work is not None:
                work._reporter.check(error)
            raise ImageDecodeError(f"invalid SVG XML: {error}") from error

    root = doc.document_element
    if root is None or root.namespace_uri != SVG_NAMESPACE or root.local_name != "svg":
        raise ImageDecodeError("XML document root is not <svg> in the SVG namespace")
    return doc


def _natural_size_from_root(root: Element) -> NaturalSize:
    """Compute :class:`NaturalSize` from a parsed ``<svg>`` root element."""
    width = _length(root.get_attribute("width"))
    height = _length(root.get_attribute("height"))
    if width and height:
        ratio: float | None = width / height
    else:
        par = parse_preserve_aspect_ratio(root.get_attribute("preserveAspectRatio"))
        ratio = (
            None if par[0] == "none" else _view_box_ratio(root.get_attribute("viewBox"))
        )
        if ratio is not None and width is not None:
            height = None
    if ratio is not None and not 0 < ratio < math.inf:
        ratio = None
    return NaturalSize(width, height, ratio)


def _data_only_stylesheet_loader(url: str) -> Resource | None:
    """Stylesheet loader allowing ``data:`` URLs only (Chrome 158 isolation)."""
    if url[:5].lower() != "data:":
        return None
    try:
        raw, _mime, content_type = parse_data_url_with_header(url)
    except ImageLoadError:
        return None
    return Resource(raw, content_type)


def _sheets_have_media(sheets: list[css.StyleSheet]) -> bool:
    """Whether any sheet uses a media list or an ``@media`` rule."""
    for sheet in sheets:
        if sheet.disabled or sheet.load_error is not None:
            continue
        if sheet.media.queries:
            return True
        stack = list(sheet.rules)
        while stack:
            rule = stack.pop()
            if isinstance(rule, MediaRule):
                return True
            nested = getattr(rule, "rules", None)
            if nested:
                stack.extend(nested)
    return False


def _default_media_size(natural: NaturalSize) -> tuple[float, float]:
    if natural.width is not None and natural.height is not None:
        return (float(natural.width), float(natural.height))
    if natural.width is not None:
        h = natural.width / natural.ratio if natural.ratio else 150.0
        return (float(natural.width), float(h))
    if natural.height is not None:
        w = natural.height * natural.ratio if natural.ratio else 300.0
        return (float(w), float(natural.height))
    if natural.ratio is not None:
        if 300.0 / 150.0 <= natural.ratio:
            return (300.0, 300.0 / natural.ratio)
        return (150.0 * natural.ratio, 150.0)
    return (300.0, 150.0)


def _make_data_image_loader(
    depth: int,
    max_pixels: int,
    measurer: Any = None,
) -> Callable[[str], Any]:
    """Return an ``<image href>`` loader that decodes ``data:`` URLs only."""
    cache: dict[str, Any] = {}

    def _load(href: str) -> Any:
        if href in cache:
            return cache[href]
        if href[:5].lower() != "data:":
            cache[href] = None
            return None
        try:
            raw, mime = parse_data_url(href)
            if is_svg_bytes(raw) or mime == "image/svg+xml":
                if depth >= _MAX_NESTED_SVG_DEPTH:
                    cache[href] = None
                    return None
                img: Any = parse_svg_document(
                    raw, max_pixels=max_pixels, measurer=measurer, _depth=depth + 1
                )
            else:
                img = decode_image(
                    raw, mime_type=mime, max_frames=1, max_pixels=max_pixels
                ).image
        except Exception:  # noqa: BLE001 - broken inner <image> draws nothing
            img = None
        cache[href] = img
        return img

    return _load


def _can_use_raster_cache(rasterizer: PathRasterizer | None) -> bool:
    return rasterizer is None or (
        type(rasterizer) is BuiltinPathRasterizer and rasterizer.subpixel == 256
    )


class SvgImage:
    """A parsed, isolated SVG image rasterized at draw size with an LRU cache."""

    __slots__ = (
        "_cache",
        "_cache_bytes",
        "_cache_used",
        "_data_image_loader",
        "_document",
        "_has_media",
        "_measurer",
        "_scene_cache",
        "_sheets",
        "natural",
        "scene",
    )

    def __init__(
        self,
        document: Document,
        natural: NaturalSize,
        sheets: list[css.StyleSheet],
        scene: SvgScene,
        *,
        has_media: bool = False,
        data_image_loader: Callable[[str], Any] | None = None,
        cache_bytes: int = DEFAULT_RASTER_CACHE_BYTES,
        measurer: Any = None,
    ) -> None:
        self._document = document
        self.natural = natural
        self._sheets = sheets
        self.scene = scene
        self._has_media = has_media
        self._data_image_loader = data_image_loader
        self._measurer = measurer
        self._scene_cache: OrderedDict[tuple[int, int], SvgScene] = OrderedDict()
        self._cache: OrderedDict[tuple[int, int], bytes] = OrderedDict()
        self._cache_bytes = max(0, int(cache_bytes))
        self._cache_used = 0

    def _scene_for_size(self, width: int, height: int) -> SvgScene:
        if not self._has_media:
            return self.scene
        key = (width, height)
        cached = self._scene_cache.get(key)
        if cached is not None:
            self._scene_cache.move_to_end(key)
            return cached
        root = self._document.document_element
        assert root is not None
        resolver = css.StyleResolver(
            user_agent=css.default_stylesheet(),
            author=self._sheets,
            media=MediaContext(width=float(width), height=float(height)),
            document_mode="no-quirks",
        )
        scene = build_svg_tree(
            root,
            resolver,
            context=SvgContext(root),
            image_loader=self._data_image_loader,
        )
        self._scene_cache[key] = scene
        if len(self._scene_cache) > 16:
            self._scene_cache.popitem(last=False)
        return scene

    def _render_window(
        self,
        full_w: int,
        full_h: int,
        scroll_x: int,
        scroll_y: int,
        out_w: int,
        out_h: int,
        *,
        path_rasterizer: PathRasterizer | None = None,
        tick: Callable[[], object] | None = None,
        work: _Work | None = None,
    ) -> bytes:
        from ..backends.raster import RasterBackend

        scene = self._scene_for_size(full_w, full_h)
        commands: list[DisplayCommand] = []
        paint_svg(
            commands,
            scene,
            Rect(0.0, 0.0, float(full_w), float(full_h)),
            standalone=True,
            natural_size=self.natural,
            measurer=self._measurer,
            work=work,
        )
        if tick is not None:
            tick()
        dl = DisplayList(tuple(commands))
        explicit_fonts = getattr(self._measurer, "font_mapping", None)
        backend = RasterBackend(
            out_w,
            out_h,
            background=(0, 0, 0, 0),
            fonts=explicit_fonts,
            path_rasterizer=path_rasterizer,
        )
        offset = (float(scroll_x), float(scroll_y))
        if work is not None:
            backend._draw(dl, offset, work)
        elif tick is not None:
            with _reporter(lambda _ev: tick()).start("rasterize-svg", None) as w:
                backend._draw(dl, offset, w)
        else:
            backend.draw(dl, offset)
        return bytes(backend.rgba)

    def rasterize(
        self,
        width: int,
        height: int,
        *,
        path_rasterizer: PathRasterizer | None = None,
        tick: Callable[[], object] | None = None,
        work: _Work | None = None,
    ) -> bytes:
        """Return straight RGBA bytes of size ``width x height``."""
        if width <= 0 or height <= 0:
            return b""
        use_cache = _can_use_raster_cache(path_rasterizer)
        key = (width, height)
        if use_cache:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached

        rgba = self._render_window(
            width,
            height,
            0,
            0,
            width,
            height,
            path_rasterizer=path_rasterizer,
            tick=tick,
            work=work,
        )
        size = len(rgba)
        if use_cache and self._cache_bytes > 0 and size <= self._cache_bytes // 2:
            while self._cache and self._cache_used + size > self._cache_bytes:
                _, evicted = self._cache.popitem(last=False)
                self._cache_used -= len(evicted)
            self._cache[key] = rgba
            self._cache_used += size
        return rgba

    def rasterize_region(
        self,
        full_w: int,
        full_h: int,
        rx0: int,
        ry0: int,
        rw: int,
        rh: int,
        *,
        path_rasterizer: PathRasterizer | None = None,
        tick: Callable[[], object] | None = None,
        work: _Work | None = None,
    ) -> bytes:
        """Rasterize only the visible ``rw x rh`` window at ``(rx0, ry0)``."""
        if full_w <= 0 or full_h <= 0 or rw <= 0 or rh <= 0:
            return b""
        return self._render_window(
            full_w,
            full_h,
            rx0,
            ry0,
            rw,
            rh,
            path_rasterizer=path_rasterizer,
            tick=tick,
            work=work,
        )


def parse_svg_document(
    data: bytes,
    *,
    max_pixels: int = 50_000_000,
    cache_bytes: int = DEFAULT_RASTER_CACHE_BYTES,
    measurer: Any = None,
    progress: Callable[[ProgressEvent], object] | None = None,
    _depth: int = 0,
    _reporter_inst: _Reporter | None = None,
) -> SvgImage:
    """Parse, style, and build an isolated :class:`SvgImage` from ``data``."""
    reporter = _reporter_inst if _reporter_inst is not None else _reporter(progress)
    sheet_progress = (
        progress
        if progress is not None
        else (None if _reporter_inst is None else _reporter_inst._callback)
    )
    if _reporter_inst is not None and sheet_progress is not None:
        raw_cb = sheet_progress

        def _guarded_cb(ev: ProgressEvent) -> object:
            try:
                return raw_cb(ev)
            except BaseException as exc:
                _reporter_inst._abort(exc)
                raise

        sheet_progress = _guarded_cb
    with _reporter_work(reporter, "parse-svg") as work:
        doc = parse_svg_xml(data, work=work)

    root = doc.document_element
    assert root is not None
    natural = _natural_size_from_root(root)
    sheets = css.document_stylesheets(
        doc,
        loader=_data_only_stylesheet_loader,
        progress=sheet_progress,
    )
    has_media = _sheets_have_media(sheets)
    mw, mh = _default_media_size(natural)
    resolver = css.StyleResolver(
        user_agent=css.default_stylesheet(),
        author=sheets,
        media=MediaContext(width=mw, height=mh),
        document_mode="no-quirks",
    )
    svg_measurer = measurer
    if resolver.font_faces():
        from ..fonts.matched import MatchingMeasurer
        from ..fonts.matching import FontMatcher
        from ..fonts.web import WebFontSource

        if isinstance(measurer, MatchingMeasurer):
            orig = measurer.matcher
            web = WebFontSource(
                resolver,
                _data_only_stylesheet_loader,
                sources=orig.sources,
            )
            svg_measurer = MatchingMeasurer(
                FontMatcher(
                    (web, *orig.sources),
                    generic=orig.generic,
                    fallback=orig.fallback,
                )
            )
    image_loader = _make_data_image_loader(_depth, max_pixels, measurer=svg_measurer)
    with _reporter_work(reporter, "svg-tree") as work:
        scene = build_svg_tree(
            root,
            resolver,
            context=SvgContext(root),
            image_loader=image_loader,
            work=work,
        )
    return SvgImage(
        doc,
        natural,
        sheets,
        scene,
        has_media=has_media,
        data_image_loader=image_loader,
        cache_bytes=cache_bytes,
        measurer=svg_measurer,
    )


def _reporter_work(reporter: Any, name: str) -> Any:
    from contextlib import nullcontext

    return nullcontext() if reporter is None else reporter.start(name, None)
