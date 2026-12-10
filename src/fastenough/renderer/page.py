"""``Page``: one document prepared for layout and rendering."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote_to_bytes

from fastenough import css
from fastenough.css.media import MediaContext
from fastenough.utils.url import document_base_url, resolve_url

from .boxes import BlockBox, Box, InlineBox, ReplacedBox, build_box_tree
from .display_list import DisplayList
from .fonts.bitmap import BitmapFontMeasurer
from .fonts.metrics import TextMeasurer
from .geometry import Size
from .images import Image, ImageDecodeError, decode_png
from .layout.block import layout_block_tree
from .paint import paint_box_tree

if TYPE_CHECKING:
    from .backends.raster import RasterBackend

__all__ = ["Page"]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"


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


def _decode_data_url(url: str) -> Image | None:
    """Decode a ``data:`` URL containing an ``image/png`` payload (RFC 2397)."""
    rest = url[5:]
    comma = rest.find(",")
    if comma < 0:
        return None
    meta = rest[:comma]
    payload = rest[comma + 1 :]
    parts = [p.strip() for p in meta.split(";") if p.strip()]
    is_base64 = False
    if parts and parts[-1].lower() == "base64":
        is_base64 = True
        parts.pop()
    mediatype = parts[0].lower() if parts else "text/plain"
    if mediatype != "image/png":
        return None
    try:
        if is_base64:
            raw = base64.b64decode(payload.strip(), validate=False)
        else:
            raw = unquote_to_bytes(payload)
        return decode_png(raw)
    except (ValueError, binascii.Error, ImageDecodeError):
        return None


class Page:
    """A parsed document paired with stylesheets, resolvers, and cached layouts.

    ``Page`` collects ``css.document_stylesheets(document, url=url)`` once
    and caches one ``css.StyleResolver`` per layout width using
    ``fastenough.css.media.MediaContext(width=width, height=720)``. If a
    caller supplies ``resolver``, that resolver is used as is for every width.
    """

    __slots__ = (
        "_author_sheets",
        "_caller_resolver",
        "_display_lists",
        "_image_cache",
        "_layouts",
        "_loader",
        "_resolvers",
        "base_url",
        "document",
        "measurer",
        "url",
        "viewport_width",
    )

    def __init__(
        self,
        document: Any,
        viewport_width: float = 1024.0,
        url: str | None = None,
        measurer: TextMeasurer | None = None,
        resolver: css.StyleResolver | None = None,
        loader: Callable[[str], bytes | str | tuple[bytes, str] | None] | None = None,
    ) -> None:
        self.document = document
        self.viewport_width = float(viewport_width)
        self.url = url
        self.measurer: TextMeasurer = (
            measurer if measurer is not None else BitmapFontMeasurer()
        )
        self._caller_resolver = resolver
        self._loader = loader
        self._author_sheets: list[css.StyleSheet] | None = (
            None
            if resolver is not None
            else css.document_stylesheets(document, url=url, loader=loader)
        )
        self.base_url: str | None = document_base_url(url, _find_base_href(document))
        self._resolvers: dict[float, css.StyleResolver] = {}
        self._layouts: dict[tuple[Any, float, bool, bool], BlockBox] = {}
        self._display_lists: dict[tuple[Any, float, bool], DisplayList] = {}
        self._image_cache: dict[str, Image | None] = {}

    def _load_image_url(self, src: str, base: str | None = None) -> Image | None:
        cleaned = src.strip(" \t\n\f\r")
        if not cleaned:
            return None
        resolved = resolve_url(base or self.base_url, cleaned)
        if resolved in self._image_cache:
            return self._image_cache[resolved]

        img: Image | None = None
        if resolved[:5].lower() == "data:":
            img = _decode_data_url(resolved)
        elif self._loader is not None:
            try:
                loaded = self._loader(resolved)
            except Exception:  # noqa: BLE001 - caller loader may raise any exception
                loaded = None
            raw_bytes: bytes | None = None
            if isinstance(loaded, tuple) and len(loaded) >= 1:
                first = loaded[0]
                if isinstance(first, (bytes, bytearray)):
                    raw_bytes = bytes(first)
            elif isinstance(loaded, (bytes, bytearray)):
                raw_bytes = bytes(loaded)
            if raw_bytes is not None:
                try:
                    img = decode_png(raw_bytes)
                except ImageDecodeError:
                    img = None

        self._image_cache[resolved] = img
        return img

    def _load_image(self, src: str) -> Image | None:
        return self._load_image_url(src, None)

    def resolver_for_width(self, width: float) -> css.StyleResolver:
        """Return the ``css.StyleResolver`` for ``width``."""
        if self._caller_resolver is not None:
            return self._caller_resolver
        w = float(width)
        resolver = self._resolvers.get(w)
        if resolver is None:
            resolver = css.StyleResolver(
                user_agent=css.default_stylesheet(),
                author=self._author_sheets,
                media=MediaContext(width=w, height=720.0),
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

        resolver = self.resolver_for_width(w)
        root = build_box_tree(
            self.document,
            resolver,
            image_loader=self._load_image if load_images else None,
        )
        layout_block_tree(root, w, m, force_wrap=force_wrap)
        self._layouts[cache_key] = root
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
        root = self.layout(width=width, measurer=measurer, force_wrap=force_wrap)
        max_x = root.border_box.right
        max_y = root.border_box.bottom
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
        size = self.content_size(width=w, measurer=m, force_wrap=force_wrap)
        dl = paint_box_tree(
            root,
            Size(max(w, size.width), size.height),
            m,
            image_loader=self._load_image_url,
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
        target.draw(dl, offset=(scroll_x, scroll_y))
