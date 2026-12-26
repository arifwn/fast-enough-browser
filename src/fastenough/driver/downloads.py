"""Downloads: files that stream to disk beside the tabs (ADR 0044).

A :class:`Downloads` is shared by every tab of a browser. It takes over a
response a navigator has opened, or fetches a URL itself, and writes it to
``NAME.part`` on its own thread, renamed to ``NAME`` when complete. No file is
ever overwritten or made executable. It runs in the browser process and is
driven like the navigator: register :meth:`Downloads.fileno` with a
``selectors`` loop and call :meth:`Downloads.handle` when it is readable.
"""

from __future__ import annotations

import os
import re
import stat
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from fastenough.net import (
    HTTPStatusError,
    NetworkError,
    Request,
    ResponseStream,
    Session,
)
from fastenough.utils.progress import ProgressCancelled, ProgressEvent

__all__ = [
    "MAX_ACTIVE",
    "Downloads",
    "download_directory",
    "safe_filename",
]

#: How many downloads run at once; the others wait their turn.
MAX_ACTIVE = 4
_PROGRESS_INTERVAL = 0.25  # seconds between two progress events of a download
_SPEED_WINDOW = 2.0  # seconds the speed is measured over
_MAX_NAME_BYTES = 200
_PART = ".part"
_DISPOSITION_NAME = re.compile(
    r"""(?:^|;)\s*filename\s*=\s*(?:"((?:\\.|[^"\\])*)"|([^;]*))""", re.IGNORECASE
)
_DISPOSITION_NAME_STAR = re.compile(
    r"(?:^|;)\s*filename\*\s*=\s*([\w-]+)'[\w-]*'([^;\s]*)", re.IGNORECASE
)


def download_directory(
    environ: dict[str, str] | None = None, home: Path | None = None
) -> Path:
    """The user's downloads folder: ``XDG_DOWNLOAD_DIR`` of
    ``user-dirs.dirs``, else ``~/Downloads``."""
    environ = dict(os.environ) if environ is None else environ
    home = Path.home() if home is None else home
    config = environ.get("XDG_CONFIG_HOME") or str(home / ".config")
    try:
        text = (Path(config) / "user-dirs.dirs").read_text("utf-8", "replace")
    except OSError:
        text = ""
    found = re.findall(
        r'^\s*XDG_DOWNLOAD_DIR\s*=\s*"((?:\\.|[^"\\])*)"', text, re.MULTILINE
    )
    if found:
        value = re.sub(r"\\(.)", r"\1", found[-1])
        if value == "$HOME" or value.startswith("$HOME/"):
            value = str(home) + value[len("$HOME") :]
        # Only absolute paths count, and $HOME itself means "none".
        if os.path.isabs(value) and Path(value) != home:
            return Path(value)
    return home / "Downloads"


def safe_filename(
    disposition: str | None, url: str, suggested: str | None = None
) -> str:
    """A file name from ``Content-Disposition``, else ``suggested`` (the
    ``download`` attribute of a link), else from the URL, that cannot name a
    path, hide itself or smuggle control characters."""
    name = ""
    if disposition:
        starred = _DISPOSITION_NAME_STAR.search(disposition)
        if starred:
            try:
                name = unquote(starred[2], starred[1], "replace")
            except (LookupError, ValueError):
                name = ""
        if not name:
            plain = _DISPOSITION_NAME.search(disposition)
            if plain:
                name = (
                    re.sub(r"\\(.)", r"\1", plain[1])
                    if plain[1] is not None
                    else plain[2].strip()
                )
    if not name and suggested:
        name = suggested
    if not name and not url.startswith("data:"):
        name = unquote(urlsplit(url).path.rsplit("/", 1)[-1], errors="replace")
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if c.isprintable()).strip().lstrip(". ")
    name = name.rstrip(". ")
    while len(name.encode("utf-8", "replace")) > _MAX_NAME_BYTES:
        stem, dot, ext = name.rpartition(".")
        if dot and stem and len(ext) < 20:
            name = stem[:-1] + dot + ext
        else:
            name = name[:-1]
    return name or "download"


def _numbered(name: str) -> Iterator[str]:
    """``name``, ``name (1)``, ... with the number before the extension."""
    stem, dot, ext = name.rpartition(".")
    if not stem:
        stem, dot, ext = name, "", ""
    elif stem.lower().endswith(".tar"):
        stem, ext = stem[:-4], f"{stem[-3:]}.{ext}"
    yield name
    for number in range(1, 1000):
        yield f"{stem} ({number}){dot}{ext}"


def _referrer(source: str | None, target: str) -> str | None:
    """``strict-origin-when-cross-origin``, the default referrer policy."""
    if not source:
        return None
    old, new = urlsplit(source), urlsplit(target)
    if old.scheme not in ("http", "https") or new.scheme not in ("http", "https"):
        return None
    if old.scheme == "https" and new.scheme == "http":
        return None
    netloc = old.netloc.rpartition("@")[2]
    if (old.scheme, netloc) == (new.scheme, new.netloc.rpartition("@")[2]):
        return f"{old.scheme}://{netloc}{old.path or '/'}" + (
            f"?{old.query}" if old.query else ""
        )
    return f"{old.scheme}://{netloc}/"


def _reserve(directory: Path, name: str) -> tuple[Path, int]:
    """A name not taken, with its partial file newly made and open."""
    directory.mkdir(parents=True, exist_ok=True)
    for candidate in _numbered(name):
        path = directory / candidate
        if os.path.lexists(path):
            continue
        try:
            # 0o666 less the umask: never an execute bit.
            fd = os.open(f"{path}{_PART}", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:
            continue
        return path, fd
    raise FileExistsError(f"too many files named {name!r}")


def _append(part: Path, size: int) -> int:
    """Open the partial file to go on at ``size``. Never through a link, and
    only a plain file of just that length."""
    flags = os.O_WRONLY | os.O_APPEND
    # O_NONBLOCK: a pipe put in its place must not hold the thread.
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(part, flags)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
        os.close(fd)
        raise OSError("the partial file was changed")
    return fd


def _finish(part: Path, path: Path) -> Path:
    """Give the partial file its name, or the next free one, and return it."""
    for candidate in _numbered(path.name):
        target = path.with_name(candidate)
        try:
            os.link(part, target)  # unlike a rename, never replaces
        except FileExistsError:
            continue
        except OSError:  # a file system without hard links
            try:
                os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
            except FileExistsError:
                continue
            os.replace(part, target)
            return target
        os.unlink(part)
        return target
    raise FileExistsError(f"too many files named {path.name!r}")


def _check_status(download: _Download, stream: ResponseStream) -> None:
    """An error status fails the download, as in browsers: its body is the
    server's page about the error, not the file."""
    status = stream.response.status
    if status >= 400:
        stream.close()
        raise HTTPStatusError(f"HTTP status {status}", download.url, status)


class _Download:
    def __init__(
        self,
        number: int,
        url: str,
        name: str,
        referrer: str | None,
        suggested: str | None,
        method: str,
        stream: ResponseStream | None,
    ) -> None:
        self.id = number
        self.url = url
        self.name = name
        self.referrer = referrer
        self.suggested = suggested
        self.method = method
        self.stream = stream  # opened by a navigator and not yet read
        self.path: Path | None = None
        self.part: Path | None = None
        self.state = "queued"
        self.received = 0
        self.total: int | None = None
        self.speed = 0.0
        self.error: str | None = None
        self.validator: str | None = None
        # Set to stop the attempt that runs; each attempt has its own.
        self.cancel = threading.Event()
        # An attempt's thread has not ended, so no other may start: it may
        # still be writing to the partial file.
        self.busy = False

    @property
    def resumable(self) -> bool:
        """Whether an unfinished download can go on from where it is."""
        return (
            self.state in ("queued", "in_progress", "paused")
            and self.method == "GET"
            and self.validator is not None
            and self.part is not None
        )

    def data(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "url": self.url,
            "name": self.name,
            "path": None if self.path is None else str(self.path),
            "state": self.state,
            "received": self.received,
            "total": self.total,
            "speed": self.speed,
            "error": self.error,
            "resumable": self.resumable,
        }


class _Writer:
    """The sink of one attempt, which stops at any piece."""

    def __init__(self, file: Any, cancel: threading.Event) -> None:
        self._file = file
        self._cancel = cancel

    def write(self, data: bytes) -> None:
        if self._cancel.is_set():
            raise ProgressCancelled
        self._file.write(data)


class Downloads:
    """The downloads of a browser session.

    A download is plain data: ``id``, ``url``, ``name``, ``path`` (``None``
    until the file is made), ``state`` (``queued``, ``in_progress``,
    ``paused``, ``done``, ``failed`` or ``cancelled``), ``received`` and
    ``total`` (bytes as sent; ``total`` may be ``None``), ``speed`` (bytes a
    second), ``error`` and ``resumable`` (an unfinished download that would go
    on from where it is rather than start over).
    ``directory`` is where files go (by default the user's downloads folder).
    Call :meth:`close` when done. The list lasts as long as this object.
    """

    def __init__(
        self,
        session: Session,
        directory: Path | None = None,
        *,
        max_active: int = MAX_ACTIVE,
    ) -> None:
        self._session = session
        self._directory = directory
        self._max_active = max_active
        self._read, self._write = os.pipe()
        os.set_blocking(self._read, False)
        os.set_blocking(self._write, False)
        self._lock = threading.RLock()
        self._events: deque[dict[str, Any]] = deque()
        self._downloads: dict[int, _Download] = {}
        self._queue: deque[_Download] = deque()
        self._running: set[threading.Thread] = set()
        self._active = 0
        self._last_id = 0
        self._closed = False

    # The loop

    def fileno(self) -> int:
        """Readable when :meth:`handle` has something to say."""
        return self._read

    def timeout(self) -> float | None:
        """No timers: threads wake the pipe."""
        return None

    def handle(self) -> list[dict[str, Any]]:
        """What happened: ``download_started``, ``download_progress`` (at most
        a few a second), ``download_paused``, ``download_done``,
        ``download_failed`` and ``download_cancelled``, each with the fields of a download."""
        try:
            while os.read(self._read, 4096):
                pass
        except BlockingIOError:
            pass
        with self._lock:
            events, self._events = list(self._events), deque()
        return events

    def _post(self, kind: str, download: _Download) -> None:
        """With the lock held."""
        if self._closed:
            return
        self._events.append({"type": f"download_{kind}", **download.data()})
        try:
            os.write(self._write, b".")
        except BlockingIOError:
            pass  # the pipe is full, so the loop will wake anyway

    # Commands

    def list(self) -> list[dict[str, Any]]:
        """Every download, the oldest first."""
        with self._lock:
            return [download.data() for download in self._downloads.values()]

    @property
    def active(self) -> int:
        """How many are running or waiting to."""
        with self._lock:
            return sum(
                d.state in ("queued", "in_progress") for d in self._downloads.values()
            )

    def start(
        self,
        url: str,
        *,
        referrer: str | None = None,
        filename: str | None = None,
        stream: ResponseStream | None = None,
        method: str = "GET",
    ) -> int:
        """Download ``url`` and return the download's id.

        ``stream`` is a response already opened (``url`` is then where it came
        from and nothing is asked again); it is closed by this object.
        ``referrer`` is the document that asked, and ``filename`` the name it
        suggested. ``method`` other than ``GET`` cannot be retried.
        """
        if self._closed:
            raise RuntimeError("the downloads are closed")
        disposition = None
        if stream is not None:
            disposition = stream.response.headers.get("content-disposition")
        with self._lock:
            self._last_id += 1
            download = _Download(
                self._last_id,
                url,
                safe_filename(disposition, url, filename),
                referrer,
                filename,
                method,
                stream,
            )
            if stream is not None:
                download.total = stream.total
            self._downloads[download.id] = download
            self._queue.append(download)
            self._post("started", download)
            self._schedule()
        return download.id

    def cancel(self, number: int) -> bool:
        """Stop a download and delete its partial file."""
        with self._lock:
            download = self._downloads.get(number)
            if download is None or download.state not in (
                "queued",
                "in_progress",
                "paused",
                "failed",
            ):
                return False
            self._stop(download)
            download.state = "cancelled"
            download.speed = 0.0
            download.error = None
            self._post("cancelled", download)
            self._schedule()
        return True

    def pause(self, number: int) -> bool:
        """Stop a running or waiting download and keep its partial file.

        Without a validator (:meth:`list`'s ``resumable`` is false)
        :meth:`resume` starts over. A download answering a ``POST`` cannot be
        paused: the form is not sent twice, so it could never go on.
        """
        with self._lock:
            download = self._downloads.get(number)
            if (
                download is None
                or download.state not in ("queued", "in_progress")
                or download.method != "GET"
            ):
                return False
            download.cancel.set()
            self._unqueue(download)
            download.state = "paused"
            download.speed = 0.0
            self._post("paused", download)
            self._schedule()
        return True

    def resume(self, number: int) -> bool:
        """Go on with a paused download: a ``Range`` request for the rest, or
        the whole file again when the server or the validator says so."""
        with self._lock:
            download = self._downloads.get(number)
            if download is None or download.state != "paused" or self._closed:
                return False
            self._enqueue(download)
        return True

    def retry(self, number: int) -> bool:
        """Try a failed or cancelled download again, from where the partial
        file ends if the server allows it."""
        with self._lock:
            download = self._downloads.get(number)
            if (
                download is None
                or download.state not in ("failed", "cancelled")
                or download.method != "GET"
                or self._closed
            ):
                return False
            self._enqueue(download)
        return True

    def remove(self, number: int) -> bool:
        """Take a download that is not running off the list. A complete file
        stays; the partial file of a failed one is deleted."""
        with self._lock:
            download = self._downloads.get(number)
            if download is None or download.state in ("queued", "in_progress"):
                return False
            self._discard_part(download)
            del self._downloads[number]
        return True

    def close(self) -> None:
        """Cancel what runs, delete partial files and join the threads."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for download in self._downloads.values():
                if download.state in ("queued", "in_progress", "paused"):
                    download.state = "cancelled"
                self._stop(download)
            self._queue.clear()
            running = list(self._running)
        for thread in running:
            thread.join()
        os.close(self._read)
        os.close(self._write)

    # With the lock held

    def _enqueue(self, download: _Download) -> None:
        download.cancel = threading.Event()
        download.state = "queued"
        download.error = None
        self._queue.append(download)
        self._post("started", download)
        self._schedule()

    def _unqueue(self, download: _Download) -> None:
        if download in self._queue:
            self._queue.remove(download)
            if download.stream is not None:
                download.stream.close()
                download.stream = None

    def _stop(self, download: _Download) -> None:
        download.cancel.set()
        self._unqueue(download)
        self._discard_part(download)

    def _discard_part(self, download: _Download) -> None:
        part, download.part = download.part, None
        if part is not None:
            try:
                os.unlink(part)
            except OSError:
                pass

    def _schedule(self) -> None:
        while self._active < self._max_active and not self._closed:
            download = next((d for d in self._queue if not d.busy), None)
            if download is None:
                return
            self._queue.remove(download)
            download.busy = True
            download.state = "in_progress"
            self._active += 1
            thread = threading.Thread(
                target=self._run,
                args=(download, download.cancel),
                name=f"download-{download.id}",
            )
            self._running.add(thread)
            thread.start()

    # A download's thread

    def _run(self, download: _Download, cancel: threading.Event) -> None:
        error: str | None = None
        try:
            self._attempt(download, cancel)
        except ProgressCancelled:
            pass
        except (NetworkError, OSError, ValueError) as exception:
            error = str(exception)
        except Exception as exception:  # noqa: BLE001 - a thread must answer
            error = f"{type(exception).__name__}: {exception}"
        finally:
            with self._lock:
                self._running.discard(threading.current_thread())
                self._active -= 1
                download.busy = False
                if download.state == "paused" and download.part is not None:
                    download.received = self._resume_size(download)
                # A cancelled or retried attempt no longer speaks for it.
                if download.cancel is cancel and not cancel.is_set():
                    download.speed = 0.0
                    if error is None:
                        download.state = "done"
                        if download.total is None:
                            download.total = download.received
                        self._post("done", download)
                    else:
                        download.state = "failed"
                        download.error = error
                        self._post("failed", download)
                self._schedule()

    def _attempt(self, download: _Download, cancel: threading.Event) -> None:
        with self._lock:
            stream, download.stream = download.stream, None
        progress = self._progress(download, cancel)
        if stream is not None:
            _check_status(download, stream)
            try:
                self._receive(download, cancel, stream, progress)
                return
            except NetworkError:
                # A connection that waited its turn may have been dropped
                # meanwhile. Once bytes have come, a failure is a failure.
                if download.method != "GET" or self._resume_size(download):
                    raise
        offset = self._resume_offset(download)
        try:
            stream = self._open(download, offset, progress)
        except HTTPStatusError as error:
            if not offset or error.status != 416:
                raise
            stream = self._open(download, 0, progress)
        _check_status(download, stream)
        self._receive(download, cancel, stream, progress)

    def _resume_offset(self, download: _Download) -> int:
        return 0 if download.validator is None else self._resume_size(download)

    def _resume_size(self, download: _Download) -> int:
        """The bytes in the partial file, if there is one."""
        if download.part is None:
            return 0
        try:
            info = os.lstat(download.part)
        except OSError:
            return 0
        return info.st_size if stat.S_ISREG(info.st_mode) else 0

    def _open(
        self,
        download: _Download,
        offset: int,
        progress: Callable[[ProgressEvent], None],
    ) -> ResponseStream:
        referrer = _referrer(download.referrer, download.url)
        request = Request(
            download.url,
            headers=[("Referer", referrer)] if referrer else [],
            document_url=download.referrer,
            cache="no-store",
        )
        return self._session.open(
            request,
            offset=offset,
            validator=download.validator if offset else None,
            progress=progress,
        )

    def _receive(
        self,
        download: _Download,
        cancel: threading.Event,
        stream: ResponseStream,
        progress: Callable[[ProgressEvent], None],
    ) -> None:
        with stream:
            disposition = stream.response.headers.get("content-disposition")
            with self._lock:
                if cancel.is_set():
                    return
                if stream.offset:
                    assert download.part is not None
                    fd = _append(download.part, stream.offset)
                    download.received = stream.offset
                else:
                    self._discard_part(download)
                    name = safe_filename(
                        disposition, stream.response.url, download.suggested
                    )
                    directory = self._directory or download_directory()
                    download.path, fd = _reserve(directory, name)
                    download.name = download.path.name
                    download.part = Path(f"{download.path}{_PART}")
                    download.received = 0
                download.total = stream.total
                download.validator = stream.validator
                self._post("progress", download)
            with os.fdopen(fd, "wb") as file:
                stream.save(_Writer(file, cancel), progress=progress)
        with self._lock:
            if cancel.is_set():
                return
            assert download.part is not None
            assert download.path is not None
            download.path = _finish(download.part, download.path)
            download.name = download.path.name
            download.part = None

    def _progress(
        self, download: _Download, cancel: threading.Event
    ) -> Callable[[ProgressEvent], None]:
        samples: deque[tuple[float, int]] = deque()
        posted = [time.monotonic()]

        def report(event: ProgressEvent) -> None:
            if cancel.is_set():
                raise ProgressCancelled
            # "Still waiting" for a connection or a head says done=0.
            if event.phase != "step" or not event.done:
                return
            now = time.monotonic()
            with self._lock:
                if cancel.is_set():
                    return
                download.received = event.done
                if not samples:
                    samples.append((now, event.done))
                if now - posted[0] < _PROGRESS_INTERVAL:
                    return
                posted[0] = now
                samples.append((now, event.done))
                while len(samples) > 2 and now - samples[0][0] > _SPEED_WINDOW:
                    samples.popleft()
                then, count = samples[0]
                if now > then:
                    download.speed = (event.done - count) / (now - then)
                self._post("progress", download)

        return report
