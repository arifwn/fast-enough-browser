"""History, fetching and what to do with a response: the browser's half.

A :class:`Navigator` fetches on a small thread pool so that its caller's loop
never blocks on the network. It is driven by a ``selectors`` loop: register
:meth:`Navigator.fileno` for reading, call :meth:`Navigator.handle` when it is
readable or when :meth:`Navigator.timeout` passed, and act on the events that
come back. Pages are made by the *page factory* given to it, so it does not know
whether they run here or in another process; it talks to them through
``subresources()``, ``refresh()``, ``info()``, ``scroll_position()``,
``restore_scroll()`` and ``go_to()``, and a progressive one also through
``blocking_resources()`` and ``resources_arrived()``.

A ``progressive`` navigator (ADR 0046) shows a page once its blocking style
sheets have arrived, and gives it everything else as it comes. Its loader never
waits: it raises :class:`~fastenough.utils.resource.ResourcePending`.
"""

from __future__ import annotations

import html
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urlsplit

from fastenough.net import (
    Headers,
    NetworkError,
    RefusedError,
    Request,
    Response,
    ResponseStream,
    Session,
)
from fastenough.utils.progress import ProgressCancelled, ProgressEvent
from fastenough.utils.resource import ResourcePending, mime_essence

from .downloads import (
    Downloads,
    _numbered,
    _referrer,
    download_directory,
    safe_filename,
)
from .save import PageSource, SaveError

__all__ = ["Navigator", "download_directory", "safe_filename"]

_SHOWN = frozenset({"text/html", "application/xhtml+xml", "text/plain"})
#: Downloads a tab may start without the user doing anything in between.
MAX_AUTOMATIC_DOWNLOADS = 3
# Resources that arrive close together are given to the page at once.
_REDRAW_INTERVAL = 0.3
# Where a page that is not a local file may send the browser.
_FROM_THE_WEB = frozenset({"http", "https", "data", "about"})


def _save(directory: Path, name: str, data: bytes) -> Path:
    """Write ``data`` to a new file, never over an old one."""
    directory.mkdir(parents=True, exist_ok=True)
    for candidate in _numbered(name):
        path = directory / candidate
        try:
            with open(path, "xb") as file:
                file.write(data)
        except FileExistsError:
            continue
        return path
    raise FileExistsError(f"too many files named {name!r}")


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    netloc = parts.netloc.rpartition("@")[2].lower()
    default = {"http": ":80", "https": ":443"}.get(parts.scheme.lower(), "")
    return parts.scheme.lower(), netloc.removesuffix(default) if default else netloc


def _is_download(request: dict[str, Any], response: Response) -> bool:
    """Whether the headers, or the link clicked, make a response a file to
    save rather than a page to show."""
    disposition = response.headers.get("content-disposition")
    if (
        disposition is not None
        and disposition.partition(";")[0].strip().lower() == "attachment"
    ):
        return True
    if request.get("download") is not None and (
        response.url.startswith("data:")
        # As in browsers, the attribute does not follow to another origin.
        or _origin(response.url) == _origin(request["url"])
    ):
        return True
    essence = mime_essence(response.content_type)
    return not (essence is None or essence in _SHOWN or essence.startswith("image/"))


def _discard(page: Any) -> None:
    """End a page that holds more than memory (a page in an engine process)."""
    close = getattr(page, "close", None)
    if close is not None:
        close()


def _error_page(url: str, message: str) -> Response:
    body = (
        "<!DOCTYPE html><meta charset=utf-8><title>Cannot open the page</title>"
        f"<h1>Cannot open the page</h1><p>{html.escape(url)}"
        f"<p>{html.escape(message)}"
    )
    return Response(
        url,
        status=0,
        status_text="",
        headers=[("Content-Type", "text/html; charset=utf-8")],
        body=body.encode("utf-8", "replace"),
    )


class _Load:
    """One navigation, and the fetches of the page it made."""

    def __init__(
        self, request: dict[str, Any], how: str, index: int, user: bool
    ) -> None:
        self.user = user  # whether something the user did started it
        self.request = request
        self.how = how  # "new", "replace" or "history"
        self.index = index  # the history entry, for "history"
        self.cancel = threading.Event()
        self.response: Response | None = None
        self.page: Any = None
        self.resources: dict[str, Future] = {}
        self.failed = False
        self.error: str | None = None
        # History entries of one document share this; holding the load itself
        # would keep every page that was ever shown.
        self.document = object()
        # Progressive display only.
        self.waiting: set[str] = set()  # asked for, and not arrived then
        self.blocking: list[str] | None = None  # the first paint waits for
        self.complete = False
        self.stopped = False  # by the user: what comes later is not waited for
        self.fresh = False  # shown, and not yet asked for what it names
        self.told = 0.0  # when the page was last given resources
        self.refresh: tuple[float, dict[str, Any], str] | None = None


class Navigator:
    """Turns requests into pages.

    ``page_factory(url, status, headers, chunks, loader)`` makes a page.
    ``check(url)`` may refuse a URL, document or subresource, by returning the
    reason. ``downloads`` is where what cannot be shown is saved (by default the
    user's downloads folder), and ``save=False`` refuses it. With a
    ``manager`` (:class:`~fastenough.driver.downloads.Downloads`, which has its
    own directory) a download is handed over as soon as the headers decide it;
    without one it is read whole, then saved, unless its status is an error.

    With ``progressive`` the page is shown before its images, fonts and other
    style sheet resources have arrived; without it, when all the document
    names has. Call :meth:`close` when done.
    """

    def __init__(
        self,
        session: Session,
        page_factory: Callable[..., Any],
        *,
        check: Callable[[str], str | None] | None = None,
        downloads: Path | None = None,
        save: bool = True,
        manager: Downloads | None = None,
        workers: int = 6,
        progressive: bool = False,
    ) -> None:
        self._session = session
        self._factory = page_factory
        self._check = check
        self._downloads = downloads
        self._save = save
        self._manager = manager
        self._automatic = 0  # downloads since the user last did something
        self._read, self._write = os.pipe()
        os.set_blocking(self._read, False)
        os.set_blocking(self._write, False)
        self._messages: deque[tuple[Any, ...]] = deque()
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(workers, thread_name_prefix="fetch")
        self._progressive = progressive
        # What nothing waits for has threads of its own, so that an image that
        # never ends cannot hold up a document or a style sheet.
        self._later = (
            ThreadPoolExecutor(workers, thread_name_prefix="fetch-later")
            if progressive
            else self._pool
        )
        self._load: _Load | None = None  # in progress
        self._shown: _Load | None = None  # of the current page
        self._entries: list[dict[str, Any]] = []
        self._index = -1
        self._refresh: tuple[float, dict[str, Any], str] | None = None
        self._closed = False
        self.page: Any = None

    # The loop

    def fileno(self) -> int:
        """Readable when :meth:`handle` has something to do."""
        return self._read

    def timeout(self) -> float | None:
        """Seconds until :meth:`handle` is wanted again for a timer, or ``None``."""
        times = []
        if self._refresh is not None:
            times.append(self._refresh[0])
        shown = self._shown
        if shown is not None and self._ready(shown):
            times.append(shown.told + _REDRAW_INTERVAL)
        if not times:
            return None
        return max(0.0, min(times) - time.monotonic())

    def handle(self) -> list[dict[str, Any]]:
        """Do what arrived and what is due, and say what happened.

        Events are dictionaries with a ``type``: ``progress`` (``url``,
        ``done``, ``total``), ``page`` (``url``, ``status``, ``error``: a new
        :attr:`page` is current; ``error`` is why it is an error page),
        ``download`` (``url``, ``path``; without a ``manager``),
        ``download_started`` (``url``, ``id``, ``name``; with one), ``stopped``, ``refused`` and
        ``failed`` (``url``, ``message``: nothing changed). A progressive
        navigator also says ``changed`` (resources arrived and the page may
        look different: draw it again) and ``loaded`` (everything the page
        named has arrived).
        """
        try:
            while os.read(self._read, 4096):
                pass
        except BlockingIOError:
            pass
        events: list[dict[str, Any]] = []
        # Timers first: one set below waits for the next call, so that the
        # caller sees its page before the page is left.
        if self._refresh is not None and time.monotonic() >= self._refresh[0]:
            _, request, how = self._refresh
            self._refresh = None
            self._start(request, how, events=events, from_page=True, user=False)
        while True:
            with self._lock:
                if not self._messages:
                    break
                message = self._messages.popleft()
            self._receive(message, events)
        if self._progressive:
            self._give(events)
        return events

    def _post(self, *message: Any) -> None:
        with self._lock:
            self._messages.append(message)
        if not self._closed:
            try:
                os.write(self._write, b".")
            except BlockingIOError:
                pass  # the pipe is full, so the loop will wake anyway

    def _receive(self, message: tuple[Any, ...], events: list[dict[str, Any]]) -> None:
        kind, load = message[0], message[1]
        if load is not self._load:
            if kind == "stream":
                message[2].close()
            if not (
                kind == "progress"
                and load is self._shown
                and not load.complete
                and self._load is None
            ):
                return  # stopped or replaced
        if kind == "progress":
            events.append(
                {
                    "type": "progress",
                    "url": message[2],
                    "done": message[3],
                    "total": message[4],
                }
            )
        elif kind == "response":
            self._respond(load, message[2], None, events)
        elif kind == "stream":
            self._hand_over(load, message[2], events)
        elif kind == "failed":
            self._respond(
                load, _error_page(load.request["url"], message[2]), message[2], events
            )
        elif kind == "resource":
            if not self._progressive:
                if all(f.done() for f in load.resources.values()):
                    self._commit(load, events)
            elif load.blocking is not None and all(
                load.resources[url].done()
                for url in load.blocking
                if url in load.resources
            ):
                self._unblock(load, events)

    # Progressive display

    def _unblock(self, load: _Load, events: list[dict[str, Any]]) -> None:
        """Show the page if no blocking style sheet is left to wait for."""
        try:
            while True:
                ready = self._ready(load)
                if ready:
                    load.waiting.difference_update(ready)
                    load.page.resources_arrived(ready)
                load.blocking = load.page.blocking_resources()
                if any(
                    url in load.resources and not load.resources[url].done()
                    for url in load.blocking
                ):
                    return  # its arrival brings us back
                # One may have arrived while the page was asking for it, and
                # is then still to be given. Nothing is given twice.
                if not load.waiting.intersection(load.blocking):
                    break
        except ProgressCancelled:
            self._abandon(load, events)
            return
        except Exception as error:  # noqa: BLE001 - hostile input
            self._fail(load, load.response.url, error, events)
            return
        self._commit(load, events)

    def _ready(self, load: _Load) -> list[str]:
        return [url for url in load.waiting if load.resources[url].done()]

    def _give(self, events: list[dict[str, Any]]) -> None:
        """Give the page shown what has arrived for it."""
        load = self._shown
        if load is None or self.page is None:
            return
        outstanding = any(not f.done() for f in load.resources.values())
        ready = self._ready(load)
        if ready and (
            not outstanding or time.monotonic() >= load.told + _REDRAW_INTERVAL
        ):
            try:
                self._tell(load, ready, events)
            except ProgressCancelled:
                events.extend(self.stop())
                return
        if load.complete:
            return
        if load.fresh:
            # The front end draws the page first, which may name more.
            load.fresh = False
            self._post("resource", load)
        elif not load.waiting and all(f.done() for f in load.resources.values()):
            load.complete = True
            events.append({"type": "loaded", "url": load.request["url"]})
            if self._load is None:
                self._refresh, load.refresh = load.refresh, None

    def _tell(
        self, load: _Load, ready: list[str], events: list[dict[str, Any]]
    ) -> None:
        load.waiting.difference_update(ready)
        load.told = time.monotonic()
        try:
            changed = self.page.resources_arrived(ready)["changed"]
        except ProgressCancelled:
            raise
        except Exception as error:  # noqa: BLE001 - a page whose engine failed
            events.append(
                {
                    "type": "failed",
                    "url": load.request["url"],
                    "message": f"{type(error).__name__}: {error}",
                }
            )
            return
        if changed:
            events.append({"type": "changed", "url": load.request["url"]})

    def _abort_resources(self, load: _Load) -> None:
        """Stop what is being fetched for ``load``, which stays usable."""
        load.cancel.set()
        load.stopped = True
        for url, future in list(load.resources.items()):
            if not future.done():
                future.cancel()
                missing: Future = Future()
                missing.set_result((False, NetworkError("stopped", url)))
                load.resources[url] = missing
        # A page not built yet has no resources, and its document may still
        # be on the way: that stays cancelled.
        if load.page is not None:
            load.cancel = threading.Event()
        load.refresh = None

    # Commands

    @property
    def loading(self) -> bool:
        """Whether a navigation is in progress, or what the page shown names
        is still arriving."""
        shown = self._shown
        return self._load is not None or (
            self._progressive and shown is not None and not shown.complete
        )

    @property
    def navigating(self) -> bool:
        """Whether another page is on its way."""
        return self._load is not None

    @property
    def shown_url(self) -> str | None:
        """The URL the current page's response came from, or ``None``."""
        shown = self._shown
        if shown is None or shown.response is None:
            return None
        return shown.response.url

    def page_source(self) -> PageSource:
        """What was received for the page shown, to save it (ADR 0049).

        Raises :class:`~fastenough.driver.save.SaveError` when there is none:
        no page, an error page or ``about:``.
        """
        shown = self._shown
        if shown is None or shown.response is None or self.page is None:
            raise SaveError("there is no page to save")
        response = shown.response
        url = response.url
        if shown.failed or urlsplit(url).scheme.lower() == "about":
            raise SaveError("this page cannot be saved")
        session = self._session
        fetched = {}
        for name, future in shown.resources.items():
            if future.done() and not future.cancelled():
                ok, value = future.result()
                if ok:
                    fetched[name] = value
        return PageSource(
            url,
            response.content_type,
            self.page.info()["title"],
            response.body,
            self._check,
            lambda progress: session.loader(url, progress=progress),
            fetched,
        )

    def load(
        self,
        target: str | dict[str, Any],
        *,
        opener: str | None = None,
        user: bool = True,
    ) -> list[dict[str, Any]]:
        """Go to a URL, or a page's navigation request.

        A string is the user's own choice. A request dictionary comes from the
        page, and like a refresh it may reach local files only from a local
        file. ``opener`` is the :attr:`shown_url` of the page that made the
        request when another navigator shows it (a link opened in a new tab);
        it is judged by that page instead of this one's.

        ``user`` says that something the user just did asks for this: an
        address typed, a link clicked, a form sent. Pass ``False`` otherwise,
        so that the limit on downloads the user did not ask for applies.
        A request with ``download`` (a suggested name, maybe empty) saves the
        response, if it is of the same origin as its URL.

        Returns the events that happened at once (a fragment of the current
        document, a refusal); the rest come from :meth:`handle`.
        """
        from_page = not isinstance(target, str)
        if not from_page:
            target = {
                "method": "GET",
                "url": target,
                "body": None,
                "content_type": None,
                "referrer": None,
                "target": None,
            }
        events: list[dict[str, Any]] = []
        if user:
            self._automatic = 0
        self._start(
            target,
            "new",
            events=events,
            from_page=from_page,
            opener=opener,
            user=user,
        )
        return events

    def back(self) -> list[dict[str, Any]]:
        """Go back one entry, if there is one."""
        return self._go(self._index - 1)

    def forward(self) -> list[dict[str, Any]]:
        """Go forward one entry, if there is one."""
        return self._go(self._index + 1)

    def reload(self) -> list[dict[str, Any]]:
        """Load the current entry again; a submitted form is not sent twice."""
        return self._go(self._index, reload=True)

    def stop(self) -> list[dict[str, Any]]:
        """Stop the navigation in progress, and what the page shown still
        waits for.

        A document that has arrived is shown with the subresources that came.
        """
        events: list[dict[str, Any]] = []
        self._refresh = None
        load, shown = self._load, self._shown
        stopped = None
        if self._progressive and shown is not None and not shown.complete:
            stopped = shown.request["url"]
            self._abort_resources(shown)
            shown.complete = True
            try:
                self._tell(shown, self._ready(shown), events)
            except ProgressCancelled:
                pass
        if load is not None:
            stopped = load.request["url"]
            self._abort_resources(load)
            if load.page is None:
                self._load = None
            elif not self._progressive:
                self._commit(load, events)
            else:
                ready = self._ready(load)
                load.waiting.difference_update(ready)
                try:
                    if ready:
                        load.page.resources_arrived(ready)
                except Exception:  # noqa: BLE001, S110 - shown as it is
                    pass
                self._commit(load, events)
                load.complete = True
                self._refresh = None
        if stopped is not None:
            events.append({"type": "stopped", "url": stopped})
        return events

    def note_url(self) -> None:
        """Add a history entry if the page moved to another fragment itself."""
        if self.page is None or not self._entries:
            return
        try:
            info = self.page.info()
        except Exception:  # noqa: BLE001 - a dead engine has nothing to say
            return
        url = info["url"]
        entry = self._entries[self._index]
        if url != entry["url"]:
            if info.get("left"):
                entry.update(info["left"])
            new = dict(entry, url=url, scroll_x=0.0, scroll_y=0.0)
            new["request"] = dict(entry["request"], url=url)
            del self._entries[self._index + 1 :]
            self._entries.append(new)
            self._index += 1

    def history(self) -> dict[str, Any]:
        """``entries`` (``url``, ``title``, ``scroll_x``, ``scroll_y``) and ``index``."""
        return {
            "entries": [
                {k: e[k] for k in ("url", "title", "scroll_x", "scroll_y")}
                for e in self._entries
            ],
            "index": self._index,
        }

    def close(self) -> None:
        """Stop everything, join the threads and close the pipe."""
        if self._closed:
            return
        for load in (self._load, self._shown):
            if load is not None:
                load.cancel.set()
        if self._load is not None and self._load.page is not self.page:
            _discard(self._load.page)
        self._load = None
        _discard(self.page)
        self._pool.shutdown(wait=True, cancel_futures=True)
        self._later.shutdown(wait=True, cancel_futures=True)
        for message in self._messages:
            if message[0] == "stream":
                message[2].close()
        self._messages.clear()
        self._closed = True
        os.close(self._read)
        os.close(self._write)

    # Navigation

    def _remember_scroll(self) -> None:
        if self.page is not None and self._entries:
            try:
                self._entries[self._index].update(self.page.scroll_position())
            except Exception:  # noqa: BLE001, S110 - keep the last known position
                pass

    def _go(self, index: int, *, reload: bool = False) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        self._automatic = 0  # back, forward and reload are the user's
        if not 0 <= index < len(self._entries):
            return events
        self._remember_scroll()
        entry = self._entries[index]
        self._cancel()
        shown = self._shown
        if (
            not reload
            and shown is not None
            and entry["document"] is shown.document
            and self.page is not None
        ):
            # Another fragment of the document on screen.
            try:
                self.page.go_to(entry["url"])
                self.page.restore_scroll(entry["scroll_x"], entry["scroll_y"])
                event = self._page_event(shown)
            except Exception:  # noqa: BLE001, S110 - its engine is gone: load it again
                pass
            else:
                self._index = index
                events.append(event)
                return events
        self._start(
            entry["request"], "history", index=index, events=events, reload=reload
        )
        return events

    def refusal(self, url: str, *, opener: str | None = None) -> str | None:
        """Why the page shown, or that at ``opener``, may not send the browser
        to ``url``: the rule of :meth:`load` with a page's request, for a shell
        that saves a link or an image (ADR 0048). ``None``: it may."""
        reason = self._refuse_local(url, opener)
        if reason is None and self._check is not None:
            reason = self._check(url)
        return reason

    def _refuse_local(self, url: str, opener: str | None = None) -> str | None:
        """Why the current page, or that at ``opener``, may not send the
        browser to ``url``."""
        if urlsplit(url).scheme.lower() in _FROM_THE_WEB:
            return None
        source = self.shown_url if opener is None else opener
        if source is not None and urlsplit(source).scheme.lower() == "file":
            return None
        return "only a local file may open this"

    def _cancel(self) -> None:
        self._refresh = None
        load, self._load = self._load, None
        if load is not None:
            load.cancel.set()
            for future in load.resources.values():
                future.cancel()
            if load.page is not self.page:
                _discard(load.page)

    def _start(
        self,
        request: dict[str, Any],
        how: str,
        *,
        index: int = -1,
        events: list[dict[str, Any]],
        reload: bool = False,
        from_page: bool = False,
        opener: str | None = None,
        user: bool = True,
    ) -> None:
        url = request["url"]
        reason = self._refuse_local(url, opener) if from_page else None
        if reason is None and self._check is not None:
            reason = self._check(url)
        if reason is not None:
            events.append({"type": "refused", "url": url, "message": reason})
            return
        downloading = request.get("download") is not None
        refresh = self._refresh
        self._cancel()
        if downloading:
            self._refresh = refresh  # the page is not being left
        if how != "history":
            self._remember_scroll()
            current = self._entries[self._index] if self._entries else None
            if (
                how == "new"
                and not downloading
                and self.page is not None
                and current is not None
                and request["method"] == "GET"
                and "#" in url
                and urldefrag(url).url == urldefrag(current["url"]).url
            ):
                try:
                    self.page.go_to(url)
                    self.note_url()
                    events.append(self._page_event(self._shown))
                    return
                except Exception:  # noqa: BLE001, S110 - load it again
                    pass
        load = self._load = _Load(request, how, index, user)
        if how == "history":
            stored = self._entries[index]["response"]
            if stored is not None:
                self._respond(load, stored, None, events)
                return
        self._pool.submit(self._fetch_document, load, reload)

    def _progress(
        self, load: _Load, url: str, cancel: threading.Event | None = None
    ) -> Callable[[ProgressEvent], None]:
        last = [0.0]
        cancel = load.cancel if cancel is None else cancel

        def report(event: ProgressEvent) -> None:
            if cancel.is_set():
                raise ProgressCancelled
            now = time.monotonic()
            if event.phase != "step" or now - last[0] >= 0.1:
                last[0] = now
                self._post("progress", load, url, event.done, event.total)

        return report

    def _fetch_document(self, load: _Load, reload: bool) -> None:
        request = load.request
        url = request["url"]
        try:
            headers = []
            if request.get("content_type"):
                headers.append(("Content-Type", request["content_type"]))
            referrer = _referrer(request.get("referrer"), url)
            if referrer:
                headers.append(("Referer", referrer))
            if request["method"] != "GET":
                source = urlsplit(request.get("referrer") or "")
                origin = "null"
                if source.scheme in ("http", "https"):
                    origin = f"{source.scheme}://{source.netloc.rpartition('@')[2]}"
                headers.append(("Origin", origin))
            stream = self._session.open(
                Request(
                    url,
                    method=request["method"],
                    headers=Headers(headers),
                    body=request.get("body"),
                    document_url=request.get("referrer"),
                    cache="no-cache" if reload else "default",
                ),
                progress=self._progress(load, url),
            )
            if (
                self._manager is not None
                and self._save
                and _is_download(request, stream.response)
            ):
                self._post("stream", load, stream)
                return
            with stream:
                response = stream.read(progress=self._progress(load, url))
        except ProgressCancelled:
            return
        except (NetworkError, ValueError) as error:
            self._post("failed", load, str(error))
        except Exception as error:  # noqa: BLE001 - a thread must always answer
            self._post("failed", load, f"{type(error).__name__}: {error}")
        else:
            self._post("response", load, response)

    def _respond(
        self,
        load: _Load,
        response: Response,
        error: str | None,
        events: list[dict[str, Any]],
    ) -> None:
        load.response = response
        load.failed = error is not None
        if error is None and _is_download(load.request, response):
            self._download(load, response, events)
            return
        if response.status >= 400 and not response.body:
            error = f"HTTP status {response.status} {response.status_text}".strip()
            load.failed = True
            response = load.response = _error_page(response.url, error)
        try:
            load.page = self._factory(
                response.url,
                response.status,
                response.headers.multi_items(),
                (response.body,),
                self._loader(load, response.url),
            )
            resources = load.page.subresources()
        except ProgressCancelled:
            # Stop, from a page factory that reports its progress.
            self._abandon(load, events)
            return
        except Exception as exception:  # noqa: BLE001 - hostile input
            self._fail(load, response.url, exception, events)
            return
        load.error = error
        for resource in resources:
            url = resource["url"]
            if self._check is None or self._check(url) is None:
                pool = self._pool if resource["kind"] == "style" else self._later
                self._fetch(pool, load, response.url, url)
        if self._progressive:
            self._unblock(load, events)
        elif not load.resources:
            self._commit(load, events)

    def _fetch(
        self, pool: ThreadPoolExecutor, load: _Load, document_url: str, url: str
    ) -> Future:
        # The event of now: Stop gives the load another for what comes after.
        future = pool.submit(self._fetch_resource, load, document_url, url, load.cancel)
        load.resources[url] = future
        future.add_done_callback(lambda _: self._post("resource", load))
        return future

    def _abandon(self, load: _Load, events: list[dict[str, Any]]) -> None:
        """Give up a navigation that was stopped."""
        _discard(load.page)
        load.page = None
        self._load = None
        events.append({"type": "stopped", "url": load.request["url"]})

    def _fail(
        self,
        load: _Load,
        url: str,
        error: Exception,
        events: list[dict[str, Any]],
    ) -> None:
        _discard(load.page)
        load.page = None
        self._load = None
        message = f"{type(error).__name__}: {error}"
        events.append({"type": "failed", "url": url, "message": message})

    def _refuse_download(
        self, load: _Load, url: str, events: list[dict[str, Any]]
    ) -> bool:
        if load.user:
            return False
        if self._automatic >= MAX_AUTOMATIC_DOWNLOADS:
            message = "too many downloads that you did not ask for"
            events.append({"type": "failed", "url": url, "message": message})
            return True
        self._automatic += 1
        return False

    def _hand_over(
        self,
        load: _Load,
        stream: ResponseStream,
        events: list[dict[str, Any]],
    ) -> None:
        assert self._manager is not None
        self._load = None
        url = stream.response.url
        if self._refuse_download(load, url, events):
            stream.close()
            return
        request = load.request
        try:
            number = self._manager.start(
                request["url"],
                referrer=request.get("referrer"),
                filename=request.get("download") or None,
                stream=stream,
                method=request["method"],
            )
        except RuntimeError as error:  # the manager is closed
            stream.close()
            events.append({"type": "failed", "url": url, "message": str(error)})
            return
        name = safe_filename(
            stream.response.headers.get("content-disposition"),
            url,
            request.get("download") or None,
        )
        events.append(
            {"type": "download_started", "url": url, "id": number, "name": name}
        )

    def _download(
        self,
        load: _Load,
        response: Response,
        events: list[dict[str, Any]],
    ) -> None:
        self._load = None
        url = response.url
        if response.status >= 400:  # its body tells of the error, it is no file
            message = f"HTTP status {response.status}"
            events.append({"type": "failed", "url": url, "message": message})
            return
        if not self._save:
            events.append(
                {
                    "type": "failed",
                    "url": url,
                    "message": f"cannot show {response.content_type or 'this file'}",
                }
            )
            return
        if self._refuse_download(load, url, events):
            return
        directory = self._downloads or download_directory()
        name = safe_filename(
            response.headers.get("content-disposition"),
            url,
            load.request.get("download") or None,
        )
        try:
            path = _save(directory, name, response.body)
        except OSError as error:
            events.append({"type": "failed", "url": url, "message": str(error)})
            return
        events.append({"type": "download", "url": url, "path": str(path)})

    def _loader(self, load: _Load, document_url: str) -> Callable[[str], Any]:
        def fetch(url: str) -> Any:
            reason = None if self._check is None else self._check(url)
            if reason is not None:
                raise RefusedError(reason, url)
            future = load.resources.get(url)
            if self._progressive and url[:5].lower() != "data:":
                if future is None:
                    # Before the page is shown, only style sheets are asked for.
                    pool = self._pool if load is self._load else self._later
                    future = self._fetch(pool, load, document_url, url)
                    if load is self._shown and not load.stopped:
                        # Named by the page as it was drawn: not all here yet.
                        load.complete = False
                if not future.done():
                    load.waiting.add(url)
                    raise ResourcePending(url)
            if future is not None:
                ok, value = future.result()
                if not ok:
                    raise value
                return value
            try:
                return self._session.loader(
                    document_url, progress=self._progress(load, url)
                )(url)
            except ProgressCancelled:
                raise NetworkError("stopped", url) from None

        return fetch

    def _fetch_resource(
        self, load: _Load, document_url: str, url: str, cancel: threading.Event
    ) -> tuple[bool, Any]:
        try:
            loader = self._session.loader(
                document_url, progress=self._progress(load, url, cancel)
            )
            return True, loader(url)
        except ProgressCancelled:
            return False, NetworkError("stopped", url)
        except Exception as error:  # noqa: BLE001 - raised again by the loader
            return False, error

    def _commit(self, load: _Load, events: list[dict[str, Any]]) -> None:
        self._load = None
        if load.cancel.is_set():
            load.cancel = threading.Event()
        page = load.page
        response = load.response
        assert response is not None
        try:
            info = page.info()
            if load.how == "history":
                old = self._entries[load.index]
                page.restore_scroll(old["scroll_x"], old["scroll_y"])
            refresh = None if load.failed else page.refresh()
        except Exception as error:  # noqa: BLE001 - a page whose engine failed
            _discard(page)
            events.append(
                {
                    "type": "failed",
                    "url": response.url,
                    "message": f"{type(error).__name__}: {error}",
                }
            )
            return
        if self._shown is not None and self._shown is not load:
            self._shown.cancel.set()
            for future in self._shown.resources.values():
                future.cancel()
        previous = self.page
        self._shown = load
        self.page = page
        if previous is not page:
            _discard(previous)
        post = load.request["method"] != "GET" and not response.redirected
        request = load.request
        if not post:
            request = {
                "method": "GET",
                "url": info["url"],
                "body": None,
                "content_type": None,
                "referrer": load.request.get("referrer"),
            }
        entry = {
            "url": info["url"],
            "title": info["title"],
            "scroll_x": 0.0,
            "scroll_y": 0.0,
            "request": request,
            "response": response if post else None,
            "document": load.document,
        }
        if load.how == "history":
            old = self._entries[load.index]
            entry["scroll_x"], entry["scroll_y"] = old["scroll_x"], old["scroll_y"]
            # Other fragments of the old document are this one's now.
            load.document = entry["document"] = old["document"]
            self._entries[load.index] = entry
            self._index = load.index
        elif load.how == "replace" and self._entries:
            self._entries[self._index] = entry
        else:
            del self._entries[self._index + 1 :]
            self._entries.append(entry)
            self._index += 1
        if refresh is not None:
            # A quick or self refresh replaces the history entry.
            replace = (
                refresh["delay"] <= 1
                or urldefrag(refresh["request"]["url"]).url
                == urldefrag(info["url"]).url
            )
            self._refresh = (
                time.monotonic() + refresh["delay"],
                refresh["request"],
                "replace" if replace else "new",
            )
        if self._progressive:
            # The delay counts from when everything has arrived.
            load.refresh, self._refresh = self._refresh, None
            load.fresh = True
            load.told = time.monotonic()
            self._post("resource", load)
        events.append(self._page_event(load, info["url"]))

    def _page_event(self, load: _Load | None, url: str | None = None) -> dict[str, Any]:
        assert load is not None
        assert load.response is not None
        return {
            "type": "page",
            "url": self.page.info()["url"] if url is None else url,
            "status": load.response.status,
            "error": load.error,
        }
