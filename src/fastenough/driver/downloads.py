"""Downloads: files that stream to disk beside the tabs (ADR 0044).

A :class:`Downloads` is shared by every tab of a browser. It takes over a
response a navigator has opened, or fetches a URL itself, and writes it to
``NAME.part`` on its own thread, renamed to ``NAME`` when complete. No file is
ever overwritten or made executable. With a state file the list is kept
between runs. It runs in the browser process and is
driven like the navigator: register :meth:`Downloads.fileno` with a
``selectors`` loop and call :meth:`Downloads.handle` when it is readable.
"""

from __future__ import annotations

import json
import logging
import os
import re
import stat
import tempfile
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

try:
    import fcntl
except ImportError:  # Windows: the last browser to write wins
    fcntl = None  # type: ignore[assignment]

__all__ = [
    "MAX_ACTIVE",
    "Downloads",
    "SaveTarget",
    "clean_filename",
    "download_directory",
    "download_state_file",
    "safe_filename",
]

#: How many downloads run at once; the others wait their turn.
MAX_ACTIVE = 4
_PROGRESS_INTERVAL = 0.25  # seconds between two progress events of a download
_SPEED_WINDOW = 2.0  # seconds the speed is measured over
_MAX_NAME_BYTES = 200
_PART = ".part"
_LOG = logging.getLogger("fastenough.driver")
MAX_ENTRIES = 100  # of the saved list
_MAX_STATE = 1 << 20  # bytes of the state file
_MAX_SAVED_URL = 4096
_STATES = ("queued", "in_progress", "paused", "done", "failed", "cancelled")
_UNFINISHED = ("queued", "in_progress", "paused")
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


def download_state_file(
    environ: dict[str, str] | None = None, home: Path | None = None
) -> Path:
    """Where the list of downloads is kept: ``fastenough/downloads.json`` in
    ``XDG_STATE_HOME``, else in ``~/.local/state``."""
    environ = dict(os.environ) if environ is None else environ
    state = environ.get("XDG_STATE_HOME", "")
    if not os.path.isabs(state):  # a relative one is to be ignored
        state = str((Path.home() if home is None else home) / ".local" / "state")
    return Path(state) / "fastenough" / "downloads.json"


def _read_state(path: Path) -> list[dict[str, Any]]:
    """The saved entries; ``ValueError`` when the file is not what we write."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a file")
        data = file.read(_MAX_STATE + 1)
    if len(data) > _MAX_STATE:
        raise ValueError("over 1 MiB")
    try:
        saved = json.loads(data)
    except RecursionError:
        raise ValueError("nested too deep") from None
    if not isinstance(saved, dict) or saved.get("version") != 1:
        raise ValueError("not a list of downloads")
    entries = saved.get("downloads")
    if not isinstance(entries, list) or not all(map(_valid, entries)):
        raise ValueError("not a list of downloads")
    return entries[-MAX_ENTRIES:]


def _valid(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    texts = ("url", "name", "method", "state")
    if not all(isinstance(entry.get(key), str) for key in texts):
        return False
    optional = ("directory", "file", "referrer", "suggested", "error", "validator")
    if not all(isinstance(entry.get(key), str | None) for key in optional):
        return False
    received, total = entry.get("received"), entry.get("total")
    if type(received) is not int or received < 0:
        return False
    if total is not None and (type(total) is not int or total < 0):
        return False
    validator = entry.get("validator")
    if validator is not None and not validator.isprintable():
        return False
    directory, name = entry.get("directory"), entry.get("file")
    if type(entry.get("partial")) is not bool:
        return False
    if (directory is None) != (name is None) or entry["state"] not in _STATES:
        return False
    # The file is a plain name in its directory, never a path out of it.
    return name is None or (
        os.path.isabs(directory)
        and "\0" not in directory + name
        and name not in ("", ".", "..")
        and os.path.basename(name) == name
    )


def _keeps_url(url: str) -> bool:
    """Whether the saved list takes the whole of ``url``."""
    return not url.startswith("data:") and len(url) <= _MAX_SAVED_URL


def _is_file(path: Path) -> bool:
    """A plain file, not a link to one."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except (OSError, ValueError):
        return False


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


#: Names Windows keeps for devices, with any ending.
_DEVICES = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")
_RESERVED = re.compile(r'[/\\:*?"<>|]')


def clean_filename(stem: str, ext: str = "", limit: int = _MAX_NAME_BYTES) -> str:
    """``stem + ext`` as one plain file name: no separators, control or
    reserved characters, not hidden, not a device, at most ``limit`` bytes of
    UTF-8 (the stem is cut). Unlike :func:`safe_filename` nothing before a
    ``/`` is dropped, since a title may hold one."""
    stem = _RESERVED.sub("_", stem)
    stem = "".join(c if c.isprintable() else "_" for c in stem).strip()
    ext = _RESERVED.sub("_", ext)
    ext = "".join(c for c in ext if c.isprintable()).rstrip(". ")
    if len(ext.encode("utf-8", "replace")) > 20:
        ext = ""
    if stem.startswith("."):
        stem = "_" + stem[1:]
    if _DEVICES.fullmatch(stem):
        stem = "_" + stem
    room = limit - len(ext.encode("utf-8", "replace"))
    stem = stem.encode("utf-8", "replace")[:room].decode("utf-8", "ignore")
    if not ext:
        stem = stem.rstrip(". ")
    return (stem or "saved") + ext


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


def _reserve_folder(directory: Path, name: str) -> tuple[Path, int, Path]:
    """:func:`_reserve`, with a new folder ``STEM_files`` beside the file."""
    directory.mkdir(parents=True, exist_ok=True)
    for candidate in _numbered(name):
        path = directory / candidate
        folder = directory / f"{candidate.rpartition('.')[0] or candidate}_files"
        if os.path.lexists(path) or os.path.lexists(f"{path}{_PART}"):
            continue
        try:
            os.mkdir(folder)  # fails on whatever is there, a link included
        except FileExistsError:
            continue
        try:
            fd = os.open(f"{path}{_PART}", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except OSError as error:
            os.rmdir(folder)
            if isinstance(error, FileExistsError):
                continue
            raise
        return path, fd, folder
    raise FileExistsError(f"too many files named {name!r}")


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
        # A page being saved (ADR 0049): its method is "SAVE", which is never
        # requested, paused or retried.
        self.writer: Callable[[SaveTarget], None] | None = None
        self.folder = False
        self.missing = 0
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
        self.deleted = False  # a finished file that is no longer there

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
            "deleted": self.deleted,
            "page": self.method == "SAVE",
            "missing": self.missing,
        }

    def record(self) -> dict[str, Any]:
        """What is saved."""
        url, method, referrer = self.url, self.method, self.referrer
        if not _keeps_url(url):
            url, method = url[:64], ""  # not all of it: never asked again
        if referrer and (
            referrer.startswith("data:") or len(referrer) > _MAX_SAVED_URL
        ):
            referrer = None
        path = None if self.path is None else self.path.absolute()
        return {
            "url": url,
            "name": self.name,
            "directory": None if path is None else str(path.parent),
            "file": None if path is None else path.name,
            "referrer": referrer,
            "suggested": None if self.suggested is None else self.suggested[:200],
            "method": method,
            "state": self.state,
            "received": self.received,
            "total": self.total,
            "error": None if self.error is None else self.error[:500],
            "validator": self.validator,
            # Whether the partial file of that name is this download's.
            "partial": self.part is not None,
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


class SaveTarget:
    """What a saved page is written into (:meth:`Downloads.save`).

    :meth:`write` writes the file itself and :meth:`add` a new file in the
    folder beside it (:attr:`folder`, ``None`` without one). :meth:`check`
    raises ``ProgressCancelled`` when the download was stopped, and
    :attr:`missing` is how many of the page's files could not be saved.
    """

    def __init__(
        self,
        file: Any,
        folder: Path | None,
        cancel: threading.Event,
        progress: Callable[[ProgressEvent], None],
    ) -> None:
        self.folder = folder
        self.progress = progress
        self.missing = 0
        self.files: list[Path] = []
        self._file = file
        self._cancel = cancel
        self._bytes = 0

    def check(self) -> None:
        if self._cancel.is_set():
            raise ProgressCancelled

    def write(self, data: bytes) -> None:
        self.check()
        self._file.write(data)
        self._count(len(data))

    def add(self, name: str, data: bytes) -> None:
        """Write a new file ``name`` in the folder. ``name`` is a plain name
        (:func:`clean_filename`), never one that is there already."""
        self.check()
        assert self.folder is not None
        if os.path.basename(name) != name or name in ("", ".", ".."):
            raise ValueError(f"not a file name: {name!r}")
        path = self.folder / name
        with open(path, "xb") as file:
            self.files.append(path)
            file.write(data)
        self._count(len(data))

    def _count(self, size: int) -> None:
        self._bytes += size
        self.progress(ProgressEvent("step", "fetch", None, self._bytes, None, 0))


class Downloads:
    """The downloads of a browser session.

    A download is plain data: ``id``, ``url``, ``name``, ``path`` (``None``
    until the file is made), ``state`` (``queued``, ``in_progress``,
    ``paused``, ``done``, ``failed`` or ``cancelled``), ``received`` and
    ``total`` (bytes as sent; ``total`` may be ``None``), ``speed`` (bytes a
    second), ``error``, ``resumable`` (an unfinished download that would go
    on from where it is rather than start over) and ``deleted`` (a finished
    file that was gone when the list was loaded).
    ``directory`` is where files go (by default the user's downloads folder).

    With ``state`` (see :func:`download_state_file`) the list is loaded from
    that file and saved there as it changes, and what can be resumed is kept
    at :meth:`close`. Nothing starts by itself. Only one object at a time
    keeps a file: another one says so in :attr:`warning` and keeps its list
    in memory. Without ``state`` the list lasts as long as this object. Call
    :meth:`close` when done.
    """

    def __init__(
        self,
        session: Session,
        directory: Path | None = None,
        *,
        max_active: int = MAX_ACTIVE,
        state: Path | None = None,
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
        #: What went wrong with the state file, for the user.
        self.warning: str | None = None
        self._state: Path | None = None
        self._state_lock: int | None = None
        if state is not None:
            self._load(state)

    @property
    def persistent(self) -> bool:
        """Whether the list is saved, so that :meth:`close` can keep what
        is resumable."""
        return self._state is not None

    # The state file

    def _warn(self, message: str) -> None:
        self.warning = message
        _LOG.warning("%s", message)

    def _load(self, state: Path) -> None:
        try:
            state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if fcntl is not None:
                # A file of its own: saving replaces the list's.
                lock = os.open(f"{state}.lock", os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    os.close(lock)
                    raise
                self._state_lock = lock
            try:
                entries = _read_state(state)
            except ValueError as error:
                aside = state.with_name(state.name + ".bad")
                os.replace(state, aside)
                self._warn(f"the list of downloads was damaged ({error}): {aside}")
                entries = []
        except BlockingIOError:
            self._warn("another browser keeps the download list: this one is not saved")
            return
        except OSError as error:
            self._unlock()
            self._warn(f"the list of downloads is not saved: {error}")
            return
        self._state = state
        for entry in entries:
            self._restore(entry)

    def _restore(self, entry: dict[str, Any]) -> None:
        self._last_id += 1
        download = _Download(
            self._last_id,
            entry["url"],
            entry["name"],
            entry["referrer"],
            entry["suggested"],
            entry["method"],
            None,
        )
        download.state = entry["state"]
        download.received = entry["received"]
        download.total = entry["total"]
        download.error = entry["error"]
        download.validator = entry["validator"]
        if entry["file"] is not None:
            download.path = Path(entry["directory"]) / entry["file"]
        if download.path is not None and download.state != "cancelled":
            part = Path(f"{download.path}{_PART}")
            if download.state == "done":
                download.deleted = not os.path.lexists(download.path)
            elif not entry["partial"]:
                pass  # a file of that name is someone else's
            elif _is_file(part) and all(
                other.part != part for other in self._downloads.values()
            ):
                download.part = part
                download.received = self._resume_size(download)
            elif download.state == "paused":
                download.state = "failed"
                download.error = "the partial file is gone"
        if download.state == "paused" and download.method != "GET":
            download.state = "failed"
            download.error = "its address was too long to keep"
        # Saved while it ran, so the browser did not close.
        if download.state in ("queued", "in_progress"):
            if download.resumable:
                download.state = "paused"
            else:
                download.state = "failed"
                download.error = "the browser stopped before it was complete"
        self._downloads[download.id] = download

    def _save(self) -> None:
        """With the lock held."""
        if self._state is None:
            return
        finished = [d for d in self._downloads.values() if d.state not in _UNFINISHED]
        for download in finished[: max(0, len(self._downloads) - MAX_ENTRIES)]:
            self._discard_part(download)
            del self._downloads[download.id]
        entries = [d.record() for d in self._downloads.values()][-MAX_ENTRIES:]
        while True:
            text = json.dumps({"version": 1, "downloads": entries})
            if len(text) <= _MAX_STATE:
                break
            del entries[: len(entries) // 10 + 1]  # the oldest
        temporary = None
        try:
            fd, temporary = tempfile.mkstemp(  # mode 0600
                prefix=".downloads-", dir=self._state.parent
            )
            with os.fdopen(fd, "w", encoding="ascii") as file:
                file.write(text)
            os.replace(temporary, self._state)
        except OSError as error:
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)
            if self.warning is None:
                self._warn(f"the list of downloads is not saved: {error}")

    def _unlock(self) -> None:
        if self._state_lock is not None:
            os.close(self._state_lock)
            self._state_lock = None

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
        """With the lock held. All but progress is a change that is saved."""
        if self._closed:
            return
        if kind != "progress":
            self._save()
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

    def save(
        self,
        url: str,
        name: str,
        write: Callable[[SaveTarget], None],
        *,
        folder: bool = False,
    ) -> int:
        """Save a page from what ``write`` puts in its :class:`SaveTarget`,
        run on a download's thread, and return the download's id.

        The file is named ``name`` or the next free name, and with ``folder``
        has a new folder ``STEM_files`` beside it. It is listed as a
        download of ``url`` whose ``page`` is true; it can be cancelled but
        not paused or retried. A save that fails leaves nothing behind.
        """
        if self._closed:
            raise RuntimeError("the downloads are closed")
        with self._lock:
            self._last_id += 1
            download = _Download(self._last_id, url, name, None, None, "SAVE", None)
            download.writer = write
            download.folder = folder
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
            if (
                download is None
                or download.state != "paused"
                or download.method != "GET"
                or self._closed
            ):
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
            self._save()
        return True

    def close(self) -> None:
        """Stop what runs and join the threads.

        With a state file, a running or paused download that is resumable
        keeps its partial file and is saved as ``paused``. The others are
        cancelled, and their partial files and those of failed ones deleted.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for download in self._downloads.values():
                if download.state in _UNFINISHED:
                    download.cancel.set()
            for download in list(self._queue):
                self._unqueue(download)
            running = list(self._running)
        for thread in running:
            thread.join()
        with self._lock:
            for download in self._downloads.values():
                keep = (
                    self.persistent and download.resumable and _keeps_url(download.url)
                )
                if keep and _is_file(download.part):
                    download.state = "paused"
                    download.received = self._resume_size(download)
                    download.speed = 0.0
                    continue
                if download.state in _UNFINISHED:
                    download.state = "cancelled"
                self._discard_part(download)
            self._save()
            self._unlock()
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
                    self._save()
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

    def _save_page(self, download: _Download, cancel: threading.Event) -> None:
        assert download.writer is not None
        folder = None
        with self._lock:
            if cancel.is_set():
                return
            directory = self._directory or download_directory()
            if download.folder:
                download.path, fd, folder = _reserve_folder(directory, download.name)
            else:
                download.path, fd = _reserve(directory, download.name)
            download.name = download.path.name
            download.part = Path(f"{download.path}{_PART}")
            self._save()
            self._post("progress", download)
        target = None
        done = False
        try:
            with os.fdopen(fd, "wb") as file:
                progress = self._progress(download, cancel)
                target = SaveTarget(file, folder, cancel, progress)
                download.writer(target)
            with self._lock:
                if cancel.is_set():
                    return
                assert download.part is not None
                download.path = _finish(download.part, download.path)
                download.name = download.path.name
                download.part = None
                download.missing = target.missing
                download.received = target._bytes
                done = True
        finally:
            if not done:
                if target is not None:
                    for path in target.files:
                        path.unlink(missing_ok=True)
                if folder is not None:
                    try:
                        folder.rmdir()
                    except OSError:
                        pass  # someone put something there
                with self._lock:
                    self._discard_part(download)

    def _attempt(self, download: _Download, cancel: threading.Event) -> None:
        if download.writer is not None:
            self._save_page(download, cancel)
            return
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
                # One that would not load again is as good as none.
                validator = stream.validator
                download.validator = (
                    validator if validator and validator.isprintable() else None
                )
                self._save()  # the file and the validator are known now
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
