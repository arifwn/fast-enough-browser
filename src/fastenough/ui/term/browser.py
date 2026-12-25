"""The terminal browser (ADR 0043, "The terminal front end").

An address bar, the page in text mode (or as pixels), and a status bar, over
a :class:`~fastenough.driver.Navigator` and the page its factory makes. All
of it runs on one event loop.

Until the engine has its own process, parsing and layout run in this one and
the loop cannot turn while they do. The page's progress callback then does
the loop's two urgent jobs: it repaints the status line, and it reads the
terminal for the Stop keys, raising
:class:`~fastenough.utils.progress.ProgressCancelled`.
"""

from __future__ import annotations

import logging
import signal
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from fastenough.driver import Navigator
from fastenough.net import Session
from fastenough.renderer.geometry import Rect
from fastenough.renderer.grid import TextGrid
from fastenough.renderer.images import Image
from fastenough.renderer.terminal_safe import safe_text, safe_url
from fastenough.utils.progress import ProgressCancelled, ProgressEvent

from ..dump import _refuse, _target
from ..loop import EventLoop, Timer
from .capabilities import Capabilities
from .colors import TerminalColors
from .graphics import PROTOCOLS, Picture, invert, pixel_page
from .input import Event, KeyEvent, Modifiers, MouseEvent, PasteEvent, ResizeEvent
from .output import MAX_COPY, Frame, Screen, Style, clean_text
from .widgets import (
    BAR,
    PAGE_BACKGROUND,
    HelpScreen,
    LineEditor,
    PopupList,
    StatusLine,
    elide_middle,
    grid_cells,
)

__all__ = ["HELP", "TerminalBrowser"]

HELP = (
    "Addresses",
    "  g, Ctrl+L       edit the address: a URL or a file path",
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
    "  y               copy the link's address, or else the page's",
    "  Y               copy the page's address",
    "  Ctrl+Y          copy the text of the focused field",
    "  Shift+drag      select text with the terminal",
    "",
    "Other",
    "  p               show the page as pixels (terminals with images)",
    "  d               light or dark color scheme",
    "  a               pause and resume animations",
    "  ?, F1           this help",
    "  Ctrl+Z          stop; fg comes back",
    "  q               quit",
)

_ADDRESS = BAR
_LABEL = " URL: "
_UNSAFE = " unsandboxed "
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
# How often long engine work repaints the status line and looks for Stop.
_POLL = 0.1
# The shortest time between two steps of the animations.
_STEP = 0.1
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
        self.browser.message = record.getMessage()[:500]


def _one_line(text: str) -> str:
    """Pasted lines for a one-line field, as browsers join them."""
    return text.rstrip("\n").replace("\n", " ").replace("\t", " ")


class TerminalBrowser:
    """The browser on a :class:`~.output.Screen`.

    ``pages(progress)`` returns the navigator's page factory and the reason
    web pages are refused, or ``None`` when they may open. ``source`` is
    the terminal's input, of which ``poll()`` is used while the engine works.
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
        color_scheme: str = "light",
        colors: str = "page",
    ) -> None:
        self.screen = screen
        self.loop = loop
        self.abilities = abilities
        self.no_sandbox = no_sandbox
        # The preference pages get, and whether text mode draws with the
        # page's colours ("page") or the terminal's ("terminal").
        self.color_scheme = color_scheme
        self.colors = colors
        self._pages, self.refusal = pages(self._engine_progress)
        self.navigator = Navigator(
            Session() if session is None else session,
            self._pages,
            check=None if self.refusal is None else _refuse(self.refusal),
            downloads=downloads,
        )
        self.source: Any = None
        self.protocol = abilities.images if abilities.images in PROTOCOLS else None
        self.pixels = self.protocol is not None and abilities.render == "pixels"
        self.rows, self.columns = screen.size()
        self.message = ""
        self.status = StatusLine()
        self.address = LineEditor()
        self.finder = LineEditor()
        self.editing: str | None = None  # "address" or "find"
        self.popup: PopupList | None = None
        self.help: HelpScreen | None = None
        self.location = ""
        self.title = ""
        self._notice: tuple[str, ...] = (
            "Press g and type a URL or a file path, or ? for help.",
        )
        self._focus: dict[str, Any] | None = None
        self._hover: str | None = None
        self._pointer: tuple[int, int] = (-1, -1)
        self._query = ""
        self._anchor = (2, 4)
        # What the page looked like last: cells data or the pixel picture.
        self._data: dict[str, Any] | None = None
        self._grid: list[list[tuple[str, Style]]] = []
        self._canvas = Style(bg=None if colors == "terminal" else PAGE_BACKGROUND)
        self._pictures: list[Picture] = []
        self._images: dict[int, Image] = {}
        self._caret: list[int] | None = None
        self._pixel_key: Any = None
        self._stale = False
        self._left = 0
        self._top = 0
        self._total = 0
        self._dragging = False
        self._frame: Frame | None = None
        # Long engine work: how deep, and what the user did meanwhile.
        self._busy = 0
        self._polled = 0.0
        self._queued: list[Event] = []
        self._draw_queued = False
        self._refresh_timer: Timer | None = None
        self._quitting = False
        # Animated images: the next step, whether the page may have one, when
        # time was last given to the engine and what the last step cost.
        self._animation_timer: Timer | None = None
        self._animation_due = 0.0
        self._animating = False
        self._animation_clock: float | None = None
        self._animation_cost = 0.0
        self._last_cost = 0.0
        # A step is running; input stopped it; how often in a row, and until
        # when the next one waits because of that.
        self._stepping = False
        self._interrupted = False
        self._interruptions = 0
        self._animation_hold = 0.0
        self.paused = False
        # What animation steps change: the pictures of a cell frame by their
        # number, the pixels of a pixel frame and the patches over it.
        self._view_images: list[Image] = []
        self._frame_rgba: bytearray | None = None
        self._patches: dict[tuple[int, int, int, int], Picture] = {}

    # Life

    def start(self, source: str | None) -> None:
        self.loop.add_reader(self.navigator.fileno(), self._navigator_ready)
        if source:
            self.open(source)
        self._redraw()

    def close(self) -> None:
        self.loop.remove_reader(self.navigator.fileno())
        if self._refresh_timer is not None:
            self._refresh_timer.cancel()
        self._stop_animation()
        self.navigator.close()
        close = getattr(self._pages, "close", None)
        if close is not None:
            close()

    def quit(self) -> None:
        self._quitting = True
        self.loop.stop()

    def log_handler(self) -> logging.Handler:
        return _StatusHandler(self)

    # Navigation

    @property
    def page(self) -> Any:
        return self.navigator.page

    def open(self, source: str) -> None:
        """Go to what the user typed: a URL or a file path."""
        source = source.strip()
        if not source or source == "-":
            self.message = "type a URL or a file path"
            return
        try:
            url = _target(source)
        except (OSError, ValueError) as error:
            self.message = str(error)
            return
        self.location = url
        if self.page is None:
            self._notice = ()
        self._navigate(lambda: self.navigator.load(url))

    def _navigate(self, command: Callable[[], list[dict[str, Any]]]) -> None:
        """Run a navigator command and act on what it says."""
        self.message = ""
        events = self._work(command)
        if events is None:  # stopped while the page was being made
            events = self.navigator.stop()
        for event in events:
            self._navigated(event)
        if self.navigator.loading and not self.status.progress:
            # Before the first report, as during a slow name lookup.
            self.status.progress, self.status.url = "loading", self.location
        self._arm_refresh()
        self._redraw()

    def _navigator_ready(self) -> None:
        events = self._work(self.navigator.handle)
        if events is None:
            events = self.navigator.stop()
        for event in events:
            self._navigated(event)
        self._arm_refresh()
        self._redraw()

    def _arm_refresh(self) -> None:
        if self._refresh_timer is not None:
            self._refresh_timer.cancel()
            self._refresh_timer = None
        wait = self.navigator.timeout()
        if wait is not None:
            self._refresh_timer = self.loop.call_later(wait, self._navigator_ready)

    def _navigated(self, event: dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "progress":
            size = f" {event['done'] // 1024} KiB" if event["done"] else ""
            self.status.progress = f"loading{size}"
            self.status.url = event["url"]
        elif kind == "page":
            # The page may have been made before the scheme was switched.
            self._work(self.page.set_color_scheme, self.color_scheme)
            info = self.page.info()
            self.location = info["url"]
            self.title = info["title"]
            self._focus = self._hover = None
            self._query = ""
            self._data = None
            self._pictures = []
            self._images = {}
            self._pixel_key = None
            self._stop_animation()
            self._animating = False
            self._animation_clock = None
            self._animation_cost = self._last_cost = 0.0
            self._interruptions = 0
            self._animation_hold = 0.0
            self._view_images = []
            self._patches = {}
            self._frame_rgba = None
            self._left = self._top = 0
            self._notice = ()
            self.popup = None
            self._stale = True
            if event["error"]:
                self.message = event["error"]
            elif event["status"] >= 400:
                self.message = f"HTTP status {event['status']}"
        elif kind == "download":
            self.message = f"saved to {event['path']}"
        elif kind == "stopped":
            self.message = "stopped"
        elif kind in ("failed", "refused"):
            refused = kind == "refused" and self.refusal is not None
            text = event["message"]
            self.message = text
            if refused and self.page is None:
                self._notice = _REFUSED
            elif self.page is None:
                self._notice = (f"Cannot open the page: {text}",)
        if kind != "progress" and not self.navigator.loading:
            self.status.progress = self.status.url = ""
            if self.page is not None and kind != "page":
                self.location = self.page.info()["url"]

    # The engine

    def _work(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Call into the engine, which Stop may cut short; ``None`` if it did."""
        self._busy += 1
        self._polled = time.monotonic()
        try:
            return function(*args, **kwargs)
        except ProgressCancelled:
            self.message = "stopped"
            return None
        except Exception as error:  # noqa: BLE001 - a page must not end the browser
            self.message = f"error: {type(error).__name__}: {error}"[:500]
            return None
        finally:
            self._busy -= 1
            if not self._busy and not self.navigator.loading:
                self.status.progress = self.status.url = ""

    def _engine_progress(self, event: ProgressEvent) -> None:
        if not self._busy:
            return
        now = time.monotonic()
        if now - self._polled < _POLL:
            return
        self._polled = now
        self.status.progress = _WORKS.get(event.work, event.work)
        self.status.url = event.resource or ""
        self._paint_status()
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
            self._later(typed)
        if self._stepping and self._queued and not stop:
            # An animation never keeps a key waiting: the step is tried later.
            self._interrupted = stop = True
        if stop:
            raise ProgressCancelled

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
        if frame is None or self.help is not None:
            return
        self._draw_status(frame)
        self.screen.draw(frame, None, self._pictures_shown())

    def _react(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Give the page an input and act on its reaction."""
        if self.page is None:
            return None
        if self._data is None:
            # A page that has not drawn a frame yet still has its default
            # viewport, and would scroll to a match or focus for that size.
            self._render()
        reaction = self._work(function, *args, **kwargs)
        if reaction is None:
            return None
        self._focus = reaction["focus"]
        if not self.pixels:
            self._left = round(reaction["scroll_x"] / 8.0)
        if reaction["changed"]:
            self._stale = True
            self.navigator.note_url()
            self.location = self.page.info()["url"]
        if reaction["message"]:
            self.message = reaction["message"]
        if reaction["options"] is not None:
            self._open_list(reaction["options"])
        if reaction["navigate"] is not None:
            request = reaction["navigate"]
            self.location = request["url"]
            self._navigate(lambda: self.navigator.load(request))
        return reaction

    def _open_list(self, options: list[dict[str, Any]]) -> None:
        labels = [
            f"{o['group']}: {o['label']}" if o["group"] else o["label"] for o in options
        ]
        selected = next((i for i, o in enumerate(options) if o["selected"]), 0)
        self.popup = PopupList(labels, selected, anchor=self._anchor)

    # Frames of the page

    def _area(self) -> tuple[int, int]:
        """The page's rows and columns (without the scroll bar)."""
        rows = max(1, self.rows - 2)
        return rows, max(1, self.columns - (0 if self.pixels else 1))

    def _scale(self) -> float:
        return max(1.0, self.abilities.cell_size[1] / 16.0)

    def _render(self) -> None:
        """Ask the page for a new frame."""
        if self.page is None or not self._stale:
            return
        # Once: a frame that was stopped is not tried again until asked for.
        self._stale = False
        rows, columns = self._area()
        if self.pixels:
            self._render_pixels(rows, columns)
        else:
            self._render_cells(rows, columns)
        if self._data is None:
            if not self._notice:
                self._notice = ("This page was not drawn. r loads it again.",)
            return
        # The page may animate: the first step says.
        self._animating = True
        if self._animation_clock is None:
            self._animation_clock = time.monotonic()
        self._arm_animation(0.0)

    def _render_cells(self, rows: int, columns: int) -> None:
        images = self.abilities.images
        if self.protocol is not None:
            images = "ascii" if self.screen.depth == "none" else "halfblocks"
        data = self._work(
            self.page.frame_cells,
            columns,
            rows,
            images=images,
            overflow="wrap",
            graphics=self.protocol is not None,
        )
        if data is None:
            return
        self._data = data
        self._notice = ()
        grid = TextGrid.from_data(data)
        rows = grid.rows
        # Below the page's last row the canvas goes on.
        canvas = PAGE_BACKGROUND if grid.canvas is None else grid.canvas
        terminal = None
        if self.colors == "terminal":
            background = self.abilities.background
            terminal = TerminalColors(
                (0, 0, 0) if background is None else background, canvas
            )
        self._grid = [grid_cells(row, terminal=terminal) for row in rows]
        self._canvas = Style(bg=None if terminal is not None else canvas)
        self._top = data["scroll_row"]
        self._total = data["total_rows"]
        self._left = round(self.page.scroll_position()["scroll_x"] / 8.0)
        self._caret = data["caret"]
        self._pictures = []
        if self.protocol is None:
            return
        images_by_data = {}
        pictures = []
        for image in data["images"]:
            key = id(image["rgba"])
            found = self._images.get(key)
            if found is None:
                found = Image(image["width"], image["height"], bytes(image["rgba"]))
            images_by_data[key] = found
            pictures.append(found)
        self._images = images_by_data
        self._view_images = pictures
        for placement in data["placements"]:
            x, y, width, height = placement["source"]
            self._pictures.append(
                Picture(
                    placement["row"] + 1,
                    placement["column"] - self._left,
                    placement["rows"],
                    placement["columns"],
                    pictures[placement["image"]],
                    Rect(x, y, width, height),
                )
            )

    def _render_pixels(self, rows: int, columns: int) -> None:
        cell_width, cell_height = self.abilities.cell_size
        scale = self._scale()
        frame = self._work(
            self.page.frame_pixels,
            max(1, int(columns * cell_width / scale)),
            max(1, int(rows * cell_height / scale)),
            scale=scale,
        )
        if frame is None:
            return
        self._data = frame
        self._notice = ()
        self._top = round(frame["scroll_y"] * scale / cell_height)
        self._total = round(frame["content_height"] * scale / cell_height)
        key = (frame["width"], frame["height"], frame["caret"])
        # Patches are cut from the newest frame's pixels.
        self._frame_rgba = None
        if frame["damage"] == [] and key == self._pixel_key and self._pictures:
            return
        self._pixel_key = key
        self._patches = {}
        self._pictures = [
            pixel_page(
                frame["rgba"],
                (frame["width"], frame["height"]),
                1,
                0,
                self.abilities.cell_size,
                frame["caret"],
            )
        ]

    # Animations

    def _arm_animation(self, delay: float) -> None:
        """Take the next step in ``delay`` seconds, at most ten a second and
        less often when a step is slow, unless one is due sooner."""
        if self.paused or self._quitting:
            return
        now = self.loop.time()
        delay = max(delay, _STEP, 4 * self._animation_cost, self._animation_hold - now)
        due = now + delay
        if self._animation_timer is not None:
            if self._animation_due <= due:
                return
            self._animation_timer.cancel()
        self._animation_due = due
        self._animation_timer = self.loop.call_later(delay, self._animate)

    def _stop_animation(self) -> None:
        if self._animation_timer is not None:
            self._animation_timer.cancel()
            self._animation_timer = None

    def _animate(self) -> None:
        """Let the engine know the time passed, and show what changed."""
        self._animation_timer = None
        if self.paused or self._quitting or self.page is None:
            return
        if self.help is not None or self.popup is not None:
            return  # drawing without them starts the clock again
        if self._stale or self._data is None:
            self._redraw()  # the new frame arms the next step
            return
        if self._busy or self._queued:
            self._arm_animation(0.0)
            return
        started = time.monotonic()
        clock = started if self._animation_clock is None else self._animation_clock
        elapsed = max(0, int((started - clock) * 1000))
        self._animation_clock = clock + elapsed / 1000
        message = self.message
        self._stepping, self._interrupted = True, False
        try:
            step = self._work(self.page.advance_animations, elapsed)
        finally:
            self._stepping = False
        if step is None and self._interrupted:
            self.message = message
            self._interruptions += 1
            wait = min(8.0, 2.0 ** (self._interruptions - 1))
            self._animation_hold = self.loop.time() + wait
            self._arm_animation(wait)
            self._redraw()
            return
        if step is None:
            # Stopped, as by Escape while a long GIF was decoded: leave it be.
            self._animating = False
            if self.message == "stopped":
                self.paused = True
                self.message = "stopped; animations paused (a resumes them)"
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
        self._animation_cost = min(cost, self._last_cost)
        self._last_cost = cost
        self._interruptions = 0
        if step["next_ms"] is None:
            self._animating = False  # until something else is drawn
        else:
            self._arm_animation(step["next_ms"] / 1000)

    def _apply_cells(self, step: dict[str, Any]) -> None:
        data = self._data
        made = TextGrid.from_data(
            {**data, "rows": step["rows"], "columns": 0, "width": 0}
        ).rows
        for (row, column), runs, cells in zip(
            step["segments"], step["rows"], made, strict=True
        ):
            if not (0 <= row < len(self._grid) and 0 <= column):
                continue
            stop = column + len(cells)
            if stop > len(self._grid[row]):
                continue
            data["rows"][row][column:stop] = runs
            self._grid[row][column:stop] = grid_cells(cells)
        for changed in step["images"]:
            number = changed["image"]
            if number >= len(self._view_images):
                continue
            old = self._view_images[number]
            new = Image(changed["width"], changed["height"], bytes(changed["rgba"]))
            self._view_images[number] = new
            data["images"][number] = changed
            alpha = new.rgba[3::4]
            erase = alpha.count(255) != len(alpha)
            self._pictures = [
                replace(picture, image=new, animated=True, erase=erase)
                if picture.image is old
                else picture
                for picture in self._pictures
            ]

    def _apply_patches(self, patches: list[dict[str, Any]]) -> None:
        """Pixel mode: put the cells the patches touch over the page's picture,
        which stays as it is in the terminal."""
        if not self._pictures:
            return
        base = self._pictures[0]
        width, height = self._data["width"], self._data["height"]
        if self._frame_rgba is None:
            self._frame_rgba = bytearray(self._data["rgba"])
        rgba = self._frame_rgba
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
            # The cells it covers, as the page's picture is laid over cells.
            left = x * base.columns // width
            top = y * base.rows // height
            right = -(-(x + across) * base.columns // width)
            bottom = -(-(y + down) * base.rows // height)
            places.append((left, top, right, bottom))
        for left, top, right, bottom in places:
            x0 = round(left * width / base.columns)
            x1 = round(right * width / base.columns)
            y0 = round(top * height / base.rows)
            y1 = round(bottom * height / base.rows)
            crop = b"".join(
                rgba[(line * width + x0) * 4 : (line * width + x1) * 4]
                for line in range(y0, y1)
            )
            size = (x1 - x0, y1 - y0)
            caret = self._data["caret"]
            if caret is not None:
                crop = invert(crop, size, (caret[0] - x0, caret[1] - y0, *caret[2:]))
            picture = Picture(
                base.row + top,
                base.column + left,
                bottom - top,
                right - left,
                Image(*size, crop),
                Rect(0, 0, *size),
                animated=True,
            )
            # The newest goes last, on top.
            self._patches.pop(picture.place, None)
            self._patches[picture.place] = picture
        self._pictures = [base, *self._patches.values()]

    def _toggle_animations(self) -> None:
        self.paused = not self.paused
        if self.paused:
            self._stop_animation()
            self.message = "animations paused (a resumes them)"
        else:
            self.message = "animations resumed"
            self._animation_clock = time.monotonic()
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
        if self.help is not None:
            self.help.draw(frame)
            self.screen.draw(frame)
            return
        cursor = self._draw_page(frame)
        cursor = self._draw_address(frame) or cursor
        cursor = self._draw_status(frame) or cursor
        if self.popup is not None:
            self.popup.draw(frame)
            cursor = None
        elif self._animating and self._animation_timer is None:
            self._arm_animation(0.0)
        self.screen.draw(frame, cursor, self._pictures_shown())

    def _pictures_shown(self) -> list[Picture]:
        if self.help is not None or self._data is None:
            return []
        if self.popup is None:
            return self._pictures
        top, left, height, width = self.popup._box
        return [
            p
            for p in self._pictures
            if p.row + p.rows <= top
            or p.row >= top + height
            or p.column + p.columns <= left
            or p.column >= left + width
        ]

    def _draw_address(self, frame: Frame) -> tuple[int, int] | None:
        frame.fill(0, 0, 1, frame.columns, _ADDRESS)
        frame.put(0, 0, _LABEL, _ADDRESS)
        width = frame.columns - len(_LABEL)
        if self.no_sandbox:
            width -= len(_UNSAFE)
            frame.put(0, len(_LABEL) + max(0, width), _UNSAFE, Style(fg=(255, 80, 80)))
        width = max(0, width)
        if self.editing == "address":
            return self.address.draw(frame, 0, len(_LABEL), width, _ADDRESS)
        url = elide_middle(safe_url(self.location), width)
        frame.put(0, len(_LABEL), url, _ADDRESS)
        return None

    def _draw_status(self, frame: Frame) -> tuple[int, int] | None:
        row = frame.rows - 1
        if self.editing == "find":
            frame.fill(row, 0, 1, frame.columns)
            frame.put(row, 0, "/")
            return self.finder.draw(frame, row, 1, frame.columns - 1)
        status = self.status
        line = StatusLine()
        link = self._link()
        line.progress = status.progress
        line.url = status.url if status.progress else (link or "")
        line.message = self.message or ("" if line.url else self.title)
        line.draw(frame, row, 0, frame.columns)
        return None

    def _link(self) -> str | None:
        """The hovered or else the focused link's URL."""
        if self._hover is None and self._focus is not None:
            return self._focus["link"]
        return self._hover

    def _draw_page(self, frame: Frame) -> tuple[int, int] | None:
        rows, columns = self._area()
        if self._data is None or self.page is None:
            for number, text in enumerate(self._notice[:rows]):
                frame.put(number + 2, 2, safe_text(text))
            return None
        if not self.pixels:
            frame.fill(1, 0, rows, columns, self._canvas)
            for number, cells in enumerate(self._grid[:rows]):
                frame.blit(number + 1, 0, cells, columns, self._left)
            self._draw_bar(frame, rows)
            caret = self._caret
            if caret is not None and 0 <= caret[1] - self._left < columns:
                return (caret[0] + 1, caret[1] - self._left)
        return None

    def _draw_bar(self, frame: Frame, rows: int) -> None:
        total = self._total
        start = length = 0
        if total > rows:
            length = max(1, rows * rows // total)
            hidden = total - rows
            start = (self._top * (rows - length) + hidden // 2) // hidden
        for y in range(rows):
            thumb = start <= y < start + length
            frame.put(y + 1, frame.columns - 1, "█" if thumb else "│")

    # Input

    def resize(self, rows: int, columns: int) -> None:
        self.handle(ResizeEvent(rows, columns))

    def repaint(self) -> None:
        # After a suspend: the time away does not count.
        self._animation_clock = None
        self.screen.invalidate()
        self._redraw()

    def _typing(self) -> bool:
        """Whether keys type into something."""
        return self.editing is not None or (
            self._focus is not None and self._focus["value"] is not None
        )

    def handle(self, event: Event) -> None:
        if self._quitting:
            return
        if isinstance(event, ResizeEvent):
            self.rows, self.columns = event.rows, event.columns
            self._pixel_key = None
            self._stale = True
        elif self.help is not None:
            if self.help.handle(event) == "close":
                self.help = None
        elif self.popup is not None:
            self._in_popup(event)
        elif isinstance(event, MouseEvent):
            self._mouse(event)
        elif self.editing is not None:
            self._in_editor(event)
        elif isinstance(event, PasteEvent):
            self._paste(event.text)
        elif isinstance(event, KeyEvent):
            self._key(event)
        self._redraw()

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
        if self._focus is None or self._focus["value"] is None:
            return
        text = clean_text(text)
        if self._focus["tag"] != "textarea":
            text = _one_line(text)
        if text:
            self._react(self.page.text, text)

    def _in_editor(self, event: Event) -> None:
        # The address bar drops line ends itself: a long URL may be wrapped.
        if self.editing == "find" and isinstance(event, PasteEvent):
            event = PasteEvent(_one_line(clean_text(event.text)))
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
        self.message = ""
        self.address.set_text(self.location)

    def _find(self, query: str) -> None:
        if self.page is None:
            return
        self._query = query
        reaction = self._react(self.page.find, query)
        if reaction is not None and query:
            self._matched(reaction)

    def _matched(self, reaction: dict[str, Any]) -> None:
        if reaction["matches"]:
            self.message = f"match {reaction['match'] + 1} of {reaction['matches']}"
        else:
            self.message = "not found"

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
                    self._navigate(self.navigator.stop)
                else:
                    self.message = "press q to quit"
            elif name == "y":
                self._copy_field()
            elif name == "z":
                self.screen.suspend()
                self._animation_clock = None
            return
        if alt:
            if name == "left":
                self._navigate(self.navigator.back)
            elif name == "right":
                self._navigate(self.navigator.forward)
            return
        if name == "f1":
            self.help = HelpScreen(HELP)
            return
        if name == "escape" and self.navigator.loading:
            self._navigate(self.navigator.stop)
            return
        if name == "tab":
            self.message = ""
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
            self.message = ""
            self._react(self.page.key, keys[name])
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
            self.quit()
        elif name == "?":
            self.help = HelpScreen(HELP)
        elif name == "g":
            self._edit_address()
        elif name == "/":
            self.editing = "find"
            self.finder.set_text("")
        elif name == "d":
            self._switch_color_scheme()
        elif name == "r":
            self._navigate(self.navigator.reload)
        elif name == "backspace":
            self._navigate(self.navigator.back)
        elif name in ("y", "Y"):
            link = None if name == "Y" or shift else self._link()
            if link is None:
                self._copy(self.location, "the page's address")
            else:
                self._copy(link, "the link's address")
        elif self.page is None:
            return
        elif name in ("n", "N"):
            back = name == "N" or shift
            reaction = self._react(self.page.find_next, backwards=back)
            if reaction is not None and self._query:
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
            self.message = ""
            if self._query:
                self._find("")
            elif self._focus is not None:
                self._react(self.page.key, "Escape")

    def _copy_field(self) -> None:
        focus = self._focus
        if focus is None or focus["value"] is None:
            self.message = "no text field has the focus"
        elif focus["type"] == "password":
            self.message = "a password is not copied"
        else:
            self._copy(focus["value"], "the field's text")

    def _copy(self, text: str, what: str) -> None:
        text = clean_text(text)
        if not text:
            self.message = "nothing to copy"
        elif not self.screen.copy(text):
            self.message = "this terminal has no clipboard"
        elif len(text.encode("utf-8")) > MAX_COPY:
            self.message = f"copied the first {MAX_COPY // 1000} KB of {what}"
        else:
            self.message = f"copied {what}"

    def _activate_key(self, key: str) -> bool:
        """Give the focused element ``key``; whether it used it."""
        if self._focus is None:
            return False
        self.message = ""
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
        if self.page is not None:
            self._react(self.page.scroll_by, 0.0, rows * self._row_height())

    def _switch_color_scheme(self) -> None:
        """Change the preference of this page and of those that follow."""
        scheme = "light" if self.color_scheme == "dark" else "dark"
        self.color_scheme = self._pages.color_scheme = scheme
        self.message = f"{scheme} color scheme"
        if self.page is not None:
            self._pixel_key = None
            self._react(self.page.set_color_scheme, scheme)

    def _toggle_pixels(self) -> None:
        if self.protocol is None:
            self.message = "this terminal shows no images"
            return
        self.pixels = not self.pixels
        self._data = None
        self._pictures = []
        self._pixel_key = None
        self._stale = True

    # The pointer

    def _point(self, event: MouseEvent) -> tuple[float, float, bool]:
        """Page coordinates of a cell, and whether they are in cells."""
        assert self.page is not None
        position = self.page.scroll_position()
        if not self.pixels:
            return (event.column + self._left, event.row - 1 + self._top, True)
        cell_width, cell_height = self.abilities.cell_size
        scale = self._scale()
        return (
            position["scroll_x"] + (event.column + 0.5) * cell_width / scale,
            position["scroll_y"] + (event.row - 0.5) * cell_height / scale,
            False,
        )

    def _mouse(self, event: MouseEvent) -> None:
        rows, columns = self._area()
        if event.action == "press" and event.button in ("back", "forward"):
            back = event.button == "back"
            self._navigate(self.navigator.back if back else self.navigator.forward)
            return
        if self._dragging:
            if event.action == "release":
                self._dragging = False
            else:
                self._drag(event.row - 1, rows)
            return
        if event.row == 0:
            if event.action == "press" and event.button == "left":
                offset = event.column - len(_LABEL)
                if self.editing != "address":
                    self._edit_address()
                else:
                    self.address.click(offset)
            return
        if self.page is None or self._data is None or not 0 < event.row <= rows:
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
        if event.action == "press" and event.button == "left":
            self.editing = None
            self.message = ""
            if on_bar:
                self._dragging = True
                self._drag(event.row - 1, rows)
                return
            self._anchor = (event.row, event.column)
            x, y, cells = self._point(event)
            self._react(self.page.pointer_down, x, y, cells=cells)
        elif event.action == "release" and event.button == "left" and not on_bar:
            x, y, cells = self._point(event)
            self._react(self.page.pointer_up, x, y, cells=cells)
        elif event.action == "move" and (event.row, event.column) != self._pointer:
            self._pointer = (event.row, event.column)
            x, y, cells = self._point(event)
            reaction = self._work(self.page.pointer_move, x, y, cells=cells)
            self._hover = None if reaction is None else reaction["hover_link"]

    def _drag(self, offset: int, rows: int) -> None:
        span = max(1, rows - 1)
        hidden = max(0, self._total - rows)
        row = round(hidden * min(span, max(0, offset)) / span)
        position = self.page.scroll_position()
        self._react(self.page.scroll_to, position["scroll_x"], row * self._row_height())
