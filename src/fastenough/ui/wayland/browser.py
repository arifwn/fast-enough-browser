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
from ._seat import BTN_LEFT, KeyEvent, PointerFrame
from ._workers import ControlsWorker, PageWorker
from ._xkb import MOD_CONTROL, MOD_MOD1

if TYPE_CHECKING:
    from ._display import Display

__all__ = ["BAR_HEIGHT", "MARGIN", "WaylandBrowser"]

# CSS pixels, as in data/controls.html.
BAR_HEIGHT = 46
MARGIN = 24  # the shadow around the window
_RADIUS = 10
_BACKGROUND = {"light": (255, 255, 255), "dark": (30, 30, 30)}
_RETRY = 0.02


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
    ) -> None:
        self.display = display
        self.loop = loop
        self.color_scheme = color_scheme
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

        # The frames, and what is being rendered.
        self.page_frame: dict[str, Any] | None = None
        self.bar_frame: dict[str, Any] | None = None
        self._canvas: Canvas | None = None
        self._canvas_key: Any = None
        self._page_busy = False
        self._bar_busy = False
        self._page_dirty = False
        self._bar_dirty = True
        self._draw_queued = False
        self._retry: Timer | None = None

        # The controls' state: what was sent to the document and what is due.
        self._sent: dict[tuple[str, str], str | None] = {}
        self._changes: dict[tuple[str, str], str | None] = {}

        # Input.
        self.focus = "page"  # or "address"
        self._pointer = (0.0, 0.0)
        self._pressed: str | None = None

    # Life

    def start(self, url: str | None) -> None:
        self.display.attach(self.loop, on_error=lambda error: self.quit())
        self.window.on_configure = lambda configure: self.resized()
        self.window.on_scale_change = lambda scale: self.resized()
        self.window.on_frame = self._schedule_draw
        self.window.on_close = self.quit
        seat = self.display.seat
        seat.on_pointer_frame = self._pointer_frame
        seat.on_key = self._key
        self.page_worker.start()
        self.controls_worker.start()
        if url:
            self.open(url)
        else:
            self.focus_address()
        self.display.flush()

    def close(self) -> None:
        self.closing = True
        if self._retry is not None:
            self._retry.cancel()
        self.page_worker.close()
        self.controls_worker.close()
        self.window.close()

    def quit(self) -> None:
        self.closing = True
        self.loop.stop()

    def _deliver(self, name: str, *args: Any) -> None:
        """Called on a worker's thread."""
        self.loop.call_soon_threadsafe(getattr(self, name), *args)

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
        self._set("address", "#value", url)
        self.page_worker.post(self.page_worker.load, url)

    def command(self, name: str) -> None:
        if name == "close":
            self.quit()
        elif name == "maximize":
            if self.window.configure_state and self.window.configure_state.maximized:
                self.window.unset_maximized()
            else:
                self.window.set_maximized()
        elif name in ("back", "forward", "reload", "stop"):
            self.message = ""
            if name == "stop":
                self.page_worker.cancelled.set()
            self.page_worker.post(self.page_worker.command, name)

    # From the workers

    def on_page(self, url: str, title: str, status: int, error: str | None) -> None:
        self.url, self.title = url, title
        self.message = error or (f"HTTP status {status}" if status >= 400 else "")
        self.window.set_title(f"{title or url} - fastenough")
        if self.focus != "address":
            self._set("address", "#value", url)
        self._page_dirty = True
        self._pump()

    def on_url(self, url: str) -> None:
        if url != self.url:
            self.url = url
            if self.focus != "address":
                self._set("address", "#value", url)
                self._pump()

    def on_state(self, loading: bool, back: bool, forward: bool) -> None:
        self.loading = loading
        for name, possible in (("back", back), ("forward", forward)):
            self._set(name, "href", f"fastenough:{name}" if possible else None)
        self._set("stop", "hidden", None if loading else "")
        self._set("reload", "hidden", "" if loading else None)
        self._pump()

    def on_progress(self, url: str, done: int) -> None:
        pass

    def on_message(self, message: str) -> None:
        self.message = message
        self._pump()

    def on_page_frame(self, frame: dict[str, Any] | None) -> None:
        self._page_busy = False
        if frame is not None:
            unchanged = (
                frame["damage"] == []
                and self.page_frame is not None
                and self.page_frame["width"] == frame["width"]
                and self.page_frame["height"] == frame["height"]
                and self.page_frame["caret"] == frame["caret"]
            )
            self.page_frame = frame
            if not unchanged:
                self._schedule_draw()
        self._pump()

    def on_controls_frame(self, frame: dict[str, Any] | None) -> None:
        self._bar_busy = False
        if frame is not None:
            self.bar_frame = frame
            self._schedule_draw()
        self._pump()

    def on_page_reaction(self, reaction: dict[str, Any] | None, tag: Any) -> None:
        if reaction is not None and reaction["changed"]:
            self._page_dirty = True
            self._pump()

    def on_controls_reaction(self, reaction: dict[str, Any] | None, tag: Any) -> None:
        if reaction is None:
            return
        if reaction["changed"]:
            self._bar_dirty = True
        if tag == "submit":
            focus = reaction["focus"]
            if focus is not None and focus["value"] is not None:
                self.focus_page()
                self.open(focus["value"])
        elif reaction["navigate"] is not None:
            url = reaction["navigate"]["url"]
            if url.startswith("fastenough:"):
                self.command(url.removeprefix("fastenough:"))
        self._pump()

    # Rendering

    def _set(self, element: str, name: str, value: str | None) -> None:
        """Change the controls document."""
        key = element, name
        if name != "#value" and key in self._sent and self._sent[key] == value:
            return
        self._sent[key] = value
        self._changes.pop(key, None)
        self._changes[key] = value
        self._bar_dirty = True

    def resized(self) -> None:
        self._page_dirty = self._bar_dirty = True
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
            changes = [(*key, value) for key, value in self._changes.items()]
            self._changes.clear()
            worker = self.controls_worker
            worker.post(worker.render, self.window.width, BAR_HEIGHT, scale, changes)
        if self._page_dirty and not self._page_busy:
            self._page_dirty = False
            self._page_busy = True
            worker = self.page_worker
            worker.cancelled.clear()
            worker.post(worker.render, *self._page_size(), scale, (0, 0))

    def _schedule_draw(self) -> None:
        if not self._draw_queued and not self.closing:
            self._draw_queued = True
            self.loop.call_soon(self.draw)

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
        assert self._canvas is not None
        return self._canvas, scale

    def compose(self) -> Canvas:
        """The window's pixels from the newest frames."""
        canvas, scale = self._device()
        canvas.begin()
        left, top = canvas.left, canvas.top
        bar_height = round(BAR_HEIGHT * scale)
        bar = self.bar_frame
        if bar is not None:
            area = (0, 0, bar["width"], bar_height)
            canvas.blit(bar["rgba"], bar["width"], area, left, top)
            if bar["caret"] is not None and self.focus == "address":
                x, y, width, height = bar["caret"]
                canvas.invert(left + x, top + y, width, height)
        page = self.page_frame
        if page is not None:
            area = (0, 0, page["width"], page["height"])
            canvas.blit(page["rgba"], page["width"], area, left, top + bar_height)
            if page["caret"] is not None and self.focus == "page":
                x, y, width, height = page["caret"]
                canvas.invert(left + x, top + bar_height + y, width, height)
        canvas.finish()
        return canvas

    def draw(self) -> None:
        self._draw_queued = False
        if self.closing or not self.window.configured:
            return
        if self.window.frame_pending:
            return  # on_frame calls again
        canvas = self.compose()
        presented = self.window.present(canvas.pixels, canvas.width, canvas.height)
        if not presented and self._retry is None:
            # Both buffers are still the compositor's.
            self._retry = self.loop.call_later(_RETRY, self._draw_again)
        self.display.flush()

    def _draw_again(self) -> None:
        self._retry = None
        self.draw()

    # Input

    def focus_address(self) -> None:
        if self.focus != "address":
            self.focus = "address"
            self._set("address", "#focus", None)
            self._pump()

    def focus_page(self) -> None:
        if self.focus == "address":
            self.focus = "page"
            self._sent.pop(("address", "#focus"), None)
            self._set("address", "#blur", None)
            self._schedule_draw()
            self._pump()

    def _controls(self, method: str, *args: Any, tag: Any = None) -> None:
        worker = self.controls_worker
        worker.post(worker.input, method, args, tag)

    def _page(self, method: str, *args: Any, tag: Any = None) -> None:
        worker = self.page_worker
        worker.post(worker.input, method, args, tag)

    def _page_point(self) -> tuple[float, float]:
        """The pointer in the page's coordinates, as last drawn."""
        x, y = self._pointer
        frame = self.page_frame
        scroll_x = 0.0 if frame is None else frame["scroll_x"]
        scroll_y = 0.0 if frame is None else frame["scroll_y"]
        return scroll_x + x, scroll_y + y - BAR_HEIGHT

    def _pointer_frame(self, frame: PointerFrame) -> None:
        margin_left, margin_top, _, _ = self.window.margins
        self._pointer = frame.x - margin_left, frame.y - margin_top
        for button in frame.buttons:
            if button.button != BTN_LEFT:
                continue
            if button.pressed:
                self._press()
            else:
                self._release()

    def _press(self) -> None:
        x, y = self._pointer
        if not (0 <= x < self.window.width and 0 <= y < self.window.height):
            return
        if y < BAR_HEIGHT:
            self._pressed = "bar"
            if self.focus == "page":
                self.focus = "address"
            self._controls("pointer_down", x, y)
        else:
            self._pressed = "page"
            self.focus_page()
            self._page("pointer_down", *self._page_point())

    def _release(self) -> None:
        pressed, self._pressed = self._pressed, None
        if pressed == "bar":
            self._controls("pointer_up", *self._pointer)
        elif pressed == "page":
            self._page("pointer_up", *self._page_point())

    def _key(self, event: KeyEvent) -> None:
        if not event.pressed:
            return
        name = event.keysym_name or ""
        mods = event.mods_depressed | event.mods_latched | event.mods_locked
        command = bool(mods & (MOD_CONTROL | MOD_MOD1))
        if mods & MOD_CONTROL and name.lower() == "q":
            self.quit()
        elif self.focus == "address":
            if name in ("Return", "KP_Enter"):
                self._controls("update_elements", [], tag="submit")
            elif name == "BackSpace":
                self._controls("key", "Backspace")
            elif event.text and event.text.isprintable() and not command:
                self._controls("text", event.text)
