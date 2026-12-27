"""``Page``: one document prepared for layout and rendering."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from fastenough import css
from fastenough.css.media import MediaContext
from fastenough.utils.progress import ProgressEvent, _Reporter, _reporter, _Work
from fastenough.utils.resource import Resource, ResourcePending, mime_essence
from fastenough.utils.url import document_base_url, resolve_url

from ._data_url import parse_data_url
from ._edit import control_boxes, edit_control, field_index_at, field_rects
from ._sources import ImageSources, corrected_size
from .backends._page_scale import scale_commands
from .backends._scrolled import resolve
from .boxes import BlockBox, Box, InlineBox, ReplacedBox, build_box_tree
from .display_list import (
    DisplayCommand,
    DisplayList,
    FillRect,
    PopClip,
    PopTransform,
    PushClip,
    PushScrolling,
    PushTransform,
)
from .fonts.bitmap import BitmapFontMeasurer
from .fonts.matched import MatchingMeasurer
from .fonts.matching import FontMatcher
from .fonts.metrics import CellMeasurer, TextMeasurer
from .fonts.source import FontSource, SystemFontSource
from .fonts.web import (
    DEFAULT_MAX_FONT_BYTES,
    DEFAULT_MAX_FONT_FETCHES,
    WebFontSource,
    _FontBudget,
)
from .geometry import NaturalSize, Rect, Size
from .hit import HitIndex, HitResult
from .images import (
    Image,
    ImageDecoder,
    ImageLoadError,
    UnsupportedImageError,
    decode_image,
)
from .images.animation import AnimatedImage, Animations, animation_timing
from .images.decoder import _DEFAULT_MAX_PIXELS, BUILTIN_MIME_TYPES
from .layout._ratio import style_ratio, style_ratio_is_auto
from .layout.block import _resolve_overflow_propagation, layout_block_tree
from .paint import paint_box_tree, paint_control_lines
from .selection import TextMap
from .svg import SvgImage, is_svg_bytes, parse_svg_document
from .terminal_safe import safe_text

if TYPE_CHECKING:
    from .backends.raster import RasterBackend

__all__ = ["Page"]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
# A ``data:`` URL can be megabytes long.
_LOGGED_URL_LENGTH = 200
_LOG = logging.getLogger("fastenough.renderer")


@contextmanager
def _font_progress(measurer, reporter):
    """Nest system font work in this page's current progress work."""
    if reporter is None or not isinstance(measurer, MatchingMeasurer):
        yield
        return
    saved = []
    seen = set()
    for source in measurer.matcher.sources:
        if (
            not isinstance(source, (SystemFontSource, WebFontSource))
            or id(source) in seen
        ):
            continue
        seen.add(id(source))
        original = source.progress

        def report(event, original=original):
            try:
                if original is not None and original is not reporter._callback:
                    original(event)
                parent = event.parent
                if parent is None and reporter._open:
                    parent = reporter._open[-1].id
                reporter._send(replace(event, parent=parent))
            except BaseException as exc:
                reporter._abort(exc)
                raise

        saved.append((source, original))
        source.progress = report
    try:
        yield
    finally:
        for source, original in reversed(saved):
            source.progress = original


def _find_base_href(document: Any) -> str | None:
    """Iteratively find the first HTML ``<base href>`` attribute in ``document``."""
    stack = list(reversed(list(document.element_children())))
    while stack:
        el = stack.pop()
        children = list(el.element_children())
        if children:
            stack.extend(reversed(children))
        ns = getattr(el, "namespace_uri", _HTML_NAMESPACE)
        if (ns is None or ns == _HTML_NAMESPACE) and el.local_name == "base":
            href = el.get_attribute("href")
            if href is not None:
                return str(href)
    return None


def _parse_data_url(url: str) -> tuple[bytes, str | None]:
    return parse_data_url(url)


def _image_payload(loaded: object, url: str) -> tuple[bytes, str | None]:
    """Return the bytes and MIME type in a loader result."""
    mime_type = None
    if loaded is None:
        raise ImageLoadError(
            f"the loader returned None for {url[:_LOGGED_URL_LENGTH]!r}"
        )
    if isinstance(loaded, Resource):
        mime_type = mime_essence(loaded.content_type)
        loaded = loaded.data
    elif isinstance(loaded, tuple) and loaded:
        loaded = loaded[0]
    if not isinstance(loaded, (bytes, bytearray, memoryview)):
        raise TypeError(f"image loader returned {type(loaded).__name__}, not bytes")
    return bytes(loaded), mime_type


def _work(
    reporter: _Reporter | None, name: str, resource: str | None
) -> AbstractContextManager[_Work | None]:
    """A piece of work of ``reporter``, or nothing without one."""
    return nullcontext() if reporter is None else reporter.start(name, resource)


def _drop_tracebacks(error: BaseException) -> None:
    """Drop the tracebacks of an error that is about to be stored.

    Their frames reach the page itself (a reference cycle that only the
    garbage collector frees) and any buffers of the failed decode.
    """
    seen: set[int] = set()
    pending: list[BaseException | None] = [error]
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        current.__traceback__ = None
        pending.append(current.__cause__)
        pending.append(current.__context__)


def _looks_like_xml_svg(data: bytes) -> bool:
    """Cheap check for broken XML/SVG payloads without a matching MIME type."""
    head = data[:256]
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    stripped = head.removeprefix(b"\xef\xbb\xbf").lstrip()
    return stripped.startswith(
        (b"<svg", b"<?xml", b"<!DOCTYPE svg", b"<!doctype svg", b"<!--")
    )


def _raster_draw() -> Callable[..., None]:
    from .backends.raster import RasterBackend

    return RasterBackend.draw


def _content_size(
    root: BlockBox, w: float, m: TextMeasurer, viewport_height: float
) -> Size:
    """:meth:`Page.content_size` of a layout already made."""
    max_x = root.border_box.right
    max_y = root.border_box.bottom
    if not root.has_stacking and not root.has_abs_pos:
        stack: list[Box] = [root]
        while stack:
            box = stack.pop()
            if isinstance(box, InlineBox):
                for child in box.children:
                    if child.is_float or (
                        isinstance(child, InlineBox) and child.has_paint_float
                    ):
                        stack.append(child)
                continue
            max_x = max(max_x, box.border_box.right)
            max_y = max(max_y, box.border_box.bottom)
            if isinstance(box, BlockBox):
                for line in box.lines:
                    max_x = max(max_x, line.rect.right)
                    max_y = max(max_y, line.rect.bottom)
                    for frag in line.fragments:
                        max_x = max(max_x, frag.rect.right)
                        if isinstance(frag.box, BlockBox) and frag.box.is_inline_block:
                            stack.append(frag.box)
                if box.marker is not None and box.marker.is_outside:
                    max_x = max(max_x, box.marker.border_box.right)
                    max_y = max(max_y, box.marker.border_box.bottom)
                for child in box.children:
                    if (
                        (isinstance(child, BlockBox) and not child.is_inline_block)
                        or (isinstance(child, ReplacedBox) and child.is_block)
                        or (isinstance(child, InlineBox) and child.has_paint_float)
                    ):
                        stack.append(child)
        return Size(max(0.0, max_x), max(0.0, max_y))

    vh = m.snap_block(viewport_height)
    pstack: list[tuple[Box, float | None, float | None, float | None, float | None]] = [
        (root, None, None, None, None)
    ]
    while pstack:
        box, cx0, cy0, cx1, cy1 = pstack.pop()
        if box.is_abs_pos:
            pc = box.paint_clip
            cx0, cy0, cx1, cy1 = pc if pc is not None else (None, None, None, None)
            if box.style["position"] == "fixed":
                cx0 = 0.0 if cx0 is None else max(cx0, 0.0)
                cy0 = 0.0 if cy0 is None else max(cy0, 0.0)
                cx1 = w if cx1 is None else min(cx1, w)
                cy1 = vh if cy1 is None else min(cy1, vh)
        if isinstance(box, InlineBox):
            for child in box.children:
                if child.out_of_flow or (
                    isinstance(child, InlineBox)
                    and (child.has_paint_float or child.has_abs_pos)
                ):
                    pstack.append((child, cx0, cy0, cx1, cy1))
            continue
        bb = box.border_box
        if (
            bb.right > 0.0
            and bb.bottom > 0.0
            and not (
                (cx0 is not None and bb.right <= cx0)
                or (cx1 is not None and bb.x >= cx1)
                or (cy0 is not None and bb.bottom <= cy0)
                or (cy1 is not None and bb.y >= cy1)
            )
        ):
            max_x = max(max_x, min(bb.right, cx1) if cx1 is not None else bb.right)
            max_y = max(max_y, min(bb.bottom, cy1) if cy1 is not None else bb.bottom)
        if isinstance(box, BlockBox):
            ncx0, ncy0, ncx1, ncy1 = cx0, cy0, cx1, cy1
            mask = box.overflow_clip
            if mask:
                pb = box.padding_box
                if mask & 1:
                    ncx0 = pb.x if ncx0 is None else max(ncx0, pb.x)
                    ncx1 = pb.right if ncx1 is None else min(ncx1, pb.right)
                if mask & 2:
                    ncy0 = pb.y if ncy0 is None else max(ncy0, pb.y)
                    ncy1 = pb.bottom if ncy1 is None else min(ncy1, pb.bottom)
            for line in box.lines:
                lr = line.rect
                if (
                    lr.right > 0.0
                    and lr.bottom > 0.0
                    and not (
                        (ncx0 is not None and lr.right <= ncx0)
                        or (ncx1 is not None and lr.x >= ncx1)
                        or (ncy0 is not None and lr.bottom <= ncy0)
                        or (ncy1 is not None and lr.y >= ncy1)
                    )
                ):
                    max_x = max(
                        max_x, min(lr.right, ncx1) if ncx1 is not None else lr.right
                    )
                    max_y = max(
                        max_y,
                        min(lr.bottom, ncy1) if ncy1 is not None else lr.bottom,
                    )
                for frag in line.fragments:
                    fr = frag.rect
                    if (
                        fr.right > 0.0
                        and fr.bottom > 0.0
                        and not (
                            (ncx0 is not None and fr.right <= ncx0)
                            or (ncx1 is not None and fr.x >= ncx1)
                            or (ncy0 is not None and fr.bottom <= ncy0)
                            or (ncy1 is not None and fr.y >= ncy1)
                        )
                    ):
                        max_x = max(
                            max_x,
                            min(fr.right, ncx1) if ncx1 is not None else fr.right,
                        )
                        max_y = max(
                            max_y,
                            min(fr.bottom, ncy1) if ncy1 is not None else fr.bottom,
                        )
                    if isinstance(frag.box, BlockBox) and frag.box.is_inline_block:
                        pstack.append((frag.box, ncx0, ncy0, ncx1, ncy1))
                    elif isinstance(frag.box, ReplacedBox):
                        rbb = frag.box.border_box
                        if (
                            rbb.right > 0.0
                            and rbb.bottom > 0.0
                            and not (
                                (ncx0 is not None and rbb.right <= ncx0)
                                or (ncx1 is not None and rbb.x >= ncx1)
                                or (ncy0 is not None and rbb.bottom <= ncy0)
                                or (ncy1 is not None and rbb.y >= ncy1)
                            )
                        ):
                            max_x = max(
                                max_x,
                                min(rbb.right, ncx1) if ncx1 is not None else rbb.right,
                            )
                            max_y = max(
                                max_y,
                                min(rbb.bottom, ncy1)
                                if ncy1 is not None
                                else rbb.bottom,
                            )
                for ibf in line.inline_boxes:
                    ir = ibf.rect
                    if (
                        ir.right > 0.0
                        and ir.bottom > 0.0
                        and not (
                            (ncx0 is not None and ir.right <= ncx0)
                            or (ncx1 is not None and ir.x >= ncx1)
                            or (ncy0 is not None and ir.bottom <= ncy0)
                            or (ncy1 is not None and ir.y >= ncy1)
                        )
                    ):
                        max_x = max(
                            max_x,
                            min(ir.right, ncx1) if ncx1 is not None else ir.right,
                        )
                        max_y = max(
                            max_y,
                            min(ir.bottom, ncy1) if ncy1 is not None else ir.bottom,
                        )
            if box.marker is not None and box.marker.is_outside:
                mb = box.marker.border_box
                if (
                    mb.right > 0.0
                    and mb.bottom > 0.0
                    and not (
                        (ncx0 is not None and mb.right <= ncx0)
                        or (ncx1 is not None and mb.x >= ncx1)
                        or (ncy0 is not None and mb.bottom <= ncy0)
                        or (ncy1 is not None and mb.y >= ncy1)
                    )
                ):
                    max_x = max(
                        max_x, min(mb.right, ncx1) if ncx1 is not None else mb.right
                    )
                    max_y = max(
                        max_y,
                        min(mb.bottom, ncy1) if ncy1 is not None else mb.bottom,
                    )
            for child in box.children:
                if (
                    (isinstance(child, BlockBox) and not child.is_inline_block)
                    or (isinstance(child, ReplacedBox) and child.is_block)
                    or (
                        isinstance(child, InlineBox)
                        and (child.has_paint_float or child.has_abs_pos)
                    )
                ):
                    pstack.append((child, ncx0, ncy0, ncx1, ncy1))
    return Size(max(0.0, max_x), max(0.0, max_y))


@dataclass(frozen=True, slots=True, eq=False)
class _PendingImage(NaturalSize):
    """What the box tree gets for an image that has not arrived: no size of its
    own. A box that can be filled in later puts ``(box, density)`` in
    ``uses``."""

    uses: list[tuple[Any, float]] = field(default_factory=list)


def _fill_boxes(
    uses: list[_PendingImage], image: object, layouts: dict[Any, BlockBox]
) -> bool:
    """Give the boxes waiting for ``image`` its pixels, if no layout changes.

    ``False`` if the page has to be laid out again.
    """
    if not uses:
        return True  # drawn by the paint only, as a background is
    if not isinstance(image, Image) or any(
        isinstance(key[0], CellMeasurer) for key in layouts
    ):
        return False
    found = []
    for use in uses:
        if not use.uses:
            return False  # shown as text, or not as an ``<img>``
        for box, density in use.uses:
            natural = corrected_size(image.width, image.height, density)
            if not _same_size(box, natural):
                return False
            found.append((box, natural))
    for box, natural in found:
        ratio = natural.ratio
        style = box.style
        if style["aspect-ratio"] != "auto" and not style_ratio_is_auto(style):
            ratio = style_ratio(style)
        box.image = image
        box.natural = NaturalSize(natural.width, natural.height, ratio)
    return True


def _same_size(box: Any, natural: NaturalSize) -> bool:
    """Whether ``box`` is laid out the same with ``natural`` as without."""
    style = box.style
    width, height = style["width"], style["height"]
    # A flex or grid item's automatic minimum size depends on its content.
    if box.is_flex_item or box.is_grid_item or not isinstance(width, (int, float)):
        return False
    if isinstance(height, (int, float)):
        return True
    before = box.natural.ratio
    if height != "auto" or before is None:
        return False
    if style["aspect-ratio"] != "auto" and not style_ratio_is_auto(style):
        return True
    return natural.ratio is not None and abs(natural.ratio - before) < 1e-9


class Page:
    """A parsed document paired with stylesheets, resolvers, and cached layouts.

    ``Page`` collects ``css.document_stylesheets(document, url=url)`` once
    and caches one ``css.StyleResolver`` per layout width using
    ``fastenough.css.media.MediaContext(width=width, height=viewport_height)``.
    If a caller supplies ``resolver``, that resolver is used as is for every width.

    ``color_scheme`` is the user's preference, ``"light"`` or ``"dark"``, that
    ``prefers-color-scheme``, ``light-dark()`` and ``color-scheme`` see. A page
    that does not support dark stays white. It does not apply to a caller's
    ``resolver``, whose own media context counts.

    ``fonts`` opts into matched fonts with a :class:`FontMatcher` or
    :class:`FontSource`, including the document's ``@font-face`` rules. It
    cannot be combined with ``measurer``; without either, the bundled bitmap
    font remains the default. ``max_font_bytes`` and ``max_font_fetches``
    bound web-font files and distinct attempted URLs, respectively. Failures
    are available from :attr:`font_errors`.

    ``image_decoders`` are preferred over the built-in ones for the formats
    they handle (:func:`~fastenough.renderer.images.decode_image`). An image
    that fails to load or decode renders as its ``alt`` text and is listed in
    :attr:`image_errors`.

    An ``<img>`` shows the one image its ``src``, ``srcset``, ``sizes`` and
    ``<picture>`` choose for the resolver's viewport and resolution; no other
    candidate is tried when it fails. An SVG image that no decoder handles is
    listed as unsupported too, but its box takes its natural size.

    An animated GIF shows its first frame until :meth:`Animations.advance` and
    :meth:`sync_animation` move it on; ``animations`` holds the frames and
    where each image is, and a page built later with the same object goes on
    from there.

    ``progress`` is told what the page is doing
    (:mod:`fastenough.utils.progress`): ``fetch`` and ``parse-stylesheet``
    while it is built, then ``style``, ``layout``, ``paint``, ``fetch`` and
    ``decode-image`` as its methods need them. Cached results send nothing.
    After a callback raised :class:`~fastenough.utils.progress.ProgressCancelled`,
    the same method can be called again.
    """

    __slots__ = (
        "_animation_cache",
        "_author_sheets",
        "_bounds",
        "_caller_resolver",
        "_container_sizes",
        "_control_boxes",
        "_control_spans",
        "_display_lists",
        "_font_errors",
        "_hit_indexes",
        "_image_cache",
        "_image_decoders",
        "_image_errors",
        "_layout_size_key",
        "_layouts",
        "_legacy_bitmap_font_sizes",
        "_loader",
        "_moving",
        "_pending_fonts",
        "_pending_images",
        "_pending_uses",
        "_reporter",
        "_resolvers",
        "_scaled_list",
        "_scopes",
        "_scrollbars",
        "_text_maps",
        "_web_budget",
        "_web_enabled",
        "_web_loaded",
        "_web_measurers",
        "animations",
        "base_url",
        "color_scheme",
        "document",
        "measurer",
        "url",
        "viewport_height",
        "viewport_width",
    )

    def __init__(
        self,
        document: Any,
        viewport_width: float = 1024.0,
        viewport_height: float = 720.0,
        url: str | None = None,
        measurer: TextMeasurer | None = None,
        resolver: css.StyleResolver | None = None,
        loader: Callable[[str], bytes | str | tuple[bytes, str] | Resource | None]
        | None = None,
        *,
        fonts: FontMatcher | FontSource | None = None,
        max_font_bytes: int = DEFAULT_MAX_FONT_BYTES,
        max_font_fetches: int = DEFAULT_MAX_FONT_FETCHES,
        image_decoders: Sequence[ImageDecoder] = (),
        progress: Callable[[ProgressEvent], object] | None = None,
        color_scheme: str = "light",
        animations: Animations | None = None,
    ) -> None:
        if color_scheme not in ("light", "dark"):
            raise ValueError(
                f'color_scheme must be "light" or "dark", got {color_scheme!r}'
            )
        self.color_scheme = color_scheme
        self.animations = Animations() if animations is None else animations
        self._animation_cache: dict[tuple[str, Any], tuple] = {}
        # Of the display list last asked about: whether anything in it stays in
        # the view, and its scopes.
        self._moving: tuple[DisplayList, bool] | None = None
        self._scopes: tuple[DisplayList, list] | None = None
        self.document = document
        self.viewport_width = float(viewport_width)
        self._scrollbars = 0.0, 0.0
        self.viewport_height = float(viewport_height)
        self.url = url
        if fonts is not None and measurer is not None:
            raise ValueError("fonts and measurer cannot both be supplied")
        self._legacy_bitmap_font_sizes = fonts is None and not isinstance(
            measurer, MatchingMeasurer
        )
        if fonts is not None:
            matcher = fonts if isinstance(fonts, FontMatcher) else FontMatcher([fonts])
            measurer = MatchingMeasurer(matcher)
        self.measurer: TextMeasurer = (
            measurer if measurer is not None else BitmapFontMeasurer()
        )
        self._caller_resolver = resolver
        self._loader = loader
        self._author_sheets: list[css.StyleSheet] | None = (
            None
            if resolver is not None
            else css.document_stylesheets(
                document, url=url, loader=loader, progress=progress
            )
        )
        self._reporter = _reporter(progress)
        self.base_url: str | None = document_base_url(url, _find_base_href(document))
        self._resolvers: dict[object, css.StyleResolver] = {}
        self._container_sizes: dict[object, dict[Any, tuple[float, float]]] = {}
        self._layout_size_key: dict[object, Any] = {}
        self._layouts: dict[tuple[Any, float, bool, bool], BlockBox] = {}
        self._display_lists: dict[tuple[Any, float, bool], DisplayList] = {}
        self._scaled_list: tuple[DisplayList, float, list] | None = None
        self._bounds: tuple[DisplayList, list] | None = None
        self._hit_indexes: dict[tuple[Any, float, bool, bool], HitIndex] = {}
        self._text_maps: dict[int, TextMap] = {}
        self._control_boxes: dict[int, dict[int, Any]] = {}
        self._control_spans: dict[tuple[Any, float, bool], dict] = {}
        self._image_cache: dict[str, Image | SvgImage | None] = {}
        self._image_decoders = tuple(image_decoders)
        self._image_errors: dict[str, Exception] = {}
        self._web_enabled = fonts is not None
        self._web_budget = _FontBudget(max_font_bytes, max_font_fetches)
        self._web_measurers: dict[float, MatchingMeasurer] = {}
        self._web_loaded: dict = {}
        self._font_errors: dict[str, Exception] = {}
        # What the loader said has not arrived: image URLs, font URLs, and for
        # each pending image the box tree's uses of it.
        self._pending_images: set[str] = set()
        self._pending_fonts: set[str] = set()
        self._pending_uses: dict[str, list[_PendingImage]] = {}

    @property
    def font_errors(self) -> dict[str, Exception]:
        """Failures encountered while loading web fonts, by source."""
        return dict(self._font_errors)

    def _effective_measurer(self, width: float, measurer: TextMeasurer) -> TextMeasurer:
        if not self._web_enabled or measurer is not self.measurer:
            return measurer
        assert isinstance(measurer, MatchingMeasurer)
        existing = self._web_measurers.get(width)
        if existing is not None:
            return existing
        resolver = self._resolver_for_layout(width, self._legacy_bitmap_font_sizes)
        if not resolver.font_faces():
            return measurer
        original = measurer.matcher
        web = WebFontSource(
            resolver, self._loader, base_url=self.base_url, sources=original.sources
        )
        web._loaded = self._web_loaded
        web._budget = self._web_budget
        web.errors = self._font_errors
        web.pending = self._pending_fonts
        matcher = FontMatcher(
            (web, *original.sources),
            generic=original.generic,
            fallback=original.fallback,
        )
        effective = MatchingMeasurer(matcher)
        self._web_measurers[width] = effective
        return effective

    @property
    def image_errors(self) -> dict[str, Exception]:
        """Images that failed to load or decode, by resolved URL (a copy).

        Images load lazily: ``<img>`` during layout, background images while
        the display list is built. External images of a page without a loader
        are not fetched and so are not listed. The errors carry no traceback;
        the ``fastenough.renderer`` logger has it at debug level.
        """
        return dict(self._image_errors)

    def _image_types(self) -> frozenset[str]:
        """The MIME types of the images that can be decoded."""
        return BUILTIN_MIME_TYPES.union(("image/svg+xml",)).union(
            mime.lower()
            for decoder in self._image_decoders
            for mime in decoder.mime_types
        )

    def image_source(self, image: Any, width: float | None = None) -> str | None:
        """The absolute URL the HTML ``<img>`` element ``image`` shows in the
        layout at ``width`` (``<picture>`` and ``srcset`` chosen), or ``None``."""
        width = self.viewport_width if width is None else width
        media = self.resolver_for_width(width).media
        sources = ImageSources(media, self._image_types())
        parent = image.parent_element
        if (
            parent is not None
            and parent.local_name == "picture"
            and parent.namespace_uri == _HTML_NAMESPACE
        ):
            sources.enter_picture(parent)
        chosen = sources.select(image)
        return None if chosen is None else self._resolve_image_url(chosen[0], None)

    def _resolve_image_url(self, src: str, base: str | None) -> str | None:
        cleaned = src.strip(" \t\n\f\r")
        if not cleaned:
            return None
        try:
            return resolve_url(base or self.base_url, cleaned)
        except ValueError as error:
            if cleaned not in self._image_cache:
                self._image_cache[cleaned] = None
                self._report_image_error(cleaned, error)
            return None

    def _load_image_url(
        self, src: str, base: str | None = None
    ) -> Image | SvgImage | None:
        resolved = self._resolve_image_url(src, base)
        if resolved is None:
            return None
        if resolved in self._image_cache:
            return self._image_cache[resolved]
        if resolved in self._pending_images:
            return None
        animated = self.animations.get(resolved)
        if animated is not None:
            self._image_cache[resolved] = animated
            return animated

        return self._fetch_image(resolved)

    def _fetch_image(self, resolved: str) -> Image | SvgImage | None:
        """Load, decode and cache one image."""
        data_url = resolved[:5].lower() == "data:"
        if not data_url and self._loader is None:
            self._image_cache[resolved] = None
            return None

        reporter = self._reporter
        raw: bytes | None = None
        mime_type: str | None = None
        if not data_url:
            with _work(reporter, "fetch", resolved) as work:
                try:
                    assert self._loader is not None
                    raw, mime_type = _image_payload(self._loader(resolved), resolved)
                    failure = None
                except ResourcePending:
                    self._pending_images.add(resolved)
                    return None
                except Exception as error:  # noqa: BLE001 - a broken image is data
                    # ``net`` reports from inside the loader.
                    if reporter is not None:
                        reporter.check(error)
                    failure = error
                if failure is not None:
                    self._finish_image(resolved, None, failure, work)
                    return None

        with _work(reporter, "decode-image", resolved) as work:
            image: Image | SvgImage | None = None
            failure = None
            try:
                if raw is None:
                    raw, mime_type = _parse_data_url(resolved)
                # SVG is recognized by content, as decoders recognize theirs,
                # so that a wrong type cannot hand it to another decoder.
                svg_content = is_svg_bytes(raw)
                if svg_content:
                    mime_type = "image/svg+xml"
                try:
                    image = decode_image(
                        raw,
                        decoders=self._image_decoders,
                        mime_type=mime_type,
                        max_frames=1,
                        progress=None if work is None else work.step,
                    ).image
                except UnsupportedImageError:
                    if not (
                        svg_content
                        or mime_type == "image/svg+xml"
                        or _looks_like_xml_svg(raw)
                    ):
                        raise
                    image = parse_svg_document(
                        raw, measurer=self.measurer, _reporter_inst=reporter
                    )
            except Exception as error:  # noqa: BLE001 - a broken image is data
                if reporter is not None:
                    reporter.check(error)
                failure = error
            if type(image) is Image and raw is not None:
                image = self._animate(resolved, image, raw, mime_type)
            self._finish_image(resolved, image, failure, work)
            return image

    def _animate(
        self, url: str, first: Image, data: bytes, mime_type: str | None
    ) -> Image:
        """``first``, or the image that can play the frames of ``data``."""
        timing = animation_timing(data, _DEFAULT_MAX_PIXELS)
        if timing is None:
            return first
        durations, loop_count = timing
        decoders = self._image_decoders

        def decode(progress: Callable[..., object] | None) -> Any:
            return decode_image(
                data,
                decoders=decoders,
                mime_type=mime_type,
                max_frames=len(durations),
                progress=progress,
            )

        return self.animations.add(url, first, durations, loop_count, decode)

    def sync_animation(self, image: AnimatedImage) -> bool:
        """Show the frame of ``image`` that is due. Whether its pixels changed.

        Layout and display lists hold ``image`` itself, so whatever draws them
        next draws the new frame. An image whose frames do not decode stays
        as it is and is listed in :attr:`image_errors`.
        """
        if image.index == image.shown:
            return False
        reporter = self._reporter
        url = next(
            (u for u, i in self._image_cache.items() if i is image), "animated image"
        )
        with _work(reporter, "decode-image", url) as work:
            changed = image.sync(
                None if work is None else work.step,
                None if reporter is None else reporter.check,
            )
            if image.failed is not None:
                self._report_image_error(url, image.failed)
        return changed

    def image_regions(
        self, width: float, scroll: tuple[float, float] = (0.0, 0.0)
    ) -> dict[Image, list[Rect | None]]:
        """Where the display list of ``width`` draws each animated image at the
        scroll position, in page coordinates (``None``: anywhere)."""
        from .backends._animation import image_regions

        display_list = self.display_list(width)
        if not self._moves(display_list):
            scroll = (0.0, 0.0)
        key = ("regions", float(width))
        found = self._animation_cache.get(key)
        if found is None or found[0] is not display_list or found[1] != scroll:
            found = (display_list, scroll, image_regions(display_list, scroll))
            self._animation_cache[key] = found
        return found[2]

    def _moves(self, display_list: DisplayList) -> bool:
        """Whether anything of ``display_list`` stays in the view."""
        found = self._moving
        if found is None or found[0] is not display_list:
            found = self._moving = (
                display_list,
                any(type(c) is PushScrolling for c in display_list),
            )
        return found[1]

    def display_list_at(
        self, width: float, scroll_x: float, scroll_y: float
    ) -> DisplayList:
        """The display list of ``width`` with what stays in the view where it
        is at the scroll position, as :meth:`paint` draws it."""
        display_list = self.display_list(width)
        if not self._moves(display_list):
            return display_list
        key = ("at", float(width))
        found = self._animation_cache.get(key)
        scroll = (scroll_x, scroll_y)
        if found is None or found[0] is not display_list or found[1] != scroll:
            placed = DisplayList(resolve(display_list, scroll_x, scroll_y))
            found = self._animation_cache[key] = (display_list, scroll, placed)
        return found[2]

    def canvas_color(self, width: float) -> tuple[int, int, int]:
        """The colour behind everything on the canvas of ``width``: the root's
        or body's background over white."""
        from .display_list import FillCanvas

        for command in self.display_list(width):
            if type(command) is FillCanvas:
                red, green, blue, alpha = command.color
                return tuple(  # type: ignore[return-value]
                    (part * alpha + 255 * (255 - alpha) + 127) // 255
                    for part in (red, green, blue)
                )
        return 255, 255, 255

    def scroll_scopes(self, width: float) -> list[Any]:
        """What the display list of ``width`` keeps in the view: a
        :class:`~fastenough.renderer.backends._scrolled.Scope` for each pair of
        scrolling commands, empty for a page that all moves as one."""
        display_list = self.display_list(width)
        if not self._moves(display_list):
            return []
        found = self._scopes
        if found is None or found[0] is not display_list:
            from .backends._scrolled import scopes

            bounds, fonts = self._command_bounds(display_list, width)
            found = self._scopes = (display_list, scopes(display_list, bounds, fonts))
        return found[1]

    def _command_bounds(
        self,
        display_list: DisplayList,
        width: float,
        tick: Callable[[], object] | None = None,
    ) -> tuple[list, Any]:
        from .backends._animation import command_bounds

        # With web fonts it is not ``self.measurer``.
        measurer = self._effective_measurer(width, self.measurer)
        fonts = (
            measurer.font_mapping if isinstance(measurer, MatchingMeasurer) else None
        )
        bounds = self._bounds
        if bounds is None or bounds[0] is not display_list:
            bounds = display_list, command_bounds(display_list, fonts, tick)
            self._bounds = bounds
        return bounds[1], fonts

    def _scaled(
        self,
        display_list: DisplayList,
        scale: float,
        *,
        keep: bool,
        tick: Callable[[], object] | None = None,
    ) -> list:
        """``display_list`` in device pixels; the last whole one is kept."""
        found = self._scaled_list
        if found is not None and found[0] is display_list and found[1] == scale:
            return found[2]
        commands = scale_commands(display_list, scale, tick)
        if keep:
            self._scaled_list = display_list, scale, commands
        return commands

    def _culled(
        self,
        display_list: DisplayList,
        clip: Rect,
        width: float,
        tick: Callable[[], object] | None = None,
        scroll: tuple[float, float] = (0.0, 0.0),
    ) -> DisplayList:
        """The commands of ``display_list`` that can draw inside ``clip`` at
        the ``scroll`` position."""
        from .backends._animation import commands_in

        key = ("culled", clip)
        found = self._animation_cache.get(key)
        if found is None or found[0] is not display_list or found[1] != scroll:
            if len(self._animation_cache) >= 256:
                self._animation_cache.clear()
            bounds = self._command_bounds(display_list, width, tick)[0]
            found = (
                display_list,
                scroll,
                commands_in(display_list, clip, bounds, scroll),
            )
            self._animation_cache[key] = found
        return found[2]

    def _finish_image(
        self,
        url: str,
        image: Image | SvgImage | None,
        failure: Exception | None,
        work: _Work | None,
    ) -> None:
        """Keep the outcome of an image, then end the work that produced it."""
        if failure is not None:
            self._report_image_error(url, failure)
        self._image_cache[url] = image
        if work is not None:
            work.end(failure)

    def _report_image_error(self, url: str, error: Exception) -> None:
        self._image_errors[url] = error
        _LOG.warning(
            "image %r failed: %s: %s",
            url[:_LOGGED_URL_LENGTH],
            type(error).__name__,
            # It can quote the page or a server, and may end up on a terminal.
            safe_text(str(error)[:500]),
        )
        # The only place the traceback of a failing decoder can be seen.
        _LOG.debug("traceback of the failed image", exc_info=error)
        _drop_tracebacks(error)

    def _load_image(
        self, src: str, base: str | None = None
    ) -> Image | SvgImage | _PendingImage | None:
        """The image of an ``<img>`` or CSS ``url()``, for the box tree."""
        image = self._load_image_url(src, base)
        if image is None and self._pending_images:
            resolved = self._resolve_image_url(src, base)
            if resolved in self._pending_images:
                use = _PendingImage(0.0, 0.0, None)
                self._pending_uses.setdefault(resolved, []).append(use)
                return use
        return image

    # Resources that arrive later (ADR 0046)

    def pending_sheets(self, *, matching: bool = False) -> list[str]:
        """The URLs of the style sheets the loader said have not arrived:
        linked sheets and ``@import`` rules, alternate sheets left out. With
        ``matching``, only those whose ``media`` applies to the viewport,
        which are the ones that block the first paint.
        """
        if self._author_sheets is None:
            return []
        media = MediaContext(
            width=self.viewport_width + self._scrollbars[0],
            height=self.viewport_height + self._scrollbars[1],
            prefers_color_scheme=self.color_scheme,
        )
        found: dict[str, None] = {}
        stack: list[Any] = [s for s in self._author_sheets if not s.alternate]
        stack.reverse()
        while stack:
            # A sheet or an ``@import``: both have media and may have failed.
            item = stack.pop()
            if matching and item.media is not None and not item.media.matches(media):
                continue
            if isinstance(item.load_error, ResourcePending):
                if item.url is not None:
                    found[item.url] = None
                continue
            sheet = item.stylesheet if isinstance(item, css.ImportRule) else item
            if sheet is not None:
                imports = [r for r in sheet.rules if isinstance(r, css.ImportRule)]
                stack.extend(reversed(imports))
        return list(found)

    def resources_arrived(self, urls: Iterable[str]) -> bool:
        """Ask the loader again for what it said had not arrived.

        ``urls`` are URLs the loader was asked for. Returns whether what the
        page draws may have changed, so that it is worth drawing again. A style
        sheet restyles the page and a web font lays it out again. An image lays
        it out again only if its size may move something; otherwise only the
        next drawing changes, and an animated one can start.
        """
        wanted = set(urls)
        sheets = wanted.intersection(self.pending_sheets())
        fonts = wanted & self._pending_fonts
        images = wanted & self._pending_images
        changed = False
        if sheets:
            matching = sheets.intersection(self.pending_sheets(matching=True))
            reporter = self._reporter
            self._author_sheets = css.document_stylesheets(
                self.document,
                url=self.url,
                loader=self._loader,
                progress=None if reporter is None else reporter._callback,
            )
            self._resolvers.clear()
            self._container_sizes.clear()
            self._layout_size_key.clear()
            # A sheet for another medium changes nothing on this screen.
            if matching:
                self._web_measurers.clear()
                self._drop_layouts()
                changed = True
        if fonts:
            self._pending_fonts -= fonts
            # Matchers remember the fallbacks they chose.
            self._web_measurers.clear()
            self._drop_layouts()
            changed = True
        if images:
            self._pending_images -= images
            self._drop_drawing()
            try:
                relayout = False
                for url in images:
                    uses = self._pending_uses.pop(url, [])
                    image = self._fetch_image(url)
                    if url in self._pending_images:
                        self._pending_uses[url] = uses
                    elif not _fill_boxes(uses, image, self._layouts):
                        relayout = True
                if relayout:
                    self._drop_layouts()
            except BaseException:
                self._drop_layouts()
                raise
            changed = True
        return changed

    def _drop_drawing(self) -> None:
        self._display_lists.clear()
        self._hit_indexes.clear()
        self._text_maps.clear()
        self._scaled_list = None
        self._moving = self._scopes = None
        self._control_spans.clear()
        self._animation_cache.clear()

    def _drop_layouts(self) -> None:
        """Forget the layouts, and what was made from them."""
        self._drop_drawing()
        self._layouts.clear()
        self._control_boxes.clear()
        self._pending_uses.clear()
        if any(self._container_sizes.values()):
            # Container query answers belong to the layout that is gone.
            self._resolvers.clear()
            self._container_sizes.clear()
            self._layout_size_key.clear()

    def set_viewport(
        self,
        width: float,
        height: float,
        *,
        scrollbars: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """Change the viewport of a page, keeping its style sheets.

        ``scrollbars`` are how much the vertical and the horizontal scroll bar
        take beside ``width`` and ``height``: as in browsers, media queries and
        viewport units see the viewport with them, layout without.
        """
        self.viewport_width, self.viewport_height = float(width), float(height)
        self._scrollbars = float(scrollbars[0]), float(scrollbars[1])
        self._drop_layouts()
        self._resolvers.clear()
        self._container_sizes.clear()
        self._layout_size_key.clear()
        self._web_measurers.clear()

    def resolver_for_width(self, width: float) -> css.StyleResolver:
        """Return the ``css.StyleResolver`` for ``width``."""
        return self._resolver_for_layout(width, self._legacy_bitmap_font_sizes)

    def _resolver_for_layout(
        self, width: float, legacy_sizes: bool
    ) -> css.StyleResolver:
        if self._caller_resolver is not None:
            return self._caller_resolver
        w = float(width)
        key: object = (
            w if legacy_sizes == self._legacy_bitmap_font_sizes else (w, legacy_sizes)
        )
        resolver = self._resolvers.get(key)
        if resolver is None:
            sizes: dict[Any, tuple[float, float]] = {}
            self._container_sizes[key] = sizes
            resolver = css.StyleResolver(
                user_agent=css.default_stylesheet(),
                author=self._author_sheets,
                media=MediaContext(
                    width=w + self._scrollbars[0],
                    height=self.viewport_height + self._scrollbars[1],
                    prefers_color_scheme=self.color_scheme,
                ),
                document_mode=getattr(self.document, "mode", "no-quirks"),
                container_sizes=sizes.get,
            )
            resolver._legacy_bitmap_font_sizes = legacy_sizes
            self._resolvers[key] = resolver
        return resolver

    def _layout_internal(
        self,
        width: float | None = None,
        measurer: TextMeasurer | None = None,
        *,
        force_wrap: bool = False,
        load_images: bool = True,
    ) -> BlockBox:
        w = self.viewport_width if width is None else float(width)
        m = self.measurer if measurer is None else measurer
        m = self._effective_measurer(w, m)
        try:
            hash(m)
            m_key: Any = m
        except TypeError:
            m_key = id(m)
        cache_key = (m_key, w, force_wrap, load_images)
        cached = self._layouts.get(cache_key)
        if cached is not None:
            return cached

        reporter = self._reporter
        if self._caller_resolver is None:
            legacy_sizes = self._legacy_bitmap_font_sizes or isinstance(m, CellMeasurer)
            resolver_key: object = (
                w
                if legacy_sizes == self._legacy_bitmap_font_sizes
                else (w, legacy_sizes)
            )
            prev_key = self._layout_size_key.get(resolver_key)
            if (
                prev_key is not None
                and prev_key != cache_key
                and self._container_sizes.get(resolver_key)
            ):
                self._resolvers.pop(resolver_key, None)
                self._container_sizes.pop(resolver_key, None)
            self._layout_size_key[resolver_key] = cache_key
            resolver = self._resolver_for_layout(w, legacy_sizes)
            sizes: dict[Any, tuple[float, float]] | None = self._container_sizes[
                resolver_key
            ]
            deferred: dict[int, Any] | None = {}
        else:
            resolver = self._caller_resolver
            sizes = None
            deferred = None

        try:
            with _work(reporter, "style", self.url) as work:
                root = build_box_tree(
                    self.document,
                    resolver,
                    image_loader=self._load_image if load_images else None,
                    url_image_loader=self._load_image if load_images else None,
                    image_types=self._image_types(),
                    cells=isinstance(m, CellMeasurer),
                    ascii=isinstance(m, CellMeasurer) and m.ascii,
                    work=work,
                    deferred=deferred,
                )
            with (
                _work(reporter, "layout", self.url) as work,
                _font_progress(m, reporter),
            ):
                layout_block_tree(
                    root,
                    w,
                    m,
                    viewport_height=self.viewport_height,
                    force_wrap=force_wrap,
                    quirks=getattr(self.document, "mode", "no-quirks") == "quirks",
                    work=work,
                    deferred=deferred,
                    container_sizes=sizes,
                    style_reporter=reporter if deferred else None,
                    style_url=self.url,
                )
                self._layouts[cache_key] = root
        except BaseException:
            if self._caller_resolver is None:
                self._resolvers.pop(resolver_key, None)
                self._container_sizes.pop(resolver_key, None)
                self._layout_size_key.pop(resolver_key, None)
            raise
        return root

    def layout(
        self,
        width: float | None = None,
        measurer: TextMeasurer | None = None,
        *,
        force_wrap: bool = False,
    ) -> BlockBox:
        """Build and lay out the box tree at ``width`` with ``measurer``.

        When ``force_wrap`` is ``True``, inline runs that still overflow their
        line box (including ``white-space: nowrap`` and ``pre``) are broken
        between grapheme clusters.
        """
        return self._layout_internal(
            width=width, measurer=measurer, force_wrap=force_wrap, load_images=True
        )

    def _cache_key(
        self,
        width: float | None,
        measurer: TextMeasurer | None,
        force_wrap: bool,
    ) -> tuple[float, TextMeasurer, tuple[Any, float, bool]]:
        w = self.viewport_width if width is None else float(width)
        m = self.measurer if measurer is None else measurer
        m = self._effective_measurer(w, m)
        try:
            hash(m)
            m_key: Any = m
        except TypeError:
            m_key = id(m)
        return w, m, (m_key, w, force_wrap)

    def content_size(
        self,
        width: float | None = None,
        *,
        measurer: TextMeasurer | None = None,
        force_wrap: bool = False,
    ) -> Size:
        """Return the laid-out content bounding :class:`Size` in CSS pixels."""
        w = self.viewport_width if width is None else float(width)
        m = self.measurer if measurer is None else measurer
        m = self._effective_measurer(w, m)
        root = self.layout(width=w, measurer=m, force_wrap=force_wrap)
        return _content_size(root, w, m, self.viewport_height)

    def viewport_overflow(self, width: float | None = None) -> tuple[str, str]:
        """``overflow-x`` and ``overflow-y`` of the viewport (CSS Overflow 3
        §3.1.4): the root element's, or the body's in its place."""
        root = self.layout(width)
        style = _resolve_overflow_propagation(root).style
        return str(style["overflow-x"]), str(style["overflow-y"])

    def display_list(
        self,
        width: float | None = None,
        *,
        measurer: TextMeasurer | None = None,
        force_wrap: bool = False,
    ) -> DisplayList:
        """Build and cache the :class:`DisplayList` for ``width`` and ``measurer``."""
        w, m, cache_key = self._cache_key(width, measurer, force_wrap)
        cached = self._display_lists.get(cache_key)
        if cached is not None:
            return cached
        root = self.layout(width=w, measurer=m, force_wrap=force_wrap)
        with (
            _work(self._reporter, "paint", self.url) as work,
            _font_progress(m, self._reporter),
        ):
            size = self.content_size(width=w, measurer=m, force_wrap=force_wrap)
            spans: dict[int, tuple[int, int, Any]] = {}
            dl = paint_box_tree(
                root,
                Size(max(w, size.width), size.height),
                m,
                image_loader=self._load_image_url,
                image_types=self._image_types(),
                resolution=self.resolver_for_width(w).media.resolution,
                work=work,
                control_spans=spans,
                viewport=Size(w, m.snap_block(self.viewport_height)),
            )
            self._display_lists[cache_key] = dl
            self._control_spans[cache_key] = spans
        return dl

    def edit_control(
        self,
        element: Any,
        caret: int,
        scroll: tuple[float, float] = (0.0, 0.0),
        *,
        width: float | None = None,
        measurer: TextMeasurer | None = None,
        force_wrap: bool = False,
    ) -> tuple[Rect, tuple[float, float], Any, Rect | None] | None:
        """Show the current value of a text field without laying out again.

        Every cached layout and display list that holds the field is brought up
        to date. ``caret`` is an index into the value and ``scroll`` what the
        last call returned. For the layout named by ``width``, ``measurer``
        and ``force_wrap`` it returns the caret in page coordinates, the
        field's new scroll position, its box, and the rectangle of page
        coordinates to draw again (``None`` if that is not known, as under a
        transform), or ``None`` if that layout has no such field. Layout never
        changes: a field's size does not depend on its
        value. Styles that depend on the value, such as
        ``:placeholder-shown``, stay as they were until the page is rebuilt.
        """
        _, _, wanted = self._cache_key(width, measurer, force_wrap)
        result = None
        for key, root in self._layouts.items():
            m, w, wrap, _ = key
            if not hasattr(m, "measure_width"):
                continue
            boxes = self._control_boxes.get(id(root))
            if boxes is None:
                boxes = self._control_boxes[id(root)] = control_boxes(root)
            box = boxes.get(id(element))
            if box is None:
                continue
            resolver = self._caller_resolver or self._resolver_for_layout(
                w, self._legacy_bitmap_font_sizes or isinstance(m, CellMeasurer)
            )
            rect, new_scroll = edit_control(
                box, resolver, m, caret, scroll, force_wrap=wrap
            )
            damage: Rect | None = None
            if key[:3] == wanted:
                result = rect, new_scroll, box, damage
            display_key = key[:3]
            spans = self._control_spans.get(display_key, {})
            span = spans.get(id(box))
            commands = self._display_lists.get(display_key)
            if span is None or commands is None or not key[3]:
                continue
            start, end, decorations = span
            new = paint_control_lines(box, m, decorations)
            if key[:3] == wanted:
                before = commands[:start]
                if sum(type(c) is PushTransform for c in before) == sum(
                    type(c) is PopTransform for c in before
                ):
                    result = rect, new_scroll, box, box.border_box
            self._display_lists[display_key] = DisplayList(
                [*commands[:start], *new, *commands[end:]]
            )
            shift = len(new) - (end - start)
            for other, (a, b, d) in spans.items():
                if a >= end:
                    spans[other] = (a + shift, b + shift, d)
            spans[id(box)] = (start, start + len(new), decorations)
        return result

    def field_box(
        self,
        element: Any,
        *,
        width: float | None = None,
        measurer: TextMeasurer | None = None,
        force_wrap: bool = False,
    ) -> Any:
        """The box of a text field in a layout already made, or ``None``."""
        _, _, key = self._cache_key(width, measurer, force_wrap)
        for layout_key, root in self._layouts.items():
            if layout_key[:3] != key:
                continue
            boxes = self._control_boxes.get(id(root))
            if boxes is None:
                boxes = self._control_boxes[id(root)] = control_boxes(root)
            box = boxes.get(id(element))
            if box is not None:
                return box
        return None

    def field_index_at(
        self,
        element: Any,
        x: float,
        y: float,
        *,
        under: bool = False,
        width: float | None = None,
        measurer: TextMeasurer | None = None,
        force_wrap: bool = False,
    ) -> int | None:
        """The index in a text field's value nearest to the point ``(x, y)``,
        as it is shown (with ``under``, of the character there); ``None`` if
        the layout has no such field."""
        box = self.field_box(
            element, width=width, measurer=measurer, force_wrap=force_wrap
        )
        if box is None:
            return None
        m = self._cache_key(width, measurer, force_wrap)[1]
        return field_index_at(box, m, x, y, under)

    def field_rects(
        self,
        element: Any,
        start: int,
        end: int,
        *,
        width: float | None = None,
        measurer: TextMeasurer | None = None,
        force_wrap: bool = False,
    ) -> list[Rect]:
        """Where the characters ``start`` to ``end`` of a text field's value
        show, in page coordinates."""
        box = self.field_box(
            element, width=width, measurer=measurer, force_wrap=force_wrap
        )
        if box is None:
            return []
        m = self._cache_key(width, measurer, force_wrap)[1]
        return field_rects(box, m, start, end)

    def hit_index(
        self,
        width: float | None = None,
        *,
        measurer: TextMeasurer | None = None,
        force_wrap: bool = False,
        load_images: bool = True,
    ) -> HitIndex:
        """Where each box and text fragment of the layout at ``width`` is.

        Cached with the layout; building it paints the page once more. The
        arguments must be those of the layout that was drawn.
        """
        w, m, key = self._cache_key(width, measurer, force_wrap)
        cache_key = (*key, load_images)
        cached = self._hit_indexes.get(cache_key)
        if cached is not None:
            return cached
        root = self._layout_internal(
            width=w, measurer=m, force_wrap=force_wrap, load_images=load_images
        )
        with (
            _work(self._reporter, "paint", self.url) as work,
            _font_progress(m, self._reporter),
        ):
            size = _content_size(root, w, m, self.viewport_height)
            commands = paint_box_tree(
                root,
                Size(max(w, size.width), size.height),
                m,
                image_loader=self._load_image_url if load_images else None,
                image_types=self._image_types(),
                resolution=self.resolver_for_width(w).media.resolution,
                work=work,
                marks=True,
                viewport=Size(w, m.snap_block(self.viewport_height)),
            )
            index = self._hit_indexes[cache_key] = HitIndex(root, commands, m)
        return index

    def text_map(
        self,
        width: float | None = None,
        *,
        measurer: TextMeasurer | None = None,
        force_wrap: bool = False,
        load_images: bool = True,
    ) -> TextMap:
        """The text of the layout at ``width`` as something to select.

        The arguments are those of :meth:`hit_index`, which it is built on.
        """
        index = self.hit_index(
            width, measurer=measurer, force_wrap=force_wrap, load_images=load_images
        )
        found = self._text_maps.get(id(index))
        if found is None:
            w, m, _ = self._cache_key(width, measurer, force_wrap)
            resolver = self._caller_resolver or self._resolver_for_layout(
                w, self._legacy_bitmap_font_sizes or isinstance(m, CellMeasurer)
            )
            found = self._text_maps[id(index)] = TextMap(
                index, self.document, resolver.computed_style
            )
        return found

    def hit_test(
        self, x: float, y: float, *, width: float | None = None
    ) -> HitResult | None:
        """What is under the point ``(x, y)``, in page CSS pixels.

        See :mod:`fastenough.renderer.hit` for the rules.
        """
        return self.hit_index(width).hit_test(x, y)

    def hit_test_cell(
        self,
        column: int,
        row: int,
        *,
        columns: int = 80,
        ascii: bool = False,
        force_wrap: bool = False,
        load_images: bool = True,
    ) -> HitResult | None:
        """What is under a cell of a ``columns`` wide ``TextBackend`` grid.

        ``force_wrap`` and ``load_images`` are those of the backend that drew
        it: ``overflow="wrap"`` and ``images`` other than ``"alt"``.
        """
        measurer = CellMeasurer(ascii=ascii)
        index = self.hit_index(
            columns * measurer.cell_width,
            measurer=measurer,
            force_wrap=force_wrap,
            load_images=load_images,
        )
        return index.hit_test(
            (column + 0.5) * measurer.cell_width, (row + 0.5) * measurer.cell_height
        )

    def paint(
        self,
        target: RasterBackend,
        scroll_x: float = 0.0,
        scroll_y: float = 0.0,
        *,
        scale: float = 1.0,
        overlay: Sequence[DisplayCommand] = (),
        clip: Rect | None = None,
        cull: bool = False,
        view: tuple[float, float] | None = None,
    ) -> None:
        """Lay out at ``target.width`` and draw onto ``target`` at ``(scroll_x, scroll_y)``.

        ``scale`` is device pixels per CSS pixel: the page is laid out at
        ``target.width / scale`` and drawn that many times larger. ``overlay``
        is drawn after the page's own commands, in page coordinates (see
        :func:`~fastenough.renderer.hit.overlay_commands`). With ``clip``, a
        rectangle of page coordinates, only that part of ``target`` is drawn
        again over what it holds; ``cull`` first picks, once for each
        rectangle, the commands that can reach it, so that drawing it again
        and again (an animation) costs what is in it, not what is on the page.

        ``view`` is the scroll position of the viewport when ``target`` holds
        more of the page than that: what stays in the view is placed for it.
        """
        if scale <= 0.0:
            raise ValueError(f"scale must be positive, got {scale!r}")
        width = target.width / scale
        dl = self.display_list(width=width)
        moves = self._moves(dl)
        with _work(self._reporter, "paint", self.url) as work:
            tick = None if work is None else work.tick
            # What stays in the view is placed for the scroll position drawn,
            # which is a whole device pixel.
            scroll = (0.0, 0.0)
            if moves:
                at_x, at_y = (scroll_x, scroll_y) if view is None else view
                scroll = round(at_x * scale) / scale, round(at_y * scale) / scale
            if cull and clip is not None:
                dl = self._culled(dl, clip, width, tick, scroll)
            offset = (scroll_x, scroll_y)
            if scale != 1.0:
                # Drawn in device pixels, from a whole one.
                offset = (round(scroll_x * scale), round(scroll_y * scale))
                commands = self._scaled(dl, scale, keep=not (cull and clip), tick=tick)
                if moves:
                    commands = resolve(commands, *scroll, scale, tick)
                dl = DisplayList([*commands, *scale_commands(overlay, scale)])
                if clip is not None:
                    clip = Rect(
                        (clip.x - scroll_x) * scale + offset[0],
                        (clip.y - scroll_y) * scale + offset[1],
                        clip.width * scale,
                        clip.height * scale,
                    )
            elif moves or overlay:
                commands = resolve(dl, *scroll, tick=tick) if moves else dl
                dl = DisplayList([*commands, *overlay])
            if clip is not None:
                white = (255, 255, 255, 255)
                dl = DisplayList(
                    [PushClip(clip), FillRect(clip, white), *dl, PopClip()]
                )
            own_backend = getattr(type(target), "draw", None) is _raster_draw()
            previous_fonts = None
            measurer = self._effective_measurer(width, self.measurer)
            if own_backend and isinstance(measurer, MatchingMeasurer):
                previous_fonts = target._explicit_fonts
                target._explicit_fonts = {
                    **measurer.font_mapping,
                    **(previous_fonts or {}),
                }
            try:
                # Only our own ``draw`` can report steps.
                if work is not None and own_backend:
                    target._draw(dl, offset, work)
                else:
                    target.draw(dl, offset=offset)
            finally:
                if own_backend and isinstance(measurer, MatchingMeasurer):
                    target._explicit_fonts = previous_fonts
