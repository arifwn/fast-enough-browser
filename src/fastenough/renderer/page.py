"""``Page``: one document prepared for layout and rendering."""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote_to_bytes

from fastenough import css
from fastenough.css.media import MediaContext
from fastenough.utils.progress import ProgressEvent, _Reporter, _reporter, _Work
from fastenough.utils.resource import Resource, mime_essence
from fastenough.utils.url import document_base_url, resolve_url

from ._svg import svg_natural_size
from ._terminal_safe import safe_text
from .boxes import BlockBox, Box, InlineBox, ReplacedBox, build_box_tree
from .display_list import DisplayList
from .fonts.bitmap import BitmapFontMeasurer
from .fonts.metrics import CellMeasurer, TextMeasurer
from .geometry import NaturalSize, Size
from .images import (
    Image,
    ImageDecoder,
    ImageLoadError,
    UnsupportedImageError,
    decode_image,
)
from .images.decoder import BUILTIN_MIME_TYPES
from .layout.block import layout_block_tree
from .paint import paint_box_tree

if TYPE_CHECKING:
    from .backends.raster import RasterBackend

__all__ = ["Page"]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
# A ``data:`` URL can be megabytes long.
_LOGGED_URL_LENGTH = 200
_LOG = logging.getLogger("fastenough.renderer")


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


def _forgiving_base64(data: bytes) -> bytes:
    """The Infra Standard's forgiving-base64 decode: padding is optional."""
    data = data.translate(None, b" \t\n\f\r")
    if len(data) % 4 == 0:
        if data.endswith(b"=="):
            data = data[:-2]
        elif data.endswith(b"="):
            data = data[:-1]
    if b"=" in data:
        raise ValueError("misplaced base64 padding")
    return base64.b64decode(data + b"=" * (-len(data) % 4), validate=True)


def _parse_data_url(url: str) -> tuple[bytes, str | None]:
    """Return the payload and media type of a ``data:`` URL.

    As in the Fetch Standard, a fragment is not part of the payload, and the
    payload is percent-decoded before it is base64-decoded.
    """
    meta, comma, payload = url[5:].partition("#")[0].partition(",")
    if not comma:
        raise ImageLoadError("malformed data: URL: no comma")
    parts = [p.strip() for p in meta.split(";") if p.strip()]
    is_base64 = False
    if parts and parts[-1].lower() == "base64":
        is_base64 = True
        parts.pop()
    mime_type = mime_essence(parts[0]) if parts and "/" in parts[0] else None
    try:
        raw = unquote_to_bytes(payload)
        if is_base64:
            raw = _forgiving_base64(raw)
    except ValueError as error:
        raise ImageLoadError(f"malformed data: URL: {error}") from error
    return raw, mime_type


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


def _raster_draw() -> Callable[..., None]:
    from .backends.raster import RasterBackend

    return RasterBackend.draw


class Page:
    """A parsed document paired with stylesheets, resolvers, and cached layouts.

    ``Page`` collects ``css.document_stylesheets(document, url=url)`` once
    and caches one ``css.StyleResolver`` per layout width using
    ``fastenough.css.media.MediaContext(width=width, height=viewport_height)``.
    If a caller supplies ``resolver``, that resolver is used as is for every width.

    ``image_decoders`` are preferred over the built-in ones for the formats
    they handle (:func:`~fastenough.renderer.images.decode_image`). An image
    that fails to load or decode renders as its ``alt`` text and is listed in
    :attr:`image_errors`.

    An ``<img>`` shows the one image its ``src``, ``srcset``, ``sizes`` and
    ``<picture>`` choose for the resolver's viewport and resolution; no other
    candidate is tried when it fails. An SVG image that no decoder handles is
    listed as unsupported too, but its box takes its natural size.

    ``progress`` is told what the page is doing
    (:mod:`fastenough.utils.progress`): ``fetch`` and ``parse-stylesheet``
    while it is built, then ``style``, ``layout``, ``paint``, ``fetch`` and
    ``decode-image`` as its methods need them. Cached results send nothing.
    After a callback raised :class:`~fastenough.utils.progress.ProgressCancelled`,
    the same method can be called again.
    """

    __slots__ = (
        "_author_sheets",
        "_caller_resolver",
        "_container_sizes",
        "_display_lists",
        "_image_cache",
        "_image_decoders",
        "_image_errors",
        "_layout_size_key",
        "_layouts",
        "_loader",
        "_reporter",
        "_resolvers",
        "_svg_sizes",
        "base_url",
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
        image_decoders: Sequence[ImageDecoder] = (),
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> None:
        self.document = document
        self.viewport_width = float(viewport_width)
        self.viewport_height = float(viewport_height)
        self.url = url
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
        self._resolvers: dict[float, css.StyleResolver] = {}
        self._container_sizes: dict[float, dict[Any, tuple[float, float]]] = {}
        self._layout_size_key: dict[float, Any] = {}
        self._layouts: dict[tuple[Any, float, bool, bool], BlockBox] = {}
        self._display_lists: dict[tuple[Any, float, bool], DisplayList] = {}
        self._image_cache: dict[str, Image | None] = {}
        self._image_decoders = tuple(image_decoders)
        self._image_errors: dict[str, Exception] = {}
        # The natural sizes of SVG images that no decoder draws.
        self._svg_sizes: dict[str, NaturalSize] = {}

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
        return BUILTIN_MIME_TYPES.union(
            mime.lower()
            for decoder in self._image_decoders
            for mime in decoder.mime_types
        )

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

    def _load_image_url(self, src: str, base: str | None = None) -> Image | None:
        resolved = self._resolve_image_url(src, base)
        if resolved is None:
            return None
        if resolved in self._image_cache:
            return self._image_cache[resolved]

        return self._fetch_image(resolved)

    def _fetch_image(self, resolved: str) -> Image | None:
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
                except Exception as error:  # noqa: BLE001 - a broken image is data
                    failure = error
                if failure is not None:
                    self._finish_image(resolved, None, failure, work)
                    return None

        with _work(reporter, "decode-image", resolved) as work:
            image: Image | None = None
            size: NaturalSize | None = None
            failure = None
            try:
                if raw is None:
                    raw, mime_type = _parse_data_url(resolved)
                # SVG is recognized by content, as decoders recognize theirs,
                # so that a wrong type cannot hand it to another decoder.
                size = svg_natural_size(raw)
                if size is not None:
                    mime_type = "image/svg+xml"
                image = decode_image(
                    raw,
                    decoders=self._image_decoders,
                    mime_type=mime_type,
                    max_frames=1,
                    progress=None if work is None else work.step,
                ).image
            except Exception as error:  # noqa: BLE001 - a broken image is data
                if reporter is not None:
                    reporter.check(error)
                failure = error
            # A decoder that takes the file and fails leaves it broken.
            if not isinstance(failure, UnsupportedImageError):
                size = None
            self._finish_image(resolved, image, failure, work, size)
            return image

    def _finish_image(
        self,
        url: str,
        image: Image | None,
        failure: Exception | None,
        work: _Work | None,
        size: NaturalSize | None = None,
    ) -> None:
        """Keep the outcome of an image, then end the work that produced it."""
        if size is not None:
            self._svg_sizes[url] = size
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
    ) -> Image | NaturalSize | None:
        """The image of an ``<img>`` or CSS ``url()``, or the size of an SVG."""
        image = self._load_image_url(src, base)
        if image is not None or not self._svg_sizes:
            return image
        resolved = self._resolve_image_url(src, base)
        return None if resolved is None else self._svg_sizes.get(resolved)

    def resolver_for_width(self, width: float) -> css.StyleResolver:
        """Return the ``css.StyleResolver`` for ``width``."""
        if self._caller_resolver is not None:
            return self._caller_resolver
        w = float(width)
        resolver = self._resolvers.get(w)
        if resolver is None:
            sizes: dict[Any, tuple[float, float]] = {}
            self._container_sizes[w] = sizes
            resolver = css.StyleResolver(
                user_agent=css.default_stylesheet(),
                author=self._author_sheets,
                media=MediaContext(width=w, height=self.viewport_height),
                document_mode=getattr(self.document, "mode", "no-quirks"),
                container_sizes=sizes.get,
            )
            self._resolvers[w] = resolver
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
            prev_key = self._layout_size_key.get(w)
            if (
                prev_key is not None
                and prev_key != cache_key
                and self._container_sizes.get(w)
            ):
                self._resolvers.pop(w, None)
                self._container_sizes.pop(w, None)
            self._layout_size_key[w] = cache_key
            resolver = self.resolver_for_width(w)
            sizes: dict[Any, tuple[float, float]] | None = self._container_sizes[w]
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
            with _work(reporter, "layout", self.url) as work:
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
                self._resolvers.pop(w, None)
                self._container_sizes.pop(w, None)
                self._layout_size_key.pop(w, None)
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
        root = self.layout(width=w, measurer=m, force_wrap=force_wrap)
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
                            if (
                                isinstance(frag.box, BlockBox)
                                and frag.box.is_inline_block
                            ):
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

        vh = m.snap_block(self.viewport_height)
        pstack: list[
            tuple[Box, float | None, float | None, float | None, float | None]
        ] = [(root, None, None, None, None)]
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
                max_y = max(
                    max_y, min(bb.bottom, cy1) if cy1 is not None else bb.bottom
                )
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
                                    min(rbb.right, ncx1)
                                    if ncx1 is not None
                                    else rbb.right,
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
        with _work(self._reporter, "paint", self.url) as work:
            size = self.content_size(width=w, measurer=m, force_wrap=force_wrap)
            dl = paint_box_tree(
                root,
                Size(max(w, size.width), size.height),
                m,
                image_loader=self._load_image_url,
                image_types=self._image_types(),
                resolution=self.resolver_for_width(w).media.resolution,
                work=work,
            )
            self._display_lists[cache_key] = dl
        return dl

    def paint(
        self,
        target: RasterBackend,
        scroll_x: float = 0.0,
        scroll_y: float = 0.0,
    ) -> None:
        """Lay out at ``target.width`` and draw onto ``target`` at ``(scroll_x, scroll_y)``."""
        dl = self.display_list(width=float(target.width))
        offset = (scroll_x, scroll_y)
        with _work(self._reporter, "paint", self.url) as work:
            # Only our own ``draw`` can report steps.
            if (
                work is not None
                and getattr(type(target), "draw", None) is _raster_draw()
            ):
                target._draw(dl, offset, work)
            else:
                target.draw(dl, offset=offset)
