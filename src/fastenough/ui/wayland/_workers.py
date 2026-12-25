"""The engine threads of the window browser.

Calls into a page wait for the engine, for seconds on a long page, so they do
not run on the loop that talks to the compositor. Each tab has one thread, with
its navigator, and the controls another, so that the address bar and the Stop
button answer while a page is laid out, and one tab's long page does not hold
up another. Each thread has an
:class:`~fastenough.ui.loop.EventLoop`; only it touches its pages. Jobs go in
with :meth:`Worker.post`; answers go back through ``deliver``, which posts to
the browser's loop.

``deliver(name, *args)`` calls the browser's method ``name``.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import urldefrag

from fastenough.driver import Navigator
from fastenough.net import Session
from fastenough.utils.progress import ProgressCancelled, ProgressEvent

from ..loop import EventLoop, Timer

__all__ = ["CONTROLS_URL", "ControlsWorker", "PageWorker", "SharedPages", "Worker"]

CONTROLS_URL = "about:controls"

log = logging.getLogger("fastenough.ui")

# The worker whose thread is running, for progress reports.
_current = threading.local()


def _progress(event: ProgressEvent) -> None:
    worker = getattr(_current, "worker", None)
    if worker is not None:
        worker.progress(event)


class SharedPages:
    """The page factory of every tab's worker.

    ``build(progress)`` returns the factory and, when web pages must be
    refused, the reason. A factory that says it is ``shared`` is made once and
    reports progress to whichever worker calls it; any other one, which runs
    pages in this process, is made for each worker.
    """

    def __init__(
        self, build: Callable[..., tuple[Callable[..., Any], str | None]]
    ) -> None:
        self._build = build
        self._lock = threading.Lock()
        self._shared: tuple[Any, str | None] | None = None

    def get(self) -> tuple[Any, str | None, bool]:
        """The factory, why web pages are refused, and whether the caller
        owns the factory (and so closes it)."""
        with self._lock:
            if self._shared is None:
                made = self._build(_progress)
                if not getattr(made[0], "shared", False):
                    return *made, True
                self._shared = made
            return *self._shared, False

    def close(self) -> None:
        with self._lock:
            shared, self._shared = self._shared, None
        if shared is not None:
            shared[0].close()


class Worker:
    """A thread that runs posted jobs one at a time."""

    def __init__(self, name: str, deliver: Callable[..., None]) -> None:
        self.deliver = deliver
        # Set to stop the job that runs now, through the progress callback.
        self.cancelled = threading.Event()
        self.closing = False  # only the tear down still runs
        self._started = False  # setup runs to its end, whatever is cancelled
        self._loop: EventLoop | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._main, name=name, daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready.wait()
        self.post(self._setup)

    def _setup(self) -> None:
        self.setup()
        self._started = True

    def _main(self) -> None:
        _current.worker = self
        with EventLoop() as loop:
            self._loop = loop
            self._ready.set()
            loop.run()

    def post(self, job: Callable[..., object], *args: Any) -> None:
        assert self._loop is not None
        self._loop.call_soon_threadsafe(self._run, job, args)

    def _run(self, job: Callable[..., object], args: tuple[Any, ...]) -> None:
        if self.closing and job != self._finish:
            return
        try:
            job(*args)
        except ProgressCancelled:
            pass  # whoever stopped it says so
        except Exception as error:
            log.debug("a job failed", exc_info=True)
            self.deliver("on_message", f"error: {type(error).__name__}: {error}"[:500])

    def progress(self, event: ProgressEvent) -> None:
        if self._started and (self.closing or self.cancelled.is_set()):
            raise ProgressCancelled

    def setup(self) -> None:
        """Runs first on the thread."""

    def teardown(self) -> None:
        """Runs last on the thread."""

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def shutdown(self) -> None:
        """Stop the job that runs and tear down, without waiting for it."""
        if self.closing or not self._thread.is_alive():
            return
        self.closing = True
        self.cancelled.set()
        self.post(self._finish)

    def close(self, timeout: float = 5.0) -> None:
        """:meth:`shutdown` and join the thread."""
        self.shutdown()
        if self._thread.is_alive():
            self._thread.join(timeout)

    def _finish(self) -> None:
        try:
            self.teardown()
        finally:
            assert self._loop is not None
            self._loop.stop()


class PageWorker(Worker):
    """A tab's navigator and its page."""

    def __init__(
        self,
        deliver: Callable[..., None],
        pages: SharedPages,
        refuse: Callable[[str], Callable[[str], str | None]],
        *,
        session: Session,
        downloads: Any = None,
        color_scheme: str = "light",
        fonts: str = "system",
    ) -> None:
        super().__init__("fastenough-page", deliver)
        self._shared = pages
        self._refuse = refuse
        self._session = session
        self._downloads = downloads
        self._color_scheme = color_scheme
        self._fonts = fonts
        self.navigator: Navigator | None = None
        self._pages: Any = None
        self._owns_pages = False
        self._timer: Timer | None = None
        self._painted: tuple[Any, str] | None = None  # the page and its scheme

    def setup(self) -> None:
        self._pages, refusal, self._owns_pages = self._shared.get()
        self.settings(self._color_scheme, self._fonts)
        self.navigator = Navigator(
            self._session,
            self._pages,
            check=None if refusal is None else self._refuse(refusal),
            downloads=self._downloads,
        )
        assert self._loop is not None
        self._loop.add_reader(self.navigator.fileno(), self._run, self._ready_read, ())

    def teardown(self) -> None:
        if self.navigator is not None:
            assert self._loop is not None
            self._loop.remove_reader(self.navigator.fileno())
            self.navigator.close()
        close = getattr(self._pages, "close", None)
        if close is not None and self._owns_pages:
            close()

    def _prepare_next(self) -> None:
        prepare = getattr(self._pages, "prepare", None)
        if prepare is not None:
            prepare()

    def settings(self, color_scheme: str, fonts: str) -> None:
        """For the pages made from now on; the one shown takes the color
        scheme with its next frame."""
        self._color_scheme, self._fonts = color_scheme, fonts
        if self._pages is not None and hasattr(self._pages, "shared"):
            self._pages.color_scheme = color_scheme
            self._pages.fonts = fonts

    # Navigation

    def load(self, target: str | dict[str, Any], opener: str | None = None) -> None:
        self.cancelled.clear()
        self._events(self.navigator.load(target, opener=opener))

    def open_link(self, x: float, y: float, click: bool) -> None:
        """Ask for the link at ``(x, y)`` to be opened in a background tab.
        Where there is none, ``click`` presses and releases there instead."""
        page = self.navigator.page
        if page is None:
            return
        link = page.pointer_move(x, y)["hover_link"]
        if link is None:
            if click:
                self.input("pointer_down", (x, y), {}, None)
                self.input("pointer_up", (x, y), {}, None)
        elif link.lower().startswith("javascript:"):
            self.deliver("on_message", "JavaScript is not supported yet.")
        else:
            request = {
                "method": "GET",
                "url": link,
                "body": None,
                "content_type": None,
                "referrer": urldefrag(page.info()["url"]).url,
                "target": "_blank",
            }
            self.deliver("on_open_tab", request, self.navigator.shown_url, True)

    def command(self, name: str) -> None:
        """``back``, ``forward``, ``reload`` or ``stop``."""
        self.cancelled.clear()
        self._events(getattr(self.navigator, name)())

    def _ready_read(self) -> None:
        self.cancelled.clear()
        self._events(self.navigator.handle())

    def _events(self, events: list[dict[str, Any]]) -> None:
        navigator = self.navigator
        for event in events:
            kind = event["type"]
            if kind == "page":
                info = navigator.page.info()
                self.deliver(
                    "on_page",
                    info["url"],
                    info["title"],
                    event["status"],
                    event["error"],
                )
            elif kind == "progress":
                self.deliver("on_progress", event["url"], event["done"])
            elif kind == "download":
                self.deliver("on_message", f"Saved to {event['path']}")
            elif kind == "stopped":
                self.deliver("on_message", "Stopped")
            else:
                self.deliver("on_message", event["message"])
        history = navigator.history()
        index, count = history["index"], len(history["entries"])
        self.deliver("on_state", navigator.loading, index > 0, index + 1 < count)
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        wait = navigator.timeout()
        if wait is not None:
            assert self._loop is not None
            self._timer = self._loop.call_later(wait, self._run, self._ready_read, ())

    # The page

    def input(
        self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any], tag: Any
    ) -> None:
        """Give the page an input; its reaction comes back with ``tag``."""
        page = self.navigator.page
        reaction = None
        try:
            if page is not None:
                reaction = getattr(page, method)(*args, **kwargs)
        finally:
            self.deliver("on_page_reaction", reaction, tag)
        if reaction is None:
            return
        if reaction["changed"]:
            self.navigator.note_url()
            self.deliver("on_url", page.info()["url"])
        request = reaction["navigate"]
        if request is None:
            return
        if request["target"] is not None and request["method"] == "GET":
            self.deliver("on_open_tab", request, self.navigator.shown_url, False)
        else:
            self._events(self.navigator.load(request))

    def render(
        self, width: int, height: int, scale: float, scroll: tuple[float, float]
    ) -> None:
        """A frame of the page, after scrolling by ``scroll``. Always answers."""
        frame = None
        self.cancelled.clear()
        try:
            page = self.navigator.page
            if page is not None:
                if self._painted != (page, self._color_scheme):
                    # Made before the last change of scheme, or not told yet.
                    page.set_color_scheme(self._color_scheme)
                    self._painted = page, self._color_scheme
                if scroll != (0, 0):
                    page.scroll_by(*scroll)
                frame = page.frame_pixels(width, height, scale=scale)
        finally:
            self.deliver("on_page_frame", frame)
        # With this page on screen, the next one's engine can warm up.
        self.post(self._prepare_next)


class ControlsWorker(Worker):
    """The page that draws the controls.

    ``pages(progress)`` returns a factory, ``html`` is the controls document.
    """

    def __init__(
        self,
        deliver: Callable[..., None],
        pages: Callable[..., Callable[..., Any]],
        html: bytes,
    ) -> None:
        super().__init__("fastenough-controls", deliver)
        self._pages_builder = pages
        self._html = html
        self._pages: Any = None
        self.page: Any = None

    def setup(self) -> None:
        self._pages = self._pages_builder(self.progress)
        self.page = self._pages(
            CONTROLS_URL,
            200,
            [("Content-Type", "text/html; charset=utf-8")],
            (self._html,),
            lambda url: None,
        )

    def teardown(self) -> None:
        close = getattr(self._pages, "close", None)
        if close is not None:
            close()

    def input(
        self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any], tag: Any
    ) -> None:
        reaction = None
        try:
            reaction = getattr(self.page, method)(*args, **kwargs)
        finally:
            self.deliver("on_controls_reaction", reaction, tag)

    def update(self, changes: list[tuple[str, str, str | None]]) -> None:
        self.page.update_elements(changes)

    def render(self, width: int, height: int, scale: float) -> None:
        """A frame of the controls, unscrolled. Always answers."""
        frame = None
        try:
            frame = self.page.frame_pixels(width, height, 0.0, 0.0, scale)
        finally:
            self.deliver("on_controls_frame", frame)
