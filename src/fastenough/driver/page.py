"""One document in the engine: parse it, show it, and take input.

A :class:`PageSession` is made from a response. It produces frames as plain
data, takes input as plain data and returns plain dictionaries: nothing that
could not be sent between processes (ADR 0043). It never navigates by itself:
following a link, submitting a form and ``<meta http-equiv=refresh>`` come back
as a *navigation request*::

    {"method": "GET", "url": str, "body": bytes | None,
     "content_type": str | None, "referrer": str, "target": str | None}

with ``"download": str`` too for a link with the ``download`` attribute. A
reaction's ``hover_download`` and its focus's ``download`` say the same of a
link pointed at or focused, for a front end that opens links itself.

Coordinates are CSS pixels of the page (``cells=True`` takes columns and rows of
the text grid). Every input method returns a *reaction*, see
:meth:`PageSession._reaction`.
"""

from __future__ import annotations

import base64
import math
import random
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any
from urllib.parse import unquote, urldefrag, urlsplit

from fastenough import dom
from fastenough.css.media import MediaContext
from fastenough.dom import forms
from fastenough.renderer import (
    BUILTIN_DECODERS,
    AnimatedImage,
    Animations,
    CellMeasurer,
    FontMatcher,
    FontSource,
    Page,
    RasterBackend,
    Rect,
    TextBackend,
    TextMap,
    image_urls,
    overlay_commands,
)
from fastenough.renderer.backends.text import (
    edit_grid_control,
    refresh_animated_cells,
)
from fastenough.utils.frames import move_pixels, resized_pixels
from fastenough.utils.microsyntax import parse_non_negative_integer
from fastenough.utils.progress import ProgressCancelled, ProgressEvent
from fastenough.utils.resource import ResourcePending, mime_charset, mime_essence
from fastenough.utils.url import document_base_url, resolve_url
from fastenough.utils.words import next_boundary, previous_boundary, word_at

from ._describe import describe
from ._selection import CHARACTER, PARAGRAPH, WORD, Selection

__all__ = ["PageSession"]

_HTML = "http://www.w3.org/1999/xhtml"
_ASCII_WHITESPACE = " \t\n\f\r"
_TEXT_INPUTS = frozenset(
    [
        "text",
        "search",
        "url",
        "tel",
        "email",
        "password",
        "number",
        "date",
        "month",
        "week",
        "time",
        "datetime-local",
    ]
)
# The types ``maxlength`` applies to.
_MAX_DOWNLOAD_NAME = 255
_MAX_TARGET = 256
# The longest URL ``context_at`` sends; ``context_url`` gives a longer one.
_MAX_CONTEXT_URL = 64 * 1024
# The longest link text or ``alt`` it sends.
_MAX_CONTEXT_TEXT = 4096
_LIMITED = frozenset(["text", "search", "url", "tel", "email", "password"])
_BUTTONS = frozenset({"submit", "reset", "button", "image"})
# A press on one of these leaves the page's selection alone.
_CONTROLS = frozenset({"button", "input", "select", "textarea"})
_ACTIVATABLE = frozenset(
    {"a", "area", "button", "input", "label", "select", "summary", "textarea"}
)
# A frame with more painted rectangles is sent whole.
_MAX_RECTS = 64
#: A rectangle and how far scrolling has moved it.
_Shifted = tuple[Rect, tuple[float, float]]
_MAX_PIXELS = 100_000_000
# The longest text ``selected_text`` gives (the sandbox's limit on a string).
_MAX_SELECTED = 4 * 1024 * 1024
# How far the pointer goes, in CSS pixels, before a press on a link is a drag.
_DRAG_THRESHOLD = 4.0
_REFRESH = re.compile(
    r"[\t\n\f\r ]*(?P<delay>[0-9]+(?:\.[0-9.]*)?|\.[0-9.]+)"
    r"(?:(?=[\t\n\f\r ;,])[\t\n\f\r ]*[;,]?[\t\n\f\r ]*(?P<rest>.*))?",
    re.DOTALL,
)


def _is_html(element: Any, name: str) -> bool:
    return (
        getattr(element, "local_name", None) == name and element.namespace_uri == _HTML
    )


def _elements(root: Any) -> Iterator[Any]:
    stack = list(reversed(root.children))
    while stack:
        element = stack.pop()
        yield element
        stack.extend(reversed(element.children))


def _find_html(document: Any, name: str, attribute: str | None = None) -> Any:
    for element in _elements(document):
        if _is_html(element, name) and (
            attribute is None or element.has_attribute(attribute)
        ):
            return element
    return None


def _text_field(element: Any) -> bool:
    if element is None:
        return False
    if _is_html(element, "textarea"):
        return True
    return _is_html(element, "input") and forms.control_type(element) in _TEXT_INPUTS


def _clean(text: str) -> str:
    """``text`` without lone surrogates, which cannot be sent."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _check_scheme(scheme: str) -> str:
    if scheme not in ("light", "dark"):
        raise ValueError(f'color_scheme must be "light" or "dark", got {scheme!r}')
    return scheme


class PageSession:
    """A response, parsed and ready to be shown and used.

    ``headers`` are ``(name, value)`` pairs and ``body`` bytes or an iterable of
    chunks. ``loader`` fetches subresources (what ``renderer.Page(loader=)``
    takes) and is asked at most once per URL. HTML is parsed with scripting
    off, so ``<noscript>`` content shows; other text is shown as plain text and
    images as a page with one image. ``fonts`` turns on matched fonts.
    ``width`` and ``height`` are the viewport in CSS pixels until a frame sets
    another. ``color_scheme`` is the user's preference, ``"light"`` or
    ``"dark"`` (``renderer.Page(color_scheme=)``).
    """

    def __init__(
        self,
        url: str,
        status: int = 200,
        headers: Sequence[tuple[str, str]] = (),
        body: bytes | Iterable[bytes] = b"",
        *,
        loader: Callable[[str], Any] | None = None,
        width: float = 1024.0,
        height: float = 720.0,
        fonts: FontMatcher | FontSource | None = None,
        progress: Callable[[ProgressEvent], object] | None = None,
        color_scheme: str = "light",
    ) -> None:
        self._color_scheme = _check_scheme(color_scheme)
        self.url = url
        self.status = status
        self.headers = [(str(name), str(value)) for name, value in headers]
        self._loader = loader
        self._fonts = fonts
        self._progress = progress
        self._loaded: dict[str, Any] = {}
        # What the loader said has not arrived, not to be asked for again.
        self._pending: set[str] = set()
        # Where the last restore or fragment meant to scroll, and where that
        # got to on the page as it was then (ADR 0046).
        self._anchor: tuple[Any, str | None, tuple[float, float]] | None = None
        content_type = next(
            (v for k, v in self.headers if k.lower() == "content-type"), None
        )
        self.content_type = mime_essence(content_type)
        chunks = (body,) if isinstance(body, (bytes, bytearray)) else body
        self.document = self._parse(chunks, content_type, progress)
        base = _find_html(self.document, "base", "href")
        self.base_url = document_base_url(
            url, None if base is None else base.get_attribute("href")
        )
        # The view: "pixels" or "cells", its size in CSS pixels and, for
        # cells, the options of the text backend.
        self._mode = "pixels"
        self._width = float(width)
        self._height = float(height)
        #: What the scroll bars take beside them, the width a bar was asked to
        #: have, and the layout they were last fitted to.
        self._bars = 0.0, 0.0
        self._bar_width = 0.0
        self._fitted: tuple[Any, ...] | None = None
        self._cell_options = (80, False, "halfblocks", "grow")
        #: Whether the last cell frame was of the whole page.
        self._whole = False
        self._scroll_x = 0.0
        self._scroll_y = 0.0
        self._page: Page | None = None
        self._grid: Any = None
        self._focus: Any = None
        self._focus_shown = True
        self._pressed: Any = None
        # The selection in the page, and the press that is dragging it:
        # ``(x, y, column or row, count, moved)`` while a button is held.
        self._selection = Selection()
        self._drag: list[Any] | None = None
        self._carets: dict[int, int] = {}
        # The other end of a field's selection; the caret is the end that moves.
        self._anchors: dict[int, int] = {}
        # A drag in the focused field: ``(unit, start, end)`` of where it began.
        self._field_drag: tuple[int, int, int] | None = None
        self._drag_from: tuple[float, float] = (0.0, 0.0)
        # Text fields: how far their content is scrolled, those whose text in
        # the layout is older than their value, and the caret of the focused
        # one (page coordinates, its box).
        self._field_scroll: dict[int, tuple[float, float]] = {}
        self._stale: dict[int, Any] = {}
        self._caret: tuple[Rect, Any] | None = None
        self._follow_caret = False
        # The layout and view the caret was found in.
        self._caret_view: tuple[Any, ...] = ()
        self._size: tuple[Any, tuple[float, float]] | None = None
        # The last pixel frame, to draw only what changed onto it.
        self._drawn: tuple[Any, Any] | None = None
        # Its number: a caller that holds the pixels of this one can be sent
        # only what changed since.
        # Another page's numbers are unlikely to be taken for this one's.
        self._frame_id = random.randrange(2**48)
        # The animated images: their frames outlive a rebuild of the page.
        self._animations = Animations()
        # What the last frames showed of them: the pixels drawn (image to
        # frame), and in cells the grid, the rows and columns of the view and
        # the pictures sent with it, each with its frame.
        self._painted: dict[Any, int] = {}
        # The grid shown, its rows and columns, and the grid it was made from.
        self._cell_view: tuple[Any, int, int, int, Any] | None = None
        self._sent: list[tuple[Any, int]] = []
        self._damage: list[Rect] | None = []
        self._query = ""
        self._matches: list[Any] | None = None
        # The matches and the selectable text placed for a scroll position.
        self._placed: tuple[Any, Any, list[Any]] | None = None
        self._text_view: tuple[Any, Any, TextMap] | None = None
        self._current = -1
        # The full URLs under the point ``context_at`` was last asked about.
        self._context: dict[str, str] = {}
        self._fragment: str | None = urldefrag(url).fragment if "#" in url else None
        self._restore: tuple[float, float] | None = None
        self._left: dict[str, float] | None = None

    # Loading

    def _parse(
        self,
        chunks: Iterable[bytes],
        content_type: str | None,
        progress: Callable[[ProgressEvent], object] | None,
    ) -> Any:
        essence = mime_essence(content_type)
        if essence in (None, "text/html", "application/xhtml+xml"):
            charset = mime_charset(content_type)
            parser = dom.Parser(
                url=self.url,
                transport_encoding=charset,
                progress=progress,
            )
            for chunk in chunks:
                parser.feed_bytes(chunk)
            parser.close()
            return parser.document
        data = b"".join(chunks)
        name = unquote(urldefrag(self.url).url.partition("?")[0].rsplit("/", 1)[-1])
        if essence.startswith("image/"):
            document = dom.parse(
                "<!DOCTYPE html><html><head><title></title></head>"
                '<body style="margin:0"><img alt="" style="display:block"></body></html>'
            )
            image = _find_html(document, "img")
            source = self.url
            if len(source) > 2048 or not source.startswith(
                ("http:", "https:", "file:")
            ):
                source = f"data:{essence};base64,{base64.b64encode(data).decode()}"
            else:
                self._loaded[source] = (data, essence)
            image.set_attribute("src", source)
        else:
            document = dom.parse("<!DOCTYPE html><title></title><pre></pre>")
            charset = mime_charset(content_type)
            parser = dom.parse_bytes(
                b"<plaintext>" + data,
                transport_encoding=charset,
                default_encoding="utf-8",
            )
            holder = _find_html(parser, "plaintext")
            _find_html(document, "pre").append(
                document.create_text_node(holder.text_content if holder else "")
            )
        _find_html(document, "title").append(document.create_text_node(name))
        return document

    def _load(self, url: str) -> Any:
        """The loader, remembered: a rebuild must not fetch again."""
        if url in self._loaded:
            result = self._loaded[url]
            if isinstance(result, Exception):
                raise result
            return result
        if url in self._pending:
            raise ResourcePending(url)
        if self._loader is None:
            return None
        try:
            result = self._loader(url)
        except ResourcePending:
            self._pending.add(url)
            raise
        except ProgressCancelled:
            raise
        except Exception as error:
            self._loaded[url] = error
            raise
        self._loaded[url] = result
        return result

    # Resources that arrive later

    def blocking_resources(self) -> list[str]:
        """The style sheets the first paint waits for that have not arrived:
        linked sheets whose ``media`` applies, and what they and ``<style>``
        elements ``@import``. Asking builds the page's style sheets, which
        asks the loader for them.
        """
        return self._ensure_page().pending_sheets(matching=True)

    def resources_arrived(self, urls: Sequence[str]) -> dict[str, Any]:
        """Take what the loader said had not arrived, now that it has, or has
        failed. ``urls`` are those the loader was asked for.

        ``changed`` says that a new frame may differ. Scroll position, focus,
        typed text and find stay; a position that history or the URL's fragment
        asked for is tried again, until something else scrolls.
        """
        waiting = self._pending.intersection(urls)
        self._pending -= waiting
        page = self._page
        if not waiting or page is None:
            # A page that is not built yet asks the loader when it is.
            return {"changed": bool(waiting)}
        try:
            with self._unfocused():
                changed = page.resources_arrived(waiting)
        except BaseException:
            self._forget_drawing()
            raise
        if changed:
            self._forget_drawing()
            anchor = self._anchor
            if anchor is not None and anchor[2] == (self._scroll_x, self._scroll_y):
                self._restore, self._fragment = anchor[0], anchor[1]
            self._anchor = None
        return {"changed": changed}

    def _forget_drawing(self) -> None:
        """The layout or the pixels changed under what was made from them."""
        self._grid = None
        self._matches = None
        self._drawn = None
        self._size = None
        self._damage = None
        self._cell_view = None
        # The caret is looked for again, and the focused field laid out.
        self._caret_view = ()

    # The layout

    def _ensure_page(self) -> Page:
        page = self._page
        if page is None:
            with self._unfocused():
                page = Page(
                    self.document,
                    viewport_width=self._width,
                    viewport_height=self._height,
                    url=self.url,
                    loader=self._load,
                    fonts=self._fonts,
                    progress=self._progress,
                    color_scheme=self._color_scheme,
                    animations=self._animations,
                )
                if self._bars != (0.0, 0.0):
                    page.set_viewport(self._width, self._height, scrollbars=self._bars)
            self._page = page
            self._grid = None
            self._matches = None
        return page

    @contextmanager
    def _unfocused(self) -> Iterator[None]:
        """Style the page without ``:focus``: focus is drawn as an overlay, and
        author styles for it are not applied yet (ADR 0043)."""
        if self._focus is None:
            yield
            return
        dom.set_focused_element(self.document, None)
        try:
            yield
        finally:
            dom.set_focused_element(
                self.document, self._focus, visible=self._focus_shown
            )

    def _dirty(self) -> None:
        """Something changed what the page looks like: rebuild it when asked."""
        self._page = None
        self._grid = None
        self._matches = None
        self._stale.clear()
        self._drawn = None
        self._size = None
        # The same page may be laid out again: find the caret anew.
        self._caret_view = ()

    def _edited(self, element: Any) -> None:
        """The value or the caret of a text field changed: no new layout."""
        self._stale[id(element)] = element
        self._follow_caret = True

    def _update_fields(self) -> None:
        """Bring the text of edited fields into the layout of the view, and
        find the caret."""
        focus = self._focus
        page = self._ensure_page()
        view_now = (page, self._mode, self._cell_options, self._width, focus)
        if view_now != self._caret_view:
            self._caret_view = view_now
            self._caret = None
            if _text_field(focus):
                self._stale[id(focus)] = focus
        if not self._stale:
            return
        with self._unfocused():
            if self._mode == "cells":
                columns, ascii, _, overflow = self._cell_options
                grid = self._render_grid()
                measurer = CellMeasurer(ascii=ascii)
                view = {
                    "width": columns * measurer.cell_width,
                    "measurer": measurer,
                    "force_wrap": overflow == "wrap",
                }
            else:
                page.display_list(self._width)
                grid = None
                view = {"width": self._width}
            for key, element in self._stale.items():
                # A field that is not focused shows its beginning.
                caret = self._editing(element)[1] if element is focus else 0
                done = page.edit_control(
                    element, caret, self._field_scroll.get(key, (0.0, 0.0)), **view
                )
                if done is None:
                    continue
                rect, scroll, box, damage = done
                self._field_scroll[key] = scroll
                if element is focus:
                    self._caret = rect, box, element
                if grid is not None:
                    edit_grid_control(grid, box, view["measurer"])
                elif damage is None:
                    self._damage = None
                elif self._damage is not None:
                    dx, dy = self._shift_of(element)
                    self._damage.append(
                        Rect(damage.x + dx, damage.y + dy, damage.width, damage.height)
                    )
        # Only the focused field has to be done again for the next frame.
        self._stale.clear()
        if self._follow_caret:
            self._follow_caret = False
            caret = self._caret
            if caret is not None and not self._base_index().is_fixed(caret[2]):
                self._reveal(caret[0])

    def _bars_for(self, scrollbar: float) -> tuple[float, float]:
        """The scroll bars to lay the next frame out with, until it is seen
        what it needs. A new page is taken to be long, so that a long page is
        laid out once."""
        if not scrollbar:
            return 0.0, 0.0
        if self._bar_width != scrollbar:
            return scrollbar, 0.0
        return self._bars

    def _set_bars(
        self,
        outer: tuple[float, float],
        scrollbar: float,
        bars: tuple[float, float],
    ) -> None:
        self._bar_width = scrollbar
        self._set_view("pixels", outer[0] - bars[0], outer[1] - bars[1], bars)

    def _fit_bars(self, outer: tuple[float, float], scrollbar: float) -> None:
        """Give the view the scroll bars its page needs, as Chrome does: a bar
        that is added because the page overflows without it stays, even if the
        page fits beside it, so this does not go round in circles."""
        with self._unfocused():
            tree = self._ensure_page().layout(self._width)
        if self._fitted == (outer, scrollbar, tree):
            return
        width, height = outer
        bw, bh = self._bars

        def measure() -> tuple[float, float]:
            self._set_bars(outer, scrollbar, (bw, bh))
            return self._content_size()

        content_width, content_height = measure()
        with self._unfocused():
            across, down = self._ensure_page().viewport_overflow(self._width)
        no_down = down in ("hidden", "clip")
        no_across = across in ("hidden", "clip")

        def too_tall() -> bool:
            return not no_down and content_height > height - bh + 0.5

        if no_down or down == "scroll":
            bw = 0.0 if no_down else scrollbar
            content_width, content_height = measure()
        elif not bw:
            if too_tall():
                bw = scrollbar
                content_width, content_height = measure()
        elif content_height <= 2.0 * (height - bh):
            # A short page: see whether it fits without the bar. A long one is
            # not laid out twice for this.
            bw = 0.0
            content_width, content_height = measure()
            if too_tall():
                bw = scrollbar
                content_width, content_height = measure()
        sideways = across == "scroll" or (
            not no_across and content_width > width - bw + 0.5
        )
        if sideways != bool(bh):
            bh = scrollbar if sideways else 0.0
            content_width, content_height = measure()
            if not bw and too_tall():
                bw = scrollbar
                measure()
        with self._unfocused():
            tree = self._ensure_page().layout(self._width)
        self._fitted = outer, scrollbar, tree

    def _set_view(
        self,
        mode: str,
        width: float,
        height: float,
        bars: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        if (width, height, bars) != (self._width, self._height, self._bars):
            self._width, self._height = float(width), float(height)
            self._bars = bars
            # The style sheets stay: only what depends on the size is redone.
            page = self._page
            self._dirty()
            if page is not None:
                with self._unfocused():
                    page.set_viewport(self._width, self._height, scrollbars=bars)
                self._page = page
        if mode != self._mode:
            self._mode = mode
            self._matches = None

    def _index(self) -> Any:
        """The hit index of the layout the last frame drew, with what stays in
        the view where it is at the scroll position."""
        index = self._base_index()
        with self._unfocused():
            return index.at(self._scroll_x, self._scroll_y)

    def _base_index(self) -> Any:
        """:meth:`_index` with everything where layout put it."""
        page = self._ensure_page()
        with self._unfocused():
            if self._mode == "cells":
                columns, ascii, images, overflow = self._cell_options
                measurer = CellMeasurer(ascii=ascii)
                return page.hit_index(
                    columns * measurer.cell_width,
                    measurer=measurer,
                    force_wrap=overflow == "wrap",
                    load_images=images != "alt",
                )
            return page.hit_index(self._width)

    def _render_grid(self) -> Any:
        if self._grid is None:
            columns, ascii, images, overflow = self._cell_options
            page = self._ensure_page()
            backend = TextBackend(columns, ascii, overflow, images=images)
            with self._unfocused():
                # A whole page is drawn in its own order; a view of it draws
                # what stays in the view over the rows that are shown.
                self._grid = backend.render(page, detach=not self._whole)
        return self._grid

    def _shown_grid(self) -> Any:
        """The grid as the last cell frame showed it."""
        grid = self._render_grid()
        view = self._cell_view
        return view[0] if view is not None and view[4] is grid else grid

    def _content_size(self) -> tuple[float, float]:
        if self._mode == "cells":
            grid = self._render_grid()
            return grid.width * 8.0, len(grid.rows) * 16.0
        page = self._ensure_page()
        # Measuring walks the whole layout; editing a field changes none of it.
        if self._size is None or self._size[0] != (page, self._width):
            with self._unfocused():
                size = page.content_size(self._width)
            self._size = (page, self._width), (size.width, size.height)
        return self._size[1]

    def _clamp_scroll(self, x: float, y: float) -> None:
        width, height = self._content_size()
        self._scroll_x = max(0.0, min(x, width - self._width))
        self._scroll_y = max(0.0, min(y, height - self._height))
        if self._mode == "cells":
            self._scroll_x = round(self._scroll_x / 8.0) * 8.0
            self._scroll_y = round(self._scroll_y / 16.0) * 16.0

    def _settle(self) -> None:
        """Apply a scroll position or the URL's fragment, once there is a view."""
        intent = self._restore, self._fragment
        if self._restore is not None:
            # A position from history wins over the fragment's.
            (x, y), self._restore = self._restore, None
            if self._fragment is not None:
                self._go_to_fragment(self._fragment)
                self._fragment = None
            self._clamp_scroll(x, y)
        if self._fragment is not None:
            fragment, self._fragment = self._fragment, None
            self._go_to_fragment(fragment)
        if intent != (None, None):
            self._anchor = (*intent, (self._scroll_x, self._scroll_y))

    def _marked(self) -> tuple[list[_Shifted], list[_Shifted], list[_Shifted]]:
        """The focus ring, the other find matches and the current one, each
        rectangle with how far scrolling has moved it."""
        focus: list[_Shifted] = []
        others: list[_Shifted] = []
        current: list[_Shifted] = []
        if self._focus is not None and self._focus_shown:
            focus = self._index().moved_rects_of(self._focus)
        for number, match in enumerate(self._found()):
            shifts = match.shifts or ((0.0, 0.0),) * len(match.rects)
            (current if number == self._current else others).extend(
                zip(match.rects, shifts, strict=True)
            )
        return focus, others, current

    def _overlays(self) -> tuple[list[Rect], list[Rect], list[Rect]]:
        """:meth:`_marked` without the shifts."""
        focus, others, current = self._marked()
        return (
            [rect for rect, _ in focus],
            [rect for rect, _ in others],
            [rect for rect, _ in current],
        )

    def _shift_of(self, element: Any) -> tuple[float, float]:
        """How far scrolling has moved ``element`` from where layout put it, in
        a pixel view. (A cell grid keeps its own account: ``control_areas``.)"""
        if self._mode == "cells" or not self._ensure_page().scroll_scopes(self._width):
            return 0.0, 0.0
        return self._index().shift_of(element)

    # Frames

    def frame_pixels(
        self,
        width: int,
        height: int,
        scroll_x: float | None = None,
        scroll_y: float | None = None,
        scale: float = 1.0,
        *,
        full_page: bool = False,
        max_height: float | None = None,
        base: int | None = None,
        scrollbar: float = 0.0,
        margins: Sequence[float] = (0.0, 0.0, 0.0),
        extend: bool = False,
    ) -> dict[str, Any]:
        """The view as RGBA bytes.

        ``width`` and ``height`` are CSS pixels, ``scale`` device pixels per CSS
        pixel. ``scroll_x``/``scroll_y`` default to the page's position and are
        clamped to it; the frame shows them to the nearest device pixel. With
        ``full_page`` the whole page is drawn (laid out for a ``height`` tall
        viewport), cut at ``max_height`` if given.

        When only the scroll position changed, the last frame is moved and the
        rest painted. ``base`` is the ``id`` of the frame whose pixels the
        caller holds. If that is the last one drawn, the result may have
        ``moved`` (``[dx, dy]`` in device pixels) and ``rects``, with in
        ``rgba`` the pixels of those rectangles only (see
        :func:`fastenough.utils.frames.apply_moved`).

        ``scrollbar`` is the width of the caller's scroll bars: ``width`` and
        ``height`` are then the whole view, and the page is laid out and drawn
        beside the bars it needs, as browsers do. ``bars`` in the result says
        how much the vertical and the horizontal one take.

        ``margins`` asks for more than the view: ``[above, below, sides]`` CSS
        pixels of the page around it, so that a scroll can be shown before its
        frame (ADR 0051). The frame then has ``view``, ``[x, y, width,
        height]`` of the view in it, and its ``width`` and ``height`` are its
        own. A frame painted whole is only the view unless ``extend``: a
        caller draws the margins when it has time, and a moved frame keeps
        them. A frame that grew says so with ``from``, the size of the frame it
        was moved from.
        """
        outer = float(width), float(height)
        if full_page or not 0.0 < scrollbar < min(outer):
            scrollbar = 0.0
        self._set_bars(outer, scrollbar, self._bars_for(scrollbar))
        self._settle()
        self._damage = []
        self._update_fields()
        if scrollbar:
            view = self._width, self._height
            self._fit_bars(outer, scrollbar)
            if (self._width, self._height) != view:
                self._update_fields()  # the caret moved with the layout
        self._clamp_scroll(
            self._scroll_x if scroll_x is None else scroll_x,
            self._scroll_y if scroll_y is None else scroll_y,
        )
        content_width, content_height = self._content_size()
        width, height = self._width, self._height
        x, y, rows = self._scroll_x, self._scroll_y, height
        if full_page:
            x = y = 0.0
            rows = max(rows, math.ceil(content_height))
            if max_height is not None:
                rows = min(rows, max(height, max_height))
        view_width = max(1, round(width * scale))
        view_height = max(1, round(rows * scale))
        if view_width * view_height > _MAX_PIXELS:
            raise ValueError(f"a frame of {view_width}x{view_height} is too large")
        # Drawn from a whole device pixel, so that a frame can be moved.
        column, line = math.floor(x * scale + 0.5), math.floor(y * scale + 0.5)
        x, y = column / scale, line / scale
        view = view_width, view_height
        content = (
            math.floor(content_width * scale + 0.5),
            math.floor(content_height * scale + 0.5),
        )
        above, below, sides = (
            (0.0, 0.0, 0.0) if full_page else (max(0.0, float(m)) for m in margins)
        )
        wanted = (
            _grown(view_width, sides + sides, scale, content[0]),
            _grown(view_height, above + below, scale, content[1]),
        )
        if wanted[0] * wanted[1] > _MAX_PIXELS:
            wanted = view
        around = (round(sides * scale), round(above * scale))

        def frame_at(size: tuple[int, int]) -> tuple[int, int]:
            """The page's device pixel at the top left of a frame."""
            left, top = (
                max(
                    min(max(0, min(at - margin, length - across)), at),
                    at + shown - across,
                )
                for at, shown, across, length, margin in zip(
                    (column, line), view, size, content, around, strict=True
                )
            )
            return left, top

        marked = self._marked()
        page = self._ensure_page()
        self._sync_decoded()
        marks = overlay_commands(*([rect for rect, _ in group] for group in marked))
        # What a moved frame must share with the one it is made from: the
        # marks are compared where they are in the page (one on a box that
        # stays in the view has not changed when the page scrolls under it),
        # and the selection, whose commands are cut to the frame, by what is
        # selected, so that a frame with a selection can still be moved.
        shared = (_unmoved(marked), self._selection_key(), view)
        damage = self._damage
        previous, self._drawn = self._drawn, None  # until it is drawn whole
        compatible = (
            previous is not None
            and damage is not None
            and previous[0][2] == scale
            and previous[0][6:] == shared
        )
        size = view
        if compatible:
            held = previous[0][:2]
            if all(v <= h <= w for v, h, w in zip(view, held, wanted, strict=True)):
                size = held
        if extend:
            size = wanted
        ox, oy = frame_at(size)
        if not extend and size != view:
            # A jump past the frame paints it whole: only the view then.
            _, _, _, last_x, last_y = previous[0][:5]
            if (
                abs(ox - round(last_x * scale)) >= size[0]
                or abs(oy - round(last_y * scale)) >= size[1]
            ):
                size, (ox, oy) = view, frame_at(view)
        pixel_width, pixel_height = size
        left_x, top_y = ox / scale, oy / scale
        overlay = (
            self._selection_overlay(
                Rect(left_x, top_y, pixel_width / scale, pixel_height / scale)
            )
            + marks
        )
        key = (pixel_width, pixel_height, scale, left_x, top_y, tuple(overlay), *shared)
        with self._unfocused():
            scopes = page.scroll_scopes(self._width)
        places = [scope.shift(x, y, scale) for scope in scopes]
        placed_marks = [
            (rect, (round(dx * scale), round(dy * scale)))
            for group in marked
            for rect, (dx, dy) in group
        ]
        holds = base is not None and base == self._frame_id
        backend: RasterBackend | None = None
        # What was done to the last frame's pixels: how far they were moved and
        # the device rectangles painted. ``None``: all was painted.
        moved: tuple[int, int] | None = None
        rects: list[tuple[int, int, int, int]] = []
        # Numbered before the pixels change: a caller of a frame that fails
        # half way must not be taken to hold it.
        self._frame_id += 1
        try:
            with self._unfocused():
                stale: list[tuple[int, int, int, int]] = []
                grown_from: tuple[int, int] | None = None
                if compatible:
                    moved = _movement(previous[0], key)
                if moved is not None and (scopes or previous[2]):
                    found = None
                    if previous[2] is scopes:
                        found = _left_behind(
                            scopes,
                            (previous[3], previous[4]),
                            (places, placed_marks),
                            moved,
                            (column, line) != previous[5],
                            (ox, oy),
                            (pixel_width, pixel_height, scale),
                        )
                    if found is None:
                        moved = None
                        if not extend and size != view:
                            # Painted whole: only the view.
                            size, (ox, oy) = view, frame_at(view)
                            pixel_width, pixel_height = size
                            left_x, top_y = ox / scale, oy / scale
                            key = (*size, scale, left_x, top_y, key[5], *shared)
                    else:
                        stale = found
                drawn = scopes, places, placed_marks, (column, line)
                if moved is None:
                    damage = None
                    backend = RasterBackend(pixel_width, pixel_height)
                    page.paint(
                        backend,
                        left_x,
                        top_y,
                        scale=scale,
                        overlay=overlay,
                        view=(x, y),
                    )
                    self._painted = {image: image.shown for image in self._animations}
                    self._drawn = key, backend, *drawn
                else:
                    backend = previous[1]
                    old = previous[0][:2]
                    dx, dy = moved
                    if old == size:
                        move_pixels(backend.rgba, pixel_width, pixel_height, dx, dy)
                    else:
                        grown_from = old
                        pixels = resized_pixels(backend.rgba, old, size, dx, dy)
                        backend = RasterBackend(pixel_width, pixel_height)
                        backend.rgba[:] = pixels
                    rects = _merged(_uncovered(size, old, dx, dy) + stale)
                    for left, top, across, down in rects:
                        strip = Rect(
                            left_x + left / scale,
                            top_y + top / scale,
                            across / scale,
                            down / scale,
                        )
                        page.paint(
                            backend,
                            left_x,
                            top_y,
                            scale=scale,
                            overlay=overlay,
                            clip=strip,
                            cull=True,
                            view=(x, y),
                        )
                    for rect in damage:
                        page.paint(
                            backend,
                            left_x,
                            top_y,
                            scale=scale,
                            overlay=overlay,
                            clip=rect,
                            view=(x, y),
                        )
                    self._drawn = key, backend, *drawn
                    if len(self._animations):
                        damage = [*damage, *self._repaint_animated()]
                    for rect in damage:
                        shown = _device_rect(
                            rect, left_x, top_y, scale, pixel_width, pixel_height
                        )
                        if shown is not None:
                            rects.append(shown)
        except BaseException:
            # An extension that only painted into a new buffer: the last
            # frame and its number still stand, to be moved as before.
            if extend and previous is not None and backend is not previous[1]:
                self._drawn = previous
                self._frame_id -= 1
            raise
        for image in self._visible_regions():
            image.start()
        self._damage = []
        caret = None
        if self._caret is not None:
            rect = self._caret[0]
            sx, sy = self._shift_of(self._caret[2])
            left, top = (rect.x + sx - left_x) * scale, (rect.y + sy - top_y) * scale
            if 0 <= left < pixel_width and -rect.height * scale < top < pixel_height:
                caret = [
                    round(left),
                    round(top),
                    max(1, round(scale)),
                    max(1, round(rect.height * scale)),
                ]
        damaged = None
        if damage is not None and moved == (0, 0):
            damaged = [
                [
                    math.floor((r.x - left_x) * scale),
                    math.floor((r.y - top_y) * scale),
                    math.ceil(r.width * scale) + 1,
                    math.ceil(r.height * scale) + 1,
                ]
                for r in damage
            ]
        result = {
            "id": self._frame_id,
            "width": pixel_width,
            "height": pixel_height,
            "scale": scale,
            "scroll_x": self._scroll_x if not full_page else 0.0,
            "scroll_y": self._scroll_y if not full_page else 0.0,
            "content_width": content_width,
            "content_height": content_height,
            "caret": caret,
            # After a move all of it has changed.
            "damage": damaged,
        }
        if scrollbar:
            result["bars"] = list(self._bars)
        if size != view:
            result["view"] = [column - ox, line - oy, view_width, view_height]
        if not full_page:
            with self._unfocused():
                result["canvas"] = list(page.canvas_color(self._width))
            fixed = _fixed_rects(
                scopes,
                places,
                (x, y),
                (ox, oy),
                (pixel_width, pixel_height, scale),
                view,
            )
            if fixed:
                result["fixed"] = fixed
        area = sum(r[2] * r[3] for r in rects)
        if (
            holds
            and moved is not None
            and len(rects) <= _MAX_RECTS
            and area <= pixel_width * pixel_height // 2
        ):
            if grown_from is not None:
                result["from"] = list(grown_from)
            result["moved"] = list(moved)
            result["rects"] = [list(r) for r in rects]
            stride = pixel_width * 4
            view = memoryview(backend.rgba)
            result["rgba"] = b"".join(
                view[row * stride + left * 4 : row * stride + (left + across) * 4]
                for left, top, across, down in rects
                for row in range(top, top + down)
            )
        else:
            result["rgba"] = bytes(backend.rgba)
        return result

    def frame_cells(
        self,
        columns: int,
        rows: int | None = None,
        scroll_row: int | None = None,
        *,
        ascii: bool = False,
        images: str = "halfblocks",
        overflow: str = "grow",
        graphics: bool = False,
    ) -> dict[str, Any]:
        """The view as character cells.

        ``rows`` of ``None`` gives the whole page. The result has the keys of
        :meth:`fastenough.renderer.TextGrid.to_data` (the reference list's
        links are in ``links``, in document order of their keys), plus
        ``scroll_row``, ``total_rows`` and, with ``graphics``, ``images`` (the
        RGBA data of each) and ``placements`` (where each is drawn, for the
        image protocols). ``images`` is one of ``TextBackend``'s image modes.
        """
        options = (columns, ascii, images, overflow)
        if options != self._cell_options or self._whole != (not rows):
            self._cell_options, self._whole = options, not rows
            self._grid = None
            self._matches = None
        height = 16.0 * rows if rows else 720.0
        self._set_view("cells", columns * 8.0, height)
        self._settle()
        following = self._follow_caret
        self._update_fields()
        if scroll_row is None or (following and self._caret is not None):
            scroll_row = round(self._scroll_y / 16.0)
        self._sync_decoded()
        total = len(self._render_grid().rows)
        start = max(0, min(scroll_row, total - rows)) if rows else 0
        stop = start + rows if rows else total
        self._scroll_y = start * 16.0
        grid = shown = self._render_grid()
        if grid.scrolled is not None:
            with self._unfocused():
                shown = grid.scrolled(self._scroll_x, self._scroll_y, start, stop)
        self._cell_view = shown, start, stop, columns, grid
        for record in self._visible_records():
            record.image.start()
            refresh_animated_cells(shown, record)
        data = shown.to_data(start, stop)
        focus, others, current = self._overlays()
        selected = self._cell_selection(start, stop)
        if _text_field(self._focus):
            # The focused field is reversed already, so its selection is not.
            _reverse(data["rows"], [*focus, *others, *current], start)
            _reverse(data["rows"], selected, start, toggle=True)
        else:
            _reverse(data["rows"], [*focus, *others, *current, *selected], start)
        data["scroll_row"] = start
        data["total_rows"] = total
        data["caret"] = self._cell_caret(start, stop, columns)
        self._sent = []
        if graphics:
            data["images"], data["placements"] = self._placements(start, stop)
        return data

    def _cell_selection(self, start: int, stop: int) -> list[Rect]:
        """The selection's rectangles in rows ``start`` to ``stop``."""
        view = Rect(0.0, start * 16.0, 1e9, (stop - start) * 16.0)
        rects = [rect for rect, *_ in self._selection_rects(view)]
        if not _text_field(self._focus) or self._caret is None:
            return rects
        area = self._shown_grid().control_areas.get(id(self._caret[1]))
        if area is None:
            return []
        c0, r0, c1, r1, dc, dr = area
        shown = []
        for rect in rects:
            left = max(rect.x + dc * 8.0, c0 * 8.0)
            right = min(rect.right + dc * 8.0, c1 * 8.0)
            top = max(rect.y + dr * 16.0, r0 * 16.0)
            bottom = min(rect.bottom + dr * 16.0, r1 * 16.0)
            if right > left and bottom > top:
                shown.append(Rect(left, top, right - left, bottom - top))
        return shown

    def _cell_caret(self, start: int, stop: int, columns: int) -> list[int] | None:
        """``[row, column]`` of the caret in the frame."""
        if self._caret is None:
            return None
        rect, box, _ = self._caret
        area = self._shown_grid().control_areas.get(id(box))
        if area is None:
            return None
        column = round(rect.x / 8.0) + area[4]
        row = round(rect.y / 16.0) + area[5]
        if not (area[1] <= row < area[3] and area[0] <= column <= area[2]):
            return None
        if not (start <= row < stop and 0 <= column < columns):
            return None
        return [row - start, column]

    def _placements(self, start: int, stop: int) -> tuple[list[Any], list[Any]]:
        numbers: dict[int, int] = {}
        pictures: list[dict[str, Any]] = []
        placements = []
        for placement in self._shown_grid().images:
            top = max(placement.row, start)
            bottom = min(placement.row + placement.rows, stop)
            if bottom <= top:
                continue
            image = placement.image
            number = numbers.get(id(image))
            if number is None:
                number = numbers[id(image)] = len(pictures)
                shown = image.shown if isinstance(image, AnimatedImage) else 0
                self._sent.append((image, shown))
                pictures.append(
                    {
                        "width": image.width,
                        "height": image.height,
                        "rgba": image.rgba,
                    }
                )
            source = placement.source
            x, y, width, height = source.x, source.y, source.width, source.height
            cell = height / placement.rows
            y += (top - placement.row) * cell
            height = (bottom - top) * cell
            placements.append(
                {
                    "row": top - start,
                    "column": placement.column,
                    "rows": bottom - top,
                    "columns": placement.columns,
                    "source": [x, y, width, height],
                    "image": number,
                }
            )
        return pictures, placements

    # Animations

    def advance_animations(self, elapsed_ms: int) -> dict[str, Any]:
        """Let ``elapsed_ms`` pass for the animated images, and draw what that
        changed in the view of the last frame.

        ``changed`` says whether anything did, ``next_ms`` when the next frame
        of an image in the view is due (``None``: nothing in it animates). Of a
        pixel frame, ``patches`` are the rectangles drawn again (``x``, ``y``,
        ``width``, ``height`` in its pixels, and ``rgba``). Of a cell frame,
        ``rows`` are the runs of cells that changed, each at the
        ``[row, column]`` of the same index in ``segments``, and ``images`` the
        new data of the frame's pictures, by their index in it (``image``). An
        image scrolled out of view is only counted on, not drawn.
        """
        self._animations.advance(elapsed_ms)
        result: dict[str, Any] = {
            "changed": False,
            "next_ms": None,
            "patches": [],
            "segments": [],
            "images": [],
            "rows": [],
        }
        if self._page is None or not len(self._animations):
            return result
        if self._mode == "cells":
            visible = self._advance_cells(result)
        else:
            visible = self._advance_pixels(result)
        due = [image.next_ms() for image in visible]
        result["next_ms"] = min((ms for ms in due if ms is not None), default=None)
        result["changed"] = bool(
            result["patches"] or result["rows"] or result["images"]
        )
        if result["patches"]:
            # A caller that drops them no longer holds the frame.
            self._frame_id += 1
            result["id"] = self._frame_id
        return result

    def _sync_animations(self, images: Iterable[Any]) -> None:
        page = self._ensure_page()
        for image in images:
            page.sync_animation(image)

    def _sync_decoded(self) -> None:
        """For a frame: show what is due of the images already decoded. Only
        :meth:`advance_animations` starts a decode, which may take seconds and
        be stopped, and must not be tried again by every frame."""
        self._sync_animations([i for i in self._animations if i.decoded])

    def _visible_records(self) -> list[Any]:
        """The animated cells in the view of the last cell frame."""
        if self._cell_view is None or self._cell_view[4] is not self._grid:
            return []
        grid, start, stop, columns, _ = self._cell_view
        left = round(self._scroll_x / 8.0)
        return [
            r
            for r in grid.animated
            if r.row < stop
            and r.row + len(r.cells) > start
            and r.column < left + columns
            and r.column + r.window[2] > left
        ]

    def _advance_cells(self, result: dict[str, Any]) -> set[Any]:
        records = self._visible_records()
        visible = {record.image for record in records}
        if not records:
            return visible
        grid, start, stop = self._cell_view[:3]
        self._sync_animations(visible)
        runs = []
        for record in records:
            runs += refresh_animated_cells(grid, record)
        runs = [run for run in runs if start <= run[0] < stop]
        if runs:
            focus, others, current = self._overlays()
            overlays = [
                (
                    max(0, round(rect.x / 8.0)),
                    max(max(0, round(rect.x / 8.0)) + 1, round(rect.right / 8.0)),
                    round(rect.y / 16.0),
                    max(round(rect.y / 16.0) + 1, round(rect.bottom / 16.0)),
                )
                for rect in (
                    *focus,
                    *others,
                    *current,
                    *(
                        ()
                        if _text_field(self._focus)
                        else self._cell_selection(start, stop)
                    ),
                )
            ]
            for row, column, length in runs:
                cells = [grid.cell_data(row, column + n) for n in range(length)]
                for c0, c1, r0, r1 in overlays:
                    if r0 <= row < r1:
                        for n in range(length):
                            if c0 <= column + n < c1:
                                cells[n][3] |= 16
                if _text_field(self._focus):
                    for rect in self._cell_selection(start, stop):
                        if round(rect.y / 16.0) <= row < round(rect.bottom / 16.0):
                            first, last = round(rect.x / 8.0), round(rect.right / 8.0)
                            for n in range(length):
                                if first <= column + n < last:
                                    cells[n][3] ^= 16
                result["segments"].append([row - start, column])
                result["rows"].append(cells)
        for number, (image, shown) in enumerate(self._sent):
            if isinstance(image, AnimatedImage) and image.shown != shown:
                self._sent[number] = image, image.shown
                result["images"].append(
                    {
                        "image": number,
                        "width": image.width,
                        "height": image.height,
                        "rgba": image.rgba,
                    }
                )
        return visible

    def _visible_regions(self) -> dict[Any, list[Rect]]:
        """Where the last pixel frame shows each animated image (page
        coordinates, inside the view)."""
        if self._drawn is None or not len(self._animations):
            return {}
        width, height, scale, x, y = self._drawn[0][:5]
        right, bottom = x + width / scale, y + height / scale
        found: dict[Any, list[Rect]] = {}
        with self._unfocused():
            regions = self._ensure_page().image_regions(self._width, (x, y))
        for image, rects in regions.items():
            for rect in rects:
                if rect is None:
                    rect = Rect(x, y, right - x, bottom - y)
                left, top = max(x, rect.x), max(y, rect.y)
                across = min(right, rect.right) - left
                down = min(bottom, rect.bottom) - top
                if across > 0 and down > 0:
                    found.setdefault(image, []).append(Rect(left, top, across, down))
        return found

    def _repaint_animated(self) -> list[Rect]:
        """Draw again, on the last pixel frame, the images in view whose frame
        is not the one painted. Returns the rectangles drawn."""
        (_, _, scale, x, y, overlay), backend = self._drawn[0][:6], self._drawn[1]
        column, line = self._drawn[5]
        rects = [
            rect
            for image, found in self._visible_regions().items()
            if self._painted.get(image) != image.shown
            for rect in found
        ]
        page = self._ensure_page()
        with self._unfocused():
            for rect in rects:
                page.paint(
                    backend,
                    x,
                    y,
                    scale=scale,
                    overlay=list(overlay),
                    clip=rect,
                    cull=True,
                    view=(column / scale, line / scale),
                )
        for image in self._animations:
            self._painted[image] = image.shown
        return rects

    def _advance_pixels(self, result: dict[str, Any]) -> set[Any]:
        visible = set(self._visible_regions())
        if not visible:
            return visible
        self._sync_animations(visible)
        width, height, scale, x, y = self._drawn[0][:5]
        backend = self._drawn[1]
        stride = width * 4
        for rect in self._repaint_animated():
            left = max(0, math.floor((rect.x - x) * scale) - 1)
            top = max(0, math.floor((rect.y - y) * scale) - 1)
            right = min(width, math.ceil((rect.right - x) * scale) + 1)
            bottom = min(height, math.ceil((rect.bottom - y) * scale) + 1)
            if right <= left or bottom <= top:
                continue
            view = memoryview(backend.rgba)
            result["patches"].append(
                {
                    "x": left,
                    "y": top,
                    "width": right - left,
                    "height": bottom - top,
                    "rgba": b"".join(
                        view[row * stride + left * 4 : row * stride + right * 4]
                        for row in range(top, bottom)
                    ),
                }
            )
        return visible

    # What the page is

    def info(self) -> dict[str, Any]:
        """``url``, ``title``, ``status``, ``content_type`` and ``left``.

        ``left`` is the scroll position before the page last followed a link to
        one of its own fragments, for history, or ``None``.
        """
        title = _find_html(self.document, "title")
        text = "" if title is None else title.child_text_content
        return {
            "url": self.url,
            "title": " ".join(text.split()),
            "status": self.status,
            "content_type": self.content_type,
            "left": self._left,
        }

    def subresources(self) -> list[dict[str, str]]:
        """The URLs the parsed document asks for, to fetch ahead of time.

        Each is ``{"url": ..., "kind": "style" | "image" | "icon"}``; ``data:``
        URLs are left out, and so are resources only style sheets name.
        """
        found: list[tuple[str, str]] = []
        for element in _elements(self.document):
            if element.namespace_uri != _HTML:
                continue
            name = element.local_name
            if name == "link":
                rel = (element.get_attribute("rel") or "").lower().split()
                href = element.get_attribute("href")
                if not href or element.has_attribute("disabled"):
                    continue
                if "stylesheet" in rel and "alternate" not in rel:
                    found.append((href, "style"))
                elif "icon" in rel:
                    found.append((href, "icon"))
            elif name == "input" and forms.control_type(element) == "image":
                found.append((element.get_attribute("src") or "", "image"))
            elif name == "video":
                found.append((element.get_attribute("poster") or "", "image"))
        types = frozenset(t for d in BUILTIN_DECODERS for t in d.mime_types)
        media = MediaContext(
            width=self._width,
            height=self._height,
            prefers_color_scheme=self._color_scheme,
        )
        found += [(url, "image") for url in image_urls(self.document, media, types)]
        result: dict[str, str] = {}
        for href, kind in found:
            href = href.strip(_ASCII_WHITESPACE)
            if href and not href.startswith("data:"):
                url = urldefrag(resolve_url(self.base_url, href)).url
                if not url.startswith("data:"):
                    result.setdefault(url, kind)
        return [{"url": url, "kind": kind} for url, kind in result.items()]

    def set_color_scheme(self, scheme: str) -> dict[str, Any]:
        """Change the user's preference, ``"light"`` or ``"dark"``, as when
        the system switches. The next frame is laid out again from the same
        document, so what was typed, focused and scrolled stays."""
        scheme = _check_scheme(scheme)
        changed = scheme != self._color_scheme
        if changed:
            self._color_scheme = scheme
            self._dirty()
        return self._reaction(changed=changed)

    def describe_for_saving(self) -> dict[str, Any]:
        """The document and its style sheets with the references to the files
        to save left out, to save the page with them (ADR 0049; see
        :func:`fastenough.driver._describe.describe` for the shape)."""
        return describe(self)

    def refresh(self) -> dict[str, Any] | None:
        """``<meta http-equiv=refresh>``: ``{"delay", "request"}``, or ``None``."""
        for element in _elements(self.document):
            if not _is_html(element, "meta"):
                continue
            if (element.get_attribute("http-equiv") or "").lower() != "refresh":
                continue
            match = _REFRESH.fullmatch(element.get_attribute("content") or "")
            if match is None:
                continue
            delay = float(match["delay"].split(".")[0] or 0)
            rest = (match["rest"] or "").strip(_ASCII_WHITESPACE)
            prefix = re.match(r"(?i)url[\t\n\f\r ]*=[\t\n\f\r ]*", rest)
            if prefix:
                rest = rest[prefix.end() :]
            if rest[:1] in ("'", '"'):
                rest = rest[1:].partition(rest[0])[0]
            url = resolve_url(self.base_url, rest) if rest else self.url
            if url.lower().startswith(("javascript:", "data:")):
                continue
            return {"delay": delay, "request": self._request("GET", url)}
        return None

    # Position

    def scroll_position(self) -> dict[str, float]:
        """``scroll_x`` and ``scroll_y``, without laying anything out."""
        x, y = self._restore or (self._scroll_x, self._scroll_y)
        anchor = self._anchor
        if (
            self._restore is None
            and anchor is not None
            and anchor[0] is not None
            and anchor[2] == (x, y)
        ):
            # Not reached yet on the page as it is: still where history goes.
            x, y = anchor[0]
        return {"scroll_x": x, "scroll_y": y}

    def restore_scroll(self, x: float, y: float) -> None:
        """Scroll to ``(x, y)`` when the next frame or input needs a view."""
        self._restore = (float(x), float(y))

    def go_to(self, url: str) -> None:
        """Move to ``url``, a fragment of this document."""
        self.url = url
        self._fragment = urldefrag(url).fragment

    def update_elements(self, changes: Sequence[Sequence[Any]] = ()) -> dict[str, Any]:
        """Set what elements show, for a front end that owns the document.

        ``changes`` are ``(id, name, value)``. ``name`` ``"#text"`` replaces the
        element's content with the text ``value``, ``"#value"`` sets a text
        field's value (the caret at its end), ``"#focus"`` focuses the element
        and ``"#blur"`` drops the focus, and any other name is an attribute,
        removed when ``value`` is ``None``. An unknown id is skipped. Text is
        never parsed as markup.
        """
        dirty = edited = False
        wanted = {change[0] for change in changes}
        found: dict[str, Any] = {}
        for element in _elements(self.document):
            identifier = element.get_attribute("id")
            if identifier in wanted:
                found.setdefault(identifier, element)
        for identifier, name, value in changes:
            element = found.get(identifier)
            if name == "#blur":
                dirty |= self._focus is not None
                self._set_focus(None)
            elif element is None:
                continue
            elif name == "#focus":
                dirty |= self._focus is not element
                self._set_focus(element)
            elif name == "#value":
                if _text_field(element):
                    forms.set_user_value(element, value or "")
                    self._set_caret(element, len(value or ""))
                    self._edited(element)
                    edited = True
            elif name == "#text":
                element.text_content = value or ""
                self._dirty()
                dirty = True
            else:
                if value is None:
                    element.remove_attribute(name)
                else:
                    element.set_attribute(name, value)
                self._dirty()
                dirty = True
        return self._reaction(changed=dirty or edited)

    # Input

    def scroll_to(self, x: float, y: float) -> dict[str, Any]:
        """Scroll to ``(x, y)`` page CSS pixels, clamped to the page."""
        self._settle()
        before = (self._scroll_x, self._scroll_y)
        self._clamp_scroll(x, y)
        return self._reaction(changed=before != (self._scroll_x, self._scroll_y))

    def scroll_by(self, dx: float, dy: float) -> dict[str, Any]:
        """Scroll by CSS pixels (a row is 16 in text mode)."""
        return self.scroll_to(self._scroll_x + dx, self._scroll_y + dy)

    def _point(self, x: float, y: float, cells: bool) -> tuple[float, float]:
        return ((x + 0.5) * 8.0, (y + 0.5) * 16.0) if cells else (x, y)

    def _target_of(self, x: float, y: float) -> tuple[Any, Any]:
        """The hit result and the element that a click there activates."""
        result = self._index().hit_test(x, y)
        element = None if result is None else result.element
        while element is not None and not (
            element.namespace_uri == _HTML
            and element.local_name in _ACTIVATABLE
            and (
                element.local_name not in ("a", "area") or element.has_attribute("href")
            )
        ):
            element = element.parent_element
        return result, element

    def pointer_down(
        self,
        x: float,
        y: float,
        *,
        cells: bool = False,
        count: int = 1,
        shift: bool = False,
    ) -> dict[str, Any]:
        """A button is pressed at ``(x, y)``: it takes the focus.

        ``count`` is 1, 2 for a double click (selects a word) or 3 for a triple
        click (a paragraph); the caller decides what is one, the page reads no
        clock. With ``shift`` the selection is extended to the point.
        """
        column, row = x, y
        x, y = self._point(x, y, cells)
        _, element = self._target_of(x, y)
        self._pressed = element
        before = self._focus
        selected = self._selection_state()
        if element is None or not _is_html(element, "label"):
            self._set_focus(
                element if self._focusable(element) else None, visible=False
            )
        self._drag = self._field_drag = None
        cell = (column, row) if cells else None
        count = max(1, min(count, 3))
        if _text_field(element):
            extend = shift and before is element
            self._press_field(element, x, y, cell, count, extend)
        elif element is None or element.local_name not in _CONTROLS:
            self._press_page(x, y, cell, count, shift)
        return self._reaction(
            changed=before is not self._focus or selected != self._selection_state()
        )

    def _selection_state(self) -> tuple[Any, ...]:
        element = self._focus
        field = self._field_range(element) if _text_field(element) else None
        return (*self._selection.state(), field)

    def _field_index(
        self,
        element: Any,
        x: float,
        y: float,
        cell: tuple[float, float] | None,
        *,
        under: bool = False,
    ) -> int | None:
        """The index in the field's value at a point of the view."""
        page = self._ensure_page()
        view = self._field_view()
        with self._unfocused():
            if cell is not None:
                # A field in a scrolled box is not drawn where it was laid out.
                box = page.field_box(element, **view)
                area = self._shown_grid().control_areas.get(id(box))
                if area is not None:
                    x -= area[4] * 8.0
                    y -= area[5] * 16.0
            else:
                dx, dy = self._shift_of(element)
                x, y = x - dx, y - dy
            return page.field_index_at(element, x, y, under=under, **view)

    def _press_field(
        self,
        element: Any,
        x: float,
        y: float,
        cell: tuple[float, float] | None,
        count: int,
        extend: bool,
    ) -> None:
        """Put the caret where a text field was pressed, or select there."""
        if cell is not None and count == 1:
            x = cell[0] * 8.0 + 0.1  # the caret goes before the cell
        index = self._field_index(element, x, y, cell, under=count == 2)
        if index is None:
            return
        value = self._editing(element)[0]
        if count == 1:
            self._set_caret(element, index, extend)
            anchor = self._anchors.get(id(element), index)
            start = end = anchor
        else:
            start, end = self._field_unit(element, value, index, count)
            self._set_caret(element, start)
            self._set_caret(element, end, True)
        self._field_drag = (count, start, end)
        self._drag_from = (x, y) if cell is None else cell
        self._edited(element)
        self._follow_caret = False

    def _field_unit(
        self, element: Any, value: str, index: int, count: int
    ) -> tuple[int, int]:
        """What a double or triple click takes of a field's value."""
        secret = forms.control_type(element) == "password"
        if count == 2 and not secret:
            return word_at(value, index)
        if element.local_name != "textarea":
            return 0, len(value)
        start = value.rfind("\n", 0, index) + 1
        end = value.find("\n", index)
        return start, len(value) if end < 0 else end + 1

    def _drag_field(self, x: float, y: float, cell: tuple[float, float] | None) -> bool:
        """Move a field's selection with the pointer; whether it changed."""
        element = self._focus
        assert self._field_drag is not None
        if not _text_field(element):
            return False
        count, start, end = self._field_drag
        value = self._editing(element)[0]
        before = self._field_range(element)
        if count == 1 and cell is not None:
            press = self._drag_from
            forward = (cell[1], cell[0]) >= (press[1], press[0])
            if cell != press:
                # The cells at both ends of the drag are part of it.
                edge = press[0] * 8.0 + (0.1 if forward else 7.9)
                first = self._field_index(element, edge, press[1] * 16.0 + 8, cell)
                start = end = start if first is None else first
                x = cell[0] * 8.0 + (7.9 if forward else 0.1)
            else:
                x = cell[0] * 8.0 + 0.1
        index = self._field_index(element, x, y, cell, under=count == 2)
        if index is None:
            return False
        if count == 1:
            anchor, caret = start, index
        else:
            first, last = self._field_unit(element, value, index, count)
            if first < start:
                anchor, caret = end, first
            else:
                anchor, caret = start, max(last, end)
        self._set_caret(element, anchor)
        self._set_caret(element, max(0, min(caret, len(value))), True)
        if self._field_range(element) == before:
            return False
        self._edited(element)
        return True

    def _press_page(
        self,
        x: float,
        y: float,
        cell: tuple[float, float] | None,
        count: int,
        shift: bool,
    ) -> None:
        """Begin or extend the page's selection at a press."""
        selection = self._selection
        text = self._text_map()
        unit = {1: CHARACTER, 2: WORD, 3: PARAGRAPH}[count]
        hit = None if not text else text.at(x, y)
        if hit is None or self._unselectable(x, y):
            selection.clear()
            return
        extending = shift and selection.base is not None and count == 1
        self._drag = [x, y, cell, False, extending]
        if extending:
            if cell is not None and selection.unit == CHARACTER:
                hit = self._cell_hit(text, cell, selection.base[0])
            selection.extend(text, hit)
        else:
            selection.begin(text, hit, unit)

    def _unselectable(self, x: float, y: float) -> bool:
        """Whether the point is on something ``user-select: none`` covers."""
        result = self._index().hit_test(x, y)
        element = None if result is None else result.element
        while element is not None:
            value = self._style_of(element)["user-select"]
            if value != "auto":
                return value == "none"
            element = element.parent_element
        return False

    def _cell_hit(
        self, text: TextMap, cell: tuple[float, float], anchor: Any
    ) -> tuple[int, Any, int]:
        """The boundary on the far side of ``cell`` from ``anchor``, so that
        the cells at both ends of a drag are part of it."""
        column, row = cell
        y = (row + 0.5) * 16.0
        hit = text.at(column * 8.0 + 0.1, y)
        assert hit is not None
        at, start = text.key(hit[1]), text.key(anchor)
        if at is not None and start is not None and at >= start:
            hit = text.at((column + 1) * 8.0 - 0.1, y)
            assert hit is not None
        return hit

    def _drag_page(self, x: float, y: float, cell: tuple[float, float] | None) -> bool:
        """Move the focus of the selection with the pointer; whether it changed."""
        drag = self._drag
        assert drag is not None
        press_x, press_y, press_cell, moved, extending = drag
        if not moved:
            if cell is not None:
                moved = cell != press_cell
            else:
                moved = math.hypot(x - press_x, y - press_y) > _DRAG_THRESHOLD
            drag[3] = moved
        selection = self._selection
        before = selection.state()
        text = self._text_map()
        hit = None if not text else text.at(x, y)
        if hit is None:
            return False
        if cell is not None and selection.unit == CHARACTER and press_cell is not None:
            if not extending:
                if cell == press_cell:
                    selection.select(hit[1], hit[1])
                    return before != selection.state()
                forward = (cell[1], cell[0]) > (press_cell[1], press_cell[0])
                column, row = press_cell
                edge = column * 8.0 + 0.1 if forward else (column + 1) * 8.0 - 0.1
                first = text.at(edge, (row + 0.5) * 16.0)
                assert first is not None
                selection.begin(text, first, CHARACTER)
            hit = self._cell_hit(text, cell, selection.base[0])
        selection.extend(text, hit)
        return before != selection.state()

    def pointer_up(self, x: float, y: float, *, cells: bool = False) -> dict[str, Any]:
        """The button is released: activates what it was pressed on, unless the
        press dragged a selection."""
        cell = (x, y) if cells else None
        x, y = self._point(x, y, cells)
        changed = False
        if self._field_drag is not None:
            if (x, y) != self._drag_from and cell != self._drag_from:
                changed = self._drag_field(x, y, cell)
            self._field_drag = None
            self._pressed = None
            return self._reaction(changed=changed)
        drag = self._drag
        if drag is not None:
            if (x, y) != (drag[0], drag[1]):
                changed = self._drag_page(x, y, cell)
            self._drag = None
        _, element = self._target_of(x, y)
        pressed, self._pressed = self._pressed, None
        if drag is not None and self._selection:
            if drag[3] or drag[4]:  # a drag, or Shift+click
                return self._reaction(changed=changed)
            shook = drag[0:2] != [x, y] and self._selection.unit == CHARACTER
            if shook and element is not None and element is pressed:
                # A click that moved a little is not a selection.
                point = self._selection.base
                self._selection.select(point[0], point[0])
                changed = True
        if element is None or element is not pressed:
            return self._reaction(changed=changed)
        coordinates = (0, 0)
        if _is_html(element, "input") and forms.control_type(element) == "image":
            rects = self._index().rects_of(element)
            if rects:
                coordinates = (int(x - rects[0].x), int(y - rects[0].y))
        reaction = self._activate(element, coordinates)
        reaction["changed"] = reaction["changed"] or changed
        return reaction

    def pointer_move(
        self, x: float, y: float, *, cells: bool = False
    ) -> dict[str, Any]:
        """The pointer is at ``(x, y)``: says what is there. While a button is
        held, the selection follows it."""
        changed = False
        if self._drag is not None:
            # Nothing under the pointer is looked up: the drag goes on.
            changed = self._drag_page(
                *self._point(x, y, cells), (x, y) if cells else None
            )
            return self._reaction(changed=changed, cursor="text")
        if self._field_drag is not None:
            changed = self._drag_field(
                *self._point(x, y, cells), (x, y) if cells else None
            )
            return self._reaction(changed=changed, cursor="text")
        result, element = self._target_of(*self._point(x, y, cells))
        link = None if result is None else result.link
        cursor = "default"
        if link is not None or (
            element is not None
            and element.local_name in ("button", "select", "summary")
        ):
            cursor = "pointer"
        elif _text_field(element) or (result is not None and result.text is not None):
            cursor = "text"
        url = None if link is None else self._link_url(link)
        reaction = self._reaction(hover_link=url, cursor=cursor)
        if url is not None:
            name = self._download_name(link, url)
            if name is not None:
                reaction["hover_download"] = name
        return reaction

    # The context menu (ADR 0048)

    def context_at(
        self,
        x: float | None = None,
        y: float | None = None,
        *,
        cells: bool = False,
    ) -> dict[str, Any]:
        """What a context menu offers at ``(x, y)``, or, with no point, at the
        focused element (the Menu key).

        ``x`` and ``y`` of the answer are the point in page CSS pixels, under
        the focused element when none was given. ``url`` and ``frame_url`` are
        the document's (there are no frames). ``link`` is ``None`` or its
        ``url``, ``scheme``, ``text`` and ``download`` (the suggested name, for
        a link that downloads, else ``None``). ``image`` is ``None`` or the
        ``url``, ``scheme`` and ``alt`` of an ``<img>``. ``on_selection`` says
        whether the point is on selected text, ``selected`` how long the
        selected text is. ``field`` is ``None`` or which of ``cut``, ``copy``,
        ``paste`` and ``select_all`` apply to the text field there, which takes
        the focus and, outside its selection, the caret; ``reaction`` says what
        that changed. A URL longer than 64 Ki characters is ``None`` here:
        :meth:`context_url` gives it.

        Nothing is followed or activated. As in Chrome, a point beside a
        focused text field takes the focus from it. The page's selection stays,
        unless the point is in a text field, whose focus ends it.
        """
        self._settle()
        self._context = {}
        cell = None
        element = self._focus
        link = image = None
        if x is None or y is None:
            rects = [] if element is None else self._index().rects_of(element)
            if rects:
                point = (rects[0].x, rects[0].bottom)
            else:
                point = (self._scroll_x, self._scroll_y)
            if element is not None:
                if element.local_name in ("a", "area") and element.has_attribute(
                    "href"
                ):
                    link = element
                elif _is_html(element, "img"):
                    image = element
            on_selection = self._has_selection()
        else:
            cell = (x, y) if cells else None
            point = self._point(x, y, cells)
            result, element = self._target_of(*point)
            if result is not None:
                link = result.link
                if _is_html(result.element, "img"):
                    image = result.element
            px, py = point
            on_selection = any(
                rect.x <= px < rect.right and rect.y <= py < rect.bottom
                for rect, _, _ in self._selection_rects(Rect(px, py, 1.0, 1.0))
            )
        before = (self._focus, self._selection_state())
        field = None
        if element is not None and _text_field(element):
            if self._focusable(element):
                # A selection is kept when the menu is opened on it.
                if cell is None and x is None:
                    pass
                elif self._focus is not element or not on_selection:
                    self._set_focus(element, visible=False)
                    self._press_field(element, *point, cell, 1, False)
                    self._field_drag = None
                    on_selection = False
            field = self._field_edits(element)
        elif x is not None and _text_field(self._focus):
            # As in Chrome, a press beside a field leaves it: "Select all" is
            # then the page's.
            on_selection = False
            self._set_focus(None)
        selected = 0
        if self._has_selection():
            selected = len(self.selected_text())
        url = self._sent_url(self.url)
        answer: dict[str, Any] = {
            "x": float(point[0]),
            "y": float(point[1]),
            "url": url,
            "frame_url": url,
            "link": None,
            "image": None,
            "on_selection": on_selection,
            "selected": selected,
            "field": field,
        }
        if link is not None:
            target = self._link_url(link)
            text = " ".join(link.text_content[: 4 * _MAX_CONTEXT_TEXT].split())
            answer["link"] = {
                **self._context_target("link", target),
                "text": _clean(text[:_MAX_CONTEXT_TEXT]),
                "download": self._download_name(link, target),
            }
        if image is not None:
            source = self._ensure_page().image_source(
                image, self._field_view()["width"]
            )
            if source is not None:
                alt = image.get_attribute("alt") or ""
                answer["image"] = {
                    **self._context_target("image", source),
                    "alt": _clean(alt[:_MAX_CONTEXT_TEXT]),
                }
        reaction = answer["reaction"] = self._reaction(
            changed=before != (self._focus, self._selection_state())
        )
        focus = reaction["focus"]
        if focus is not None and focus["type"] == "password":
            focus["value"] = ""  # no part of the answer holds a password
        return answer

    def context_url(self, which: str) -> str | None:
        """The whole URL of the ``"link"`` or ``"image"`` that
        :meth:`context_at` last found, or ``None``."""
        return self._context.get(which)

    def _sent_url(self, url: str) -> str | None:
        return None if len(url) > _MAX_CONTEXT_URL else _clean(url)

    def _context_target(self, which: str, url: str) -> dict[str, Any]:
        url = _clean(url)
        self._context[which] = url
        return {
            "url": self._sent_url(url),
            "scheme": url.partition(":")[0][:64].lower(),
        }

    def _field_edits(self, element: Any) -> dict[str, bool]:
        """Which edits of a text field a menu may offer."""
        usable = self._focus is element
        fixed = element.has_attribute("readonly") or forms.is_disabled(element)
        secret = (
            element.local_name == "input" and forms.control_type(element) == "password"
        )
        start, end = self._field_range(element) if usable else (0, 0)
        picked = start != end and not secret
        return {
            "cut": picked and not fixed,
            "copy": picked,
            "paste": usable and not fixed,
            "select_all": usable and bool(self._editing(element)[0]),
        }

    def key(
        self, name: str, *, shift: bool = False, word: bool = False
    ) -> dict[str, Any]:
        """A named key: ``Tab``, ``Enter``, ``Escape``, ``" "``, ``Backspace``,
        ``Delete``, ``Home``, ``End`` or ``ArrowUp``/``Down``/``Left``/``Right``.

        In a text field ``shift`` extends the selection and ``word`` (Ctrl)
        makes the arrows and the deleting keys go by words, and ``Home`` and
        ``End`` to the value's ends.

        ``handled`` says whether the page used it; if not, the front end may
        scroll with it.
        """
        if name == "Tab":
            return self.focus_previous() if shift else self.focus_next()
        element = self._focus
        if element is None:
            return self._reaction(handled=False)
        if name == "Escape":
            self._set_focus(None)
            return self._reaction(changed=True)
        if _text_field(element):
            return self._edit_key(element, name, shift, word)
        local = element.local_name
        kind = forms.control_type(element) if local in ("input", "button") else local
        if local == "select":
            return self._select_key(element, name)
        if kind in ("checkbox", "radio"):
            if name == " ":
                return self._activate(element)
            if kind == "radio" and name.startswith("Arrow"):
                return self._move_radio(element, name in ("ArrowDown", "ArrowRight"))
            if name == "Enter":
                return self._implicit_submit(element)
        elif (name == " " and (kind in _BUTTONS or local == "summary")) or (
            name == "Enter" and self._focusable(element)
        ):
            return self._activate(element)
        return self._reaction(handled=False)

    def text(self, string: str) -> dict[str, Any]:
        """Type or paste ``string`` into the focused field, over its selection."""
        element = self._focus
        if not _text_field(element):
            return self.key(" ") if string == " " else self._reaction(handled=False)
        if element.has_attribute("readonly") or forms.is_disabled(element):
            return self._reaction()
        value, _ = self._editing(element)
        start, end = self._field_range(element)
        if element.local_name == "input":
            string = string.replace("\r", "").replace("\n", "")
        else:
            string = string.replace("\r\n", "\n").replace("\r", "\n")
        limit = None
        if element.local_name == "textarea" or forms.control_type(element) in _LIMITED:
            limit = parse_non_negative_integer(element.get_attribute("maxlength") or "")
        if limit is not None:
            string = string[: max(0, limit - (len(value) - (end - start)))]
        if not string:
            return self._reaction()
        forms.set_user_value(element, value[:start] + string + value[end:])
        self._set_caret(element, start + len(string))
        self._edited(element)
        return self._reaction(changed=True)

    def clear_field(self) -> dict[str, Any]:
        """Empty the focused field, as cutting all of it does."""
        element = self._focus
        if not _text_field(element):
            return self._reaction(handled=False)
        if element.has_attribute("readonly") or forms.is_disabled(element):
            return self._reaction()
        if not self._editing(element)[0]:
            return self._reaction()
        forms.set_user_value(element, "")
        self._set_caret(element, 0)
        self._edited(element)
        return self._reaction(changed=True)

    def delete_selection(self) -> dict[str, Any]:
        """Remove the focused field's selected text, as cutting it does."""
        element = self._focus
        if not _text_field(element):
            return self._reaction(handled=False)
        if element.has_attribute("readonly") or forms.is_disabled(element):
            return self._reaction()
        start, end = self._field_range(element)
        if start == end:
            return self._reaction()
        self._replace(element, start, end)
        return self._reaction(changed=True)

    def _replace(self, element: Any, start: int, end: int) -> None:
        """Remove the characters ``start`` to ``end`` of a field."""
        value, _ = self._editing(element)
        forms.set_user_value(element, value[:start] + value[end:])
        self._set_caret(element, start)
        self._edited(element)

    def _field_range(self, element: Any) -> tuple[int, int]:
        """The selected part of a field's value; both ends the caret if none."""
        value, caret = self._editing(element)
        anchor = self._anchors.get(id(element), caret)
        anchor = max(0, min(anchor, len(value)))
        return min(anchor, caret), max(anchor, caret)

    def _set_caret(self, element: Any, caret: int, extend: bool = False) -> None:
        """Move a field's caret; with ``extend`` the other end of the selection
        stays, else nothing is selected."""
        key = id(element)
        if extend:
            self._anchors.setdefault(key, self._editing(element)[1])
        else:
            self._anchors.pop(key, None)
        self._carets[key] = caret

    def focus_next(self) -> dict[str, Any]:
        """Focus the next link or control in tab order."""
        return self._move_focus(1)

    def focus_previous(self) -> dict[str, Any]:
        """Focus the previous link or control in tab order."""
        return self._move_focus(-1)

    def activate(self) -> dict[str, Any]:
        """Do what clicking the focused element does."""
        if self._focus is None:
            return self._reaction(handled=False)
        return self._activate(self._focus)

    def choose(self, index: int) -> dict[str, Any]:
        """Select option ``index`` of the focused ``<select>``."""
        element = self._focus
        if element is None or not _is_html(element, "select"):
            return self._reaction(handled=False)
        every = forms.options(element)
        if not 0 <= index < len(every) or forms.is_disabled(every[index]):
            return self._reaction()
        if element.has_attribute("multiple"):
            forms.set_selected(every[index], not forms.selectedness(every[index]))
        else:
            forms.set_selected(every[index], True)
        self._dirty()
        return self._reaction(changed=True)

    # Selection

    def _style_of(self, element: Any, pseudo_element: str | None = None) -> Any:
        resolver = self._ensure_page().resolver_for_width(self._width)
        with self._unfocused():
            return resolver.computed_style(element, pseudo_element)

    def _text_map(self) -> TextMap:
        """The selectable text of the layout the last frame drew, where it is
        at the scroll position."""
        text = self._base_text_map()
        index = self._index()
        if not index.moves:
            return text
        found = self._text_view
        if found is None or found[0] is not text or found[1] is not index:
            found = self._text_view = text, index, text.at_scroll(index)
        return found[2]

    def _base_text_map(self) -> TextMap:
        page = self._ensure_page()
        with self._unfocused():
            if self._mode == "cells":
                columns, ascii, images, overflow = self._cell_options
                measurer = CellMeasurer(ascii=ascii)
                return page.text_map(
                    columns * measurer.cell_width,
                    measurer=measurer,
                    force_wrap=overflow == "wrap",
                    load_images=images != "alt",
                )
            return page.text_map(self._width)

    def select_all(self) -> dict[str, Any]:
        """Select all of the focused field, or else all the text of the page."""
        self._settle()
        self._drag = None
        element = self._focus
        if _text_field(element):
            self._anchors[id(element)] = 0
            self._carets[id(element)] = len(self._editing(element)[0])
            self._edited(element)
            return self._reaction(changed=True)
        text = self._text_map()
        found = text.everything()
        if found is None:
            return self._reaction(handled=False)
        self._selection.select(*found)
        return self._reaction(changed=True)

    def clear_selection(self) -> dict[str, Any]:
        """Select nothing."""
        changed = bool(self._selection)
        element = self._focus
        if _text_field(element) and self._anchors.pop(id(element), None) is not None:
            changed = True
        self._selection.clear()
        self._drag = None
        return self._reaction(changed=changed)

    def selected_text(self) -> str:
        """The selected text of the focused field, or of the page as Chrome's
        ``Selection.toString()`` gives it (at most 4 Mi characters), or ``""``.
        A password is never given."""
        element = self._focus
        if _text_field(element):
            start, end = self._field_range(element)
            if forms.control_type(element) == "password":
                return ""
            return self._editing(element)[0][start:end][:_MAX_SELECTED]
        if not self._selection:
            return ""
        text = self._text_map()
        found = self._selection.ordered(text)
        if found is None:
            return ""
        return text.text(*found)[:_MAX_SELECTED]

    def _has_selection(self) -> bool:
        element = self._focus
        if _text_field(element):
            start, end = self._field_range(element)
            return start != end
        return bool(self._selection)

    def _field_view(self) -> dict[str, Any]:
        """The arguments that name the layout of the view."""
        if self._mode == "cells":
            columns, ascii, _, overflow = self._cell_options
            measurer = CellMeasurer(ascii=ascii)
            return {
                "width": columns * measurer.cell_width,
                "measurer": measurer,
                "force_wrap": overflow == "wrap",
            }
        return {"width": self._width}

    def _selection_rects(self, view: Rect) -> list[tuple[Rect, Any, float | None]]:
        """Where the selection shows in ``view``, with the element of each."""
        element = self._focus
        if _text_field(element):
            start, end = self._field_range(element)
            if start == end:
                return []
            page = self._ensure_page()
            with self._unfocused():
                found = page.field_rects(element, start, end, **self._field_view())
            dx, dy = self._shift_of(element)
            if dx or dy:
                found = [Rect(r.x + dx, r.y + dy, r.width, r.height) for r in found]
            return [
                (rect, element, None)
                for rect in found
                if rect.y < view.bottom
                and rect.bottom > view.y
                and rect.x < view.right
                and rect.right > view.x
            ]
        if not self._selection:
            return []
        text = self._text_map()
        found = self._selection.ordered(text)
        return [] if found is None else text.rects(*found, view)

    def _selection_key(self) -> tuple[Any, ...] | None:
        """What is selected, to compare frames by."""
        element = self._focus
        if _text_field(element):
            start, end = self._field_range(element)
            return None if start == end else (id(element), start, end)
        return self._selection.state() if self._selection else None

    def _selection_overlay(self, view: Rect) -> list[Any]:
        """The commands that draw the selection over a pixel frame."""
        rects = self._selection_rects(view)
        if not rects:
            return []
        text = self._text_map()
        with self._unfocused():
            display_list = self._ensure_page().display_list_at(
                self._width, view.x, view.y
            )
            return text.overlay(rects, display_list)

    # Find

    def _found(self) -> list[Any]:
        """The matches where they are at the scroll position."""
        if self._matches is None:
            index = self._base_index()
            self._matches = index.find(self._query) if self._query else []
        if not self._matches:
            return self._matches
        index = self._index()
        if not index.moves:
            return self._matches
        found = self._placed
        if found is None or found[0] is not self._matches or found[1] is not index:
            placed = [index.placed(match) for match in self._matches]
            found = self._placed = self._matches, index, placed
        return found[2]

    def _reveal_match(self, match: Any) -> None:
        if match.rects and not self._base_index().match_is_fixed(match):
            self._reveal(match.rects[0])

    def find(self, query: str, *, backwards: bool = False) -> dict[str, Any]:
        """Highlight every ``query`` and scroll to the first one from the view.

        An empty query ends the search. The reaction has ``matches`` and
        ``match`` (the current one, or -1).
        """
        self._settle()
        self._query = query
        self._matches = None
        matches = self._found()
        self._current = -1
        if matches:
            below = [
                number
                for number, match in enumerate(matches)
                if match.rects and match.rects[0].y >= self._scroll_y
            ]
            self._current = below[0] if below else 0
            if backwards:
                self._current = (self._current - 1) % len(matches)
            self._reveal_match(matches[self._current])
        return self._reaction(changed=True)

    def find_next(self, *, backwards: bool = False) -> dict[str, Any]:
        """Go to the next (or previous) match of the current search."""
        matches = self._found()
        if not matches:
            return self._reaction(changed=False)
        self._current = (self._current + (-1 if backwards else 1)) % len(matches)
        self._reveal_match(matches[self._current])
        return self._reaction(changed=True)

    # Internal behaviour

    def _reveal(self, rect: Rect) -> None:
        """Scroll so that ``rect`` is in view."""
        x, y = self._scroll_x, self._scroll_y
        if rect.y < y or rect.bottom > y + self._height:
            y = rect.y - self._height / 3.0
        if rect.x < x or rect.right > x + self._width:
            x = rect.x - self._width / 3.0
        self._clamp_scroll(x, y)

    def _reaction(
        self,
        *,
        changed: bool = False,
        navigate: dict[str, Any] | None = None,
        handled: bool = True,
        hover_link: str | None = None,
        cursor: str = "default",
        options: list[dict[str, Any]] | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        """What an input did.

        ``changed``: draw a new frame. ``navigate``: a navigation request.
        ``handled``: the page used the input. ``hover_link`` and ``cursor``:
        what the pointer is on. ``options``: the choices of a ``<select>`` to
        pick from with :meth:`choose`. ``message``: something to show.
        ``scroll_x``/``scroll_y``/``scroll_row``: the position. ``focus``:
        ``None``, or ``tag``, ``type``, ``link``, ``value`` and ``caret`` of the
        focused element. ``matches``/``match``: the find state. ``selection``:
        whether text is selected.

        A link that downloads also gives the ``download`` attribute's value,
        as ``hover_download`` here or ``download`` in ``focus``.
        """
        return {
            "changed": changed,
            "navigate": navigate,
            "handled": handled,
            "hover_link": hover_link,
            "cursor": cursor,
            "options": options,
            "message": message,
            "scroll_x": self._scroll_x,
            "scroll_y": self._scroll_y,
            "scroll_row": round(self._scroll_y / 16.0),
            "focus": self._describe_focus(),
            "matches": len(self._matches or ()),
            "match": self._current if self._matches else -1,
            "selection": self._has_selection(),
        }

    def _describe_focus(self) -> dict[str, Any] | None:
        element = self._focus
        if element is None:
            return None
        local = element.local_name
        field = _text_field(element)
        value, caret = self._editing(element) if field else (None, None)
        link = self._link_url(element) if local in ("a", "area") else None
        focus = {
            "tag": local,
            "type": forms.control_type(element)
            if local in ("input", "button")
            else None,
            "link": link,
            "value": value,
            "caret": caret,
        }
        if link is not None:
            name = self._download_name(element, link)
            if name is not None:
                focus["download"] = name
        return focus

    def _link_url(self, element: Any) -> str:
        href = (element.get_attribute("href") or "").strip(_ASCII_WHITESPACE)
        return resolve_url(self.base_url, href)

    def _may_download(self, url: str) -> bool:
        """Whether the ``download`` attribute of a link to ``url`` counts: only
        for a ``data:`` URL or one of the document's own origin."""
        target, own = urlsplit(url), urlsplit(self.url)
        scheme = target.scheme.lower()
        if scheme == "data":
            return True
        default = {"http": 80, "https": 443}.get(scheme)
        if default is None or own.scheme.lower() != scheme:
            return False
        try:
            return (target.hostname, target.port or default) == (
                own.hostname,
                own.port or default,
            )
        except ValueError:  # a port that is not a number
            return False

    def _download_name(self, element: Any, url: str) -> str | None:
        """The ``download`` attribute of a link to ``url`` where it counts: the
        name it suggests, maybe empty."""
        if not (
            element.namespace_uri == _HTML
            and element.has_attribute("download")
            and self._may_download(url)
        ):
            return None
        name = element.get_attribute("download")[:_MAX_DOWNLOAD_NAME]
        return name.encode("utf-8", "replace").decode("utf-8")

    def _request(
        self,
        method: str,
        url: str,
        body: bytes | None = None,
        content_type: str | None = None,
        target: str | None = None,
    ) -> dict[str, Any]:
        return {
            "method": method,
            "url": url,
            "body": body,
            "content_type": content_type,
            "referrer": urldefrag(self.url).url,
            "target": target,
        }

    def _focusable(self, element: Any) -> bool:
        if element is None:
            return False
        if element.has_attribute("tabindex"):
            return True
        if element.namespace_uri != _HTML:
            return False
        name = element.local_name
        if name in ("a", "area"):
            return element.has_attribute("href")
        if name == "input" and forms.control_type(element) == "hidden":
            return False
        if name in ("button", "input", "select", "textarea"):
            return not forms.is_disabled(element)
        return name == "summary"

    def _set_focus(self, element: Any, *, visible: bool = True) -> None:
        before = self._focus
        if before is not element and _text_field(before):
            # A field shows its beginning again when it is left.
            self._field_scroll.pop(id(before), None)
            self._stale[id(before)] = before
            self._anchors.pop(id(before), None)
            self._field_drag = None
        self._focus = element
        if _text_field(element):
            self._selection.clear()
        self._focus_shown = visible or _text_field(element)
        dom.set_focused_element(self.document, element, visible=self._focus_shown)

    def _tab_order(self) -> list[Any]:
        shown = self._index().elements()
        positive: list[tuple[int, int, Any]] = []
        normal = []
        for number, element in enumerate(_elements(self.document)):
            if not self._focusable(element) or id(element) not in shown:
                continue
            raw = (element.get_attribute("tabindex") or "").strip(_ASCII_WHITESPACE)
            try:
                index = int(raw)
            except ValueError:
                index = 0
            if index > 0:
                positive.append((index, number, element))
            elif index == 0:
                normal.append(element)
        return [item[2] for item in sorted(positive, key=lambda i: i[:2])] + normal

    def _move_focus(self, step: int) -> dict[str, Any]:
        self._settle()
        order = self._tab_order()
        if not order:
            return self._reaction(handled=False)
        at = next((i for i, e in enumerate(order) if e is self._focus), None)
        if at is None:
            at = -1 if step > 0 else 0
        self._set_focus(order[(at + step) % len(order)])
        rects = self._index().rects_of(self._focus)
        if rects:
            self._reveal(rects[0])
        return self._reaction(changed=True)

    def _editing(self, element: Any) -> tuple[str, int]:
        """The field's text as typed and the caret, clamped to it."""
        value = element.control_value()
        if value is None:
            value = forms.value(element)
        caret = self._carets.get(id(element), len(value))
        return value, max(0, min(caret, len(value)))

    def _edit_key(
        self, element: Any, name: str, shift: bool = False, word: bool = False
    ) -> dict[str, Any]:
        value, caret = self._editing(element)
        start, end = self._field_range(element)
        area = element.local_name == "textarea"
        if name == "Enter":
            return self.text("\n") if area else self._implicit_submit(element)
        if name in ("Backspace", "Delete"):
            if element.has_attribute("readonly") or forms.is_disabled(element):
                return self._reaction()
            if start == end:
                back = name == "Backspace"
                if word:
                    move = previous_boundary if back else next_boundary
                    other = move(value, caret)
                else:
                    other = max(0, caret - 1) if back else min(len(value), caret + 1)
                start, end = min(caret, other), max(caret, other)
            if start == end:
                return self._reaction()
            self._replace(element, start, end)
            return self._reaction(changed=True)
        line = value.rfind("\n", 0, caret) + 1
        stop = value.find("\n", caret)
        stop = len(value) if stop < 0 else stop
        selected = start != end and not shift
        if name in ("ArrowLeft", "ArrowRight"):
            forward = name == "ArrowRight"
            if word:
                move = next_boundary if forward else previous_boundary
                target = move(value, caret)
            elif selected:
                target = end if forward else start
            else:
                target = caret + (1 if forward else -1)
        elif name == "Home":
            target = 0 if word else line
        elif name == "End":
            target = len(value) if word else stop
        elif area and name == "ArrowUp" and line:
            above = value.rfind("\n", 0, line - 1) + 1
            target = min(above + (caret - line), line - 1)
        elif area and name == "ArrowDown" and stop < len(value):
            below = value.find("\n", stop + 1)
            below = len(value) if below < 0 else below
            target = min(stop + 1 + (caret - line), below)
        elif name in ("ArrowUp", "ArrowDown") and shift:
            target = 0 if name == "ArrowUp" else len(value)
        elif name == " ":
            return self.text(" ")
        else:
            return self._reaction(handled=False)
        self._set_caret(element, max(0, min(target, len(value))), shift)
        self._edited(element)
        return self._reaction(changed=True)

    def _select_key(self, element: Any, name: str) -> dict[str, Any]:
        if forms.is_disabled(element):
            return self._reaction()
        if name in (" ", "Enter"):
            return self._activate(element)
        every = forms.options(element)
        usable = [i for i, o in enumerate(every) if not forms.is_disabled(o)]
        chosen = forms.selected_options(element)
        at = next(
            (n for n, i in enumerate(usable) if chosen and every[i] is chosen[0]), 0
        )
        if name in ("ArrowUp", "ArrowLeft"):
            at -= 1
        elif name in ("ArrowDown", "ArrowRight"):
            at += 1
        elif name == "Home":
            at = 0
        elif name == "End":
            at = len(usable) - 1
        else:
            return self._reaction(handled=False)
        if not usable:
            return self._reaction()
        forms.set_selected(every[usable[max(0, min(at, len(usable) - 1))]], True)
        self._dirty()
        return self._reaction(changed=True)

    def _move_radio(self, element: Any, forward: bool) -> dict[str, Any]:
        group = [e for e in forms.radio_group(element) if not forms.is_disabled(e)]
        if element not in group:
            return self._reaction()
        other = group[(group.index(element) + (1 if forward else -1)) % len(group)]
        forms.set_checked(other, True)
        self._set_focus(other)
        self._dirty()
        return self._reaction(changed=True)

    def _labelled(self, label: Any) -> Any:
        wanted = label.get_attribute("for")
        labelable = (
            "button",
            "input",
            "meter",
            "output",
            "progress",
            "select",
            "textarea",
        )
        pool = _elements(self.document) if wanted is not None else _elements(label)
        for element in pool:
            if wanted is not None:
                if element.get_attribute("id") == wanted:
                    return element if element.local_name in labelable else None
            elif element.local_name in labelable:
                return element
        return None

    def _activate(
        self, element: Any, coordinates: tuple[int, int] = (0, 0)
    ) -> dict[str, Any]:
        local = element.local_name
        if element.namespace_uri != _HTML:
            return self._reaction(handled=False)
        if local in ("a", "area") and element.has_attribute("href"):
            url = self._link_url(element)
            name = self._download_name(element, url)
            if name is not None:
                request = self._request("GET", url)
                request["download"] = name
                return self._reaction(navigate=request)
            return self._follow(url, self._link_target(element))
        if local == "label":
            control = self._labelled(element)
            if control is None or forms.is_disabled(control):
                return self._reaction()
            self._set_focus(control, visible=False)
            if _text_field(control):
                return self._reaction(changed=True)
            reaction = self._activate(control)
            reaction["changed"] = True
            return reaction
        if local in ("button", "input", "select", "textarea") and forms.is_disabled(
            element
        ):
            return self._reaction()
        if local == "select":
            return self._reaction(options=self._options(element))
        if local == "summary":
            details = element.parent_element
            if details is None or not _is_html(details, "details"):
                return self._reaction()
            if details.has_attribute("open"):
                details.remove_attribute("open")
            else:
                details.set_attribute("open", "")
            self._dirty()
            return self._reaction(changed=True)
        if local not in ("button", "input"):
            return self._reaction(changed=False)
        kind = forms.control_type(element)
        if kind == "checkbox":
            forms.set_checked(element, not forms.checkedness(element))
        elif kind == "radio":
            if forms.checkedness(element):
                return self._reaction()
            forms.set_checked(element, True)
        elif kind in ("submit", "image"):
            form = forms.form_owner(element)
            if form is None:
                return self._reaction()
            return self._submit(form, element, coordinates)
        elif kind == "reset":
            form = forms.form_owner(element)
            if form is None:
                return self._reaction()
            forms.reset(form)
            self._carets.clear()
            self._anchors.clear()
        else:
            return self._reaction()
        self._dirty()
        return self._reaction(changed=True)

    def _options(self, select: Any) -> list[dict[str, Any]]:
        chosen = {id(option) for option in forms.selected_options(select)}
        result = []
        for option in forms.options(select):
            group = option.parent_element
            result.append(
                {
                    "label": forms.option_label(option),
                    "selected": id(option) in chosen,
                    "disabled": forms.is_disabled(option),
                    "group": group.get_attribute("label")
                    if _is_html(group, "optgroup")
                    else None,
                }
            )
        return result

    def _implicit_submit(self, field: Any) -> dict[str, Any]:
        found = forms.implicit_submission(field)
        if found is None:
            return self._reaction()
        return self._submit(found[0], found[1], (0, 0))

    def _submit(
        self, form: Any, submitter: Any, coordinates: tuple[int, int]
    ) -> dict[str, Any]:
        novalidate = form.has_attribute("novalidate") or (
            submitter is not None and submitter.has_attribute("formnovalidate")
        )
        if not novalidate:
            invalid = forms.invalid_controls(form)
            if invalid:
                self._set_focus(invalid[0])
                rects = self._index().rects_of(invalid[0])
                if rects:
                    self._reveal(rects[0])
                return self._reaction(
                    changed=True, message="Fill in this field correctly to submit."
                )
        found = forms.submission(
            form,
            submitter,
            document_url=self.url,
            base_url=self.base_url,
            coordinates=coordinates,
        )
        if found is None:
            return self._reaction()
        return self._reaction(
            navigate=self._request(
                found.method, found.url, found.body, found.content_type
            )
        )

    def _link_target(self, element: Any) -> str | None:
        """The name of the browsing context a link opens in, ``None`` for
        this one: its ``target`` or else that of ``<base target>``."""
        value = element.get_attribute("target")
        if value is None:
            base = self.document.query_selector("base[target]")
            value = None if base is None else base.get_attribute("target")
        if not value or value.lower() in ("_self", "_top", "_parent"):
            return None
        return value[:_MAX_TARGET].encode("utf-8", "replace").decode("utf-8")

    def _follow(self, url: str, target: str | None = None) -> dict[str, Any]:
        if url.lower().startswith("javascript:"):
            return self._reaction(message="JavaScript is not supported yet.")
        if target is not None:
            return self._reaction(navigate=self._request("GET", url, target=target))
        parts = urldefrag(url)
        if "#" in url and parts.url == urldefrag(self.url).url:
            self._left = self.scroll_position()
            self.url = url
            self._go_to_fragment(parts.fragment)
            return self._reaction(changed=True)
        return self._reaction(navigate=self._request("GET", url))

    def _go_to_fragment(self, fragment: str) -> None:
        """Set ``:target`` and scroll to it (HTML "scroll to the fragment")."""
        target = None
        if fragment:
            for name in (fragment, unquote(fragment)):
                for element in _elements(self.document):
                    if element.get_attribute("id") == name or (
                        _is_html(element, "a") and element.get_attribute("name") == name
                    ):
                        target = element
                        break
                if target is not None:
                    break
        top = not fragment or (target is None and unquote(fragment).lower() == "top")
        if dom.target_element(self.document) is not target:
            dom.set_target_element(self.document, target)
            self._dirty()
        if target is not None:
            # As Chrome: where it is drawn now, so a sticky heading that is
            # stuck does not scroll back; a fixed box is in view anywhere.
            index = self._index()
            rects = [] if index.is_fixed(target) else index.rects_of(target)
            if rects:
                self._clamp_scroll(self._scroll_x, rects[0].y)
        elif top:
            self._clamp_scroll(0.0, 0.0)


def _movement(before: tuple, after: tuple) -> tuple[int, int] | None:
    """How far, in device pixels, the frame drawn for ``before`` moves to be
    that for ``after``; ``None`` when only painting all of it will do."""
    width, height, scale, x, y = after[:5]
    if before[2] != scale or before[6:] != after[6:]:
        return None
    dx = round(x * scale) - round(before[3] * scale)
    dy = round(y * scale) - round(before[4] * scale)
    if not (-width < dx < before[0] and -height < dy < before[1]):
        return None
    return dx, dy


# The most rectangles that stay in the view a frame names, and how far a probe
# scrolls to see whether a box does, in device pixels.
_MAX_FIXED = 32
_PROBE = 4


def _fixed_rects(
    scopes: list[Any],
    places: list[tuple[int, int]],
    position: tuple[float, float],
    offset: tuple[int, int],
    frame: tuple[int, int, float],
    view: tuple[int, int],
) -> list[list[int]]:
    """The rectangles of the frame that stay in the view as the page scrolls on:
    ``[x, y, width, height, axes]`` in device pixels, ``axes`` 1 for sideways,
    2 for up and down, 3 for both.

    A shell that moves the frame's pixels keeps these where they are (ADR 0051).
    One that would cover most of the view is left out: moving it is less wrong
    than a page that does not move at all.
    """
    width, height, scale = frame
    x, y = position
    step = _PROBE / scale
    found: list[list[int]] = []
    for scope, place in zip(scopes, places, strict=True):
        if scope.area is None or scope.background:
            continue
        across = scope.shift(x + step, y, scale)[0] - place[0]
        down = scope.shift(x, y + step, scale)[1] - place[1]
        axes = (1 if across == _PROBE else 0) | (2 if down == _PROBE else 0)
        if not axes:
            continue
        a = scope.area
        left = max(0, math.floor(a[0] * scale) + place[0] - offset[0])
        top = max(0, math.floor(a[1] * scale) + place[1] - offset[1])
        right = min(width, math.ceil(a[2] * scale) + place[0] - offset[0])
        bottom = min(height, math.ceil(a[3] * scale) + place[1] - offset[1])
        if right <= left or bottom <= top:
            continue
        if (right - left) * (bottom - top) > view[0] * view[1] // 2:
            continue
        found.append([left, top, right - left, bottom - top, axes])
    return found[:_MAX_FIXED]


def _unmoved(marked: tuple[list[_Shifted], ...]) -> tuple[Any, ...]:
    """The marked rectangles where they are in the page, to compare frames by."""
    return tuple(
        tuple(
            (
                round(rect.x - dx, 2),
                round(rect.y - dy, 2),
                round(rect.width, 2),
                round(rect.height, 2),
            )
            for rect, (dx, dy) in group
        )
        for group in marked
    )


def _left_behind(
    scopes: list[Any],
    before: tuple[list[tuple[int, int]], list[tuple[Rect, tuple[int, int]]]],
    after: tuple[list[tuple[int, int]], list[tuple[Rect, tuple[int, int]]]],
    moved: tuple[int, int],
    scrolled: bool,
    offset: tuple[int, int],
    frame: tuple[int, int, float],
) -> list[tuple[int, int, int, int]] | None:
    """What moving a frame by ``moved`` leaves wrong besides the strips: the
    old and the new places of everything that did not move with the page. In
    device pixels of the new frame, whose top left is ``offset``; ``None``
    when only painting all of it will do.

    ``before`` and ``after`` are the device shift of each of ``scopes`` and of
    each marked rectangle. A pixel is right after the move if what it shows has
    the same shift as before.
    """
    width, height, scale = frame
    margin = math.ceil(3.0 * scale) + 1  # focus rings and anti-aliasing
    found: list[tuple[int, int, int, int]] = []

    def add(box: tuple[float, float, float, float], shift: tuple[int, int]) -> None:
        dx, dy = shift[0] - offset[0], shift[1] - offset[1]
        left = max(0, math.floor(box[0] * scale) + dx - margin)
        top = max(0, math.floor(box[1] * scale) + dy - margin)
        right = min(width, math.ceil(box[2] * scale) + dx + margin)
        bottom = min(height, math.ceil(box[3] * scale) + dy + margin)
        if right > left and bottom > top:
            found.append((left, top, right - left, bottom - top))

    for scope, old, new in zip(scopes, before[0], after[0], strict=True):
        if old == new and not (scope.background and scrolled):
            continue
        if scope.area is None:
            return None
        add(scope.area, old)
        add(scope.area, new)
    for (old_rect, old), (new_rect, new) in zip(before[1], after[1], strict=True):
        if old != new:
            # These rectangles are where they are drawn: no shift to add.
            for rect in (old_rect, new_rect):
                add((rect.x, rect.y, rect.right, rect.bottom), (0, 0))
    found = _merged(found)
    area = sum(r[2] * r[3] for r in found)
    area += abs(moved[0]) * height + abs(moved[1]) * width
    return None if area > width * height // 2 else found


def _merged(
    rects: list[tuple[int, int, int, int]],
) -> list[tuple[int, int, int, int]]:
    """``rects`` with those that one rectangle holds about as well made one."""
    found: list[tuple[int, int, int, int]] = []
    for rect in rects:
        left, top, across, down = rect
        right, bottom = left + across, top + down
        number = 0
        while number < len(found):
            a, b, w, h = found[number]
            x0, y0 = min(left, a), min(top, b)
            x1, y1 = max(right, a + w), max(bottom, b + h)
            if (x1 - x0) * (y1 - y0) <= (right - left) * (bottom - top) + w * h:
                left, top, right, bottom = x0, y0, x1, y1
                del found[number]
                number = 0
            else:
                number += 1
        found.append((left, top, right - left, bottom - top))
    return found


def _uncovered(
    size: tuple[int, int], old: tuple[int, int], dx: int, dy: int
) -> list[tuple[int, int, int, int]]:
    """The device rectangles of a frame of ``size`` that moving a frame of
    ``old`` size by ``(dx, dy)`` leaves to be painted."""
    width, height = size
    left, top = max(0, -dx), max(0, -dy)
    right, bottom = min(width, old[0] - dx), min(height, old[1] - dy)
    found = []
    if top:
        found.append((0, 0, width, top))
    if bottom < height:
        found.append((0, bottom, width, height - bottom))
    if left:
        found.append((0, top, left, bottom - top))
    if right < width:
        found.append((right, top, width - right, bottom - top))
    return found


def _grown(view: int, margin: float, scale: float, length: int) -> int:
    """How many device pixels a frame has along one axis of a page ``length``
    long, for a view of ``view`` with ``margin`` CSS pixels more."""
    return min(view + round(margin * scale), max(view, length))


def _device_rect(
    rect: Rect, x: float, y: float, scale: float, width: int, height: int
) -> tuple[int, int, int, int] | None:
    """The part of a frame at ``(x, y)`` that painting ``rect`` can have changed."""
    left = max(0, math.floor((rect.x - x) * scale) - 1)
    top = max(0, math.floor((rect.y - y) * scale) - 1)
    right = min(width, math.ceil((rect.right - x) * scale) + 1)
    bottom = min(height, math.ceil((rect.bottom - y) * scale) + 1)
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def _reverse(
    rows: list[list[list[Any]]], rects: list[Rect], start: int, *, toggle: bool = False
) -> None:
    """Set the reverse flag of the cells ``rects`` cover, in grid data, or with
    ``toggle`` turn it over."""
    for rect in rects:
        c0 = max(0, round(rect.x / 8.0))
        c1 = max(c0 + 1, round(rect.right / 8.0))
        r0 = round(rect.y / 16.0) - start
        r1 = max(r0 + 1, round(rect.bottom / 16.0) - start)
        for row in rows[max(0, r0) : max(0, r1)]:
            for column in range(c0, min(c1, len(row))):
                flags = row[column][3]
                row[column][3] = flags ^ 16 if toggle else flags | 16
