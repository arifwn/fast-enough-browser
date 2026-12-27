"""The window browser (ADR 0043, "The desktop front end").

One window drawn by the shell: a bar of controls, which is a document of the
browser's own, and the page below it. Both are frames of pixels from engine
threads (:mod:`._workers`); this module composes them, turns the compositor's
input into page input and never waits for an engine.

At most one frame of the page and one of the controls are being rendered at any
time. What changes meanwhile is remembered and drawn by the next one; the
window shows the last frames, cut or padded to its size.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from importlib import resources
from typing import TYPE_CHECKING, Any

from fastenough.driver.downloads import Downloads
from fastenough.driver.save import SaveError
from fastenough.net import Session
from fastenough.utils.frames import apply_moved

from .._downloads import RUNNING, quit_warning
from .._factory import MAX_TABS
from .._saving import CHOICES, save_page, saved_text
from ..loop import EventLoop, Timer
from ._compose import Canvas
from ._context import CONTEXT, ContextMenu
from ._copying import Copying, Want
from ._menu import items, zoom_step
from ._scrollbar import STRIP, Bar, bars
from ._scrolling import blit_moved, drawn_at, limits, offset, view_of
from ._seat import (
    AXIS_HORIZONTAL,
    AXIS_VERTICAL,
    BTN_LEFT,
    BTN_MIDDLE,
    BTN_RIGHT,
    KeyEvent,
    PointerFrame,
)
from ._tabs import TABS_HEIGHT, Tab, shown_tabs, title_of
from ._window import ResizeEdge, ToplevelState
from ._workers import ControlsWorker, PageWorker, SharedPages
from ._xkb import MOD_CONTROL, MOD_MOD1, MOD_SHIFT

if TYPE_CHECKING:
    from ._display import Display

__all__ = ["BAR_HEIGHT", "MARGIN", "WaylandBrowser"]

# CSS pixels, as in data/controls.html.
BAR_HEIGHT = 46
MARGIN = 24  # the shadow around the window
_RADIUS = 10
_BACKGROUND = {"light": (255, 255, 255), "dark": (30, 30, 30)}
_RETRY = 0.02

# The parts of the controls document: where each is in it. The tab strip is at
# the top, TABS_HEIGHT high, and the bar below it.
_BAR_TOP = TABS_HEIGHT
_STATUS_TOP, _STATUS_HEIGHT = 84, 22
_FIND_TOP, _FIND_WIDTH, _FIND_HEIGHT = 106, 360, 44
_LIST_TOP, _LIST_WIDTH, _ITEM_HEIGHT, _ITEMS = 150, 320, 26, 13
_HELP_TOP, _HELP_WIDTH, _HELP_HEIGHT = 436, 600, 342
_ZOOM_IN = frozenset({"plus", "equal", "KP_Add"})
_ZOOM_OUT = frozenset({"minus", "underscore", "KP_Subtract"})
_SENTINEL = bytes((1, 2, 3))  # the document's background, around the bubble

# Scrolling, in CSS pixels.
_LINE = 40.0
_NOTCH = 53.0  # one step of a wheel
# What of a frame the scroll bars show.
_BAR_KEYS = ("content_width", "content_height", "scroll_x", "scroll_y")
_FAR = 1e9
# A render running this long is stopped if what it draws is out of view.
_PATIENCE = 0.03
# How much of the page around the view frames are drawn with, as a part of the
# view's height on average above and below; most of it ahead of the scroll.
_MARGIN = 0.5
_AHEAD = 1.5
# How long after a frame, with nothing else going on, the margins are drawn.
_IDLE = 0.08
# Resize zones: this far inside the visible window and outside it.
_GRAB_IN, _GRAB_OUT = 5, 8
_DOUBLE_CLICK = 0.4
# How far apart, in pixels, the presses of a double or triple click may be.
_CLICK_SLOP = 4.0
# A render that takes longer says so in the status bubble.
_SLOW = 0.5
_MESSAGE_TIME = 6.0
_PROGRESS_WIDTH = 22  # the bar under the downloads button, in px

# Linux input-event-codes.h: the side buttons of a mouse.
_BACK_BUTTONS = frozenset({0x113, 0x116})  # BTN_SIDE, BTN_BACK
_FORWARD_BUTTONS = frozenset({0x114, 0x115})  # BTN_EXTRA, BTN_FORWARD

_EDGE_CURSORS = {
    ResizeEdge.TOP: "n_resize",
    ResizeEdge.BOTTOM: "s_resize",
    ResizeEdge.LEFT: "w_resize",
    ResizeEdge.RIGHT: "e_resize",
    ResizeEdge.TOP_LEFT: "nw_resize",
    ResizeEdge.TOP_RIGHT: "ne_resize",
    ResizeEdge.BOTTOM_LEFT: "sw_resize",
    ResizeEdge.BOTTOM_RIGHT: "se_resize",
}
_DRIVER_KEYS = {
    "Return": "Enter",
    "KP_Enter": "Enter",
    "BackSpace": "Backspace",
    "Delete": "Delete",
    "Home": "Home",
    "End": "End",
    "Left": "ArrowLeft",
    "Right": "ArrowRight",
    "Up": "ArrowUp",
    "Down": "ArrowDown",
}


def _of_tab(name: str) -> property:
    """An attribute of the tab shown."""

    def get(browser: WaylandBrowser) -> Any:
        return getattr(browser.tab, name)

    def put(browser: WaylandBrowser, value: Any) -> None:
        setattr(browser.tab, name, value)

    return property(get, put)


class WaylandBrowser:
    """The browser in one window of ``display``, running on ``loop``.

    ``pages(progress)`` returns the page factory and the reason web pages are
    refused, or ``None``; ``controls_pages(progress)`` returns the factory of
    the controls' page; ``refuse(why)`` the navigator's check for a reason.
    """

    url = _of_tab("url")
    title = _of_tab("title")
    message = _of_tab("message")
    loading = _of_tab("loading")
    hover_link = _of_tab("hover_link")
    page_frame = _of_tab("frame")
    focus = _of_tab("focus")
    finding = _of_tab("finding")
    page_worker = _of_tab("worker")
    _query = _of_tab("query")
    _page_busy = _of_tab("busy")
    _page_dirty = _of_tab("dirty")

    def __init__(
        self,
        display: Display,
        loop: EventLoop,
        pages: Callable[..., tuple[Callable[..., Any], str | None]],
        controls_pages: Callable[..., Callable[..., Any]],
        refuse: Callable[[str], Callable[[str], str | None]],
        *,
        width: int = 1100,
        height: int = 750,
        color_scheme: str = "light",
        fonts: str = "system",
        session: Any = None,
        downloads: Any = None,
        state: Any = None,
        unsandboxed: bool = False,
        controls_side: str = "right",
    ) -> None:
        self.display = display
        self.loop = loop
        self.color_scheme = color_scheme
        # Where minimize, maximize and close are: "right", or "left" as on macOS.
        self.controls_side = controls_side
        self.unsandboxed = unsandboxed  # web pages run in this process
        html = resources.files("fastenough.ui.wayland").joinpath("data/controls.html")
        self.fonts = fonts
        self._shared_pages = SharedPages(pages)
        self._refuse = refuse
        self._session = Session() if session is None else session
        # Shared by the tabs; ``downloads`` is the folder, if not the user's,
        # and ``state`` the file that keeps the list (none: in memory).
        self.downloads = Downloads(self._session, downloads, state=state)
        self._downloads_fd = self.downloads.fileno()
        self._confirm_until = 0.0  # a second quit before this one quits
        self.paused = False  # animations
        self._paint_cost = 0.0  # of the last compose and commit
        self.tabs: list[Tab] = []
        self.active = 0
        self._numbers = 0
        self._first = 0  # the first tab the strip shows
        self._closing_workers: list[PageWorker] = []
        self.controls_worker = ControlsWorker(
            self._from_controls, controls_pages, html.read_bytes()
        )
        self.window = display.create_window(
            width=width,
            height=height,
            title="fastenough",
            app_id="fastenough",
            min_size=(360, 240),
            margin=MARGIN,
        )
        self.closing = False

        # The frame of the controls, and what is being rendered.
        self.bar_frame: dict[str, Any] | None = None
        self._canvas: Canvas | None = None
        self._canvas_key: Any = None
        self._bar_busy = False
        self._bar_dirty = True
        self._draw_queued = False
        self._undrawn = False  # something changed since the last commit
        self._stale = True  # the whole canvas has to be composed again
        self._patched: list[tuple[int, int, int, int]] = []  # or only these
        # What the next commit damages: rectangles, or None for everything.
        self._damage: list[tuple[int, int, int, int]] | None = None
        self._timers: dict[str, Timer] = {}

        # What was last told to the controls document.
        self._sent: dict[tuple[str, str], str | None] = {}
        self._changes: list[tuple[str, str, str | None]] = []  # not yet sent

        # Input.
        self._select_all = False  # the next text replaces the field's
        self._pointer = (0.0, 0.0)
        # A scroll bar's thumb held: vertical, where it was taken.
        self._drag: tuple[bool, float] | None = None
        self._composed_offset = (0, 0)  # of the page, at the last compose
        self._serial = 0  # of the last button press
        self._pressed: str | None = None
        self._empty_click = 0.0
        # The last press on a document: when, where, on what and how many.
        self._click: tuple[float, float, float, str, int] = (0.0, 0.0, 0.0, "", 0)
        self._cursor = ""
        self._cursors = {"page": "default", "bar": "default"}
        self._hovering: set[str] = set()  # workers with a move under way
        self._hover_next: dict[str, tuple[float, float]] = {}
        self.popup: dict[str, Any] | None = None  # a select's list, or the menu
        self.help_open = False
        # The last answer to "Save page as".
        self.save_choice = "complete"
        self._menu_dismissed = False  # by the press that is being handled
        self.copying = Copying(self)
        self.context_menu = ContextMenu(self)
        self.tab = self._add_tab()

    # Life

    def start(self, url: str | None) -> None:
        self.display.attach(self.loop, on_error=lambda error: self.quit())
        self.window.on_configure = lambda configure: self.resized()
        self.window.on_scale_change = lambda scale: self.resized()
        self.window.on_frame = self._frame_done
        self.window.on_close = self.request_quit
        self.loop.add_reader(self._downloads_fd, self._downloads_ready)
        seat = self.display.seat
        seat.on_pointer_frame = self._pointer_frame
        seat.on_key = self._key
        self.controls_worker.start()
        self.tab.worker.start()
        side = "left" if self.controls_side == "left" else None
        for group in ("barwindow", "tabwindow"):
            self._set(group, "data-side", side)
        self._strip()
        if self.unsandboxed:
            self._set("unsandboxed", "hidden", None)
        if url:
            self.open(url)
        else:
            self.focus_address()
        if self.downloads.list():  # kept from the last run
            self.show_downloads()
        if self.downloads.warning:
            self.say(self.downloads.warning)
        self.display.flush()

    def close(self) -> None:
        self.closing = True
        for timer in self._timers.values():
            timer.cancel()
        workers = [tab.worker for tab in self.tabs] + self._closing_workers
        for worker in workers:
            worker.shutdown()
        for worker in workers:
            worker.close()
        self._shared_pages.close()
        self.loop.remove_reader(self._downloads_fd)
        self.downloads.close()
        self.controls_worker.close()
        self.window.close()

    def request_quit(self) -> None:
        """The user asked to quit: with downloads running, ask again first,
        as quitting stops them."""
        running = self.downloads.active
        if running and self.loop.time() >= self._confirm_until:
            self._confirm_until = self.loop.time() + _MESSAGE_TIME
            downloads = self.downloads
            warning = quit_warning(downloads.list(), downloads.persistent)
            self.say(warning[0].upper() + warning[1:])
            return
        self.quit()

    def quit(self) -> None:
        self.closing = True
        self.loop.stop()

    def _from_tab(self, tab: Tab, name: str, *args: Any) -> None:
        """Called on a tab's thread."""
        self.loop.call_soon_threadsafe(self._tell, tab, name, args)

    def _tell(self, tab: Tab, name: str, args: tuple[Any, ...]) -> None:
        if not tab.closed:
            getattr(self, name)(tab, *args)

    def _from_controls(self, name: str, *args: Any) -> None:
        """Called on the controls' thread."""
        if name == "on_message":
            name = "say"
        self.loop.call_soon_threadsafe(getattr(self, name), *args)

    # Tabs

    def _add_tab(self) -> Tab:
        self._numbers += 1
        tab = Tab(self._numbers)
        tab.worker = PageWorker(
            lambda name, *args: self._from_tab(tab, name, *args),
            self._shared_pages,
            self._refuse,
            session=self._session,
            downloads=self.downloads,
            color_scheme=self.color_scheme,
            fonts=self.fonts,
        )
        self.tabs.append(tab)
        return tab

    def new_tab(
        self,
        request: dict[str, Any] | None = None,
        opener: str | None = None,
        *,
        background: bool = False,
    ) -> Tab | None:
        """Open a tab: an empty one with the address focused, or one for the
        navigation ``request`` of a page, judged by that page (``opener``)."""
        if len(self.tabs) >= MAX_TABS:
            self.say(f"no more than {MAX_TABS} tabs")
            return None
        before = self._page_top()
        tab = self._add_tab()
        tab.worker.start()
        if request is not None:
            tab.url, tab.loading = request["url"], True
            tab.worker.post(tab.worker.load, request, opener)
        if self._page_top() != before:
            self._moved()
        if background:
            self.say("Opened in a new tab")
            self._strip()
        else:
            self.show_tab(len(self.tabs) - 1)
            if request is None:
                self.focus_address()
        self._pump()
        return tab

    def close_tab(self, tab: Tab | None = None) -> None:
        """Close a tab; closing the last one quits, as browsers do."""
        tab = self.tab if tab is None else tab
        if tab.closed:
            return
        if len(self.tabs) == 1:
            self.request_quit()
            return
        before = self._page_top()
        index = self.tabs.index(tab)
        shown = tab is self.tab
        if shown:
            self._leave_tab()
        tab.closed = True
        tab.worker.shutdown()
        self._closing_workers.append(tab.worker)
        self._closing_workers = [w for w in self._closing_workers if w.alive]
        self._cancel_timer(f"message-{tab.number}")
        del self.tabs[index]
        if index < self.active or self.active >= len(self.tabs):
            self.active -= 1
        if self._page_top() != before:
            self._moved()
        if shown:
            self.tab = self.tabs[self.active]
            self._enter_tab()
        else:
            self._strip()
        self._pump()

    def show_tab(self, index: int) -> None:
        if not 0 <= index < len(self.tabs) or self.tabs[index] is self.tab:
            return
        self._leave_tab()
        self.active = index
        self.tab = self.tabs[index]
        self._enter_tab()

    def step_tab(self, step: int) -> None:
        self.show_tab((self.active + step) % len(self.tabs))

    def _numbered(self, number: int) -> Tab | None:
        return next((tab for tab in self.tabs if tab.number == number), None)

    def _leave_tab(self) -> None:
        """Forget what belongs to the window and not to the tab shown."""
        self.close_popup()
        self._tell_clock(self.tab, False)
        self._cancel_timer("slow")
        self.tab.slow = False
        self.tab.hover_link = None
        self._pressed = None
        self._hover_next.pop("page", None)
        self._hovering.discard("page")

    def _enter_tab(self) -> None:
        """Show the tab that became the shown one, as it was left."""
        tab = self.tab
        self.window.set_title(self._window_title())
        address = tab.url if tab.draft is None else tab.draft
        self._set("address", "#value", address, force=True)
        self._set_buttons()
        self._set("find", "hidden", None if tab.finding else "")
        self._set("query", "#value", tab.query, force=True)
        self._set("count", "#text", tab.count)
        self._select("address", False)
        self._select("query", False)
        if tab.focus == "page":
            self._set("address", "#blur", None, force=True)
        else:
            element = "query" if tab.focus == "find" else "address"
            self._set(element, "#focus", None, force=True)
            self._select(element, tab.focus == "address" and tab.draft is None)
        if tab.frame_key != self._frame_key():
            tab.dirty = True
        self._strip()
        self._update_status()
        self._damage = None
        self._schedule_draw()
        self._pump()
        if tab.busy:
            self._after("slow", _SLOW, self._render_is_slow)

    def _strip(self) -> None:
        """Tell the controls which tabs the strip shows."""
        # The window's buttons are in the topmost row only.
        self._set("barwindow", "hidden", "" if len(self.tabs) > 1 else None)
        first, shown = shown_tabs(
            self.window.width, len(self.tabs), self.active, self._first
        )
        self._first = first
        for slot in range(MAX_TABS):
            element = f"tab{slot}"
            if slot >= shown or len(self.tabs) < 2:
                self._set(element, "hidden", "")
                continue
            tab = self.tabs[first + slot]
            self._set(element, "hidden", None)
            self._set(element, "data-active", "" if tab is self.tab else None)
            self._set(f"busy{slot}", "hidden", None if tab.loading else "")
            self._set(f"label{slot}", "#text", title_of(tab)[:200])
            self._set(f"name{slot}", "href", f"fastenough:tab?{tab.number}")
            self._set(f"x{slot}", "href", f"fastenough:tabclose?{tab.number}")
        for element, index in (("earlier", first - 1), ("later", first + shown)):
            there = 0 <= index < len(self.tabs)
            href = f"fastenough:tab?{self.tabs[index].number}" if there else None
            self._set(element, "href", href)
            self._set(element, "hidden", None if there else "")

    def _page_top(self) -> int:
        """Where the page begins: below the strip, if there is one, and the bar."""
        return (TABS_HEIGHT if len(self.tabs) > 1 else 0) + BAR_HEIGHT

    def _moved(self) -> None:
        """The strip appeared or went away."""
        for tab in self.tabs:
            tab.dirty = True
        self._damage = None
        self._schedule_draw()

    def _window_title(self) -> str:
        name = self.title or self.url
        return f"{name} - fastenough" if name else "fastenough"

    def _after(self, name: str, delay: float, callback: Callable[[], None]) -> None:
        """A named timer, replacing the one of that name."""
        self._cancel_timer(name)
        self._timers[name] = self.loop.call_later(delay, callback)

    def _cancel_timer(self, name: str) -> None:
        timer = self._timers.pop(name, None)
        if timer is not None:
            timer.cancel()

    # Navigation

    def open(self, source: str, tab: Tab | None = None) -> None:
        """Go to what the user typed or gave: a URL or a file path."""
        from ..dump import _target

        source = source.strip()
        if not source or source == "-":
            return
        try:
            url = _target(source)
        except (OSError, ValueError) as error:
            self.say(str(error), tab)
            return
        tab = self.tab if tab is None else tab
        tab.url = url
        tab.message = ""
        tab.draft = None
        if tab is self.tab:
            self._set("address", "#value", url, force=True)
        if tab.busy:
            tab.worker.cancelled.set()
        if tab is self.tab:
            self._settle_scroll()
        tab.worker.post(tab.worker.load, url)

    def _leave_page_render(self) -> None:
        """Stop a frame of a page that is about to be left."""
        if self._page_busy:
            self.page_worker.cancelled.set()

    def command(self, name: str) -> None:
        """A button of the controls, or its key."""
        if name == "close":
            self.request_quit()
        elif name == "minimize":
            self.window.set_minimized()
        elif name == "maximize":
            state = self.window.configure_state
            if state is not None and state.maximized:
                self.window.unset_maximized()
            else:
                self.window.set_maximized()
        elif name in ("back", "forward", "reload", "stop"):
            self.message = ""
            if name != "stop":
                self._settle_scroll()  # history keeps where the page was
            if name == "stop":
                self.page_worker.cancelled.set()
            else:
                self._leave_page_render()
            self.page_worker.post(self.page_worker.command, name)
        elif name == "menu":
            if not self._menu_dismissed:
                self.open_menu()
        elif name == "downloads":
            if not self._menu_dismissed:
                self.open_menu("downloads")
        elif name == "new-tab":
            self.new_tab()
        elif name.startswith(("tab?", "tabclose?")):
            kind, _, number = name.partition("?")
            tab = self._numbered(int(number)) if number.isdigit() else None
            if tab is None:
                return
            if kind == "tab":
                self.show_tab(self.tabs.index(tab))
            else:
                self.close_tab(tab)
        elif name.startswith("find-"):
            if name == "find-close":
                self.close_find()
            else:
                self._find_next(backwards=name == "find-previous")
        elif name.startswith("choose?") and self.popup is not None:
            slot = name.removeprefix("choose?")
            if slot.isdigit():
                self._choose(self.popup["top"] + int(slot))

    # From the workers

    def on_page(
        self, tab: Tab, url: str, title: str, status: int, error: str | None
    ) -> None:
        tab.url, tab.title = url, title
        if tab.focus != "address":
            tab.draft = None  # typed there and left behind
        tab.fonts = self.fonts
        tab.progress = ""
        tab.hover_link = None
        tab.page_number += 1
        tab.asked, tab.early = None, (0.0, 0.0)
        tab.drawn = tab.told = tab.moves
        tab.element = False
        tab.finding, tab.query, tab.count = False, "", ""
        if tab.focus == "find":
            tab.focus = "page"
        tab.dirty = True
        if error or status >= 400:
            self.say(error or f"HTTP status {status}", tab)
        if tab is self.tab:
            self.close_popup()
            self._set("find", "hidden", "")
            self._set("query", "#value", "", force=True)
            self._set("count", "#text", "")
            self.window.set_title(self._window_title())
            if self.focus != "address":
                self._set("address", "#value", url, force=True)
        self._strip()
        self._pump()

    def on_page_changed(self, tab: Tab) -> None:
        """Resources arrived for the page shown: draw it again."""
        tab.dirty = True
        self._pump()

    def on_url(self, tab: Tab, url: str) -> None:
        if url != tab.url:
            tab.url = url
            if tab.focus != "address":
                tab.draft = None
            if tab is self.tab and tab.focus != "address":
                self._set("address", "#value", url, force=True)
                self._pump()

    def on_state(
        self, tab: Tab, loading: bool, navigating: bool, back: bool, forward: bool
    ) -> None:
        tab.loading, tab.back, tab.forward = loading, back, forward
        tab.navigating = navigating
        if not loading:
            tab.progress = ""
        elif not tab.progress:
            tab.progress = f"Loading {tab.url}"
        self._strip()
        if tab is self.tab:
            self._set_buttons()
            self._update_status()
        else:
            self._pump()

    def _set_buttons(self) -> None:
        tab = self.tab
        for name, possible in (("back", tab.back), ("forward", tab.forward)):
            self._set(name, "href", f"fastenough:{name}" if possible else None)
        self._set("stop", "hidden", None if tab.loading else "")
        self._set("reload", "hidden", "" if tab.loading else None)

    def on_progress(self, tab: Tab, url: str, done: int) -> None:
        size = f" ({done // 1024} KiB)" if done else ""
        tab.progress = f"Loading {url}{size}"
        if tab is self.tab:
            self._update_status()

    def on_message(self, tab: Tab, message: str) -> None:
        tab.message = message
        self._after(
            f"message-{tab.number}", _MESSAGE_TIME, lambda: self._forget_message(tab)
        )
        if tab is self.tab:
            self._update_status()

    def say(self, message: str, tab: Tab | None = None) -> None:
        """Show ``message`` in the status bubble of a tab, or the shown one."""
        self.on_message(self.tab if tab is None else tab, message)

    def _forget_message(self, tab: Tab) -> None:
        tab.message = ""
        if tab is self.tab:
            self._update_status()

    def on_context(self, tab: Tab, token: int, *answer: Any) -> None:
        """What the page says is under a right press."""
        self.context_menu.answer(tab, token, *answer)

    def on_context_copy(self, tab: Tab, text: str) -> None:
        """An address, or a link's text, to put on the clipboard."""
        if tab is self.tab:
            self.copy_text(text)

    def on_open_tab(
        self, tab: Tab, request: dict[str, Any], opener: str | None, background: bool
    ) -> None:
        """A link with a ``target``, or one opened in a background tab."""
        # A tab that is not shown does not take the window away.
        self.new_tab(request, opener, background=background or tab is not self.tab)

    def on_input_done(self, tab: Tab) -> None:
        tab.inputs = max(0, tab.inputs - 1)

    def on_render_interrupted(self, tab: Tab) -> None:
        """The render was cut short for a newer scroll: it is asked again."""
        tab.interrupted = True

    def on_page_frame(self, tab: Tab, frame: dict[str, Any] | None) -> None:
        tab.busy = False
        shown = tab is self.tab
        # Said only once the frame is in: saying it starts the next render.
        slow = False
        if shown:
            self._cancel_timer("slow")
            slow, tab.slow = tab.slow, False
        if frame is None and tab.extending and tab.interrupted:
            # An extension that gave way: what is held stays, on both sides.
            tab.interrupted = tab.extending = False
            if slow:
                self._update_status()
            self._pump()
            return
        lost, tab.lost = tab.lost, frame is None
        cut, tab.interrupted = tab.interrupted, frame is None and tab.interrupted
        if frame is None:
            if not cut:  # stopped: not asked for again
                tab.drawn = tab.posted_moves
        else:
            previous = tab.frame
            if not self._move_frame(tab, previous, frame):
                # Its pixels are not what the engine moved: ask for all.
                tab.lost = tab.dirty = True
                self._pump()
                return
            tab.frame = frame
            tab.drawn = tab.posted_moves
            if tab.moves == tab.posted_moves:
                tab.asked = None
            elif tab.asked is not None:
                # Keep what was scrolled since it was asked for.
                tab.asked = self._clamped(
                    frame,
                    (
                        frame["scroll_x"] + tab.asked[0] - tab.posted_from[0],
                        frame["scroll_y"] + tab.asked[1] - tab.posted_from[1],
                    ),
                )
            if tab.early != (0.0, 0.0) and frame.get("page") == tab.page_number:
                (dx, dy), tab.early = tab.early, (0.0, 0.0)
                self._scroll_tab(tab, dx, dy)
            if shown:
                moved = offset(frame, tab.asked) != (0, 0)
                if moved or self._composed_offset != (0, 0):
                    self._damage_view(frame)
                else:
                    self._damage_page(previous, frame)
                if lost:
                    # The window may lack what the engine's damage leaves out.
                    self._damage = None
                    self._schedule_draw()
        if slow:
            self._update_status()
        self._pump()
        if (
            frame is not None
            and shown
            and tab.extensions < 2
            and not tab.busy
            and not tab.lost
            and self._reaches_further(frame)
        ):
            self._after("extend", _IDLE, self._extend)

    def _reaches_further(self, frame: dict[str, Any]) -> bool:
        """Whether there is more of the page than the view for margins."""
        width, height = limits(frame)
        return _MARGIN > 0.0 and (width > 0.0 or height > 0.0)

    def _damage_view(self, frame: dict[str, Any]) -> None:
        """All the page area and the bars have to be composed again."""
        area = (0, 0, *view_of(frame)[2:])
        if not self._damage_rects([area, *self._strips()]):
            self._schedule_draw()

    # Scrolling

    def shown_position(self) -> tuple[float, float]:
        """Where the window shows the page of the tab shown, which its frame
        may not have reached yet."""
        return self._position(self.tab)

    def _position(self, tab: Tab) -> tuple[float, float]:
        """Where the page is shown."""
        if tab.asked is not None:
            return tab.asked
        frame = tab.frame
        if frame is None:
            return 0.0, 0.0
        return frame["scroll_x"], frame["scroll_y"]

    def _clamped(
        self, frame: dict[str, Any], at: tuple[float, float]
    ) -> tuple[float, float]:
        width, height = limits(frame)
        return max(0.0, min(at[0], width)), max(0.0, min(at[1], height))

    def _scroll_tab(self, tab: Tab, dx: float, dy: float) -> None:
        x, y = self._position(tab)
        self._move_to(tab, x + dx, y + dy)

    def _move_to(self, tab: Tab, x: float, y: float) -> None:
        """The user scrolls the page to ``(x, y)``: the window shows it at
        once and the engine's frame for it follows."""
        frame = tab.frame
        if frame is None or frame.get("page") != tab.page_number:
            # Nothing of this page to move yet: applied to its first frame.
            was = self._position(tab) if frame is None else (0.0, 0.0)
            tab.early = tab.early[0] + x - was[0], tab.early[1] + y - was[1]
            return
        at = self._clamped(frame, (x, y))
        if at == self._position(tab):
            return
        tab.down = at[1] >= self._position(tab)[1]
        tab.asked = at
        tab.moves += 1
        self._cancel_timer("extend")
        if tab is self.tab:
            self._damage_view(frame)
            if tab.busy and tab.extending:
                tab.worker.interrupt()
            else:
                self._interrupt_stale(tab, frame)
        self._pump()

    def _interrupt_stale(self, tab: Tab, frame: dict[str, Any]) -> None:
        """Stop a slow render of a place that is by now out of view, unless the
        one before it was stopped too."""
        if not tab.busy or tab.interrupted or tab.asked is None:
            return
        if self.loop.time() - tab.posted_at < _PATIENCE:
            return
        scale = frame["scale"]
        gone = (
            abs(tab.asked[0] - tab.posted_from[0]) * scale >= frame["width"]
            or abs(tab.asked[1] - tab.posted_from[1]) * scale >= frame["height"]
        )
        if gone:
            tab.worker.interrupt()

    def _settle_scroll(self) -> None:
        """Have the engine scroll where the window is, before an input or a
        command that depends on it."""
        tab = self.tab
        if tab.moves != tab.told and tab.asked is not None:
            tab.told = tab.moves
            worker = tab.worker
            worker.post(worker.scroll_to, *tab.asked, tab.page_number)

    def _move_frame(
        self, tab: Tab, previous: dict[str, Any] | None, frame: dict[str, Any]
    ) -> bool:
        """Complete a moved frame with the pixels of the one before it.

        ``False`` when that is not the frame the engine moved.
        """
        if "moved" not in frame:
            return True
        size = frame.get("from", (frame["width"], frame["height"]))
        if (
            previous is None
            or previous.get("id") != frame["base"]
            or (previous["width"], previous["height"]) != tuple(size)
        ):
            return False
        pixels = previous["rgba"]
        if not isinstance(pixels, bytearray):
            pixels = bytearray(pixels)
        frame["rgba"] = apply_moved(pixels, frame)
        del frame["rects"]
        return True

    def on_controls_frame(self, frame: dict[str, Any] | None) -> None:
        self._bar_busy = False
        if frame is not None:
            self.bar_frame = frame
            self._damage = None
            self._schedule_draw()
        self._pump()

    def on_page_reaction(
        self, tab: Tab, reaction: dict[str, Any] | None, tag: Any
    ) -> None:
        if isinstance(tag, Want):
            self.copying.answer(reaction, tag)
            return
        shown = tab is self.tab
        if tag == "hover" and reaction is not None:
            tab.element = reaction["focus"] is not None
        if tag == "hover":
            if reaction is not None and reaction["changed"]:
                tab.dirty = True  # a drag moved the selection
            if shown:
                self._hovered("page", reaction)
            self._pump()
            return
        if reaction is None:
            return
        tab.element = reaction["focus"] is not None
        if reaction["options"] is not None and shown:
            self._open_popup(reaction["options"])
        if reaction["message"]:
            self.say(reaction["message"], tab)
        if isinstance(tag, tuple) and not reaction["handled"] and shown:
            self._scroll_key(*tag)
        if tag == "find":
            matches, match = reaction["matches"], reaction["match"]
            tab.count = (
                f"{match + 1}/{matches}" if matches else "0" if tab.query else ""
            )
            if shown:
                self._set("count", "#text", tab.count)
        if reaction["changed"]:
            tab.dirty = True
        self._pump()

    def on_controls_reaction(self, reaction: dict[str, Any] | None, tag: Any) -> None:
        if isinstance(tag, Want):
            self.copying.answer(reaction, tag)
            return
        if tag == "hover":
            if reaction is not None and reaction["changed"]:
                self._bar_dirty = True
                self._unmark(reaction)
            self._hovered("bar", reaction)
            self._pump()
            return
        if reaction is None:
            return
        if reaction["changed"]:
            self._bar_dirty = True
        self._unmark(reaction)
        focus = reaction["focus"]
        value = None if focus is None else focus["value"]
        kind = tag[0] if isinstance(tag, tuple) else tag
        if kind == "down":
            self._bar_pressed(tag[1], focus)
        elif kind == "middle":
            link = reaction["hover_link"] or ""
            number = link.rpartition("?")[2]
            if link.startswith("fastenough:tab") and number.isdigit():
                tab = self._numbered(int(number))
                if tab is not None:
                    self.close_tab(tab)
        elif kind == "submit":
            # The tab whose address it was, even if another is shown by now.
            tab = tag[1]
            if value is not None and not tab.closed:
                if tab is self.tab:
                    self.focus_page()
                tab.focus = "page"
                self.open(value, tab)
        elif kind == "edit":
            tab, field = tag[1], tag[2]
            if value is None or tab.closed:
                pass
            elif field == "address":
                if tab.focus == "address":
                    tab.draft = value
            elif tab.finding and value != tab.query:
                tab.query = value
                if tab is self.tab:
                    self._settle_scroll()
                tab.inputs += 1
                tab.worker.post(tab.worker.input, "find", (value,), {}, "find")
        elif reaction["navigate"] is not None:
            url = reaction["navigate"]["url"]
            if url.startswith("fastenough:"):
                self.command(url.removeprefix("fastenough:"))
        self._pump()

    # Downloads

    def _downloads_ready(self) -> None:
        for event in self.downloads.handle():
            if event["type"] == "download_done":
                self.say(
                    saved_text(event)
                    if event["page"]
                    else f"Downloaded {event['name']}"
                )
            elif event["type"] == "download_failed":
                what = "Saving" if event["page"] else "Download"
                self.say(f"{what} failed: {event['name']}: {event['error']}")
        self.show_downloads()

    def show_downloads(self) -> None:
        """Bring the bar's button and an open downloads list up to date."""
        downloads = self.downloads.list()
        self._set("downloads", "hidden", None if downloads else "")
        running = [d for d in downloads if d["state"] in RUNNING]
        self._set("dltrack", "hidden", None if running else "")
        total = sum(d["total"] or 0 for d in running)
        if running and all(d["total"] for d in running):
            done = sum(d["received"] for d in running) / total
        else:
            done = 0.5  # nobody knows
        width = round(_PROGRESS_WIDTH * min(1.0, done))
        self._set("dlbar", "style", f"width: {width}px")
        popup = self.popup
        if popup is not None and (popup["menu"] or "").startswith("download"):
            rows = self._rows()
            popup["options"] = items(self, popup["menu"])
            popup["current"] = min(popup["current"], len(popup["options"]) - 1)
            popup["top"] = min(popup["top"], len(popup["options"]) - self._rows())
            if rows != self._rows():
                self._damage = None
            self._show_popup()
        self._pump()

    # The controls document

    def _set(
        self, element: str, name: str, value: str | None, *, force: bool = False
    ) -> None:
        """Change the controls document; nothing is sent twice unless forced."""
        key = element, name
        if not force and key in self._sent and self._sent[key] == value:
            return
        self._sent[key] = value
        if not self._changes:
            self.loop.call_soon(self._flush)
        self._changes.append((element, name, value))
        self._bar_dirty = True

    def _flush(self) -> None:
        """Send the controls what changed, before they are drawn or used."""
        if self._changes and not self.closing:
            changes, self._changes = self._changes, []
            worker = self.controls_worker
            worker.post(worker.update, changes)

    def _status_text(self) -> str:
        if self.hover_link is not None:
            return self.hover_link
        if self.tab.progress:
            return self.tab.progress
        if self.tab.slow:
            return "Rendering\u2026"
        return self.message

    def _update_status(self) -> None:
        text = self._status_text()[:300]
        if text:
            self._set("status", "#text", text)
        self._set("status", "hidden", None if text else "")
        self._pump()

    def _bar_height(self) -> int:
        """How much of the controls document has to be drawn."""
        if self.help_open:
            return _HELP_TOP + _HELP_HEIGHT
        if self.popup is not None:
            return _LIST_TOP + _ITEM_HEIGHT * _ITEMS
        if self.finding:
            return _FIND_TOP + _FIND_HEIGHT
        if self._status_text():
            return _STATUS_TOP + _STATUS_HEIGHT
        return _BAR_TOP + BAR_HEIGHT

    # Select lists and the menu

    def _open_popup(self, options: list[dict[str, Any]]) -> None:
        if not options:
            return
        current = next((i for i, o in enumerate(options) if o["selected"]), 0)
        top = self._page_top()
        height = self._rows_in(len(options), top) * _ITEM_HEIGHT
        x, y = self._pointer
        x = max(0.0, min(x, self.window.width - _LIST_WIDTH))
        if y + height > self.window.height:
            y = max(float(top), min(y - height, self.window.height - height))
        self.close_popup()
        self._place_popup(options, int(x), int(y), current, None)

    def _open_at(
        self,
        options: list[dict[str, Any]],
        at: tuple[float, float],
        current: int,
        menu: str,
    ) -> None:
        """A list whose corner is at ``at``, kept inside the window."""
        x = max(0.0, min(at[0], self.window.width - 1.0))
        y = max(0.0, min(at[1], self.window.height - 1.0))
        height = self._rows_in(len(options), 0) * _ITEM_HEIGHT
        if x + _LIST_WIDTH > self.window.width:
            x = max(0.0, x - _LIST_WIDTH)
        if y + height > self.window.height:
            y = max(0.0, min(y - height, self.window.height - height))
        self.close_popup()
        self._place_popup(options, int(x), int(y), current, menu)

    def open_menu(self, name: str = "main", current: int | None = None) -> None:
        """The menu under its button, or one of its lists."""
        self.close_popup()
        options = items(self, name)
        if current is None:
            current = 0 if name == "main" else 1
            if name.startswith("download:"):
                enabled = (i for i, o in enumerate(options) if i and not o["disabled"])
                current = next(enabled, 0)
        x = max(0, self.window.width - _LIST_WIDTH - 4)
        self._place_popup(options, x, self._page_top(), current, name)

    def _place_popup(
        self,
        options: list[dict[str, Any]],
        x: int,
        y: int,
        current: int,
        menu: str | None,
    ) -> None:
        self.popup = {
            "options": options,
            "current": current,
            "top": 0,
            "x": x,
            "y": y,
            "menu": menu,
        }
        rows = self._rows()
        self.popup["top"] = max(0, min(current - rows // 2, len(options) - rows))
        self._damage = None
        self._show_popup()

    def _rows_in(self, count: int, y: int) -> int:
        """How many of ``count`` items a list at ``y`` shows."""
        room = (self.window.height - y) // _ITEM_HEIGHT
        return max(1, min(count, _ITEMS, room))

    def _rows(self) -> int:
        assert self.popup is not None
        return self._rows_in(len(self.popup["options"]), self.popup["y"])

    def _show_popup(self) -> None:
        popup = self.popup
        assert popup is not None
        options, top, rows = popup["options"], popup["top"], self._rows()
        self._set("list", "hidden", None)
        for slot in range(_ITEMS):
            item = f"item{slot}"
            if slot >= rows:
                self._set(item, "hidden", "")
                continue
            option = options[top + slot]
            label = option["label"]
            if option["group"]:
                label = f"{option['group']}: {label}"
            self._set(item, "hidden", None)
            self._set(f"what{slot}", "#text", label[:200])
            self._set(f"hint{slot}", "#text", option.get("hint", ""))
            chosen = top + slot == popup["current"]
            self._set(item, "data-selected", "" if chosen else None)
            disabled = "" if option["disabled"] else None
            self._set(item, "data-disabled", disabled)
            line = "" if option.get("separator") else None
            self._set(item, "data-separator", line)
        self._pump()

    def _scroll_popup(self, step: int) -> None:
        popup = self.popup
        assert popup is not None
        last = max(0, len(popup["options"]) - self._rows())
        popup["top"] = max(0, min(popup["top"] + step, last))
        self._show_popup()

    def _move_popup(self, step: int) -> None:
        popup = self.popup
        assert popup is not None
        options, at = popup["options"], popup["current"]
        if at < 0 and step < 0:
            at = len(options)  # nothing is highlighted: Up goes to the last
        while 0 <= at + step < len(options):
            at += step
            if not options[at]["disabled"]:
                popup["current"] = at
                break
        # -1: a menu opened by the pointer in which nothing can be chosen.
        top = min(popup["top"], max(0, popup["current"]))
        popup["top"] = max(top, popup["current"] - self._rows() + 1)
        self._show_popup()

    def _point_popup(self, y: float) -> None:
        """Highlight the item under the pointer, ``y`` down the list."""
        popup = self.popup
        assert popup is not None
        index = popup["top"] + int(y // _ITEM_HEIGHT)
        if (
            0 <= index < len(popup["options"])
            and index != popup["current"]
            and not popup["options"][index]["disabled"]
        ):
            popup["current"] = index
            self._show_popup()

    def _choose(self, index: int) -> None:
        popup = self.popup
        if popup is None or not 0 <= index < len(popup["options"]):
            return
        option = popup["options"][index]
        if option["disabled"]:
            return
        if popup["menu"] is None:
            self.close_popup()
            self._page("choose", index)
        elif option["submenu"] is not None:
            self.open_menu(option["submenu"])
        elif option["back"]:
            self._menu_back()
        else:
            name = popup["menu"]
            self.close_popup()
            option["do"]()
            if option.get("stay"):
                self.open_menu(name, index)

    def _menu_back(self) -> None:
        assert self.popup is not None
        name = self.popup["menu"]
        if name.startswith("download:"):
            self.open_menu("downloads")
            return
        options = items(self, "main")
        at = next((i for i, o in enumerate(options) if o["submenu"] == name), 0)
        self.open_menu("main", at)

    def close_popup(self) -> None:
        """Close the list or menu and the help."""
        self.context_menu.forget()
        if self.popup is None and not self.help_open:
            return
        if self.popup is not None:
            self.popup = None
            self._set("list", "hidden", "")
        if self.help_open:
            self.help_open = False
            self._set("help", "hidden", "")
        self._damage = None
        self._schedule_draw()
        self._pump()

    # The menu's actions

    def open_help(self) -> None:
        self.close_popup()
        self.help_open = True
        self._set("help", "hidden", None)
        self._damage = None
        self._pump()

    def zoom(self, step: int) -> None:
        """Zoom the tab shown in (``step`` 1), out (-1) or back to 100% (0)."""
        zoom = 1.0 if step == 0 else zoom_step(self.tab.zoom, step)
        if zoom != self.tab.zoom:
            self.tab.zoom = zoom
            self._page_dirty = True
            self._pump()
        self.say(f"Zoom {round(zoom * 100)}%")

    def set_color_scheme(self, scheme: str) -> None:
        """Light or dark, for every tab's page and for the controls."""
        if scheme == self.color_scheme:
            return
        self.color_scheme = scheme
        self._tell_workers()
        self._flush()
        worker = self.controls_worker
        self.tab.inputs += 1
        worker.post(worker.input, "set_color_scheme", (scheme,), {}, None)
        for tab in self.tabs:
            tab.dirty = True
        self._damage = None
        self._schedule_draw()
        self._pump()

    def set_fonts(self, fonts: str) -> None:
        """``"system"`` or ``"bitmap"``, for the pages loaded from now."""
        self.fonts = fonts
        self._tell_workers()
        self.say("Fonts apply to pages loaded from now; reload to apply")

    def _tell_workers(self) -> None:
        for tab in self.tabs:
            tab.worker.post(tab.worker.settings, self.color_scheme, self.fonts)

    # Find

    def open_find(self) -> None:
        self.close_popup()
        self.finding = True
        self.focus = "find"
        self.tab.draft = None
        self._set("find", "hidden", None)
        self._set("query", "#focus", None, force=True)
        self._select("query", bool(self._query))
        self._pump()

    def close_find(self) -> None:
        if not self.finding:
            return
        self.finding = False
        self._select("query", False)
        self._set("find", "hidden", "")
        self.tab.count = ""
        self._set("count", "#text", "")
        if self.focus == "find":
            self.focus = "page"
            self._set("query", "#blur", None, force=True)
        if self._query:
            self._query = ""
            self._set("query", "#value", "", force=True)
            self._page("find", "")
        self._damage = None
        self._schedule_draw()
        self._pump()

    def _find_next(self, *, backwards: bool) -> None:
        if self._query:
            self._page("find_next", backwards=backwards, tag="find")

    # Rendering

    def resized(self) -> None:
        self.close_popup()
        self._strip()
        self._page_dirty = self._bar_dirty = True
        self._damage = None
        self._schedule_draw()
        self._pump()

    def _page_size(self) -> tuple[int, int]:
        """The page's viewport, in CSS pixels at the tab's zoom."""
        zoom = self.tab.zoom
        width = max(1, round(self.window.width / zoom))
        height = max(1, round((self.window.height - self._page_top()) / zoom))
        return width, height

    def _frame_key(self) -> tuple[Any, ...]:
        """What a page frame has to have been made for to be up to date."""
        scale = self.window.scale * self.tab.zoom
        return *self._page_size(), scale, self.color_scheme

    def _margins(self, tab: Tab) -> tuple[float, float, float]:
        """How much of the page around the view a frame of ``tab`` should hold:
        ``(above, below, sides)`` CSS pixels, most of it the way the user last
        scrolled. The first of two extensions asks for half."""
        width, height = self._page_size()
        part = _MARGIN * (0.5 if tab.extending and tab.extensions < 2 else 1.0)
        ahead = height * part * _AHEAD
        behind = height * part * (2.0 - _AHEAD)
        above, below = (behind, ahead) if tab.down else (ahead, behind)
        return above, below, width * part * 0.5

    def _extend(self) -> None:
        """Draw more of the page around the view, when nothing else is going on."""
        tab = self.tab
        if tab.moves == tab.drawn and not tab.busy and not tab.lost and tab.frame:
            tab.extend_due = True
            self._pump()

    def _pump(self) -> None:
        """Start the renders that are due and not under way."""
        self._flush()
        if self.closing or not self.window.configured:
            return
        scale = self.window.scale
        if self._bar_dirty and not self._bar_busy:
            self._bar_dirty = False
            self._bar_busy = True
            worker = self.controls_worker
            worker.post(worker.render, self.window.width, self._bar_height(), scale)
        tab = self.tab
        wanted = self._page_dirty or tab.moves != tab.drawn
        if (wanted or tab.extend_due) and not self._page_busy:
            # An extension is drawn only when nothing else is waiting.
            tab.extending = not wanted
            tab.extend_due = False
            tab.extensions = tab.extensions + 1 if tab.extending else 0
            self._page_dirty = False
            to = tab.asked if tab.moves != tab.told else None
            tab.told = tab.posted_moves = tab.moves
            tab.posted_from = self._position(tab)
            tab.posted_at = self.loop.time()
            self._page_busy = True
            self.tab.frame_key = self._frame_key()
            worker = self.page_worker
            zoomed = scale * self.tab.zoom
            frame = self.tab.frame
            base = None if frame is None or self.tab.lost else frame.get("id")
            gutter = STRIP / self.tab.zoom
            size = self._page_size()
            margins = self._margins(tab)
            worker.post(
                worker.render,
                *size,
                zoomed,
                to,
                tab.page_number,
                base,
                gutter,
                margins,
                tab.extending,
            )
            self._after("slow", _SLOW, self._render_is_slow)
        self._tell_clock(self.tab, self._may_play(self.tab))

    # Animations

    def _may_play(self, tab: Tab) -> bool:
        """Whether the page's animated images are on screen and up to date."""
        return not (
            self.paused
            or self.closing
            or ToplevelState.SUSPENDED in self.window.states
            or tab.closed
            or tab.navigating
            or tab.busy
            or tab.dirty
            or tab.moves != tab.drawn
            or tab.frame is None
            or tab.lost
        )

    def _tell_clock(self, tab: Tab, play: bool) -> None:
        if play != tab.playing:
            tab.playing, tab.unshown = play, False
            tab.worker.post(tab.worker.animate, play)

    def set_animations(self, value: str) -> None:
        """``"play"`` or ``"pause"``, for every tab; pausing keeps the frame
        shown, and the time spent paused is not caught up."""
        paused = value == "pause"
        if paused == self.paused:
            return
        self.paused = paused
        if not paused:
            for tab in self.tabs:
                tab.worker.post(tab.worker.restart_clock)
        self._pump()
        self.say("Animations paused" if paused else "Animations playing")

    def on_step_interrupted(self, tab: Tab) -> None:
        tab.dirty = tab.lost = True
        self._pump()

    def on_page_patches(
        self, tab: Tab, patches: list[dict[str, Any]], frame_id: int | None = None
    ) -> None:
        """Copy the rectangles an animation step drew into the tab's frame."""
        frame = tab.frame
        if frame is None:
            return
        if not isinstance(frame["rgba"], bytearray):
            frame["rgba"] = bytearray(frame["rgba"])
        pixels, stride = frame["rgba"], frame["width"] * 4
        for patch in patches:
            row = patch["width"] * 4
            for y in range(patch["height"]):
                at = (patch["y"] + y) * stride + patch["x"] * 4
                pixels[at : at + row] = patch["rgba"][y * row : (y + 1) * row]
        if frame_id is not None:
            frame["id"] = frame_id
        if tab is not self.tab:
            return
        if offset(frame, tab.asked) != (0, 0):
            rects_of_view = [(0, 0, *view_of(frame)[2:])]
        else:
            rects_of_view = None
        # Drawn even where the clock has just stopped, as for typed input:
        # the engine counts these as painted, so no later damage names them.
        tab.unshown = tab.playing
        vx, vy = view_of(frame)[:2]
        rects = [(p["x"] - vx, p["y"] - vy, p["width"], p["height"]) for p in patches]
        if not self._damage_rects(rects_of_view or rects):
            self._patches_shown()

    def _damage_rects(self, rects: list[tuple[int, int, int, int]]) -> bool:
        """Damage rectangles of the page, given in its frame's pixels, and
        draw. Returns ``False`` when none of them is in the window."""
        canvas = self._canvas
        if canvas is None or self._damage is None:
            self._schedule_draw()
            return True
        left = canvas.left
        top = canvas.top + round(self._page_top() * self.window.scale)
        found = False
        for x, y, width, height in rects:
            width, x = width + min(x, 0), max(x, 0)
            height, y = height + min(y, 0), max(y, 0)
            width = min(width, canvas.right - left - x)
            height = min(height, canvas.bottom - top - y)
            if width > 0 and height > 0:
                rect = (left + x, top + y, width, height)
                self._damage.append(rect)
                self._patched.append(rect)
                found = True
        if found:
            self._queue_draw()
        return found

    def _patches_shown(self) -> None:
        """Let the tab's worker take its next step."""
        tab = self.tab
        if tab.unshown:
            tab.unshown = False
            tab.worker.post(tab.worker.shown, self._paint_cost)

    def _render_is_slow(self) -> None:
        if self._page_busy and self.url:
            self.tab.slow = True
            self._update_status()

    def _frame_done(self) -> None:
        """The compositor is ready for another frame: draw one if due."""
        if self._undrawn:
            self._queue_draw()
        else:
            self._patches_shown()

    def _schedule_draw(self) -> None:
        self._stale = True
        self._queue_draw()

    def _queue_draw(self) -> None:
        self._undrawn = True
        if not self._draw_queued and not self.closing:
            self._draw_queued = True
            self.loop.call_soon(self.draw)

    def _damage_page(
        self, previous: dict[str, Any] | None, frame: dict[str, Any]
    ) -> None:
        """Damage what ``frame`` changes of the window after ``previous``."""
        rects = frame["damage"]
        if (
            frame.get("moved", [0, 0]) != [0, 0]
            and previous is not None
            and self._canvas is not None
        ):
            # All of the page has moved, and nothing around it.
            area = (0, 0, *view_of(frame)[2:])
            self._damage_rects([area, *self._strips()])
            return
        if (
            rects is None
            or previous is None
            or self._canvas is None
            or (previous["width"], previous["height"])
            != (frame["width"], frame["height"])
            or view_of(previous) != view_of(frame)
        ):
            self._damage = None
        else:
            if previous["caret"] != frame["caret"]:
                rects = rects + [c for c in (previous["caret"], frame["caret"]) if c]
            vx, vy = view_of(frame)[:2]
            rects = [(x - vx, y - vy, w, h) for x, y, w, h in rects]
            if any(previous[key] != frame[key] for key in _BAR_KEYS):
                rects = [*rects, *self._strips()]
            if not rects:
                return
            if self._damage is not None:
                left = self._canvas.left
                top = self._canvas.top + round(self._page_top() * self.window.scale)
                self._damage += [(left + x, top + y, w, h) for x, y, w, h in rects]
        self._schedule_draw()

    def _device(self) -> tuple[Canvas, float]:
        window = self.window
        scale = window.scale
        width, height = window.buffer_size()
        margins = tuple(round(m * scale) for m in window.margins)
        key = (width, height, margins, self.color_scheme)
        if key != self._canvas_key:
            self._canvas_key = key
            self._canvas = Canvas(
                width,
                height,
                margins,
                round(_RADIUS * scale),
                _BACKGROUND[self.color_scheme],
            )
            self._damage = None
        assert self._canvas is not None
        return self._canvas, scale

    def compose(self) -> Canvas:
        """The window's pixels from the newest frames.

        A frame of another size, while a new one is rendered, is drawn at the
        top left, cut or padded with the background.
        """
        canvas, scale = self._device()
        canvas.begin()
        left, top = canvas.left, canvas.top
        strip = self._page_top() - BAR_HEIGHT
        bar_top = round(strip * scale)
        page_top = round(self._page_top() * scale)
        page = self.page_frame
        if page is not None:
            dx, dy = self._composed_offset = offset(page, self.tab.asked)
            blit_moved(canvas, page, left, top + page_top, dx, dy)
            if page["caret"] is not None and self.focus == "page":
                x, y, width, height = page["caret"]
                vx, vy, across, down = view_of(page)
                x, y = x - vx - dx, y - vy - dy
                if 0 <= x < across and 0 <= y < down:
                    canvas.invert(left + x, top + page_top + y, width, height)
            for bar_of_page in self._scroll_bars():
                x, y, width, height = (round(v * scale) for v in bar_of_page.thumb())
                canvas.shade(left + x, top + page_top + y, width, height)
        bar = self.bar_frame
        if bar is not None:
            from_y = round(_BAR_TOP * scale)
            area = (0, from_y, bar["width"], page_top - bar_top)
            canvas.blit(bar["rgba"], bar["width"], area, left, top + bar_top)
            if strip:
                area = (0, 0, bar["width"], bar_top)
                canvas.blit(bar["rgba"], bar["width"], area, left, top)
            self._blit_parts(canvas, bar, scale)
            if bar["caret"] is not None and self.focus != "page":
                x, y, width, height = bar["caret"]
                if self.focus == "address":
                    canvas.invert(left + x, top + bar_top + y - from_y, width, height)
                elif self.finding:
                    at_x, at_y = self._find_place()
                    canvas.invert(
                        left + round(at_x * scale) + x,
                        top + round((at_y - _FIND_TOP) * scale) + y,
                        width,
                        height,
                    )
        canvas.finish()
        return canvas

    def _scroll_bars(self) -> list[Bar]:
        """The page's scroll bars, placed as its newest frame has it."""
        frame = self.page_frame
        if frame is None:
            return []
        width, height = self.window.width, self.window.height - self._page_top()
        vertical, horizontal = frame.get("bars", (0.0, 0.0))
        return bars(
            width,
            height,
            self.tab.zoom,
            (frame["content_width"], frame["content_height"]),
            self._position(self.tab),
            (vertical > 0, horizontal > 0),
        )

    def _strips(self) -> list[tuple[int, int, int, int]]:
        """The strips of the scroll bars in the page's area, in device
        pixels."""
        width, height = self.window.width, self.window.height - self._page_top()
        scale = self.window.scale
        found = []
        for bar in self._scroll_bars():
            x, y, w, h = (
                (width - STRIP, 0, STRIP, height)
                if bar.vertical
                else (0, height - STRIP, width, STRIP)
            )
            left, top = math.floor(x * scale), math.floor(y * scale)
            right, bottom = math.ceil((x + w) * scale), math.ceil((y + h) * scale)
            found.append((left, top, right - left, bottom - top))
        return found

    def _drag_scroll(self) -> None:
        """Scroll as the thumb being dragged says."""
        vertical, grab = self._drag
        for bar in self._scroll_bars():
            if bar.vertical != vertical:
                continue
            x, y = self._pointer
            along = y - self._page_top() if vertical else x
            wanted = bar.scroll_at(along - grab)
            at_x, at_y = self._position(self.tab)
            self.close_popup()
            self._move_to(self.tab, *((at_x, wanted) if vertical else (wanted, at_y)))

    def _press_bar(self) -> None:
        """A press on a scroll bar: take its thumb, moving it under the
        pointer first if the press missed it."""
        x, y = self._pointer
        y -= self._page_top()
        for bar in self._scroll_bars():
            if not bar.hit(x, y):
                continue
            along = y if bar.vertical else x
            grab = along - bar.start
            if not 0 <= grab < bar.length:
                grab = bar.length / 2
            self._drag = bar.vertical, grab
            self._drag_scroll()

    def _find_place(self) -> tuple[int, int]:
        return max(0, self.window.width - _FIND_WIDTH - 8), self._page_top()

    def _help_place(self) -> tuple[int, int]:
        return max(0, (self.window.width - _HELP_WIDTH) // 2), self._page_top()

    def _blit_parts(self, canvas: Canvas, bar: dict[str, Any], scale: float) -> None:
        """The status bubble, the find bar and the option list, over the page."""

        def place(top: int, width: int, height: int, x: float, y: float) -> None:
            area = (0, round(top * scale), width, round(height * scale))
            canvas.blit(
                bar["rgba"],
                bar["width"],
                area,
                canvas.left + round(x * scale),
                canvas.top + round(y * scale),
            )

        if self._status_text():
            width = self._bubble_width(bar, scale)
            y = self.window.height - _STATUS_HEIGHT
            place(_STATUS_TOP, width, _STATUS_HEIGHT, 0, y)
        if self.finding:
            x, y = self._find_place()
            place(_FIND_TOP, round(_FIND_WIDTH * scale), _FIND_HEIGHT, x, y)
        if self.help_open:
            x, y = self._help_place()
            place(_HELP_TOP, round(_HELP_WIDTH * scale), _HELP_HEIGHT, x, y)
        if self.popup is not None:
            popup = self.popup
            rows = self._rows()
            place(
                _LIST_TOP,
                round(_LIST_WIDTH * scale),
                rows * _ITEM_HEIGHT,
                popup["x"],
                popup["y"],
            )

    def _bubble_width(self, bar: dict[str, Any], scale: float) -> int:
        """How wide the status bubble came out, in device pixels."""
        line = round((_STATUS_TOP + _STATUS_HEIGHT / 2) * scale)
        if line >= bar["height"]:
            return 0  # the frame that has it is not here yet
        width = bar["width"]
        row = bar["rgba"][line * width * 4 : (line + 1) * width * 4]
        for x in range(width - 1, -1, -1):
            if row[x * 4 : x * 4 + 3] != _SENTINEL:
                return x + 1
        return 0

    def _composed(self) -> Canvas:
        """The canvas, up to date: only the animation's patches are composed
        again when nothing else changed, as composing all of it costs several
        milliseconds."""
        canvas, _ = self._device()
        # A new canvas has no damage yet, so is composed whole.
        rects, self._patched = self._patched, []
        if self._stale or self._damage is None:
            self.compose()
            self._stale = False
            return canvas
        for x, y, width, height in rects:
            canvas.clip = x, y, x + width, y + height
            try:
                self.compose()
            finally:
                canvas.clip = None
        return canvas

    def draw(self) -> None:
        self._draw_queued = False
        if self.closing or not self.window.configured:
            return
        if self.window.frame_pending:
            return  # on_frame calls again
        started = time.monotonic()
        canvas = self._composed()
        presented = self.window.present(
            canvas.pixels, canvas.width, canvas.height, damage=self._damage
        )
        if presented:
            self._paint_cost = time.monotonic() - started
            self._damage = []
            self._undrawn = False
        else:
            # Both buffers are still the compositor's.
            self._after("retry", _RETRY, self._schedule_draw)
        self.display.flush()

    # Where the pointer is

    def _edge(self, x: float, y: float) -> ResizeEdge | None:
        """The resize zone at ``(x, y)``, on the sides that have a margin."""
        width, height = self.window.width, self.window.height
        left, top, right, bottom = self.window.margins
        if not (
            -_GRAB_OUT <= x < width + _GRAB_OUT and -_GRAB_OUT <= y < height + _GRAB_OUT
        ):
            return None
        edges = 0
        if top and y < _GRAB_IN:
            edges |= ResizeEdge.TOP
        elif bottom and y >= height - _GRAB_IN:
            edges |= ResizeEdge.BOTTOM
        if left and x < _GRAB_IN:
            edges |= ResizeEdge.LEFT
        elif right and x >= width - _GRAB_IN:
            edges |= ResizeEdge.RIGHT
        return ResizeEdge(edges) if edges else None

    def _region(self) -> tuple[str | None, tuple[float, float]]:
        """What the pointer is over, and where in that document."""
        x, y = self._pointer
        edge = self._edge(x, y)
        below = y - self._page_top()
        on_bar = (
            0 <= x < self.window.width
            and y < self.window.height
            and any(bar.hit(x, below) for bar in self._scroll_bars())
        )
        # A scroll bar's strip is an edge like any other side of the window,
        # its thumb apart from the outermost pixels.
        if edge is not None:
            return "edge", (x, y)
        if not (0 <= x < self.window.width and 0 <= y < self.window.height):
            return None, (x, y)
        if self.help_open:
            left, top = self._help_place()
            if left <= x < left + _HELP_WIDTH and top <= y < top + _HELP_HEIGHT:
                return "help", (x - left, y - top + _HELP_TOP)
        popup = self.popup
        if popup is not None:
            rows = self._rows()
            if (
                popup["x"] <= x < popup["x"] + _LIST_WIDTH
                and popup["y"] <= y < popup["y"] + rows * _ITEM_HEIGHT
            ):
                return "list", (x - popup["x"], y - popup["y"] + _LIST_TOP)
        if self.finding:
            left, top = self._find_place()
            if left <= x < left + _FIND_WIDTH and top <= y < top + _FIND_HEIGHT:
                return "find", (x - left, y - top + _FIND_TOP)
        top = self._page_top()
        if y < top - BAR_HEIGHT:
            return "tabs", (x, y)
        if y < top:
            return "bar", (x, y - (top - BAR_HEIGHT) + _BAR_TOP)
        if on_bar:
            return "scrollbar", (x, below)
        scroll_x, scroll_y = self._position(self.tab)
        zoom = self.tab.zoom
        return "page", (scroll_x + x / zoom, scroll_y + (y - top) / zoom)

    def _point_in(self, side: str) -> tuple[float, float]:
        """The pointer in the coordinates of the page (``side`` "page", kept
        inside its view) or of the controls region the drag began in."""
        x, y = self._pointer
        if side == "page":
            top = self._page_top()
            x = max(0.0, min(x, self.window.width - 1.0))
            y = max(top, min(y, self.window.height - 1.0))
            frame = self.page_frame
            zoom = self.tab.zoom
            return (
                (0.0 if frame is None else frame["scroll_x"]) + x / zoom,
                (0.0 if frame is None else frame["scroll_y"]) + (y - top) / zoom,
            )
        if side == "find":
            left, top = self._find_place()
            return x - left, y - top + _FIND_TOP
        if side == "bar":
            return x, y - (self._page_top() - BAR_HEIGHT) + _BAR_TOP
        return x, y

    def _set_cursor(self, shape: str, *, force: bool = False) -> None:
        if force or shape != self._cursor:
            self._cursor = shape
            self.display.seat.set_cursor(shape, scale=self.window.scale)

    def _move(self, *, entered: bool) -> None:
        if self._drag is not None:
            self._drag_scroll()
            return
        pressed = self._pressed
        if pressed in ("page", "bar", "find"):
            # A drag: it goes on wherever the pointer is.
            side = "page" if pressed == "page" else "bar"
            self._hover(side, self._point_in(pressed))
            return
        region, point = self._region()
        if region == "edge":
            edge = self._edge(*self._pointer)
            assert edge is not None
            self._set_cursor(_EDGE_CURSORS[edge], force=entered)
            return
        side = "page" if region == "page" else "bar"
        if region == "list":
            self._point_popup(point[1] - _LIST_TOP)
        if region != "page" and self.hover_link is not None:
            self.hover_link = None
            self._update_status()
        if region in (None, "scrollbar"):
            self._set_cursor("default", force=entered)
            return
        if region == "page" and not self._page_drawn():
            self._set_cursor("default", force=entered)
            if self.hover_link is not None:
                self.hover_link = None
                self._update_status()
            return
        self._set_cursor(self._cursors[side], force=entered)
        self._hover(side, point)

    def _hover(self, side: str, point: tuple[float, float]) -> None:
        """Ask what is under the pointer, one question at a time."""
        if side in self._hovering:
            self._hover_next[side] = point
            return
        self._hovering.add(side)
        send = self._page if side == "page" else self._controls
        send("pointer_move", *point, tag="hover")

    def _hovered(self, side: str, reaction: dict[str, Any] | None) -> None:
        self._hovering.discard(side)
        point = self._hover_next.pop(side, None)
        if point is not None:
            self._hover(side, point)
        if reaction is None:
            return
        region, _ = self._region()
        here = "page" if region == "page" else "bar"
        self._cursors[side] = reaction["cursor"]
        if side == here and region not in ("edge", None):
            self._set_cursor(reaction["cursor"])
            link = reaction["hover_link"] if side == "page" else None
            if link != self.hover_link:
                self.hover_link = link
                self._update_status()

    # Pointer input

    def _pointer_frame(self, frame: PointerFrame) -> None:
        if frame.left:
            self._drag = None  # a held button keeps the pointer: it is gone
            self._hover_next.clear()
            if self.hover_link is not None:
                self.hover_link = None
                self._update_status()
            if not (frame.entered or frame.buttons):
                return
        margin_left, margin_top, _, _ = self.window.margins
        self._pointer = frame.x - margin_left, frame.y - margin_top
        if frame.entered or frame.moved:
            self._move(entered=frame.entered)
        for button in frame.buttons:
            if button.button == BTN_LEFT:
                if button.pressed:
                    self._serial = button.serial
                    self._press()
                else:
                    self._release()
            elif button.pressed and button.button == BTN_RIGHT:
                self.context_menu.press()
            elif button.pressed and button.button == BTN_MIDDLE:
                self._middle_press()
            elif button.pressed and button.button in _BACK_BUTTONS:
                self.command("back")
            elif button.pressed and button.button in _FORWARD_BUTTONS:
                self.command("forward")
        if frame.axes:
            self._wheel(frame)

    def _wheel(self, frame: PointerFrame) -> None:
        delta = [0.0, 0.0]
        for axis in frame.axes:
            if axis.value120:
                amount = axis.value120 / 120 * _NOTCH
            elif axis.discrete:
                amount = axis.discrete * _NOTCH
            else:
                amount = axis.value  # a touchpad: surface pixels
            if axis.axis == AXIS_VERTICAL:
                delta[1] += amount
            elif axis.axis == AXIS_HORIZONTAL:
                delta[0] += amount
        if delta == [0.0, 0.0]:
            return
        region, _ = self._region()
        if region == "list":
            self._scroll_popup(1 if delta[1] > 0 else -1)
        elif region in ("page", "scrollbar"):
            if self._modifiers() & MOD_SHIFT and not delta[0]:
                delta = [delta[1], 0.0]
            zoom = self.tab.zoom
            self.scroll_by(delta[0] / zoom, delta[1] / zoom)

    def scroll_by(self, dx: float, dy: float) -> None:
        """Scroll the page, at once on screen; its frame follows."""
        self.close_popup()
        self._scroll_tab(self.tab, dx, dy)
        self._pump()

    def _page_drawn(self) -> bool:
        """Whether the page under the pointer is one the window holds the
        pixels of, not a part it has scrolled to and not yet drawn."""
        frame = self.page_frame
        if frame is None:
            return True
        x, y = self._pointer
        scale = self.window.scale
        u, v = x * scale, (y - self._page_top()) * scale
        return drawn_at(frame, u, v, *offset(frame, self.tab.asked))

    def _press(self) -> None:
        region, point = self._region()
        self._pressed = region
        if region == "edge":
            self._pressed = None
            edge = self._edge(*self._pointer)
            assert edge is not None
            self.window.resize(self._serial, edge)
            return
        self._menu_dismissed = False
        if region not in ("list", "help"):
            menu = self.popup is not None and self.popup["menu"] is not None
            self._menu_dismissed = menu or self.help_open
            self.close_popup()
            if self._menu_dismissed and region == "page":
                self._pressed = None  # the click only closes it
                return
        if region == "help":
            self.close_popup()
        elif region == "scrollbar":
            self._press_bar()
        elif region == "page" and not self._page_drawn():
            self._pressed = None  # nothing is there yet to press
            self.focus_page()
        elif region == "page":
            self.focus_page()
            self._settle_scroll()
            if self._modifiers() & MOD_CONTROL:
                self._pressed = None  # the release follows nothing
                worker = self.page_worker
                worker.post(worker.open_link, *point, True)
            else:
                self._page("pointer_down", *point, **self._press_options(region))
        elif region is not None:
            tag = ("down", region)
            self._controls(
                "pointer_down", *point, tag=tag, **self._press_options(region)
            )

    def _press_options(self, region: str) -> dict[str, Any]:
        """``count`` and ``shift`` of a press on the page or the controls."""
        now, (x, y) = self.loop.time(), self._pointer
        then, last_x, last_y, where, count = self._click
        again = (
            where == region
            and now - then < _DOUBLE_CLICK
            and abs(x - last_x) <= _CLICK_SLOP
            and abs(y - last_y) <= _CLICK_SLOP
        )
        count = count % 3 + 1 if again else 1
        self._click = (now, x, y, region, count)
        options: dict[str, Any] = {}
        if count > 1:
            options["count"] = count
        if self._modifiers() & MOD_SHIFT:
            options["shift"] = True
        return options

    def _middle_press(self) -> None:
        region, point = self._region()
        if region == "page" and self.popup is None and self._page_drawn():
            self._settle_scroll()
            worker = self.page_worker
            worker.post(worker.open_link, *point, False)
        elif region == "tabs":
            self._controls("pointer_move", *point, tag="middle")

    def _modifiers(self) -> int:
        depressed, latched, locked, _ = self.display.seat.modifiers
        return depressed | latched | locked

    def _release(self) -> None:
        pressed, self._pressed = self._pressed, None
        if self._drag is not None:
            self._drag = None
            return
        if pressed is None:
            return
        # Also when let go elsewhere, or a drag would not end. The page does
        # nothing where the press was on something else.
        if pressed == "page":
            self._page("pointer_up", *self._point_in("page"))
        elif pressed in ("bar", "find", "tabs"):
            self._controls("pointer_up", *self._point_in(pressed))
        elif self._region()[0] == pressed:
            self._controls("pointer_up", *self._region()[1])

    def _bar_pressed(self, region: str, focus: dict[str, Any] | None) -> None:
        """What the press on the controls landed on: move the window if it was
        on nothing, else put the keys where it went."""
        field = focus is not None and focus["value"] is not None
        if field:
            wanted = "find" if region == "find" else "address"
            if self.focus != wanted:
                self.focus = wanted
                element = "query" if wanted == "find" else "address"
                self._select(element, True)
                self._damage = None
                self._schedule_draw()
            else:
                self._select("address" if wanted == "address" else "query", False)
            return
        if self.focus == "address" and region in ("bar", "tabs"):
            self.focus = "page"
            self.tab.draft = None
            self._select("address", False)
            self._schedule_draw()
        if region not in ("bar", "tabs") or focus is not None:
            return
        now = self.loop.time()
        if now - self._empty_click < _DOUBLE_CLICK:
            self._empty_click = 0.0
            self._pressed = None
            self.command("maximize")
            return
        self._empty_click = now
        if self._pressed == region:  # still held
            self.window.move(self._serial)

    # Keys

    def focus_address(self) -> None:
        """Ctrl+L: the keys go to the address, and what is typed replaces it."""
        self.close_popup()
        self.focus = "address"
        self._set("address", "#focus", None, force=True)
        self._select("address", True)
        self._damage = None
        self._schedule_draw()
        self._pump()

    def focus_page(self) -> None:
        if self.focus == "page":
            return
        element = "query" if self.focus == "find" else "address"
        self.focus = "page"
        self._select(element, False)
        self._set(element, "#blur", None, force=True)
        self._damage = None
        self._schedule_draw()
        self._pump()

    def _select(self, element: str, on: bool) -> None:
        """Show a whole field as selected, without selecting it in the driver:
        it is marked, and the next text replaces it."""
        self._select_all = on
        self._set(element, "data-selected", "" if on else None)
        if on:
            # A part selected by dragging is not to be copied for the whole.
            self._controls("clear_selection")

    def _unmark(self, reaction: dict[str, Any]) -> None:
        """Real selection in a bar's field ends the mark of the whole field."""
        if self._select_all and reaction["selection"] and self.focus != "page":
            self._select("address" if self.focus == "address" else "query", False)

    def _controls(
        self, method: str, *args: Any, tag: Any = None, **kwargs: Any
    ) -> None:
        self._flush()
        worker = self.controls_worker
        worker.post(worker.input, method, args, kwargs, tag)

    def _page(self, method: str, *args: Any, tag: Any = None, **kwargs: Any) -> None:
        if method != "scroll_to":
            self._settle_scroll()
        self.tab.inputs += 1
        worker = self.page_worker
        worker.post(worker.input, method, args, kwargs, tag)

    def _key(self, event: KeyEvent) -> None:
        if not event.pressed:
            return
        name = event.keysym_name or ""
        mods = event.mods_depressed | event.mods_latched | event.mods_locked
        control, alt = bool(mods & MOD_CONTROL), bool(mods & MOD_MOD1)
        shift = bool(mods & MOD_SHIFT)
        text = event.text if event.text.isprintable() else ""
        if control or alt:
            text = ""
        if self.copying.key(name, control, alt, shift):
            return
        if self._shortcut(name, control, alt):
            return
        if control and not alt and not shift and name.lower() == "a":
            self._select_everything()
            return
        if name == "Escape":
            self._escape()
        elif self.help_open:
            self.close_popup()
        elif self.popup is not None:
            self._popup_key(name)
        elif self.focus == "page":
            self._page_key(name, text, shift, control)
        else:
            self._field_key(name, text, shift, control)

    def _select_everything(self) -> None:
        """Ctrl+A: all of the field or bar with the focus, or else of the page."""
        if self.popup is not None or self.help_open:
            return
        if self.focus == "page":
            self._page("select_all")
        else:
            self._select("address" if self.focus == "address" else "query", True)
            self._damage = None
            self._schedule_draw()
            self._pump()

    def ask_to_save(self) -> None:
        """Ctrl+S: the choice of how to save the page, the last one chosen."""
        if not self.url:
            return
        self.open_menu("save-now", 1 + list(CHOICES).index(self.save_choice))

    def save_page(self, choice: str) -> None:
        """Save the page of the tab shown to the downloads folder."""
        self.save_choice = choice
        tab = self.tab
        worker = tab.worker

        def job() -> None:
            try:
                save_page(worker.navigator, self.downloads, choice)
            except SaveError as error:
                text = str(error)
                self._from_tab(tab, "on_message", text[:1].upper() + text[1:])

        worker.post(worker.run_job, job)

    def copy_text(self, text: str) -> None:
        """Copy ``text`` to the clipboard and say so."""
        self.copying.copy(text)

    def _tab_shortcut(self, name: str, control: bool, alt: bool) -> bool:
        letter = name.lower()
        shift = bool(self._modifiers() & MOD_SHIFT)
        if control and letter == "t":
            self.new_tab()
        elif control and letter == "w":
            self.close_tab()
        elif control and name in ("Tab", "ISO_Left_Tab"):
            self.step_tab(-1 if shift or name != "Tab" else 1)
        elif control and name in ("Prior", "Next"):
            self.step_tab(-1 if name == "Prior" else 1)
        elif (alt or control) and len(name) == 1 and name in "123456789":
            last = len(self.tabs) - 1
            self.show_tab(last if name == "9" else int(name) - 1)
        else:
            return False
        return True

    def _menu_shortcut(self, name: str, control: bool, alt: bool) -> bool:
        if name == "Menu" or (name == "F10" and self._modifiers() & MOD_SHIFT):
            self.context_menu.key()
        elif name == "F10" or (alt and name.lower() == "f"):
            if self.popup is not None and self.popup["menu"] is not None:
                self.close_popup()
            else:
                self.open_menu()
        elif control and name in _ZOOM_IN:
            self.zoom(1)
        elif control and name in _ZOOM_OUT:
            self.zoom(-1)
        elif control and name in ("0", "KP_0"):
            self.zoom(0)
        else:
            return False
        return True

    def _shortcut(self, name: str, control: bool, alt: bool) -> bool:
        if self._menu_shortcut(name, control, alt):
            return True
        if self._tab_shortcut(name, control, alt):
            return True
        letter = name.lower()
        shift = bool(self._modifiers() & MOD_SHIFT)
        if control and letter == "q":
            self.request_quit()
        elif control and not shift and not alt and letter == "s":
            self.ask_to_save()
        elif control and letter == ("y" if shift else "j"):
            if self.popup is not None and self.popup["menu"] == "downloads":
                self.close_popup()
            else:
                self.open_menu("downloads")
        elif control and letter == "l":
            self.focus_address()
        elif control and letter == "f":
            if self.url:
                self.open_find()
        elif (control and letter == "r") or name == "F5":
            self.command("reload")
        elif alt and name in ("Left", "Right"):
            self.command("back" if name == "Left" else "forward")
        else:
            return False
        return True

    def _escape(self) -> None:
        if self.popup is not None and self.popup["menu"] not in (
            None,
            "main",
            "downloads",
            CONTEXT,
            "save-now",
        ):
            self._menu_back()
        elif self.popup is not None or self.help_open:
            self.close_popup()
        elif self.finding:
            self.close_find()
        elif self.focus == "address":
            self.tab.draft = None
            self.focus_page()
            self._set("address", "#value", self.url, force=True)
            self._pump()
        elif self.loading:
            self.command("stop")
        else:
            if self._page_busy:
                self.page_worker.cancelled.set()
                self.say("Stopped")
            self._page("key", "Escape")

    def _popup_key(self, name: str) -> None:
        assert self.popup is not None
        if name in ("Up", "Down"):
            self._move_popup(1 if name == "Down" else -1)
        elif name in ("Return", "KP_Enter", "space"):
            self._choose(self.popup["current"])
        elif name == "Right":
            current = self.popup["current"]
            if self.popup["menu"] and self.popup["options"][current]["submenu"]:
                self._choose(current)
        elif name == "Left":
            if self.popup["menu"] not in (None, "main", CONTEXT, "save-now"):
                self._menu_back()
        elif name in ("Tab", "ISO_Left_Tab"):
            self.close_popup()

    def _field_key(
        self, name: str, text: str, shift: bool, control: bool = False
    ) -> None:
        """A key for the address or the find bar."""
        element = "address" if self.focus == "address" else "query"
        key = _DRIVER_KEYS.get(name)
        if name in ("Tab", "ISO_Left_Tab"):
            self.focus_page()
        elif key == "Enter":
            if self.focus == "address":
                self._controls("update_elements", [], tag=("submit", self.tab))
            else:
                self._find_next(backwards=shift)
        elif key is not None:
            if self._select_all:
                self._select(element, False)
                if key in ("Backspace", "Delete"):
                    self._set(element, "#value", "", force=True)
                    key = "End"
            options = {"shift": True} if shift else {}
            if control:
                options["word"] = True
            self._controls("key", key, tag=("edit", self.tab, element), **options)
        elif text:
            if self._select_all:
                self._select(element, False)
                self._set(element, "#value", "", force=True)
            self._controls("text", text, tag=("edit", self.tab, element))
        self._pump()

    def _page_key(
        self, name: str, text: str, shift: bool, control: bool = False
    ) -> None:
        if name in ("Tab", "ISO_Left_Tab"):
            method = "focus_previous" if shift or name != "Tab" else "focus_next"
            self._page(method)
        elif name in ("Prior", "Next"):
            self._scroll_key(name, shift)
        elif (
            name in ("Up", "Down", "Left", "Right", "Home", "End", "space")
            and not control
            and not self.tab.element
            and not self.tab.inputs
            and not (shift and name != "space")
        ):
            # Nothing on the page takes the key: scroll without asking it.
            self._scroll_key(name, shift)
        elif name in _DRIVER_KEYS:
            options = {"word": True} if control else {}
            key = _DRIVER_KEYS[name]
            self._page("key", key, shift=shift, tag=(name, shift), **options)
        elif name == "space":
            # Into a field, on a button, or else down the page.
            self._page("text", " ", tag=(name, shift))
        elif text:
            self._page("text", text)

    def _scroll_key(self, name: str, shift: bool) -> None:
        """A key the page did not use scrolls it."""
        page = self._page_size()[1] * 0.9
        if name == "space":
            self.scroll_by(0.0, -page if shift else page)
            return
        step = {
            "Up": (0.0, -_LINE),
            "Down": (0.0, _LINE),
            "Left": (-_LINE, 0.0),
            "Right": (_LINE, 0.0),
            "Prior": (0.0, -page),
            "Next": (0.0, page),
            "Home": (0.0, -_FAR),
            "End": (0.0, _FAR),
        }.get(name)
        if step is not None:
            self.scroll_by(*step)
