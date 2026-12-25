"""The two engine threads of the window browser.

Calls into a page wait for the engine, for seconds on a long page, so they do
not run on the loop that talks to the compositor. The page has one thread, with
the navigator, and the controls another, so that the address bar and the Stop
button answer while a page is laid out. Each thread has an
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

from fastenough.driver import Navigator
from fastenough.net import Session
from fastenough.utils.progress import ProgressCancelled, ProgressEvent

from ..loop import EventLoop, Timer

__all__ = ["CONTROLS_URL", "ControlsWorker", "PageWorker", "Worker"]

CONTROLS_URL = "about:controls"

log = logging.getLogger("fastenough.ui")


class Worker:
    """A thread that runs posted jobs one at a time."""

    def __init__(self, name: str, deliver: Callable[..., None]) -> None:
        self.deliver = deliver
        # Set to stop the job that runs now, through the progress callback.
        self.cancelled = threading.Event()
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
        with EventLoop() as loop:
            self._loop = loop
            self._ready.set()
            loop.run()

    def post(self, job: Callable[..., object], *args: Any) -> None:
        assert self._loop is not None
        self._loop.call_soon_threadsafe(self._run, job, args)

    def _run(self, job: Callable[..., object], args: tuple[Any, ...]) -> None:
        try:
            job(*args)
        except ProgressCancelled:
            pass  # whoever stopped it says so
        except Exception as error:
            log.debug("a job failed", exc_info=True)
            self.deliver("on_message", f"error: {type(error).__name__}: {error}"[:500])

    def progress(self, event: ProgressEvent) -> None:
        if self._started and self.cancelled.is_set():
            raise ProgressCancelled

    def setup(self) -> None:
        """Runs first on the thread."""

    def teardown(self) -> None:
        """Runs last on the thread."""

    def close(self, timeout: float = 5.0) -> None:
        """Stop the job that runs, tear down and join the thread."""
        if not self._thread.is_alive():
            return
        self.cancelled.set()
        self.post(self._finish)
        self._thread.join(timeout)

    def _finish(self) -> None:
        try:
            self.teardown()
        finally:
            assert self._loop is not None
            self._loop.stop()


class PageWorker(Worker):
    """The navigator and its page.

    ``pages(progress)`` returns the page factory and, when web pages must be
    refused, the reason.
    """

    def __init__(
        self,
        deliver: Callable[..., None],
        pages: Callable[..., tuple[Callable[..., Any], str | None]],
        refuse: Callable[[str], Callable[[str], str | None]],
        *,
        session: Session | None = None,
        downloads: Any = None,
    ) -> None:
        super().__init__("fastenough-page", deliver)
        self._pages_builder = pages
        self._refuse = refuse
        self._session = session
        self._downloads = downloads
        self.navigator: Navigator | None = None
        self._pages: Any = None
        self._timer: Timer | None = None

    def setup(self) -> None:
        self._pages, refusal = self._pages_builder(self.progress)
        self.navigator = Navigator(
            Session() if self._session is None else self._session,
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
        if close is not None:
            close()

    def _prepare_next(self) -> None:
        prepare = getattr(self._pages, "prepare", None)
        if prepare is not None:
            prepare()

    # Navigation

    def load(self, target: str | dict[str, Any]) -> None:
        self.cancelled.clear()
        self._events(self.navigator.load(target))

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
        if reaction["navigate"] is not None:
            self._events(self.navigator.load(reaction["navigate"]))

    def render(
        self, width: int, height: int, scale: float, scroll: tuple[float, float]
    ) -> None:
        """A frame of the page, after scrolling by ``scroll``. Always answers."""
        frame = None
        self.cancelled.clear()
        try:
            page = self.navigator.page
            if page is not None:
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
