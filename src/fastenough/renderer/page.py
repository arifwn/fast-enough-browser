"""``Page``: one document prepared for layout and rendering."""

from __future__ import annotations

from typing import Any

from fastenough import css
from fastenough.css.media import MediaContext
from fastenough.utils.url import document_base_url

from .boxes import BlockBox, build_box_tree
from .fonts.metrics import CellMeasurer, TextMeasurer
from .layout.block import layout_block_tree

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
        "_layouts",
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
    ) -> None:
        self.document = document
        self.viewport_width = float(viewport_width)
        self.url = url
        self.measurer: TextMeasurer = (
            measurer if measurer is not None else CellMeasurer()
        )
        self._caller_resolver = resolver
        self._author_sheets: list[css.StyleSheet] | None = (
            None
            if resolver is not None
            else css.document_stylesheets(document, url=url)
        )
        self.base_url: str | None = document_base_url(url, _find_base_href(document))
        self._resolvers: dict[float, css.StyleResolver] = {}
        self._layouts: dict[tuple[Any, float, bool], BlockBox] = {}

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
        w = self.viewport_width if width is None else float(width)
        m = self.measurer if measurer is None else measurer
        try:
            hash(m)
            m_key: Any = m
        except TypeError:
            m_key = id(m)
        cache_key = (m_key, w, force_wrap)
        cached = self._layouts.get(cache_key)
        if cached is not None:
            return cached

        resolver = self.resolver_for_width(w)
        root = build_box_tree(self.document, resolver)
        layout_block_tree(root, w, m, force_wrap=force_wrap)
        self._layouts[cache_key] = root
        return root
