"""The right-click menu of the Wayland window (ADR 0048).

A right press, the Menu key or Shift+F10 asks the page what is there, on its
engine's thread. The answer comes back to :meth:`ContextMenu.answer` and is
shown as the window's lists are, at the pointer. An item that needs the page or
the navigator runs on that thread too.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .._context import Entry, act, entries
from ._menu import _item

if TYPE_CHECKING:
    from ._tabs import Tab
    from .browser import WaylandBrowser

__all__ = ["CONTEXT", "ContextMenu"]

CONTEXT = "context"  # the list's name


class ContextMenu:
    """The context menu of ``browser``."""

    def __init__(self, browser: WaylandBrowser) -> None:
        self.browser = browser
        self._token = 0  # of the latest question; anything else drops it

    def forget(self) -> None:
        """Drop a question under way: what it was asked about has changed."""
        self._token += 1

    def press(self) -> None:
        """A right press, which also moves an open menu."""
        browser = self.browser
        region, point = browser._region()
        if region == "list":
            return
        browser.close_popup()
        if region == "page" and browser._pressed is None:
            browser.focus_page()
            self._ask(point, browser._pointer)

    def key(self) -> None:
        """The Menu key or Shift+F10: the menu of the focused element."""
        browser = self.browser
        if browser.popup is not None and browser.popup["menu"] == CONTEXT:
            browser.close_popup()
        elif browser.focus == "page":
            browser.close_popup()
            self._ask(None, None)

    def _ask(
        self, point: tuple[float, float] | None, at: tuple[float, float] | None
    ) -> None:
        browser = self.browser
        self._token += 1
        token = self._token
        paste = browser.display.clipboard.available

        def ask(worker: Any) -> None:
            page = worker.navigator.page
            if page is None:
                return
            found = page.context_at(*(point or ()))
            opener = worker.navigator.shown_url
            menu = entries(found, worker.navigator, opener, paste=paste)
            worker.deliver("on_page_reaction", found["reaction"], None)
            worker.deliver("on_context", token, at, page, opener, found, menu)

        worker = browser.tab.worker
        worker.post(worker.run_job, lambda: ask(worker))

    def answer(
        self,
        tab: Tab,
        token: int,
        at: tuple[float, float] | None,
        page: Any,
        opener: str | None,
        found: dict[str, Any],
        menu: list[Entry],
    ) -> None:
        browser = self.browser
        if token != self._token or tab is not browser.tab or browser.closing:
            return
        if browser.popup is not None or browser.help_open:
            return
        options = [
            _item(
                entry.label,
                disabled=not entry.enabled,
                do=self._do(entry.action, page, opener, found),
                separator=not entry.action,
            )
            for entry in menu
        ]
        current = -1
        if at is None:  # by a key: at the element, on the first item
            frame = browser.page_frame
            scroll = (0.0, 0.0)
            if frame is not None:
                scroll = frame["scroll_x"], frame["scroll_y"]
            zoom = tab.zoom
            at = (
                (found["x"] - scroll[0]) * zoom,
                (found["y"] - scroll[1]) * zoom + browser._page_top(),
            )
            current = next((i for i, o in enumerate(options) if not o["disabled"]), -1)
        browser._open_at(options, at, current, CONTEXT)

    def _do(
        self, action: str, page: Any, opener: str | None, found: dict[str, Any]
    ) -> Callable[[], None]:
        browser = self.browser

        def run() -> None:
            if action in ("back", "forward", "reload"):
                browser.command(action)
            elif action == "save-page":
                browser.ask_to_save()
            elif action == "select-all":
                browser._page("select_all")
            elif action in ("cut", "copy"):
                browser.copying.take(action)
            elif action == "paste":
                browser.copying.paste()
            else:
                self._target(action, page, opener, found)

        return run

    def _target(
        self, action: str, page: Any, opener: str | None, found: dict[str, Any]
    ) -> None:
        """Open, save or copy a link or an image, on the page's thread."""
        downloads = self.browser.downloads
        worker = self.browser.tab.worker

        def job() -> None:
            navigator = worker.navigator
            if navigator.page is not page:
                worker.deliver("on_message", "The page changed")
                return
            kind, value = act(action, found, page, navigator, opener, downloads)
            if kind == "open":
                worker.deliver("on_open_tab", value, opener, True)
            elif kind == "copy":
                worker.deliver("on_context_copy", value)
            else:
                worker.deliver("on_message", value)

        worker.post(worker.run_job, job)
