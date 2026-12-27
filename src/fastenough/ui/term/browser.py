"""The terminal browser (ADR 0043, "The terminal front end").

An address bar, the page in text mode (or as pixels), and a status bar, over
a :class:`~fastenough.driver.Navigator` and the page its factory makes. All
of it runs on one event loop.

Engine calls block, so the loop cannot turn while they run. The page's
progress callback then does the loop's two urgent jobs: it repaints the status
line, and it reads the terminal for the Stop keys, raising
:class:`~fastenough.utils.progress.ProgressCancelled`.

Scrolling is the exception (ADR 0051): the last frame is drawn moved at once,
and the frame for the new place is made on a thread of its own, so that the
loop goes on reading the terminal. Every other engine call first waits for
that thread, so the engine is never called from two.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from functools import partial
from typing import Any
from urllib.parse import urldefrag

from fastenough.driver import Downloads, Navigator
from fastenough.driver.save import SaveError
from fastenough.net import Session
from fastenough.renderer.cellwidth import text_cell_width
from fastenough.renderer.geometry import Rect
from fastenough.renderer.grid import TextGrid
from fastenough.renderer.images import Image
from fastenough.renderer.terminal_safe import safe_text, safe_url
from fastenough.utils.frames import apply_moved
from fastenough.utils.progress import ProgressCancelled, ProgressEvent

from .._context import act, entries
from .._downloads import RUNNING, quit_warning, summary
from .._saving import CHOICES, save_page, saved_text
from .._text import one_line
from ..dump import _refuse, _target
from ..loop import EventLoop
from .capabilities import Capabilities
from .colors import TerminalColors
from .downloadlist import DownloadList
from .graphics import PROTOCOLS, Picture, crop_cells, invert, pixel_page
from .input import Event, KeyEvent, Modifiers, MouseEvent, PasteEvent, ResizeEvent
from .navbar import NavBar, nav_bar
from .output import MAX_COPY, Frame, Screen, Style, clean_text
from .tabs import MAX_TABS, Tab, Zone, tab_strip
from .widgets import (
    BAR,
    PAGE_BACKGROUND,
    HelpScreen,
    LineEditor,
    Menu,
    MenuItem,
    PopupList,
    StatusLine,
    elide_middle,
    grid_cells,
)

__all__ = ["HELP", "TerminalBrowser"]

HELP = (
    "Addresses",
    "  g, Ctrl+L       edit the address: a URL or a file path",
    "  m, F10          the menu; the bar's buttons take a click",
    "  Backspace, Alt+Left    back",
    "  Alt+Right       forward",
    "  r               reload",
    "  Escape, Ctrl+C  stop loading",
    "",
    "Scrolling",
    "  Up/Down, k/j    a line",
    "  PageUp/PageDown, Shift+Space/Space    a page",
    "  Home, End       the top and the bottom",
    "  Left/Right      sideways",
    "  wheel, scroll bar",
    "",
    "Links and forms",
    "  Tab, Shift+Tab  focus the next or previous link or control",
    "  Enter           follow the link, press the button, submit the form",
    "  Space           check, uncheck, press",
    "  click           follow or activate",
    "  In a text field, keys type. Tab or Escape leaves it.",
    "  In a list: Up/Down choose, Enter accepts, Escape closes.",
    "",
    "Find",
    "  /               find in the page",
    "  n, N            the next and the previous match",
    "  Escape          end the search",
    "",
    "Copy and paste",
    "  y               copy the selection, or a link's or the page's address",
    "  Y, Ctrl+Y       copy the page's address, or the field's text",
    "  drag, Ctrl+A    select text; double and triple click too",
    "  Shift+arrows    select in a field (Ctrl: by words)",
    "  Shift+drag      select text with the terminal",
    "",
    "Other",
    "  p               show the page as pixels (terminals with images)",
    "  d               light or dark color scheme",
    "  a               pause and resume animations",
    "  ?, F1           this help",
    "  Ctrl+Z          stop; fg comes back",
    "  right click     a menu: open, save, copy addresses, edit",
    "  c               that menu under the mouse, or for the focused link",
    "  Shift+F10       that menu for the focused link or field",
    "  q               quit",
    "",
    "Tabs",
    "  Ctrl+T          a new tab",
    "  Ctrl+W          close the tab; the last one quits",
    "  Alt+1 to Alt+9  go to a tab, 9 being the last",
    "  ], [, Ctrl+PageDown/PageUp    the next and the previous tab",
    "  Ctrl+Enter, middle click      open the link in a background tab",
    "  click a tab, its cross or +; middle click closes",
    "",
    "Saving",
    "  s, Ctrl+S       save the page: HTML only, or with its files",
    "",
    "Downloads",
    "  D               the downloads: pause, cancel, retry, remove, copy the path",
    "  A file that is not shown is saved to the downloads folder, never",
    "  over another, and never opened.",
    "",
    "Settings, in the menu",
    "  Images          real images, half blocks, quadrants, sextants,",
    "                  Braille, ASCII, alt text or hidden (text mode)",
    "  Display         text or pixels",
    "  Fonts           system or bitmap (pixel mode, pages loaded after)",
    "  Color scheme    light, dark or the terminal's",
    "  Colors          the page's or the terminal's (text mode)",
    "  Color depth     true color, 256, 16 or none",
    "  Animations      play or pause",
    "  Right, Enter opens a list; Left, Escape goes back.",
)

_ADDRESS = BAR
_WORKS = {
    "parse-document": "reading the page",
    "parse-stylesheet": "reading a style sheet",
    "decode-image": "decoding an image",
    "style": "styling",
    "layout": "laying out",
    "paint": "drawing",
    "fetch": "loading",
}
_WHEEL_ROWS = 3
# How long after a click a press on the same cell is a double or triple click.
_DOUBLE_CLICK = 0.4
# Keys that in a text field go by words with Ctrl.
_WORD_KEYS = frozenset({"left", "right", "home", "end", "backspace", "delete"})
# How often long engine work repaints the status line and looks for Stop.
_POLL = 0.1
# The shortest time between two steps of the animations.
_STEP = 0.1
# How long "downloaded NAME" and its like stay in the status line.
_NOTICE = 6.0
# The ways text mode draws images, as the user knows them.
_IMAGE_NAMES = {
    "real": "Real images",
    "halfblocks": "Half blocks",
    "quadrants": "Quadrants",
    "sextants": "Sextants",
    "braille": "Braille",
    "ascii": "ASCII",
    "alt": "Alt text only",
    "none": "Hide images",
}
_IMAGE_HINTS = (
    ("halfblocks", "any color terminal"),
    ("quadrants", "2 by 2 blocks"),
    ("sextants", "sharper, Unicode 13"),
    ("braille", "fine dots"),
    ("ascii", "plain characters"),
    ("alt", ""),
    ("none", ""),
)
_DEPTH_NAMES = {
    "truecolor": "True color",
    "256": "256 colors",
    "16": "16 colors",
    "none": "No color",
}
_REFUSED = (
    "Web pages are refused: there is no sufficient sandbox here.",
    "Start fastenough with --no-sandbox to open them unprotected.",
)


class _StatusHandler(logging.Handler):
    """Log records would scribble over the screen: show them in the status."""

    def __init__(self, browser: TerminalBrowser) -> None:
        super().__init__(logging.WARNING)
        self.browser = browser

    def emit(self, record: logging.LogRecord) -> None:
        # A page whose images or fonts fail is ordinary: say nothing of it.
        if record.name.startswith("fastenough.renderer"):
            return
        self.browser.tab.message = record.getMessage()[:500]


# How long a scroll waits for its frame before the old one is shown moved.
_PATIENCE = 0.03


class _Scroll:
    """A scroll and its frame, under way on a thread."""

    def __init__(self, tab: Tab, rows: int) -> None:
        self.tab = tab
        self.rows = rows
        self.stop = threading.Event()
        self.thread: threading.Thread
        # The reaction and the frame, or what was raised.
        self.result: tuple[Any, Any] = (None, None)
        self.error: BaseException | None = None


class TerminalBrowser:
    """The browser on a :class:`~.output.Screen`.

    ``pages(progress)`` returns the navigator's page factory and the reason
    web pages are refused, or ``None`` when they may open. The factory has
    ``color_scheme`` and ``fonts`` attributes, which it reads when it makes a
    page. ``source`` is the terminal's input, of which ``poll()`` is used
    while the engine works. ``color_scheme``, ``colors`` and ``fonts`` are the
    settings' starting values; the menu changes them.
    """

    def __init__(
        self,
        screen: Screen,
        loop: EventLoop,
        abilities: Capabilities,
        pages: Callable[
            [Callable[[ProgressEvent], object]], tuple[Callable[..., Any], str | None]
        ],
        *,
        no_sandbox: bool = False,
        session: Session | None = None,
        downloads: Any = None,
        state: Any = None,
        color_scheme: str = "light",
        colors: str = "page",
        fonts: str = "system",
    ) -> None:
        self.screen = screen
        self.loop = loop
        self.abilities = abilities
        self.no_sandbox = no_sandbox
        # The settings. The scheme asked for ("light", "dark" or "terminal")
        # and the preference pages get; whether text mode draws with the
        # page's colours ("page") or the terminal's ("terminal"); the fonts of
        # pixel mode for the pages made from now on.
        self.scheme_choice = color_scheme
        self.color_scheme = self._effective_scheme(color_scheme)
        self.colors = colors
        self.fonts = fonts
        self._pages, self.refusal = pages(self._engine_progress)
        self._session = Session() if session is None else session
        # Shared by the tabs; ``downloads`` is the folder, if not the user's,
        # and ``state`` the file that keeps the list (none: in memory).
        self.downloads = Downloads(self._session, downloads, state=state)
        self._downloads_fd = self.downloads.fileno()
        loop.add_reader(self._downloads_fd, self._downloads_ready)
        self.download_list: DownloadList | None = None
        self._confirm_until = 0.0  # a second quit before this one quits
        self.source: Any = None
        self.protocol = abilities.protocol
        if abilities.images in PROTOCOLS:
            self.protocol = abilities.images
        # How text mode draws images: "real" (the protocol) or a cell method.
        self.images = "real" if abilities.images in PROTOCOLS else abilities.images
        self.pixels = self.protocol is not None and abilities.render == "pixels"
        self.rows, self.columns = screen.size()
        self.address = LineEditor()
        self.finder = LineEditor()
        self.editing: str | None = None  # "address" or "find"
        self.popup: PopupList | None = None
        self.help: HelpScreen | None = None
        self.menu: Menu | None = None
        # What the context menu that is open was made from.
        self._context: tuple[Any, str | None, dict[str, Any]] | None = None
        # The last answer to "Save page as".
        self.save_choice = "complete"
        # The bar as last drawn, and the button under the pointer.
        self._bar: NavBar | None = None
        self._bar_hover: str | None = None
        self.paused = False
        self.tabs: list[Tab] = []
        self.active = 0
        self._strip_first = 0
        self._strip_zones: list[Zone] = []
        self._pointer: tuple[int, int] = (-1, -1)
        # Whether the mouse moved over the page since Tab last moved the focus.
        self._pointer_fresh = False
        self._anchor = (2, 4)
        self._dragging = False
        # The button is down on the page, so moving it selects.
        self._selecting = False
        # The last press on the page: when, at which cell, and how many.
        self._click: tuple[float, tuple[int, int], int] = (0.0, (-1, -1), 0)
        # A press on a bar was used: its release is not the page's.
        self._swallow = False
        self._frame: Frame | None = None
        self._frame_top = 1  # the page's first row in that frame
        self._shown_pictures: list[Picture] = []
        # Long engine work: how deep, for which tab, and what the user did
        # meanwhile.
        self._busy = 0
        self._running: Tab | None = None
        self._polled = 0.0
        self._queued: list[Event] = []
        self._draw_queued = False
        self._quitting = False
        # The scroll whose frame is being made, on a thread.
        self._scrolling: _Scroll | None = None
        # Tabs whose navigator has news that waits for that frame.
        self._waiting: list[Tab] = []
        # A step is running; input stopped it.
        self._stepping = False
        self._interrupted = False
        self._add_tab(("Press g and type a URL or a file path, or ? for help.",))

    # Life

    def start(self, source: str | None) -> None:
        if source:
            self.open(source)
        if self.downloads.warning:
            self._notice(self.downloads.warning)
        self._redraw()

    def close(self) -> None:
        for tab in self.tabs:
            self._dispose(tab)
        close = getattr(self._pages, "close", None)
        if close is not None:
            close()
        self.loop.remove_reader(self._downloads_fd)
        self.downloads.close()

    def request_quit(self) -> None:
        """The user asked to quit: with downloads running, ask again first,
        as quitting stops them."""
        running = self.downloads.active
        if running and time.monotonic() >= self._confirm_until:
            self._confirm_until = time.monotonic() + _NOTICE
            downloads = self.downloads
            self._notice(quit_warning(downloads.list(), downloads.persistent))
            self.download_list = None
            return
        self.quit()

    def quit(self) -> None:
        self._quitting = True
        self.loop.stop()

    def log_handler(self) -> logging.Handler:
        return _StatusHandler(self)

    # Tabs

    @property
    def tab(self) -> Tab:
        return self.tabs[self.active]

    @property
    def navigator(self) -> Any:
        return self.tab.navigator

    def _add_tab(self, notice: tuple[str, ...]) -> Tab:
        navigator = Navigator(
            self._session,
            self._pages,
            check=None if self.refusal is None else _refuse(self.refusal),
            manager=self.downloads,
            progressive=True,
        )
        canvas = None if self.colors == "terminal" else PAGE_BACKGROUND
        tab = Tab(navigator, Style(bg=canvas), notice)
        self.tabs.append(tab)
        self.loop.add_reader(tab.fd, self._navigator_ready, tab)
        return tab

    def _dispose(self, tab: Tab) -> None:
        """End a tab's timers, its navigator and so its engine."""
        job = self._scrolling
        if job is not None and job.tab is tab:
            job.stop.set()
            job.thread.join(1.0)  # ending the engine ends what is left
            self._scrolling = None
        tab.closed = True
        if self._scrolling is None and not self._quitting:
            self._resume_waiting()
        self._stop_animation(tab)
        if tab.refresh_timer is not None:
            tab.refresh_timer.cancel()
        self.loop.remove_reader(tab.fd)
        tab.navigator.close()

    def new_tab(
        self, request: dict[str, Any] | None = None, *, background: bool = False
    ) -> None:
        """Open a tab: an empty one editing the address, or one for the
        navigation ``request`` of the page shown."""
        if len(self.tabs) >= MAX_TABS:
            self.tab.message = f"no more than {MAX_TABS} tabs"
            return
        opener = self.navigator.shown_url
        tab = self._add_tab(())
        if request is None:
            self._select_tab(len(self.tabs) - 1)
            self.editing = "address"
            self.address.set_text("")
            return
        tab.location = request["url"]
        if background:
            self.tab.message = "opened in a new tab"
        else:
            self._select_tab(len(self.tabs) - 1)
        self._navigate(tab, lambda: tab.navigator.load(request, opener=opener))

    def _open_link(self, link: str, download: str | None = None) -> None:
        """Open a link of the page in a background tab, or, if it has a
        ``download`` that counts, download it, as Chrome does."""
        if link.lower().startswith("javascript:"):
            self.tab.message = "JavaScript is not supported yet."
            return
        info = self._work(self.tab, self.page.info)
        if info is None:
            return
        request = {
            "method": "GET",
            "url": link,
            "body": None,
            "content_type": None,
            "referrer": urldefrag(info["url"]).url,
            "target": "_blank",
        }
        if download is None:
            self.new_tab(request, background=True)
            return
        # The navigator of this tab downloads it, as for a plain click.
        request.update(target=None, download=download)
        tab = self.tab
        tab.location = link
        self._navigate(tab, lambda: tab.navigator.load(request))

    def close_tab(self, index: int) -> None:
        """Close a tab; closing the last one quits, as browsers do."""
        if not 0 <= index < len(self.tabs):
            return
        if len(self.tabs) == 1:
            self.request_quit()
            return
        active = index == self.active
        if active:
            self._leave_tab()
        self._dispose(self.tabs.pop(index))
        if index < self.active or self.active == len(self.tabs):
            self.active -= 1

    def _select_tab(self, index: int) -> None:
        if 0 <= index < len(self.tabs) and index != self.active:
            self._leave_tab()
            self.active = index

    def _leave_tab(self) -> None:
        """Stop what only the tab shown does, and drop what belongs to it."""
        self._settle()
        tab = self.tab
        self._stop_animation(tab)
        tab.animation_clock = None
        tab.hover = None
        self.popup = self.menu = None
        self.editing = None
        self._dragging = False
        self._pointer = (-1, -1)
        self._pointer_fresh = False

    # Navigation

    @property
    def page(self) -> Any:
        return self.navigator.page

    def open(self, source: str) -> None:
        """Go to what the user typed: a URL or a file path."""
        source = source.strip()
        if not source or source == "-":
            self.tab.message = "type a URL or a file path"
            return
        try:
            url = _target(source)
        except (OSError, ValueError) as error:
            self.tab.message = str(error)
            return
        self.tab.location = url
        if self.page is None:
            self.tab.notice = ()
        tab = self.tab
        self._navigate(tab, lambda: tab.navigator.load(url))

    def _navigate(self, tab: Tab, command: Callable[[], list[dict[str, Any]]]) -> None:
        """Run a navigator command and act on what it says."""
        tab.message = ""
        events = self._work(tab, command)
        if events is None:  # stopped while the page was being made
            events = tab.navigator.stop()
        for event in events:
            self._navigated(tab, event)
        if tab.navigator.loading and not tab.status.progress:
            # Before the first report, as during a slow name lookup.
            tab.status.progress, tab.status.url = "loading", tab.location
        self._arm_refresh(tab)
        self._redraw()

    def _navigator_ready(self, tab: Tab) -> None:
        if tab.closed:
            return
        if self._scrolling is not None:
            # A resource that arrived must not hold the loop up.
            self.loop.remove_reader(tab.fd)
            if tab not in self._waiting:
                self._waiting.append(tab)
            return
        # The page is not moved for this: its scroll has a thread of its own.
        events = self._work(tab, tab.navigator.handle, settle=False)
        if events is None:
            events = tab.navigator.stop()
        for event in events:
            self._navigated(tab, event)
        self._arm_refresh(tab)
        self._redraw()

    def _arm_refresh(self, tab: Tab) -> None:
        if tab.refresh_timer is not None:
            tab.refresh_timer.cancel()
            tab.refresh_timer = None
        wait = tab.navigator.timeout()
        if wait is not None:
            tab.refresh_timer = self.loop.call_later(wait, self._navigator_ready, tab)

    def _navigated(self, tab: Tab, event: dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "progress":
            size = f" {event['done'] // 1024} KiB" if event["done"] else ""
            tab.status.progress = f"loading{size}"
            tab.status.url = event["url"]
        elif kind == "page":
            tab.ahead = 0  # the scroll was the last page's
            # The page may have been made before the scheme was switched.
            self._work(tab, tab.page.set_color_scheme, self.color_scheme)
            tab.scheme = self.color_scheme
            tab.fonts = self.fonts
            tab.view_key = None
            info = tab.page.info()
            tab.location = info["url"]
            tab.title = info["title"]
            tab.focus = tab.hover = None
            tab.query = ""
            tab.data = None
            tab.pictures = []
            tab.images = {}
            tab.pixel_key = None
            self._stop_animation(tab)
            tab.animating = False
            tab.animation_clock = None
            tab.animation_cost = tab.last_cost = 0.0
            tab.interruptions = 0
            tab.animation_hold = 0.0
            tab.view_images = []
            tab.patches = {}
            tab.frame_rgba = None
            tab.left = tab.top = 0
            tab.notice = ()
            if tab is self.tab:
                self.popup = None
                if self.menu is not None and self.menu.at is not None:
                    self.menu = None
            tab.stale = True
            if event["error"]:
                tab.message = event["error"]
            elif event["status"] >= 400:
                tab.message = f"HTTP status {event['status']}"
        elif kind == "changed":
            # Resources arrived: the same page, drawn again.
            tab.stale, tab.pixel_key = True, None
        elif kind == "download_started":
            # The status line shows its progress from here on.
            tab.message = ""
            if tab.page is None:
                tab.notice = (f"Downloading {event['name']}.", "D lists downloads.")
        elif kind == "stopped":
            tab.message = "stopped"
        elif kind in ("failed", "refused"):
            refused = kind == "refused" and self.refusal is not None
            text = event["message"]
            tab.message = text
            if refused and tab.page is None:
                tab.notice = _REFUSED
            elif tab.page is None:
                tab.notice = (f"Cannot open the page: {text}",)
        if kind != "progress" and not tab.navigator.loading:
            tab.status.progress = tab.status.url = ""
            if tab.page is not None and kind != "page":
                tab.location = tab.page.info()["url"]

    # Downloads

    def _downloads_ready(self) -> None:
        for event in self.downloads.handle():
            kind = event["type"]
            if kind == "download_done":
                self._notice(
                    saved_text(event)
                    if event["page"]
                    else f"downloaded {event['name']}"
                )
            elif kind == "download_paused":
                self._notice(f"paused {event['name']}")
            elif kind == "download_failed":
                what = "saving" if event["page"] else "download"
                self._notice(f"{what} failed: {event['name']}: {event['error']}")
        self._redraw()

    def _notice(self, text: str) -> None:
        """Say ``text`` in the status line, for a while."""
        tab = self.tab
        tab.message = text = safe_text(text)

        def expire() -> None:
            if tab.message == text and not tab.closed:
                tab.message = ""
                self._redraw()

        self.loop.call_later(_NOTICE, expire)

    def _show_downloads(self) -> None:
        self.editing = None
        self.tab.message = ""
        self.download_list = DownloadList()

    def _in_downloads(self, event: Event) -> None:
        screen = self.download_list
        assert screen is not None
        action = screen.handle(event)
        if action is None:
            return
        self.tab.message = ""
        if action == "close":
            self.download_list = None
            return
        number = screen.selected
        assert number is not None
        found = next((d for d in self.downloads.list() if d["id"] == number), None)
        if found is None:
            return
        running = found["state"] in RUNNING
        if found["page"] and action in ("pause", "retry"):
            self.tab.message = "a saved page is not paused or saved again"
        elif action == "pause":
            if found["state"] == "paused":
                self.downloads.resume(number)
            elif not self.downloads.pause(number):
                self.tab.message = (
                    "a form's answer cannot be paused"
                    if running
                    else "it is not running"
                )
        elif action == "cancel":
            if not self.downloads.cancel(number):
                self.tab.message = "it is not running"
        elif action == "retry":
            if not self.downloads.retry(number):
                self.tab.message = "only a failed or cancelled download is retried"
        elif action == "remove":
            if running:
                self.tab.message = "cancel it first"
            else:
                self.downloads.remove(number)
        elif (
            found["path"] is None
            or found["state"] in ("cancelled", "paused")
            or found["deleted"]
        ):
            self.tab.message = "there is no file"
        else:
            self._copy(found["path"], "the path")

    # The engine

    def _work(
        self,
        tab: Tab,
        function: Callable[..., Any],
        *args: Any,
        settle: bool = True,
        **kwargs: Any,
    ) -> Any:
        """Call into the engine, which Stop may cut short; ``None`` if it did."""
        if settle:
            self._settle()
        status = tab.status.progress, tab.status.url
        self._busy += 1
        self._running = tab
        self._polled = time.monotonic()
        try:
            return function(*args, **kwargs)
        except ProgressCancelled:
            tab.message = "stopped"
            return None
        except Exception as error:  # noqa: BLE001 - a page must not end the browser
            tab.message = f"error: {type(error).__name__}: {error}"[:500]
            return None
        finally:
            self._busy -= 1
            if not self._busy:
                self._running = None
            if not self._busy:
                loading = tab.navigator.loading
                tab.status.progress, tab.status.url = status if loading else ("", "")

    def _engine_progress(self, event: ProgressEvent) -> None:
        job = self._scrolling
        if job is not None and threading.current_thread() is job.thread:
            # The loop reads the terminal; only Stop is passed on.
            if job.stop.is_set():
                raise ProgressCancelled
            return
        if not self._busy:
            return
        now = time.monotonic()
        if now - self._polled < _POLL:
            return
        self._polled = now
        assert self._running is not None
        self._running.status.progress = _WORKS.get(event.work, event.work)
        self._running.status.url = event.resource or ""
        self._paint_status()
        stop = self._poll_input()
        if self._stepping and self._queued and not stop:
            # An animation never keeps a key waiting: the step is tried later.
            self._interrupted = stop = True
        if stop:
            raise ProgressCancelled

    def _poll_input(self) -> bool:
        """Read the terminal while the loop cannot turn; whether to stop."""
        stop = False
        signals = self.loop.poll_signals()
        if any(
            number in signals
            for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
        ):
            stop = True
        for typed in [] if self.source is None else self.source.poll():
            if isinstance(typed, KeyEvent):
                name = typed.name.lower()
                ctrl = typed.modifiers == Modifiers.CTRL
                if name == "escape" or (ctrl and name == "c"):
                    stop = True
                    continue
                if name == "q" and not typed.modifiers and not self._typing():
                    self.quit()
                    stop = True
                    continue
            elif (
                isinstance(typed, MouseEvent)
                and typed.action == "press"
                and typed.button == "left"
                and typed.row == 0
                and self._bar is not None
                and self._bar.at(typed.column) == "reload"
                # Only for the tab's own work: a click that would stop
                # another tab's waits, and then does what the bar says.
                and self._running is self.tab
                and self.menu is self.popup is self.help is None
            ):
                stop = self._swallow = True
                continue
            self._later(typed)
        return stop

    def _later(self, event: Event) -> None:
        if not self._queued:
            self.loop.call_soon(self._replay)
        self._queued.append(event)

    def _replay(self) -> None:
        queued, self._queued = self._queued, []
        for event in queued:
            self.handle(event)

    def _paint_status(self) -> None:
        """Show the progress on the frame last drawn, without the engine."""
        frame = self._frame
        if frame is None or self.help is not None or self.download_list:
            return
        cursor = self._draw_address(frame)
        # A tab opened or closed since this frame: its rows are elsewhere.
        if self._frame_top == self.page_top:
            self._draw_strip(frame)
        cursor = self._draw_status(frame) or cursor
        if self.menu is not None:
            self.menu.draw(frame)
            cursor = None
        self.screen.draw(frame, cursor, self._shown_pictures)

    def _react(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Give the page an input and act on its reaction."""
        if self.page is None:
            return None
        if self.tab.data is None:
            # A page that has not drawn a frame yet still has its default
            # viewport, and would scroll to a match or focus for that size.
            self._render()
        reaction = self._work(self.tab, function, *args, **kwargs)
        if reaction is None:
            return None
        self.tab.focus = reaction["focus"]
        if not self.pixels:
            self.tab.left = round(reaction["scroll_x"] / 8.0)
        if reaction["changed"]:
            self.tab.stale = True
            self.navigator.note_url()
            self.tab.location = self.page.info()["url"]
        if reaction["message"]:
            self.tab.message = reaction["message"]
        if reaction["options"] is not None:
            self._open_list(reaction["options"])
        if reaction["navigate"] is not None:
            request = reaction["navigate"]
            if request["target"] is not None and request["method"] == "GET":
                self.new_tab(request)
            else:
                tab = self.tab
                tab.location = request["url"]
                self._navigate(tab, lambda: tab.navigator.load(request))
        return reaction

    def _open_list(self, options: list[dict[str, Any]]) -> None:
        labels = [
            f"{o['group']}: {o['label']}" if o["group"] else o["label"] for o in options
        ]
        selected = next((i for i, o in enumerate(options) if o["selected"]), 0)
        self.popup = PopupList(labels, selected, anchor=self._anchor)

    # Frames of the page

    @property
    def page_top(self) -> int:
        """The first row of the page: below the address and the tab strip."""
        return 2 if len(self.tabs) > 1 else 1

    def _area(self) -> tuple[int, int]:
        """The page's rows and columns (without the scroll bar)."""
        rows = max(1, self.rows - 1 - self.page_top)
        return rows, max(1, self.columns - (0 if self.pixels else 1))

    def _scale(self) -> float:
        return max(1.0, self.abilities.cell_size[1] / 16.0)

    def _render(self) -> None:
        """Ask the page for a new frame."""
        tab = self.tab
        if self.page is None or self._scrolling is not None:
            return  # what is stale is drawn when the scroll's frame is here
        if tab.scheme != self.color_scheme:
            self._work(tab, self.page.set_color_scheme, self.color_scheme)
            tab.scheme = self.color_scheme
            tab.stale, tab.pixel_key = True, None
        rows, columns = self._area()
        drawing = None if self.pixels else self._drawing()
        key = (rows, columns, self.page_top, self.pixels, drawing)
        if tab.view_key is not None and tab.view_key != key:
            # Another size, mode or way to draw images than the last frame of
            # this tab was for.
            if tab.view_key[3] != self.pixels:
                tab.data, tab.pictures = None, []
            elif tab.view_key[4] != drawing:
                tab.pictures = []
            tab.stale, tab.pixel_key = True, None
        if not self.pixels and tab.data is not None and tab.colors != self.colors:
            self._convert_cells(tab)
        if not tab.stale:
            return
        # Once: a frame that was stopped is not tried again until asked for.
        tab.stale = False
        tab.view_key = key
        if self.pixels:
            self._render_pixels(rows, columns)
        else:
            self._render_cells(rows, columns)
        if self.tab.data is None:
            if not self.tab.notice:
                self.tab.notice = ("This page was not drawn. r loads it again.",)
            return
        # The page may animate: the first step says.
        self.tab.animating = True
        if self.tab.animation_clock is None:
            self.tab.animation_clock = time.monotonic()
        self._arm_animation(0.0)

    def _drawing(self) -> tuple[str, bool]:
        """What ``frame_cells`` is asked for: ``images`` and ``graphics``."""
        if self.images != "real":
            return self.images, False
        # The cells under the real pictures.
        return ("ascii" if self.screen.depth == "none" else "halfblocks"), True

    def _terminal_colors(self, canvas: Any) -> TerminalColors | None:
        """How cells on ``canvas`` are converted to the terminal's colours."""
        if self.colors != "terminal":
            return None
        background = self.abilities.background
        canvas = PAGE_BACKGROUND if canvas is None else tuple(canvas)
        return TerminalColors((0, 0, 0) if background is None else background, canvas)

    def _convert_cells(self, tab: Tab) -> None:
        """The cells to draw, from the frame the page gave."""
        grid = TextGrid.from_data(tab.data)
        terminal = self._terminal_colors(grid.canvas)
        tab.grid = [grid_cells(row, terminal=terminal) for row in grid.rows]
        # Below the page's last row the canvas goes on.
        canvas = PAGE_BACKGROUND if grid.canvas is None else grid.canvas
        tab.canvas = Style(bg=None if terminal is not None else canvas)
        tab.colors = self.colors

    def _render_cells(self, rows: int, columns: int) -> None:
        images, graphics = self._drawing()
        data = self._work(
            self.tab,
            self.page.frame_cells,
            columns,
            rows,
            images=images,
            overflow="wrap",
            graphics=graphics,
        )
        if data is None:
            return
        left = self.page.scroll_position()["scroll_x"]
        self._apply_frame_cells(self.tab, data, graphics, left)

    def _apply_frame_cells(
        self, tab: Tab, data: dict[str, Any], graphics: bool, left: float
    ) -> None:
        tab.data = data
        tab.notice = ()
        self._convert_cells(tab)
        tab.top = data["scroll_row"]
        tab.total = data["total_rows"]
        tab.left = round(left / 8.0)
        tab.caret = data["caret"]
        tab.pictures = []
        if not graphics:
            tab.images, tab.view_images = {}, []
            return
        images_by_data = {}
        pictures = []
        for image in data["images"]:
            key = id(image["rgba"])
            found = tab.images.get(key)
            if found is None:
                found = Image(image["width"], image["height"], bytes(image["rgba"]))
            images_by_data[key] = found
            pictures.append(found)
        tab.images = images_by_data
        tab.view_images = pictures
        for placement in data["placements"]:
            x, y, width, height = placement["source"]
            tab.pictures.append(
                Picture(
                    placement["row"] + self.page_top,
                    placement["column"] - tab.left,
                    placement["rows"],
                    placement["columns"],
                    pictures[placement["image"]],
                    Rect(x, y, width, height),
                )
            )

    def _render_pixels(self, rows: int, columns: int) -> None:
        frame = self._work(self.tab, self._pixel_call(self.tab, rows, columns))
        if frame is not None:
            self._apply_frame_pixels(self.tab, frame)

    def _pixel_call(
        self, tab: Tab, rows: int, columns: int
    ) -> Callable[[], dict[str, Any]]:
        """``frame_pixels`` for ``tab``."""
        cell_width, cell_height = self.abilities.cell_size
        scale = self._scale()
        # The frame whose pixels are held, so that only what changed comes.
        previous = tab.data
        base = None if previous is None else previous.get("id")
        return partial(
            tab.page.frame_pixels,
            max(1, int(columns * cell_width / scale)),
            max(1, int(rows * cell_height / scale)),
            scale=scale,
            base=base,
        )

    def _apply_frame_pixels(self, tab: Tab, frame: dict[str, Any]) -> None:
        cell_height = self.abilities.cell_size[1]
        scale = self._scale()
        previous = tab.data
        if "moved" in frame:
            size = frame.get("from", (frame["width"], frame["height"]))
            if (
                previous is None
                or previous.get("id") != frame["base"]
                or (previous["width"], previous["height"]) != tuple(size)
            ):
                tab.stale, tab.pixel_key = True, None  # asked again, whole
                return
            pixels = previous["rgba"]
            if not isinstance(pixels, bytearray):
                pixels = bytearray(pixels)
            pixels = apply_moved(pixels, frame)
            frame["rgba"] = pixels
        tab.data = frame
        tab.notice = ()
        # Where nothing is drawn yet, while scrolling.
        tab.canvas = Style(bg=tuple(frame.get("canvas", PAGE_BACKGROUND))[:3])
        tab.top = round(frame["scroll_y"] * scale / cell_height)
        tab.total = round(frame["content_height"] * scale / cell_height)
        key = (frame["width"], frame["height"], frame["caret"])
        # Patches are cut from the newest frame's pixels.
        tab.frame_rgba = None
        if frame["damage"] == [] and key == tab.pixel_key and tab.pictures:
            return
        tab.pixel_key = key
        tab.patches = {}
        tab.pictures = pixel_page(
            frame["rgba"],
            (frame["width"], frame["height"]),
            self.page_top,
            0,
            self.abilities.cell_size,
            frame["caret"],
            tab.tiles,
        )

    # Animations

    def _arm_animation(self, delay: float) -> None:
        """Take the next step in ``delay`` seconds, at most ten a second and
        less often when a step is slow, unless one is due sooner."""
        if self.paused or self._quitting:
            return
        now = self.loop.time()
        delay = max(
            delay, _STEP, 4 * self.tab.animation_cost, self.tab.animation_hold - now
        )
        due = now + delay
        if self.tab.animation_timer is not None:
            if self.tab.animation_due <= due:
                return
            self.tab.animation_timer.cancel()
        self.tab.animation_due = due
        self.tab.animation_timer = self.loop.call_later(delay, self._animate)

    def _stop_animation(self, tab: Tab | None = None) -> None:
        tab = self.tab if tab is None else tab
        if tab.animation_timer is not None:
            tab.animation_timer.cancel()
            tab.animation_timer = None

    def _animate(self) -> None:
        """Let the engine know the time passed, and show what changed."""
        self.tab.animation_timer = None
        if self.paused or self._quitting or self.page is None:
            return
        if self.help is not None or self.popup is not None or self.menu is not None:
            return  # drawing without them starts the clock again
        if self.tab.stale or self.tab.data is None:
            self._redraw()  # the new frame arms the next step
            return
        if self._busy or self._queued or self._scrolling is not None:
            self._arm_animation(0.0)
            return
        started = time.monotonic()
        clock = (
            started if self.tab.animation_clock is None else self.tab.animation_clock
        )
        elapsed = max(0, int((started - clock) * 1000))
        self.tab.animation_clock = clock + elapsed / 1000
        message = self.tab.message
        self._stepping, self._interrupted = True, False
        try:
            step = self._work(self.tab, self.page.advance_animations, elapsed)
        finally:
            self._stepping = False
        if step is None and self._interrupted:
            self.tab.message = message
            self.tab.interruptions += 1
            wait = min(8.0, 2.0 ** (self.tab.interruptions - 1))
            self.tab.animation_hold = self.loop.time() + wait
            self._arm_animation(wait)
            self._redraw()
            return
        if step is None:
            # Stopped, as by Escape while a long GIF was decoded: leave it be.
            self.tab.animating = False
            if self.tab.message == "stopped":
                self.paused = True
                self.tab.message = "stopped; animations paused (a resumes them)"
            self._redraw()
            return
        if step["changed"]:
            if self.pixels:
                self._apply_patches(step["patches"])
            else:
                self._apply_cells(step)
            self.draw()
        # What two steps in a row cost: one slow step, such as the one that
        # decodes the frames, does not slow those after it.
        cost = time.monotonic() - started
        self.tab.animation_cost = min(cost, self.tab.last_cost)
        self.tab.last_cost = cost
        self.tab.interruptions = 0
        if step["next_ms"] is None:
            self.tab.animating = False  # until something else is drawn
        else:
            self._arm_animation(step["next_ms"] / 1000)

    def _apply_cells(self, step: dict[str, Any]) -> None:
        data = self.tab.data
        made = TextGrid.from_data(
            {**data, "rows": step["rows"], "columns": 0, "width": 0}
        ).rows
        terminal = self._terminal_colors(data["canvas"])
        for (row, column), runs, cells in zip(
            step["segments"], step["rows"], made, strict=True
        ):
            if not (0 <= row < len(self.tab.grid) and 0 <= column):
                continue
            stop = column + len(cells)
            if stop > len(self.tab.grid[row]):
                continue
            data["rows"][row][column:stop] = runs
            self.tab.grid[row][column:stop] = grid_cells(cells, terminal=terminal)
        for changed in step["images"]:
            number = changed["image"]
            if number >= len(self.tab.view_images):
                continue
            old = self.tab.view_images[number]
            new = Image(changed["width"], changed["height"], bytes(changed["rgba"]))
            self.tab.view_images[number] = new
            data["images"][number] = changed
            alpha = new.rgba[3::4]
            erase = alpha.count(255) != len(alpha)
            self.tab.pictures = [
                replace(picture, image=new, animated=True, erase=erase)
                if picture.image is old
                else picture
                for picture in self.tab.pictures
            ]

    def _apply_patches(self, patches: list[dict[str, Any]]) -> None:
        """Pixel mode: put the cells the patches touch over the page's picture,
        which stays as it is in the terminal."""
        if not self.tab.pictures:
            return
        row, column = self.page_top, 0
        cell_width, cell_height = self.abilities.cell_size
        width, height = self.tab.data["width"], self.tab.data["height"]
        if self.tab.frame_rgba is None:
            self.tab.frame_rgba = bytearray(self.tab.data["rgba"])
        rgba = self.tab.frame_rgba
        places = []
        for patch in patches:
            x, y = patch["x"], patch["y"]
            across, down = patch["width"], patch["height"]
            if x + across > width or y + down > height:
                continue
            for line in range(down):
                at = ((y + line) * width + x) * 4
                rgba[at : at + across * 4] = patch["rgba"][
                    line * across * 4 : (line + 1) * across * 4
                ]
            # The cells it covers.
            left, top = x // cell_width, y // cell_height
            right = -(-(x + across) // cell_width)
            bottom = -(-(y + down) // cell_height)
            places.append((left, top, right, bottom))
        for left, top, right, bottom in places:
            x0, y0 = left * cell_width, top * cell_height
            size = ((right - left) * cell_width, (bottom - top) * cell_height)
            crop = crop_cells(rgba, (width, height), x0, y0, *size)
            caret = self.tab.data["caret"]
            if caret is not None:
                crop = invert(crop, size, (caret[0] - x0, caret[1] - y0, *caret[2:]))
            picture = Picture(
                row + top,
                column + left,
                bottom - top,
                right - left,
                Image(*size, crop),
                Rect(0, 0, *size),
                animated=True,
            )
            # The newest goes last, on top.
            self.tab.patches.pop(picture.place, None)
            self.tab.patches[picture.place] = picture
        base = [p for p in self.tab.pictures if p.tile]
        self.tab.pictures = [*base, *self.tab.patches.values()]

    # Settings

    def set_setting(self, name: str, value: str) -> None:
        """Change a setting of the menu: ``images`` (``"real"`` or a cell
        method), ``display`` (``"text"`` or ``"pixels"``), ``fonts``,
        ``scheme``, ``colors``, ``depth`` or ``animations`` (``"play"`` or
        ``"pause"``). It applies to the tab shown at once, and to the others
        when they are shown."""
        if name == "images":
            if value == "real" and self.protocol is None:
                self.tab.message = "this terminal shows no images"
                return
            self.images = value
            self.tab.message = f"images: {_IMAGE_NAMES[value].lower()}"
            if self.pixels:
                self.tab.message += " (in text mode)"
        elif name == "display":
            if (value == "pixels") != self.pixels:
                self._toggle_pixels()
            if (value == "pixels") == self.pixels:
                self.tab.message = f"shown as {value}"
        elif name == "fonts":
            self.fonts = self._pages.fonts = value
            self.tab.message = f"{value} fonts in pixel mode, for pages loaded from now"
        elif name == "scheme":
            self._set_color_scheme(value)
        elif name == "colors":
            self.colors = value
            self.tab.message = f"the {value}'s colors in text mode"
        elif name == "depth":
            self.screen.set_depth(value)
            self.tab.message = f"color depth: {value}"
        elif name == "animations":
            if (value == "pause") != self.paused:
                self._toggle_animations()
        else:
            raise ValueError(f"unknown setting: {name!r}")

    def _effective_scheme(self, choice: str) -> str:
        if choice == "terminal":
            return "dark" if self.abilities.dark else "light"
        return choice

    def _toggle_animations(self) -> None:
        self.paused = not self.paused
        if self.paused:
            self._stop_animation()
            self.tab.message = "animations paused (a resumes them)"
        else:
            self.tab.message = "animations resumed"
            self.tab.animation_clock = time.monotonic()
            self._arm_animation(0.0)

    # Drawing

    def _redraw(self) -> None:
        if not self._draw_queued and not self._quitting:
            self._draw_queued = True
            self.loop.call_soon(self.draw)

    def draw(self) -> None:
        self._draw_queued = False
        if self._quitting:
            return
        self._render()
        frame = self._frame = Frame(self.rows, self.columns)
        self._frame_top = self.page_top
        if self.help is not None:
            self.help.draw(frame)
            self.screen.draw(frame)
            return
        if self.download_list is not None:
            self.download_list.draw(frame, self.downloads.list(), self.tab.message)
            self._shown_pictures = []
            self.screen.draw(frame)
            return
        cursor = self._draw_page(frame)
        cursor = self._draw_address(frame) or cursor
        self._draw_strip(frame)
        cursor = self._draw_status(frame) or cursor
        if self.popup is not None:
            self.popup.draw(frame)
            cursor = None
        elif self.menu is not None:
            self.menu.draw(frame)
            cursor = None
        elif self.tab.animating and self.tab.animation_timer is None:
            self._arm_animation(0.0)
        self._shown_pictures = self._pictures_shown()
        self.screen.draw(frame, cursor, self._shown_pictures)

    def _moved_pictures(self) -> list[Picture]:
        """The page's pictures where they are while a scroll is under way."""
        ahead = self.tab.ahead
        if not ahead:
            return self.tab.pictures
        first, rows = self.page_top, self._area()[0]
        moved = []
        for picture in self.tab.pictures:
            row = picture.row - ahead
            top, bottom = max(row, first), min(row + picture.rows, first + rows)
            if bottom <= top:
                continue
            source = picture.source
            if (top, bottom) != (row, row + picture.rows):
                each = source.height / picture.rows
                source = Rect(
                    source.x,
                    source.y + round((top - row) * each),
                    source.width,
                    round((bottom - top) * each),
                )
            moved.append(replace(picture, row=top, rows=bottom - top, source=source))
        return moved

    def _pictures_shown(self) -> list[Picture]:
        if self.help is not None or self.download_list or self.tab.data is None:
            return []
        pictures = self._moved_pictures()
        if self.menu is not None:
            top, left, height, width = self.menu.box
        elif self.popup is not None:
            top, left, height, width = self.popup._box
        else:
            return pictures
        return [
            p
            for p in pictures
            if p.row + p.rows <= top
            or p.row >= top + height
            or p.column + p.columns <= left
            or p.column >= left + width
        ]

    def _draw_address(self, frame: Frame) -> tuple[int, int] | None:
        """The navigation bar."""
        tab = self.tab
        history = tab.navigator.history()
        index, entries = history["index"], len(history["entries"])
        bar = self._bar = nav_bar(
            frame,
            back=index > 0,
            forward=index < entries - 1,
            reload=index >= 0,
            loading=tab.navigator.loading or tab is self._running,
            unsafe=self.no_sandbox,
            hover="menu" if self.menu is not None else self._bar_hover,
            unicode=self.abilities.unicode,
        )
        if self.editing == "address":
            return self.address.draw(frame, 0, bar.start, bar.width, _ADDRESS)
        url = elide_middle(safe_url(tab.location), bar.width)
        frame.put(0, bar.start, url, _ADDRESS)
        return None

    def _draw_strip(self, frame: Frame) -> None:
        self._strip_zones = []
        if len(self.tabs) < 2:
            return
        labels = [
            (tab.label(), tab.navigator.loading or tab is self._running)
            for tab in self.tabs
        ]
        self._strip_first, self._strip_zones = tab_strip(
            frame,
            1,
            labels,
            self.active,
            self._strip_first,
            unicode=self.abilities.unicode,
        )

    def _draw_status(self, frame: Frame) -> tuple[int, int] | None:
        row = frame.rows - 1
        if self.editing == "find":
            frame.fill(row, 0, 1, frame.columns)
            frame.put(row, 0, "/")
            return self.finder.draw(frame, row, 1, frame.columns - 1)
        status = self.tab.status
        line = StatusLine()
        link = self._link()
        line.progress = status.progress
        line.url = status.url if status.progress else (link or "")
        running = self._running
        if running is not None and running is not self.tab:
            number = self.tabs.index(running) + 1
            line.progress = f"tab {number}: {running.status.progress}"
            line.url = running.status.url
        line.message = self.tab.message or ("" if line.url else self.tab.title)
        if not line.progress and time.monotonic() >= self._confirm_until:
            # While no page loads, the left side shows the downloads, but it
            # makes room for the question whether to quit, to be read whole.
            line.progress = summary(self.downloads.list())
        line.draw(frame, row, 0, frame.columns)
        return None

    def _link(self) -> str | None:
        """The hovered or else the focused link's URL."""
        if self.tab.hover is None and self.tab.focus is not None:
            return self.tab.focus["link"]
        return self.tab.hover

    def _draw_page(self, frame: Frame) -> tuple[int, int] | None:
        rows, columns = self._area()
        if self.tab.data is None or self.page is None:
            for number, text in enumerate(self.tab.notice[:rows]):
                frame.put(number + self.page_top + 1, 2, safe_text(text))
            return None
        if not self.pixels:
            top = self.page_top
            frame.fill(top, 0, rows, columns, self.tab.canvas)
            ahead = self.tab.ahead  # rows not drawn yet stay canvas
            for number in range(max(0, -ahead), rows):
                if number + ahead < len(self.tab.grid):
                    cells = self.tab.grid[number + ahead]
                    frame.blit(number + top, 0, cells, columns, self.tab.left)
            self._draw_bar(frame, rows)
            caret = self.tab.caret
            if (
                caret is not None
                and 0 <= caret[0] - ahead < rows
                and 0 <= caret[1] - self.tab.left < columns
            ):
                return (caret[0] - ahead + top, caret[1] - self.tab.left)
        elif self.tab.ahead:
            frame.fill(self.page_top, 0, rows, columns, self.tab.canvas)
        return None

    def _draw_bar(self, frame: Frame, rows: int) -> None:
        total = self.tab.total
        start = length = 0
        if total > rows:
            length = max(1, rows * rows // total)
            hidden = total - rows
            top = min(hidden, max(0, self.tab.top + self.tab.ahead))
            start = (top * (rows - length) + hidden // 2) // hidden
        for y in range(rows):
            thumb = start <= y < start + length
            frame.put(y + self.page_top, frame.columns - 1, "█" if thumb else "│")

    # Input

    def resize(self, rows: int, columns: int) -> None:
        self.handle(ResizeEvent(rows, columns))

    def repaint(self) -> None:
        # After a suspend: the time away does not count.
        self.tab.animation_clock = None
        self.screen.invalidate()
        self._redraw()

    def _typing(self) -> bool:
        """Whether keys type into something."""
        return self.editing is not None or (
            self.tab.focus is not None and self.tab.focus["value"] is not None
        )

    def handle(self, event: Event) -> None:
        if self._quitting:
            return
        if self._scrolling is not None and self._stops(event):
            self._scrolling.stop.set()
            self._scrolling.tab.ahead = 0
            self._scrolling.tab.message = "stopped"
        elif isinstance(event, ResizeEvent):
            self.rows, self.columns = event.rows, event.columns
            if self.menu is not None and self.menu.at is not None:
                self.menu = None  # what it was opened on has moved
            self.tab.pixel_key = None
            self.tab.stale = True
        elif self.help is not None:
            if self.help.handle(event) == "close":
                self.help = None
        elif self.download_list is not None:
            if isinstance(event, MouseEvent) and event.action == "press":
                self._swallow = True
            self._in_downloads(event)
        elif self.popup is not None:
            if isinstance(event, MouseEvent) and event.action == "press":
                self._swallow = True
            self._in_popup(event)
        elif self.menu is not None:
            if isinstance(event, MouseEvent) and event.action == "press":
                self._swallow = True
            self._in_menu(event)
        elif isinstance(event, KeyEvent) and self._tab_key(event):
            pass
        elif isinstance(event, MouseEvent):
            self._mouse(event)
        elif self.editing is not None:
            self._in_editor(event)
        elif isinstance(event, PasteEvent):
            self._paste(event.text)
        elif isinstance(event, KeyEvent):
            self._key(event)
        self._redraw()

    def _stops(self, event: Event) -> bool:
        """Whether ``event`` is a Stop key for the engine's work."""
        if not isinstance(event, KeyEvent) or self._typing():
            return False
        name = event.name.lower()
        return name == "escape" or (event.modifiers == Modifiers.CTRL and name == "c")

    def _tab_key(self, event: KeyEvent) -> bool:
        """The keys for tabs that work whatever has the focus."""
        name, modifiers = event.name.lower(), event.modifiers
        if modifiers == Modifiers.CTRL:
            if name == "t":
                self.new_tab()
            elif name == "w":
                # In a line being edited it deletes a word, while there is one.
                editor = self.address if self.editing == "address" else self.finder
                if self.editing is not None and editor.text:
                    return False
                self.close_tab(self.active)
            elif name in ("pageup", "pagedown"):
                self._next_tab(-1 if name == "pageup" else 1)
            else:
                return False
        elif name == "f10" and not modifiers:
            self._open_menu()
        elif name == "f10" and modifiers == Modifiers.SHIFT:
            if self.editing is None:
                self._open_context()
        elif modifiers == Modifiers.ALT and len(name) == 1 and name in "123456789":
            number = int(name)
            self._select_tab(len(self.tabs) - 1 if number == 9 else number - 1)
        else:
            return False
        return True

    def _open_menu(self) -> None:
        tab = self.tab
        self.editing = None
        page = tab.page is not None
        history = tab.navigator.history()["index"] >= 0
        items = [
            MenuItem("New tab", "Ctrl+T", "new", len(self.tabs) < MAX_TABS),
            MenuItem("Close tab", "Ctrl+W", "close"),
            MenuItem("Reload", "r", "reload", history),
            MenuItem("Find in page", "/", "find", page),
            MenuItem("Copy page address", "Y", "copy", bool(tab.location)),
            MenuItem(
                "Save page as",
                action="save",
                enabled=page,
                value="s",
                submenu=self._save_items(),
            ),
            MenuItem("Downloads", "D", "downloads"),
            MenuItem("Help", "?", "help"),
            MenuItem("Quit", "q", "quit"),
            MenuItem(enabled=False),
            *self._settings_items(),
        ]
        self.menu = Menu(items, unicode=self.abilities.unicode)

    def _save_items(self) -> tuple[MenuItem, ...]:
        """The choices of "Save page as", the last one marked."""
        return tuple(
            MenuItem(label, action=f"save:{value}", checked=value == self.save_choice)
            for value, label in CHOICES.items()
        )

    def _ask_to_save(self) -> None:
        if self.tab.page is None:
            return
        self.editing = None
        self.menu = Menu(self._save_items(), unicode=self.abilities.unicode)

    def _save_page(self, choice: str) -> None:
        """Save the page to the downloads folder."""
        self.save_choice = choice
        tab = self.tab
        self.tab.message = ""

        def save() -> None:
            try:
                save_page(tab.navigator, self.downloads, choice)
            except SaveError as error:
                tab.message = str(error)

        self._work(tab, save)

    def _settings_items(self) -> list[MenuItem]:
        """One item for each setting, with its choices in a submenu."""
        protocol = self.protocol
        needs = "" if protocol else "needs image support"

        def setting(
            label: str,
            name: str,
            current: str,
            value: str,
            choices: list[tuple[str, str, str, bool]],
            *more: MenuItem,
        ) -> MenuItem:
            submenu = tuple(
                MenuItem(
                    text,
                    action=f"set:{name}:{choice}",
                    enabled=enabled,
                    hint=hint,
                    checked=choice == current,
                )
                for choice, text, hint, enabled in choices
            )
            return MenuItem(label, value=value, submenu=submenu + more)

        real = f"Real images ({protocol})" if protocol else "Real images"
        images = [
            ("real", real, needs, protocol is not None),
            *(
                (method, _IMAGE_NAMES[method], hint, True)
                for method, hint in _IMAGE_HINTS
            ),
        ]
        shown = self.images
        if shown == "real":
            shown = protocol or ""
        else:
            shown = _IMAGE_NAMES[shown].lower()
        display = "pixels" if self.pixels else "text"
        reload = self.tab.page is not None and self.tab.fonts != self.fonts
        dark = self.abilities.dark
        follows = "now light" if dark is False else "now dark"
        if dark is None:
            follows = "unknown: light"
        depth = self.screen.depth
        depths = [
            (name, text, "detected" if name == self.abilities.depth else "", True)
            for name, text in _DEPTH_NAMES.items()
        ]
        paused = "pause" if self.paused else "play"
        return [
            setting(
                "Images",
                "images",
                self.images,
                shown,
                images,
                *(
                    [MenuItem("(used in text mode)", enabled=False)]
                    if self.pixels
                    else []
                ),
            ),
            setting(
                "Display",
                "display",
                display,
                display,
                [
                    ("text", "Text", "", True),
                    ("pixels", "Pixels", needs, protocol is not None),
                ],
            ),
            setting(
                "Fonts",
                "fonts",
                self.fonts,
                self.fonts,
                [
                    ("system", "System fonts", "pixel mode only", True),
                    ("bitmap", "Bitmap font", "pixel mode only", True),
                ],
                MenuItem(enabled=False),
                MenuItem(
                    "Reload to apply", action="reload", enabled=reload, checked=False
                ),
            ),
            setting(
                "Color scheme",
                "scheme",
                self.scheme_choice,
                self.scheme_choice,
                [
                    ("light", "Light", "", True),
                    ("dark", "Dark", "", True),
                    ("terminal", "Follow terminal", follows, True),
                ],
            ),
            setting(
                "Colors",
                "colors",
                self.colors,
                self.colors,
                [
                    ("page", "Page's colors", "text mode", True),
                    ("terminal", "Terminal's colors", "text mode", True),
                ],
            ),
            setting("Color depth", "depth", depth, depth, depths),
            setting(
                "Animations",
                "animations",
                paused,
                "paused" if self.paused else "playing",
                [("play", "Play", "", True), ("pause", "Pause", "", True)],
            ),
        ]

    def _open_context(self, event: MouseEvent | None = None) -> None:
        """The context menu at ``event``, or for the focused element."""
        tab = self.tab
        page = tab.page
        if page is None or tab.data is None:
            return
        self.editing = None
        tab.message = ""
        if event is None:
            found = self._work(tab, page.context_at)
        else:
            x, y, cells = self._point(event)
            found = self._work(tab, page.context_at, x, y, cells=cells)
        if found is None:
            return
        self._react(lambda: found["reaction"])
        if tab is not self.tab or tab.page is not page:
            return
        opener = tab.navigator.shown_url
        items = [
            MenuItem(e.label, "", f"context:{e.action}", e.enabled)
            if e.action
            else MenuItem(enabled=False)
            for e in entries(found, tab.navigator, opener, paste=None)
        ]
        at = self._context_cell(found) if event is None else (event.row, event.column)
        self._context = page, opener, found
        self.menu = Menu(items, unicode=self.abilities.unicode, at=at)

    def _pointer_event(self) -> MouseEvent | None:
        """A right press where the mouse is, for the ``c`` key, or ``None``
        for the focused element: when the mouse has not moved over the page
        since the focus last moved by Tab."""
        row, column = self._pointer
        rows, columns = self._area()
        if not self._pointer_fresh or not 0 <= row - self.page_top < rows:
            return None
        if not 0 <= column < columns:
            return None
        return MouseEvent("right", "press", column, row)

    def _context_cell(self, found: dict[str, Any]) -> tuple[int, int]:
        """The cell under the element a key opened the context menu for."""
        x, y = found["x"], found["y"]
        if not self.pixels:
            row = int(y // 16) - self.tab.top
            column = int(x // 8) - self.tab.left
        else:
            reaction = found["reaction"]
            cell_width, cell_height = self.abilities.cell_size
            scale = self._scale()
            row = int((y - reaction["scroll_y"]) * scale // cell_height)
            column = int((x - reaction["scroll_x"]) * scale // cell_width)
        rows, columns = self._area()
        row = max(0, min(row, rows - 1))
        return row + self.page_top, max(0, min(column, columns - 1))

    def _context_action(self, action: str) -> None:
        """What an item of the context menu does."""
        assert self._context is not None
        page, opener, found = self._context
        tab = self.tab
        if tab.page is not page:
            tab.message = "the page changed"
        elif action in ("back", "forward"):
            command = tab.navigator.back if action == "back" else tab.navigator.forward
            self._navigate(tab, command)
        elif action == "reload":
            self._navigate(tab, tab.navigator.reload)
        elif action == "save-page":
            self._ask_to_save()
        elif action == "select-all":
            self._react(page.select_all)
        elif action == "copy":
            self._copy(self._selected_text(), "the selection")
        elif action == "cut":
            # Removed only once all of it is on the clipboard.
            if self._copy(self._selected_text(), "the selection"):
                self._react(page.delete_selection)
        else:
            done = self._work(
                tab, act, action, found, page, tab.navigator, opener, self.downloads
            )
            if done is None:
                return
            kind, value = done
            if kind == "open":
                self.new_tab(value, background=True)
            elif kind == "copy":
                what = "the link's text" if action == "copy-text" else "the address"
                self._copy(value, what)
            else:
                tab.message = value

    def _in_menu(self, event: Event) -> None:
        assert self.menu is not None
        if (
            isinstance(event, MouseEvent)
            and event.action == "press"
            and event.button == "right"
            and self.menu.at is not None
        ):
            top, left, height, width = self.menu.box
            if not (
                top <= event.row < top + height and left <= event.column < left + width
            ):
                self.menu = None
                self._mouse(event)  # the menu moves there
            return
        action = self.menu.handle(event)
        if action == "cancel":
            self.menu = None
        elif action == "select":
            chosen, self.menu = self.menu.action, None
            self._run(chosen)

    def _run(self, action: str) -> None:
        """What an item of the menu does, as its key does."""
        if action.startswith("context:"):
            self._context_action(action.removeprefix("context:"))
        elif action.startswith("set:"):
            _, name, value = action.split(":")
            self.set_setting(name, value)
        elif action.startswith("save:"):
            self._save_page(action.partition(":")[2])
        elif action == "new":
            self.new_tab()
        elif action == "close":
            self.close_tab(self.active)
        elif action == "reload":
            self._navigate(self.tab, self.tab.navigator.reload)
        elif action == "find":
            self._edit_find()
        elif action == "copy":
            self._copy(self.tab.location, "the page's address")
        elif action == "help":
            self.help = HelpScreen(HELP)
        elif action == "downloads":
            self._show_downloads()
        elif action == "quit":
            self.request_quit()

    def _edit_find(self) -> None:
        self.editing = "find"
        self.finder.set_text("")

    def _next_tab(self, step: int) -> None:
        self._select_tab((self.active + step) % len(self.tabs))

    def _in_popup(self, event: Event) -> None:
        assert self.popup is not None
        action = self.popup.handle(event)
        if action == "select":
            index = self.popup.selected
            self.popup = None
            self._react(self.page.choose, index)
        elif action == "cancel":
            self.popup = None

    def _paste(self, text: str) -> None:
        """A paste into the page: only a focused text field takes it."""
        if self.tab.focus is None or self.tab.focus["value"] is None:
            return
        text = clean_text(text)
        if self.tab.focus["tag"] != "textarea":
            text = one_line(text)
        if text:
            self._react(self.page.text, text)

    def _in_editor(self, event: Event) -> None:
        # The address bar drops line ends itself: a long URL may be wrapped.
        if self.editing == "find" and isinstance(event, PasteEvent):
            event = PasteEvent(one_line(clean_text(event.text)))
        editor = self.address if self.editing == "address" else self.finder
        action = editor.handle(event)
        if action == "cancel":
            self.editing = None
        elif action == "submit":
            editing, self.editing = self.editing, None
            if editing == "address":
                self.open(editor.text)
            else:
                self._find(editor.text)

    def _edit_address(self) -> None:
        self.editing = "address"
        self.tab.message = ""
        self.address.set_text(self.tab.location)

    def _find(self, query: str) -> None:
        if self.page is None:
            return
        self.tab.query = query
        reaction = self._react(self.page.find, query)
        if reaction is not None and query:
            self._matched(reaction)

    def _matched(self, reaction: dict[str, Any]) -> None:
        if reaction["matches"]:
            self.tab.message = f"match {reaction['match'] + 1} of {reaction['matches']}"
        else:
            self.tab.message = "not found"

    def _key(self, event: KeyEvent) -> None:
        name, modifiers = event.name, event.modifiers
        ctrl = bool(modifiers & Modifiers.CTRL)
        alt = bool(modifiers & Modifiers.ALT)
        if ctrl or alt:
            name = name.lower()
        if ctrl:
            if name == "l":
                self._edit_address()
            elif name == "c":
                if self.navigator.loading:
                    self._navigate(self.tab, self.navigator.stop)
                else:
                    self.tab.message = "press q to quit"
            elif name == "y":
                self._copy_field()
            elif name == "s":
                self._ask_to_save()
            elif name == "a":
                if self.page is not None:
                    self.tab.message = ""
                    self._react(self.page.select_all)
            elif self._typing() and name in _WORD_KEYS:
                self._in_field(event)
            elif name == "enter":
                focus = self.tab.focus
                if focus is not None and focus["link"] is not None:
                    self._open_link(focus["link"], focus.get("download"))
            elif name == "z":
                self.screen.suspend()
                self.tab.animation_clock = None
            return
        if alt:
            if name == "left":
                self._navigate(self.tab, self.navigator.back)
            elif name == "right":
                self._navigate(self.tab, self.navigator.forward)
            return
        if name == "f1":
            self.help = HelpScreen(HELP)
            return
        if name == "escape" and self.navigator.loading:
            self._navigate(self.tab, self.navigator.stop)
            return
        if name == "tab":
            self.tab.message = ""
            # The menu key follows the focus again, not the mouse.
            self._pointer_fresh = False
            shift = bool(modifiers & Modifiers.SHIFT)
            if self.page is not None:
                self._react(self.page.key, "Tab", shift=shift)
            return
        if self._typing():
            self._in_field(event)
            return
        self._command(event)

    def _in_field(self, event: KeyEvent) -> None:
        name = event.name
        keys = {
            "enter": "Enter",
            "escape": "Escape",
            "backspace": "Backspace",
            "delete": "Delete",
            "home": "Home",
            "end": "End",
            "up": "ArrowUp",
            "down": "ArrowDown",
            "left": "ArrowLeft",
            "right": "ArrowRight",
        }
        if name in keys:
            self.tab.message = ""
            options = {}
            if event.modifiers & Modifiers.SHIFT:
                options["shift"] = True
            if event.modifiers & Modifiers.CTRL:
                options["word"] = True
            self._react(self.page.key, keys[name], **options)
        elif name == "pageup":
            self._scroll_rows(-self._page_step())
        elif name == "pagedown":
            self._scroll_rows(self._page_step())
        elif event.text:
            self._react(self.page.text, event.text)

    def _command(self, event: KeyEvent) -> None:
        """A key when nothing takes typing."""
        name, modifiers = event.name, event.modifiers
        shift = bool(modifiers & Modifiers.SHIFT)
        if name == "q":
            self.request_quit()
        elif name == "D":
            self._show_downloads()
        elif name == "?":
            self.help = HelpScreen(HELP)
        elif name == "g":
            self._edit_address()
        elif name == "/":
            self._edit_find()
        elif name == "m":
            self._open_menu()
        elif name == "c":
            self._open_context(self._pointer_event())
        elif name == "d":
            self._switch_color_scheme()
        elif name == "s":
            self._ask_to_save()
        elif name == "r":
            self._navigate(self.tab, self.navigator.reload)
        elif name == "backspace":
            self._navigate(self.tab, self.navigator.back)
        elif name in ("]", "["):
            self._next_tab(1 if name == "]" else -1)
        elif name in ("y", "Y"):
            page_only = name == "Y" or shift
            selected = "" if page_only else self._selected_text()
            link = None if page_only else self._link()
            if selected:
                self._copy(selected, "the selection")
            elif link is None:
                self._copy(self.tab.location, "the page's address")
            else:
                self._copy(link, "the link's address")
        elif self.page is None:
            return
        elif name in ("n", "N"):
            back = name == "N" or shift
            reaction = self._react(self.page.find_next, backwards=back)
            if reaction is not None and self.tab.query:
                self._matched(reaction)
        elif name == "p":
            self._toggle_pixels()
        elif name == "a":
            self._toggle_animations()
        elif name == "enter":
            self._activate_key("Enter")
        elif name == "space":
            if not self._activate_key(" "):
                step = self._page_step()
                self._scroll_rows(-step if shift else step)
        elif name in ("up", "down"):
            key = "ArrowUp" if name == "up" else "ArrowDown"
            if not self._activate_key(key):
                self._scroll_rows(-1 if name == "up" else 1)
        elif name in ("left", "right"):
            key = "ArrowLeft" if name == "left" else "ArrowRight"
            if not self._activate_key(key):
                self._react(self.page.scroll_by, -64.0 if name == "left" else 64.0, 0.0)
        elif name in ("j", "k"):
            self._scroll_rows(1 if name == "j" else -1)
        elif name == "pagedown":
            self._scroll_rows(self._page_step())
        elif name == "pageup":
            self._scroll_rows(-self._page_step())
        elif name == "home":
            self._react(self.page.scroll_to, 0.0, 0.0)
        elif name == "end":
            self._react(self.page.scroll_to, 0.0, 1e12)
        elif name == "escape":
            self.tab.message = ""
            if self.tab.query:
                self._find("")
            elif self.tab.focus is not None:
                self._react(self.page.key, "Escape")

    def _copy_field(self) -> None:
        focus = self.tab.focus
        if focus is None or focus["value"] is None:
            self.tab.message = "no text field has the focus"
        elif focus["type"] == "password":
            self.tab.message = "a password is not copied"
        else:
            selected = self._selected_text()
            if selected:
                self._copy(selected, "the selection")
            else:
                self._copy(focus["value"], "the field's text")

    def _selected_text(self) -> str:
        """The selected text of the page or the focused field, or ``""``."""
        if self.page is None or self.tab.data is None:
            return ""
        text = self._work(self.tab, self.page.selected_text)
        # A no-break space is copied as a space, as in Chrome.
        return "" if not text else text.replace("\xa0", " ")

    def _copy(self, text: str, what: str) -> bool:
        """Copy ``text``; whether all of it went to the clipboard."""
        text = clean_text(text)
        if not text:
            self.tab.message = "nothing to copy"
        elif not self.screen.copy(text):
            self.tab.message = "this terminal has no clipboard"
        elif len(text.encode("utf-8")) > MAX_COPY:
            self.tab.message = f"copied the first {MAX_COPY // 1000} KB of {what}"
        else:
            self.tab.message = f"copied {what}"
            return True
        return False

    def _activate_key(self, key: str) -> bool:
        """Give the focused element ``key``; whether it used it."""
        if self.tab.focus is None:
            return False
        self.tab.message = ""
        reaction = self._react(self.page.key, key)
        return reaction is None or reaction["handled"]

    def _page_step(self) -> int:
        return max(1, self._area()[0] - 1)

    def _row_height(self) -> float:
        """The page CSS pixels one terminal row shows."""
        if self.pixels:
            return self.abilities.cell_size[1] / self._scale()
        return 16.0

    def _scroll_rows(self, rows: int) -> None:
        tab = self.tab
        if self.page is None:
            return
        if tab.data is None or tab.stale or tab.view_key is None:
            self._react(self.page.scroll_by, 0.0, rows * self._row_height())
            return
        area = self._area()[0]
        hidden = max(0, tab.total - area)
        ahead = min(hidden, max(0, tab.top + tab.ahead + rows)) - tab.top
        if ahead == tab.ahead:
            return
        tab.ahead = ahead
        tab.message = ""
        if self._scrolling is None:
            self._start_scroll(tab)
            job = self._scrolling
            assert job is not None
            # A quick frame is drawn as it is, without the old one first.
            job.thread.join(_PATIENCE)
            if not job.thread.is_alive():
                self._scrolled(job)
            elif not tab.status.progress:
                tab.status.progress = "drawing"

    def _start_scroll(self, tab: Tab) -> None:
        """Scroll ``tab``'s page where it was asked and make its frame."""
        job = self._scrolling = _Scroll(tab, tab.ahead)
        delta = job.rows * self._row_height()
        rows, columns = self._area()
        if self.pixels:
            frame = self._pixel_call(tab, rows, columns)
        else:
            images, graphics = self._drawing()
            frame = partial(
                tab.page.frame_cells,
                columns,
                rows,
                images=images,
                overflow="wrap",
                graphics=graphics,
            )
        page = tab.page

        def work() -> None:
            try:
                before = page.scroll_position()
                reaction = page.scroll_by(0.0, delta)
                try:
                    job.result = reaction, frame()
                except BaseException:
                    # Without its frame the page goes back to what is shown.
                    job.stop.clear()
                    with suppress(Exception):
                        page.scroll_to(before["scroll_x"], before["scroll_y"])
                    raise
            except BaseException as error:  # noqa: BLE001 - told on the loop
                job.error = error
            self.loop.call_soon_threadsafe(self._scrolled, job)

        job.thread = threading.Thread(target=work, name="scroll", daemon=True)
        job.thread.start()

    def _scrolled(self, job: _Scroll, *, again: bool = True) -> None:
        """The frame of a scroll is here, or what came of asking for it."""
        if self._scrolling is not job:
            return  # taken up already
        self._scrolling = None
        tab = job.tab
        if tab.status.progress == "drawing":
            tab.status.progress = ""
        if self._quitting:
            return
        if not tab.closed:
            self._take_scroll(job)
        if again:
            self._resume_waiting()
        else:
            # Asked from inside another call, whose page must not change.
            self.loop.call_soon(self._resume_waiting)
        if (
            tab.ahead
            and again
            and tab is self.tab
            and not tab.stale
            and tab.page is not None
            and self._scrolling is None
        ):
            self._start_scroll(tab)
        self._redraw()

    def _take_scroll(self, job: _Scroll) -> None:
        tab = job.tab
        if job.error is not None:
            tab.ahead = 0
            tab.stale, tab.pixel_key = False, None
            error = job.error
            tab.message = (
                "stopped"
                if isinstance(error, ProgressCancelled)
                else f"error: {type(error).__name__}: {error}"[:500]
            )
            return
        reaction, frame = job.result
        # After Stop, what was not drawn yet is given up.
        tab.ahead = 0 if job.stop.is_set() else tab.ahead - job.rows
        tab.focus = reaction["focus"]
        if self.pixels != ("rgba" in frame):
            tab.ahead = 0  # the mode changed meanwhile
            tab.stale = True
        elif self.pixels:
            self._apply_frame_pixels(tab, frame)
        else:
            self._apply_frame_cells(
                tab, frame, self._drawing()[1], reaction["scroll_x"]
            )
        if reaction["changed"] and not self.pixels:
            tab.location = tab.page.info()["url"]

    def _resume_waiting(self) -> None:
        """Hear the navigators that waited for a scroll's frame."""
        waiting, self._waiting = self._waiting, []
        for tab in waiting:
            if not tab.closed:
                self.loop.add_reader(tab.fd, self._navigator_ready, tab)
                self._navigator_ready(tab)

    def _settle(self) -> None:
        """Before anything else is asked of the engine: finish the scroll under
        way, and let the page be where it is shown."""
        job = self._scrolling
        if job is not None:
            while job.thread.is_alive():
                job.thread.join(_POLL)
                if self._poll_input():
                    job.stop.set()
                    job.tab.ahead = 0
            self._scrolled(job, again=False)
        tab = self.tab
        if tab.ahead and tab.page is not None:
            rows, tab.ahead = tab.ahead, 0
            tab.stale, tab.pixel_key = True, None
            self._react(tab.page.scroll_by, 0.0, rows * self._row_height())
            if tab.data is not None and tab.stale:
                self._render()

    def _switch_color_scheme(self) -> None:
        """The ``d`` key: light or dark."""
        self._set_color_scheme("light" if self.color_scheme == "dark" else "dark")

    def _set_color_scheme(self, choice: str) -> None:
        """Change the preference of this page and of those that follow."""
        self.scheme_choice = choice
        scheme = self._effective_scheme(choice)
        self.color_scheme = self._pages.color_scheme = scheme
        # This page is told here, the other tabs' when they are shown.
        self.tab.scheme = scheme
        self.tab.message = f"{scheme} color scheme"
        if choice == "terminal":
            self.tab.message += ", as the terminal"
        if self.page is not None:
            self.tab.pixel_key = None
            self._react(self.page.set_color_scheme, scheme)

    def _toggle_pixels(self) -> None:
        if self.protocol is None:
            self.tab.message = "this terminal shows no images"
            return
        self.pixels = not self.pixels
        self.tab.data = None
        self.tab.pictures = []
        self.tab.pixel_key = None
        self.tab.stale = True

    # The pointer

    def _point(self, event: MouseEvent) -> tuple[float, float, bool]:
        """Page coordinates of a cell, and whether they are in cells."""
        assert self.page is not None
        self._settle()
        position = self.page.scroll_position()
        if not self.pixels:
            row = event.row - self.page_top
            return (event.column + self.tab.left, row + self.tab.top, True)
        cell_width, cell_height = self.abilities.cell_size
        scale = self._scale()
        return (
            position["scroll_x"] + (event.column + 0.5) * cell_width / scale,
            position["scroll_y"]
            + (event.row - self.page_top + 0.5) * cell_height / scale,
            False,
        )

    def _mouse(self, event: MouseEvent) -> None:
        rows, columns = self._area()
        if event.action == "press" and event.button in ("back", "forward"):
            back = event.button == "back"
            self._navigate(
                self.tab, self.navigator.back if back else self.navigator.forward
            )
            return
        if self._dragging:
            if event.action == "release":
                self._dragging = False
            else:
                self._drag(event.row - self.page_top, rows)
            return
        if self._swallow and event.action == "release":
            self._swallow = False
            return
        if self._selecting and event.action in ("move", "release"):
            self._select_to(event, rows, columns)
            return
        if event.action == "press":
            self._swallow = event.row < self.page_top
        if 0 < event.row < self.page_top:
            if event.action == "press":
                self._click_strip(event)
            return
        if event.row == 0:
            if event.action == "move":
                self._bar_hover = self.tab.hover = None
                if self._bar is not None:
                    self._bar_hover = self._bar.at(event.column)
            elif event.action == "press" and event.button == "left":
                self._click_bar(event.column)
            return
        self._bar_hover = None
        if (
            self.page is None
            or self.tab.data is None
            or not 0 <= event.row - self.page_top < rows
        ):
            return
        if event.action == "wheel":
            if event.button in ("wheelup", "wheeldown"):
                sign = -1 if event.button == "wheelup" else 1
                self._scroll_rows(sign * _WHEEL_ROWS)
            else:
                sign = -1 if event.button == "wheelleft" else 1
                self._react(self.page.scroll_by, sign * 32.0, 0.0)
            return
        on_bar = not self.pixels and event.column >= columns
        if event.action == "press" and event.button == "right" and not on_bar:
            self._selecting = False
            self._open_context(event)
        elif event.action == "press" and event.button == "middle" and not on_bar:
            x, y, cells = self._point(event)
            reaction = self._work(self.tab, self.page.pointer_move, x, y, cells=cells)
            if reaction is not None and reaction["hover_link"] is not None:
                self._open_link(reaction["hover_link"], reaction.get("hover_download"))
        elif event.action == "press" and event.button == "left":
            self.editing = None
            self.tab.message = ""
            if on_bar:
                self._dragging = True
                self._drag(event.row - self.page_top, rows)
                return
            self._anchor = (event.row, event.column)
            x, y, cells = self._point(event)
            options = self._press_options(event)
            self._react(self.page.pointer_down, x, y, cells=cells, **options)
            self._selecting = self.popup is None
        elif event.action == "release" and event.button == "left" and not on_bar:
            x, y, cells = self._point(event)
            self._react(self.page.pointer_up, x, y, cells=cells)
        elif event.action == "move" and (event.row, event.column) != self._pointer:
            if self._scrolling is not None or self.tab.ahead:
                return  # the pointer's place is told when the page is there
            self._pointer = (event.row, event.column)
            self._pointer_fresh = True
            x, y, cells = self._point(event)
            reaction = self._work(self.tab, self.page.pointer_move, x, y, cells=cells)
            self.tab.hover = None if reaction is None else reaction["hover_link"]

    def _press_options(self, event: MouseEvent) -> dict[str, Any]:
        """``count`` and ``shift`` of a press on the page."""
        now, cell = time.monotonic(), (event.row, event.column)
        then, last, count = self._click
        again = cell == last and now - then < _DOUBLE_CLICK
        count = count % 3 + 1 if again else 1
        self._click = (now, cell, count)
        options: dict[str, Any] = {}
        if count > 1:
            options["count"] = count
        # Most terminals keep Shift for their own selection and send nothing.
        if event.modifiers & Modifiers.SHIFT:
            options["shift"] = True
        return options

    def _select_to(self, event: MouseEvent, rows: int, columns: int) -> None:
        """A move or the release after a press on the page, wherever it is."""
        # Letting go outside the window may send no release, only a plain move.
        held = event.action == "move" and event.button == "left"
        self._selecting = held
        if self.page is None or self.tab.data is None:
            return
        cell = (event.row, event.column)
        if held and cell == self._pointer:
            return
        self._pointer = cell
        row = max(self.page_top, min(event.row, self.page_top + rows - 1))
        column = max(0, min(event.column, columns - 1))
        x, y, cells = self._point(replace(event, row=row, column=column))
        method = self.page.pointer_move if held else self.page.pointer_up
        self.tab.hover = None
        self._react(method, x, y, cells=cells)

    def _click_bar(self, column: int) -> None:
        bar = self._bar
        action = None if bar is None else bar.at(column)
        if bar is None or action is None:
            return
        if action == "address":
            self._click_address(column - bar.start, bar.width)
            return
        self.editing = None
        tab = self.tab
        if action == "back":
            self._navigate(tab, tab.navigator.back)
        elif action == "forward":
            self._navigate(tab, tab.navigator.forward)
        elif action == "reload":
            loading = tab.navigator.loading
            command = tab.navigator.stop if loading else tab.navigator.reload
            self._navigate(tab, command)
        else:
            self._open_menu()

    def _click_address(self, offset: int, width: int) -> None:
        """Edit the address, with the caret where it was clicked."""
        if self.editing == "address":
            self.address.click(offset)
            return
        url = safe_url(self.tab.location)
        shown = elide_middle(url, width)
        self._edit_address()
        head = shown.partition("…")[0]
        if shown != url and offset > text_cell_width(head):
            # Past the cut: counted from the end.
            self.address.place(max(0, text_cell_width(shown) - offset), from_end=True)
        else:
            self.address.place(offset)

    def _click_strip(self, event: MouseEvent) -> None:
        for zone in self._strip_zones:
            if not zone.start <= event.column < zone.end:
                continue
            if event.button == "middle" and zone.action in ("tab", "close"):
                self.close_tab(zone.index)
            elif event.button != "left":
                pass
            elif zone.action == "tab":
                self._select_tab(zone.index)
            elif zone.action == "close":
                self.close_tab(zone.index)
            else:
                self.new_tab()
            return

    def _drag(self, offset: int, rows: int) -> None:
        span = max(1, rows - 1)
        hidden = max(0, self.tab.total - rows)
        row = round(hidden * min(span, max(0, offset)) / span)
        if 0 < row < hidden:  # the ends are asked of the engine, exactly
            self._scroll_rows(row - self.tab.top - self.tab.ahead)
            return
        self._settle()
        position = self.page.scroll_position()
        self._react(self.page.scroll_to, position["scroll_x"], row * self._row_height())
