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

from collections.abc import Callable
from importlib import resources
from typing import TYPE_CHECKING, Any

from ..loop import EventLoop, Timer
from ._compose import Canvas
from ._copying import Copying, Want
from ._seat import AXIS_HORIZONTAL, AXIS_VERTICAL, BTN_LEFT, KeyEvent, PointerFrame
from ._window import ResizeEdge
from ._workers import ControlsWorker, PageWorker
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

# The parts of the controls document below the bar: where each is in it.
_STATUS_TOP, _STATUS_HEIGHT = 46, 22
_FIND_TOP, _FIND_WIDTH, _FIND_HEIGHT = 68, 360, 44
_LIST_TOP, _LIST_WIDTH, _ITEM_HEIGHT, _ITEMS = 112, 320, 26, 10
_SENTINEL = bytes((1, 2, 3))  # the document's background, around the bubble

# Scrolling, in CSS pixels.
_LINE = 40.0
_NOTCH = 53.0  # one step of a wheel
_FAR = 1e9
# Resize zones: this far inside the visible window and outside it.
_GRAB_IN, _GRAB_OUT = 5, 8
_DOUBLE_CLICK = 0.4
# A render that takes longer says so in the status bubble.
_SLOW = 0.5
_MESSAGE_TIME = 6.0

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


class WaylandBrowser:
    """The browser in one window of ``display``, running on ``loop``.

    ``pages(progress)`` returns the page factory and the reason web pages are
    refused, or ``None``; ``controls_pages(progress)`` returns the factory of
    the controls' page; ``refuse(why)`` the navigator's check for a reason.
    """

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
        session: Any = None,
        downloads: Any = None,
        unsandboxed: bool = False,
    ) -> None:
        self.display = display
        self.loop = loop
        self.color_scheme = color_scheme
        self.unsandboxed = unsandboxed  # web pages run in this process
        html = resources.files("fastenough.ui.wayland").joinpath("data/controls.html")
        self.page_worker = PageWorker(
            self._deliver, pages, refuse, session=session, downloads=downloads
        )
        self.controls_worker = ControlsWorker(
            self._deliver, controls_pages, html.read_bytes()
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

        # What the page is.
        self.url = ""
        self.title = ""
        self.message = ""
        self.loading = False
        self._progress = ""
        self._slow = False
        self.hover_link: str | None = None

        # The frames, and what is being rendered.
        self.page_frame: dict[str, Any] | None = None
        self.bar_frame: dict[str, Any] | None = None
        self._canvas: Canvas | None = None
        self._canvas_key: Any = None
        self._page_busy = False
        self._bar_busy = False
        self._page_dirty = False
        self._bar_dirty = True
        self._scroll = [0.0, 0.0]  # not yet given to the page
        self._draw_queued = False
        self._undrawn = False  # something changed since the last commit
        # What the next commit damages: rectangles, or None for everything.
        self._damage: list[tuple[int, int, int, int]] | None = None
        self._timers: dict[str, Timer] = {}

        # What was last told to the controls document.
        self._sent: dict[tuple[str, str], str | None] = {}

        # Input. ``focus`` is where keys go: "page", "address" or "find".
        self.focus = "page"
        self._select_all = False  # the next text replaces the field's
        self._pointer = (0.0, 0.0)
        self._serial = 0  # of the last button press
        self._pressed: str | None = None
        self._empty_click = 0.0
        self._cursor = ""
        self._cursors = {"page": "default", "bar": "default"}
        self._hovering: set[str] = set()  # workers with a move under way
        self._hover_next: dict[str, tuple[float, float]] = {}
        self.popup: dict[str, Any] | None = None
        self.finding = False
        self._query = ""
        self.copying = Copying(self)

    # Life

    def start(self, url: str | None) -> None:
        self.display.attach(self.loop, on_error=lambda error: self.quit())
        self.window.on_configure = lambda configure: self.resized()
        self.window.on_scale_change = lambda scale: self.resized()
        self.window.on_frame = self._frame_done
        self.window.on_close = self.quit
        seat = self.display.seat
        seat.on_pointer_frame = self._pointer_frame
        seat.on_key = self._key
        self.page_worker.start()
        self.controls_worker.start()
        if self.unsandboxed:
            self._set("unsandboxed", "hidden", None)
        if url:
            self.open(url)
        else:
            self.focus_address()
        self.display.flush()

    def close(self) -> None:
        self.closing = True
        for timer in self._timers.values():
            timer.cancel()
        self.page_worker.close()
        self.controls_worker.close()
        self.window.close()

    def quit(self) -> None:
        self.closing = True
        self.loop.stop()

    def _deliver(self, name: str, *args: Any) -> None:
        """Called on a worker's thread."""
        self.loop.call_soon_threadsafe(getattr(self, name), *args)

    def _after(self, name: str, delay: float, callback: Callable[[], None]) -> None:
        """A named timer, replacing the one of that name."""
        self._cancel_timer(name)
        self._timers[name] = self.loop.call_later(delay, callback)

    def _cancel_timer(self, name: str) -> None:
        timer = self._timers.pop(name, None)
        if timer is not None:
            timer.cancel()

    # Navigation

    def open(self, source: str) -> None:
        """Go to what the user typed or gave: a URL or a file path."""
        from ..dump import _target

        source = source.strip()
        if not source or source == "-":
            return
        try:
            url = _target(source)
        except (OSError, ValueError) as error:
            self.on_message(str(error))
            return
        self.url = url
        self.message = ""
        self._set("address", "#value", url, force=True)
        self._leave_page_render()
        self.page_worker.post(self.page_worker.load, url)

    def _leave_page_render(self) -> None:
        """Stop a frame of a page that is about to be left."""
        if self._page_busy:
            self.page_worker.cancelled.set()

    def command(self, name: str) -> None:
        """A button of the controls, or its key."""
        if name == "close":
            self.quit()
        elif name == "maximize":
            state = self.window.configure_state
            if state is not None and state.maximized:
                self.window.unset_maximized()
            else:
                self.window.set_maximized()
        elif name in ("back", "forward", "reload", "stop"):
            self.message = ""
            if name == "stop":
                self.page_worker.cancelled.set()
            else:
                self._leave_page_render()
            self.page_worker.post(self.page_worker.command, name)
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

    def on_page(self, url: str, title: str, status: int, error: str | None) -> None:
        self.url, self.title = url, title
        self._progress = ""
        self.hover_link = None
        self._scroll = [0.0, 0.0]
        self.close_popup()
        self.close_find()
        if error or status >= 400:
            self.on_message(error or f"HTTP status {status}")
        self.window.set_title(f"{title or url} - fastenough")
        if self.focus != "address":
            self._set("address", "#value", url, force=True)
        self._page_dirty = True
        self._pump()

    def on_url(self, url: str) -> None:
        if url != self.url:
            self.url = url
            if self.focus != "address":
                self._set("address", "#value", url, force=True)
                self._pump()

    def on_state(self, loading: bool, back: bool, forward: bool) -> None:
        self.loading = loading
        if not loading:
            self._progress = ""
        elif not self._progress:
            self._progress = f"Loading {self.url}"
        for name, possible in (("back", back), ("forward", forward)):
            self._set(name, "href", f"fastenough:{name}" if possible else None)
        self._set("stop", "hidden", None if loading else "")
        self._set("reload", "hidden", "" if loading else None)
        self._update_status()

    def on_progress(self, url: str, done: int) -> None:
        size = f" ({done // 1024} KiB)" if done else ""
        self._progress = f"Loading {url}{size}"
        self._update_status()

    def on_message(self, message: str) -> None:
        self.message = message
        self._after("message", _MESSAGE_TIME, self._forget_message)
        self._update_status()

    def _forget_message(self) -> None:
        self.message = ""
        self._update_status()

    def on_page_frame(self, frame: dict[str, Any] | None) -> None:
        self._page_busy = False
        self._cancel_timer("slow")
        if self._slow:
            self._slow = False
            self._update_status()
        if frame is not None:
            previous, self.page_frame = self.page_frame, frame
            self._damage_page(previous, frame)
        self._pump()

    def on_controls_frame(self, frame: dict[str, Any] | None) -> None:
        self._bar_busy = False
        if frame is not None:
            self.bar_frame = frame
            self._damage = None
            self._schedule_draw()
        self._pump()

    def on_page_reaction(self, reaction: dict[str, Any] | None, tag: Any) -> None:
        if isinstance(tag, Want):
            self.copying.answer(reaction, tag)
            return
        if tag == "hover":
            self._hovered("page", reaction)
            return
        if reaction is None:
            return
        if reaction["options"] is not None:
            self._open_popup(reaction["options"])
        if reaction["message"]:
            self.on_message(reaction["message"])
        if isinstance(tag, tuple) and not reaction["handled"]:
            self._scroll_key(*tag)
        if tag == "find":
            matches, match = reaction["matches"], reaction["match"]
            count = f"{match + 1}/{matches}" if matches else "0" if self._query else ""
            self._set("count", "#text", count)
        if reaction["changed"]:
            self._page_dirty = True
        self._pump()

    def on_controls_reaction(self, reaction: dict[str, Any] | None, tag: Any) -> None:
        if isinstance(tag, Want):
            self.copying.answer(reaction, tag)
            return
        if tag == "hover":
            self._hovered("bar", reaction)
            return
        if reaction is None:
            return
        if reaction["changed"]:
            self._bar_dirty = True
        focus = reaction["focus"]
        value = None if focus is None else focus["value"]
        if isinstance(tag, tuple) and tag[0] == "down":
            self._bar_pressed(tag[1], focus)
        elif tag == "submit":
            if value is not None:
                self.focus_page()
                self.open(value)
        elif tag == "edit" and self.focus == "find" and value is not None:
            if value != self._query:
                self._query = value
                self._page("find", value, tag="find")
        elif reaction["navigate"] is not None:
            url = reaction["navigate"]["url"]
            if url.startswith("fastenough:"):
                self.command(url.removeprefix("fastenough:"))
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
        worker = self.controls_worker
        worker.post(worker.update, [(element, name, value)])
        self._bar_dirty = True

    def _status_text(self) -> str:
        if self.hover_link is not None:
            return self.hover_link
        if self._progress:
            return self._progress
        if self._slow:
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
        if self.popup is not None:
            return _LIST_TOP + _ITEM_HEIGHT * _ITEMS
        if self.finding:
            return _FIND_TOP + _FIND_HEIGHT
        if self._status_text():
            return _STATUS_TOP + _STATUS_HEIGHT
        return BAR_HEIGHT

    # Select lists

    def _open_popup(self, options: list[dict[str, Any]]) -> None:
        if not options:
            return
        current = next((i for i, o in enumerate(options) if o["selected"]), 0)
        rows = min(len(options), _ITEMS)
        height = rows * _ITEM_HEIGHT
        x, y = self._pointer
        x = max(0.0, min(x, self.window.width - _LIST_WIDTH))
        if y + height > self.window.height:
            y = max(float(BAR_HEIGHT), min(y - height, self.window.height - height))
        self.popup = {
            "options": options,
            "current": current,
            "top": max(0, min(current - rows // 2, len(options) - rows)),
            "x": int(x),
            "y": int(y),
        }
        self._show_popup()

    def _show_popup(self) -> None:
        popup = self.popup
        assert popup is not None
        options, top = popup["options"], popup["top"]
        self._set("list", "hidden", None)
        for slot in range(_ITEMS):
            item = f"item{slot}"
            if top + slot >= len(options):
                self._set(item, "hidden", "")
                continue
            option = options[top + slot]
            label = option["label"]
            if option["group"]:
                label = f"{option['group']}: {label}"
            self._set(item, "hidden", None)
            self._set(item, "#text", label[:200])
            chosen = top + slot == popup["current"]
            self._set(item, "data-selected", "" if chosen else None)
            disabled = "" if option["disabled"] else None
            self._set(item, "data-disabled", disabled)
        self._pump()

    def _scroll_popup(self, rows: int) -> None:
        popup = self.popup
        assert popup is not None
        last = max(0, len(popup["options"]) - _ITEMS)
        popup["top"] = max(0, min(popup["top"] + rows, last))
        self._show_popup()

    def _move_popup(self, step: int) -> None:
        popup = self.popup
        assert popup is not None
        options, at = popup["options"], popup["current"]
        while 0 <= at + step < len(options):
            at += step
            if not options[at]["disabled"]:
                popup["current"] = at
                break
        top = min(popup["top"], popup["current"])
        popup["top"] = max(top, popup["current"] - _ITEMS + 1)
        self._show_popup()

    def _choose(self, index: int) -> None:
        popup = self.popup
        if popup is None or not 0 <= index < len(popup["options"]):
            return
        if not popup["options"][index]["disabled"]:
            self.close_popup()
            self._page("choose", index)

    def close_popup(self) -> None:
        if self.popup is not None:
            self.popup = None
            self._set("list", "hidden", "")
            self._damage = None
            self._schedule_draw()
            self._pump()

    # Find

    def open_find(self) -> None:
        self.close_popup()
        self.finding = True
        self.focus = "find"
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
        self._page_dirty = self._bar_dirty = True
        self._damage = None
        self._schedule_draw()
        self._pump()

    def _page_size(self) -> tuple[int, int]:
        return self.window.width, max(1, self.window.height - BAR_HEIGHT)

    def _pump(self) -> None:
        """Start the renders that are due and not under way."""
        if self.closing or not self.window.configured:
            return
        scale = self.window.scale
        if self._bar_dirty and not self._bar_busy:
            self._bar_dirty = False
            self._bar_busy = True
            worker = self.controls_worker
            worker.post(worker.render, self.window.width, self._bar_height(), scale)
        scroll = self._scroll[0], self._scroll[1]
        if (self._page_dirty or scroll != (0, 0)) and not self._page_busy:
            self._page_dirty = False
            self._scroll = [0.0, 0.0]
            self._page_busy = True
            worker = self.page_worker
            worker.post(worker.render, *self._page_size(), scale, scroll)
            self._after("slow", _SLOW, self._render_is_slow)

    def _render_is_slow(self) -> None:
        if self._page_busy and self.url:
            self._slow = True
            self._update_status()

    def _frame_done(self) -> None:
        """The compositor is ready for another frame: draw one if due."""
        if self._undrawn:
            self._schedule_draw()

    def _schedule_draw(self) -> None:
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
            rects is None
            or previous is None
            or self._canvas is None
            or (previous["width"], previous["height"])
            != (frame["width"], frame["height"])
        ):
            self._damage = None
        else:
            if previous["caret"] != frame["caret"]:
                rects = rects + [c for c in (previous["caret"], frame["caret"]) if c]
            if not rects:
                return
            if self._damage is not None:
                left = self._canvas.left
                top = self._canvas.top + round(BAR_HEIGHT * frame["scale"])
                self._damage += [(left + x, top + y, w, h) for x, y, w, h in rects]
        self._schedule_draw()

    def _device(self) -> tuple[Canvas, float]:
        window = self.window
        scale = window.scale
        width, height = window.buffer_size()
        margins = tuple(round(m * scale) for m in window.margins)
        key = (width, height, margins)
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
        bar_height = round(BAR_HEIGHT * scale)
        page = self.page_frame
        if page is not None:
            area = (0, 0, page["width"], page["height"])
            canvas.blit(page["rgba"], page["width"], area, left, top + bar_height)
            if page["caret"] is not None and self.focus == "page":
                x, y, width, height = page["caret"]
                canvas.invert(left + x, top + bar_height + y, width, height)
        bar = self.bar_frame
        if bar is not None:
            area = (0, 0, bar["width"], bar_height)
            canvas.blit(bar["rgba"], bar["width"], area, left, top)
            self._blit_parts(canvas, bar, scale)
            if bar["caret"] is not None and self.focus != "page":
                x, y, width, height = bar["caret"]
                if self.focus == "address":
                    canvas.invert(left + x, top + y, width, height)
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

    def _find_place(self) -> tuple[int, int]:
        return max(0, self.window.width - _FIND_WIDTH - 8), BAR_HEIGHT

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
        if self.popup is not None:
            popup = self.popup
            rows = min(len(popup["options"]), _ITEMS)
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

    def draw(self) -> None:
        self._draw_queued = False
        if self.closing or not self.window.configured:
            return
        if self.window.frame_pending:
            return  # on_frame calls again
        canvas = self.compose()
        presented = self.window.present(
            canvas.pixels, canvas.width, canvas.height, damage=self._damage
        )
        if presented:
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
        if self._edge(x, y) is not None:
            return "edge", (x, y)
        if not (0 <= x < self.window.width and 0 <= y < self.window.height):
            return None, (x, y)
        popup = self.popup
        if popup is not None:
            rows = min(len(popup["options"]), _ITEMS)
            if (
                popup["x"] <= x < popup["x"] + _LIST_WIDTH
                and popup["y"] <= y < popup["y"] + rows * _ITEM_HEIGHT
            ):
                return "list", (x - popup["x"], y - popup["y"] + _LIST_TOP)
        if self.finding:
            left, top = self._find_place()
            if left <= x < left + _FIND_WIDTH and top <= y < top + _FIND_HEIGHT:
                return "find", (x - left, y - top + _FIND_TOP)
        if y < BAR_HEIGHT:
            return "bar", (x, y)
        frame = self.page_frame
        scroll_x = 0.0 if frame is None else frame["scroll_x"]
        scroll_y = 0.0 if frame is None else frame["scroll_y"]
        return "page", (scroll_x + x, scroll_y + y - BAR_HEIGHT)

    def _set_cursor(self, shape: str, *, force: bool = False) -> None:
        if force or shape != self._cursor:
            self._cursor = shape
            self.display.seat.set_cursor(shape, scale=self.window.scale)

    def _move(self, *, entered: bool) -> None:
        region, point = self._region()
        if region == "edge":
            edge = self._edge(*self._pointer)
            assert edge is not None
            self._set_cursor(_EDGE_CURSORS[edge], force=entered)
            return
        side = "page" if region == "page" else "bar"
        if region != "page" and self.hover_link is not None:
            self.hover_link = None
            self._update_status()
        if region is None:
            self._set_cursor("default", force=entered)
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
        elif region == "page":
            depressed, latched, locked, _ = self.display.seat.modifiers
            if (depressed | latched | locked) & MOD_SHIFT and not delta[0]:
                delta = [delta[1], 0.0]
            self.scroll_by(*delta)

    def scroll_by(self, dx: float, dy: float) -> None:
        """Scroll the page with its next frame; calls add up until then."""
        self.close_popup()
        self._scroll[0] = max(-_FAR, min(self._scroll[0] + dx, _FAR))
        self._scroll[1] = max(-_FAR, min(self._scroll[1] + dy, _FAR))
        self._pump()

    def _press(self) -> None:
        region, point = self._region()
        self._pressed = region
        if region == "edge":
            self._pressed = None
            edge = self._edge(*self._pointer)
            assert edge is not None
            self.window.resize(self._serial, edge)
            return
        if region != "list":
            self.close_popup()
        if region == "page":
            self.focus_page()
            self._page("pointer_down", *point)
        elif region is not None:
            tag = ("down", region)
            self._controls("pointer_down", *point, tag=tag)

    def _release(self) -> None:
        pressed, self._pressed = self._pressed, None
        region, point = self._region()
        if pressed is None:
            return
        if pressed == "page":
            if region == "page":
                self._page("pointer_up", *point)
        elif region == pressed:
            self._controls("pointer_up", *point)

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
        if self.focus == "address" and region == "bar":
            self.focus = "page"
            self._select("address", False)
            self._schedule_draw()
        if region != "bar" or focus is not None:
            return
        now = self.loop.time()
        if now - self._empty_click < _DOUBLE_CLICK:
            self._empty_click = 0.0
            self._pressed = None
            self.command("maximize")
            return
        self._empty_click = now
        if self._pressed == "bar":  # still held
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
        """Show a field as selected: the driver has no text selection, so the
        whole field is marked and the next text replaces it."""
        self._select_all = on
        self._set(element, "data-selected", "" if on else None)

    def _controls(self, method: str, *args: Any, tag: Any = None) -> None:
        worker = self.controls_worker
        worker.post(worker.input, method, args, {}, tag)

    def _page(self, method: str, *args: Any, tag: Any = None, **kwargs: Any) -> None:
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
        if name == "Escape":
            self._escape()
        elif self.popup is not None:
            self._popup_key(name)
        elif self.focus == "page":
            self._page_key(name, text, shift)
        else:
            self._field_key(name, text, shift)

    def copy_text(self, text: str) -> None:
        """Copy ``text`` to the clipboard and say so."""
        self.copying.copy(text)

    def _shortcut(self, name: str, control: bool, alt: bool) -> bool:
        letter = name.lower()
        if control and letter == "q":
            self.quit()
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
        if self.popup is not None:
            self.close_popup()
        elif self.finding:
            self.close_find()
        elif self.focus == "address":
            self.focus_page()
            self._set("address", "#value", self.url, force=True)
            self._pump()
        elif self.loading:
            self.command("stop")
        else:
            if self._page_busy:
                self.page_worker.cancelled.set()
                self.on_message("Stopped")
            self._page("key", "Escape")

    def _popup_key(self, name: str) -> None:
        assert self.popup is not None
        if name in ("Up", "Down"):
            self._move_popup(1 if name == "Down" else -1)
        elif name in ("Return", "KP_Enter", "space"):
            self._choose(self.popup["current"])
        elif name in ("Tab", "ISO_Left_Tab"):
            self.close_popup()

    def _field_key(self, name: str, text: str, shift: bool) -> None:
        """A key for the address or the find bar."""
        element = "address" if self.focus == "address" else "query"
        key = _DRIVER_KEYS.get(name)
        if name in ("Tab", "ISO_Left_Tab"):
            self.focus_page()
        elif key == "Enter":
            if self.focus == "address":
                self._controls("update_elements", [], tag="submit")
            else:
                self._find_next(backwards=shift)
        elif key is not None:
            if self._select_all:
                self._select(element, False)
                if key in ("Backspace", "Delete"):
                    self._set(element, "#value", "", force=True)
                    key = "End"
            self._controls("key", key, tag="edit")
        elif text:
            if self._select_all:
                self._select(element, False)
                self._set(element, "#value", "", force=True)
            self._controls("text", text, tag="edit")
        self._pump()

    def _page_key(self, name: str, text: str, shift: bool) -> None:
        if name in ("Tab", "ISO_Left_Tab"):
            method = "focus_previous" if shift or name != "Tab" else "focus_next"
            self._page(method)
        elif name in ("Prior", "Next"):
            self._scroll_key(name, shift)
        elif name in _DRIVER_KEYS:
            self._page("key", _DRIVER_KEYS[name], shift=shift, tag=(name, shift))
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
