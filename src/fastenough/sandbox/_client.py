"""The browser process's end of one engine process (ADR 0021).

:class:`EngineProcess` starts an engine, speaks the messages with it and ends
it. Everything it receives is checked, and the first thing that is wrong ends
the engine: nothing is guessed. It imports only the standard library and
:mod:`fastenough.utils`.

The interface fits one ``selectors`` loop: register :meth:`EngineProcess.fileno`
for reading and call :meth:`EngineProcess.handle` when it is readable.
:meth:`EngineProcess.call` is the synchronous form on top of it.
"""

from __future__ import annotations

import logging
import os
import re
import selectors
import signal
import subprocess
import sys
import time
import weakref
from collections.abc import Callable, Sequence
from types import MappingProxyType
from typing import Any

from fastenough.utils.progress import ProgressCancelled, ProgressEvent
from fastenough.utils.resource import Resource, ResourcePending

from ._lock import LockReport
from ._messages import (
    FROM_ENGINE,
    MAX_BLOB,
    MAX_RESOURCE,
    TO_ENGINE,
    MessageError,
    MessageReader,
    encode,
)

__all__ = ["DEFAULT_MEMORY_LIMIT", "CallError", "EngineError", "EngineProcess"]

# The virtual memory of an engine. A full-page screenshot (1024 by 16384) of a
# very large page peaks under 300 MiB.
DEFAULT_MEMORY_LIMIT = 2 * 1024**3
_CHUNK = 256 * 1024
# The raw bytes one message from the engine may hold: what most calls need, and
# what a frame of cells needs (see _cells.py). A frame with pixels gets the size
# that was asked for. Added is twice what was sent of the document, whose URL
# and links come back in results.
_BLOB = 16 * 1024 * 1024
_CELLS_BLOB = 24 * 1024 * 1024
# The text of a page to save: the document and up to 32 Mi characters of CSS.
_SAVE_BLOB = 192 * 1024 * 1024
_MAX_FETCHES = 20_000
_MAX_LOG_LINES = 200
_LOG_LINE = 2000
_CLOSE_WAIT = 2.0

# The engine runs isolated (``-I``), which leaves out the user's site-packages,
# where ``fastenough`` may be installed. It is loaded from the directory given
# as the argument instead: only the package, so that nothing beside it becomes
# importable.
_BOOTSTRAP = """\
import importlib.util, sys
directory = sys.argv[1]
spec = importlib.util.spec_from_file_location(
    "fastenough",
    directory + "/__init__.py",
    submodule_search_locations=[directory],
)
package = sys.modules["fastenough"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)
from fastenough.sandbox.engine import main
main()
"""
_PACKAGE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_LOG = logging.getLogger("fastenough.sandbox")
_LOGGER_NAME = re.compile(r"fastenough(\.[a-z0-9_]{1,40}){1,5}")


class EngineError(Exception):
    """The engine process is gone: it died, hung, broke the protocol or could
    not start. A load that meets this failed.

    Not an ``OSError``: a broken pipe to the engine is not the reader of the
    output going away.
    """


class CallError(Exception):
    """A call failed in the engine, which lives on."""


def _engine_command(package: str = _PACKAGE) -> list[str]:
    """The command that starts an engine with the ``fastenough`` in ``package``,
    by default the one this process runs."""
    return [sys.executable, "-I", "-c", _BOOTSTRAP, package]


def _end(process: subprocess.Popen) -> None:
    """Kill and reap ``process``, and close its pipes. Safe to call twice."""
    if process.poll() is None:
        process.kill()
    process.wait()
    for pipe in (process.stdin, process.stdout, process.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass


def _describe(status: int) -> str:
    if status < 0:
        try:
            return f"killed by {signal.Signals(-status).name}"
        except ValueError:
            return f"killed by signal {-status}"
    return f"exit status {status}"


def _response(number: int, value: Any) -> dict[str, Any]:
    """The message that carries what a loader returned."""
    content_type = None
    if value is None:
        kind, data = "none", None
    elif isinstance(value, Resource):
        content_type = value.content_type
        if isinstance(value.data, str):
            kind, data = "resource_text", value.data.encode("utf-8", "surrogatepass")
        else:
            kind, data = "resource", value.data
    elif isinstance(value, str):
        kind, data = "str", value.encode("utf-8", "surrogatepass")
    elif isinstance(value, (bytes, bytearray, memoryview)):
        kind, data = "bytes", bytes(value)
    elif (
        isinstance(value, tuple)
        and len(value) == 2
        and isinstance(value[0], (bytes, bytearray))
    ):
        kind, data, content_type = "tuple", bytes(value[0]), value[1]
    else:
        raise TypeError(f"the loader returned {type(value).__name__}")
    if data is not None and len(data) > MAX_RESOURCE:
        raise ValueError("the resource is too large for the engine")
    return {
        "type": "response",
        "id": number,
        "kind": kind,
        "data": data,
        "content_type": content_type,
        "error": None,
    }


def _pixel_bytes(args: dict[str, Any]) -> int:
    """The most a frame of pixels asked for with ``args`` can take."""
    height = args["height"]
    if args.get("full_page"):
        if args.get("max_height") is None:
            return MAX_BLOB
        height = max(height, args["max_height"])
    scale = args.get("scale", 1.0)
    above, below, sides = args.get("margins") or (0.0, 0.0, 0.0)
    width = args["width"] + 2 * sides
    return 4 * (int(width * scale) + 2) * (int((height + above + below) * scale) + 2)


class EngineProcess:
    """One engine process, started here and ended by :meth:`close`.

    ``loader`` answers the engine's fetches (it may be set later, it is read at
    each request). ``fonts`` is a :class:`~fastenough.utils.fontfiles.FontIndex`
    whose files the engine may ask for by number. ``memory_limit`` bounds the
    engine's address space. ``command`` replaces the engine program, for tests
    of the browser side against a hostile engine.
    """

    def __init__(
        self,
        loader: Callable[[str], Any] | None = None,
        *,
        fonts: Any = None,
        memory_limit: int | None = DEFAULT_MEMORY_LIMIT,
        start_timeout: float = 30.0,
        command: Sequence[str] | None = None,
    ) -> None:
        if os.name != "posix":
            raise EngineError("engine processes are not supported on this system")
        self.loader = loader
        self.fonts = fonts
        self.start_timeout = start_timeout
        self.report: LockReport | None = None
        self.pid = 0
        self._call = 0  # the outstanding call's id, or 0
        self._method = ""
        self._cancelled = False
        self._next = 0
        self._fetch = 0
        self._sent_fonts: set[int] = set()
        self._paused = 0.0  # seconds spent answering the engine
        self._output = bytearray()
        self._log = bytearray()
        self._log_open = True
        self._logged = 0
        self._failure: str | None = None
        self._closed = False
        self._document = 0  # bytes of the page's URL and body that were sent
        self._frame_blob = _BLOB  # that of the last frame asked for
        self._may_move = False  # the call gave the frame the caller holds
        self._reader = MessageReader(FROM_ENGINE, max_blob=_BLOB)
        environment = {
            name: os.environ[name]
            for name in ("LANG", "LC_ALL", "LC_CTYPE")
            if name in os.environ
        }
        if command is None:
            command = _engine_command()
        try:
            self._process = subprocess.Popen(
                list(command),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=environment,
                cwd="/",
                close_fds=True,
            )
        except OSError as error:
            raise EngineError(f"cannot start the engine: {error}") from None
        self.pid = self._process.pid
        self._finalizer = weakref.finalize(self, _end, self._process)
        self._selector = selectors.DefaultSelector()
        for pipe, key in (
            (self._process.stdout, "out"),
            (self._process.stderr, "log"),
        ):
            assert pipe is not None
            os.set_blocking(pipe.fileno(), False)
            self._selector.register(pipe.fileno(), selectors.EVENT_READ, key)
        assert self._process.stdin is not None
        self._input = self._process.stdin.fileno()
        os.set_blocking(self._input, False)
        self._writing = False
        self._started = time.monotonic()
        self.send(
            {
                "type": "init",
                "fonts": None if fonts is None else fonts.data(),
                "memory_limit": memory_limit,
            }
        )

    # The pipes

    def fileno(self) -> int:
        """Readable when :meth:`handle` has something to do."""
        return self._selector.fileno()

    @property
    def alive(self) -> bool:
        return not self._closed and self._failure is None

    def send(self, message: dict[str, Any]) -> None:
        """Queue ``message``; :meth:`handle` writes what does not fit now."""
        self._check_alive()
        self._output += encode(TO_ENGINE, message)
        self._limit_answer(message)
        self._flush()

    def _limit_answer(self, message: dict[str, Any]) -> None:
        """How many raw bytes the engine's next messages may hold."""
        kind = message["type"]
        base = _BLOB
        if kind == "call":
            self._may_move = message["args"].get("base") is not None
        if kind == "open":
            self._document = len(message["url"])
        elif kind == "body":
            self._document += len(message["data"])
        elif kind == "call":
            method, args = message["method"], message["args"]
            if method == "go_to":
                self._document += len(args["url"])
            elif method in ("selected_text", "context_url"):
                base = MAX_BLOB
            elif method == "describe_for_saving":
                base = _SAVE_BLOB
            elif method == "frame_pixels":
                base += _pixel_bytes(args)
            elif method == "frame_cells":
                # With graphics the pictures of the view come along.
                base = MAX_BLOB if args.get("graphics") else _CELLS_BLOB
            elif method == "advance_animations":
                # No more than the frames it draws into.
                base = self._frame_blob
        elif kind != "body_end":
            return
        if kind == "call" and message["method"].startswith("frame_"):
            self._frame_blob = base
        self._reader.max_blob = min(base + 2 * self._document, MAX_BLOB)

    def _flush(self) -> None:
        try:
            while self._output:
                with memoryview(self._output) as view:
                    sent = os.write(self._input, view[:_CHUNK])
                del self._output[:sent]
        except BlockingIOError:
            pass
        except OSError:
            # The engine is gone; reading its output says why.
            self._output.clear()
        writing = bool(self._output)
        if writing != self._writing:
            self._writing = writing
            if writing:
                self._selector.register(self._input, selectors.EVENT_WRITE, "in")
            else:
                self._selector.unregister(self._input)

    def _check_alive(self) -> None:
        if self._failure is not None:
            raise EngineError(self._failure)
        if self._closed:
            raise EngineError("the engine has been closed")

    def fail(self, reason: str) -> None:
        """End the engine and raise :class:`EngineError` with ``reason``."""
        if self._failure is None:
            self._failure = reason
        self._shut()
        raise EngineError(self._failure)

    def _shut(self) -> None:
        if not self._closed:
            self._closed = True
            self._selector.close()
            self._finalizer()

    def close(self) -> None:
        """Ask the engine to quit, then make sure it has gone."""
        if self._closed:
            return
        if self._failure is None:
            try:
                self.send({"type": "quit"})
            except (EngineError, MessageError):
                pass
            if not self._output:
                try:
                    assert self._process.stdin is not None
                    self._process.stdin.close()
                    self._process.wait(_CLOSE_WAIT)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        self._shut()

    def handle(self, timeout: float | None = 0.0) -> list[dict[str, Any]]:
        """Do what the pipes hold, waiting ``timeout`` seconds for something.

        Fetch and font requests are answered here. Returns the other messages
        from the engine: ``ready``, ``progress``, ``result``.
        """
        self._check_alive()
        messages: list[dict[str, Any]] = []
        ended = False
        for key, _ in self._selector.select(timeout):
            if key.data == "in":
                self._flush()
            elif key.data == "log":
                self._drain_log(key.fd)
            else:
                try:
                    data = os.read(key.fd, _CHUNK)
                except BlockingIOError:
                    continue
                if not data:
                    ended = True
                    continue
                try:
                    messages += self._reader.feed(data)
                except MessageError as error:
                    self.fail(f"the engine sent an invalid message: {error}")
        events = []
        for message in messages:
            event = self._receive(message)
            if event is not None:
                events.append(event)
        if ended:
            self._ended()
        return events

    def _drain_log(self, fd: int) -> None:
        if not self._log_open:
            return
        try:
            data = os.read(fd, _CHUNK)
        except (BlockingIOError, ValueError):
            return
        if not data:
            self._log_open = False
            self._selector.unregister(fd)
            return
        self._log += data
        while True:
            line, newline, rest = self._log.partition(b"\n")
            if not newline:
                break
            self._log = bytearray(rest)
            self._logged += 1
            if self._logged <= _MAX_LOG_LINES:
                text = line[:_LOG_LINE].decode("utf-8", "replace")
                name, mark, message = text.partition("\x1f")
                # Logged again under the engine's own logger, so that a front
                # end can tell a page's failed images (``fastenough.renderer``)
                # from the rest; only ``fastenough.`` names are taken.
                logger = _LOG
                if mark and _LOGGER_NAME.fullmatch(name):
                    logger = logging.getLogger(name)
                logger.warning("%s", message if mark else text)
        del self._log[_LOG_LINE:]

    def _ended(self) -> None:
        assert self._process.stderr is not None
        if not self._process.stderr.closed:
            try:
                self._drain_log(self._process.stderr.fileno())
            except (KeyError, OSError):
                pass
        try:
            status = self._process.wait(_CLOSE_WAIT)
        except subprocess.TimeoutExpired:
            self.fail("the engine closed its output")
        self.fail(f"the engine process ended ({_describe(status)})")

    def _receive(self, message: dict[str, Any]) -> dict[str, Any] | None:
        kind = message["type"]
        if kind == "error":
            self.fail(f"the engine failed: {message['text'][:500]}")
        if self.report is None:
            if kind != "ready":
                self.fail(f"the engine sent {kind} before it was ready")
            report = message["report"]
            self.report = LockReport(
                platform=report["platform"],
                sufficient=report["sufficient"],
                no_new_privs=report["no_new_privs"],
                landlock_abi=report["landlock_abi"],
                landlock_handled=tuple(report["landlock_handled"]),
                landlock_missing=tuple(report["landlock_missing"]),
                seccomp=report["seccomp"],
                seccomp_arch=report["seccomp_arch"],
                limits=MappingProxyType(
                    {name: (soft, hard) for name, soft, hard in report["limits"]}
                ),
                not_applied=MappingProxyType(dict(report["not_applied"])),
            )
            return message
        if not self._call:
            self.fail(f"the engine sent {kind} with no call outstanding")
        if kind == "result":
            if message["id"] != self._call or message["method"] != self._method:
                self.fail("the engine answered a call that was not made")
            self._call = 0
            # What the engine logged during the call is in the pipe by now.
            assert self._process.stderr is not None
            self._drain_log(self._process.stderr.fileno())
            if message["memory"]:
                self.fail("the engine ran out of memory")
            value = message["value"]
            if (
                message["method"] == "frame_pixels"
                and value is not None
                and "moved" in value
                and not self._may_move
            ):
                # Whoever did not ask takes ``rgba`` for the whole frame.
                self.fail("the engine sent part of a frame that was not asked for")
            return message
        if kind == "progress":
            return message
        if kind == "fetch":
            self._answer_fetch(message)
        elif kind == "font":
            self._answer_font(message)
        else:
            self.fail(f"the engine sent {kind} twice")
        return None

    def _answer_fetch(self, message: dict[str, Any]) -> None:
        self._fetch += 1
        if message["id"] != self._fetch or self._fetch > _MAX_FETCHES:
            self.fail("the engine asked for too much or out of order")
        if self._cancelled:
            return  # the engine reads the cancel while it waits
        began = time.monotonic()
        number = message["id"]
        try:
            if self.loader is None:
                reply = _response(number, None)
            else:
                reply = _response(number, self.loader(message["url"]))
        except ProgressCancelled:
            self._stop()
            return
        except ResourcePending:
            reply = {
                "type": "response",
                "id": number,
                "kind": "pending",
                "data": None,
                "content_type": None,
                "error": None,
            }
        except Exception as error:  # noqa: BLE001 - the engine hears of it
            reply = {
                "type": "response",
                "id": number,
                "kind": "error",
                "data": None,
                "content_type": None,
                "error": f"{type(error).__name__}: {error}"[:2000],
            }
        finally:
            self._paused += time.monotonic() - began
        try:
            self.send(reply)
        except MessageError as error:
            reply.update(kind="error", data=None, content_type=None, error=str(error))
            self.send(reply)

    def _stop(self) -> None:
        """Ask the engine to stop the outstanding call."""
        if not self._cancelled:
            self._cancelled = True
            self.send({"type": "cancel", "id": self._call})

    def _answer_font(self, message: dict[str, Any]) -> None:
        if self._cancelled:
            return  # the engine reads the cancel while it waits
        number, file = message["id"], message["file"]
        if self.fonts is None or not 0 <= file < self.fonts.file_count:
            self.fail("the engine asked for a font that is not in the index")
        if file in self._sent_fonts:
            self.fail("the engine asked for a font twice")
        self._sent_fonts.add(file)
        began = time.monotonic()
        data, error = None, None
        try:
            data = self.fonts.read(file)
        except (OSError, ValueError) as exc:
            error = f"{type(exc).__name__}: {exc}"[:2000]
        self._paused += time.monotonic() - began
        self.send({"type": "font", "id": number, "data": data, "error": error})

    # Calls

    def ready(self) -> LockReport:
        """Wait until the engine has locked itself, and say how well."""
        deadline = self._started + self.start_timeout
        while self.report is None:
            remaining = deadline - time.monotonic()
            # An engine that was started ahead may have said so long ago.
            self.handle(max(0.0, remaining))
            if self.report is None and remaining <= 0:
                self.fail(f"the engine did not start in {self.start_timeout:g} s")
        return self.report

    def flush(self, timeout: float = 1.0) -> None:
        """Write what is queued, so that the engine can go on by itself."""
        deadline = time.monotonic() + timeout
        while self._output and time.monotonic() < deadline:
            self.handle(0.01)

    def begin(self, method: str) -> int:
        """The id for a new call of ``method``, which the caller then sends."""
        self._check_alive()
        if self._call:
            raise RuntimeError("a call is already outstanding")
        # Whatever the engine said since the last call was said out of turn.
        self.handle(0)
        self._next += 1
        self._call = self._next
        self._method = method
        self._cancelled = False
        return self._call

    def wait(
        self,
        *,
        progress: Callable[[ProgressEvent], object] | None = None,
        timeout: float = 300.0,
        cancel_grace: float = 5.0,
    ) -> Any:
        """The value of the outstanding call.

        ``progress`` is told of the engine's progress and may raise
        :class:`~fastenough.utils.progress.ProgressCancelled`, which stops the
        call: the engine gets ``cancel_grace`` seconds to stop and is ended
        otherwise. ``timeout`` is how long the call may take, not counting the
        time this process takes to answer the engine's requests.
        """
        self._paused = 0.0
        deadline = time.monotonic() + timeout
        stop_at = None
        try:
            while True:
                limit = deadline + self._paused if stop_at is None else stop_at
                remaining = limit - time.monotonic()
                if remaining <= 0:
                    if stop_at is not None:
                        self._failure = "the engine did not stop when asked"
                        self._shut()
                        raise ProgressCancelled
                    self.fail(f"the engine did not answer in {timeout:g} s")
                events = self.handle(remaining)
                if self._cancelled and stop_at is None:
                    stop_at = time.monotonic() + cancel_grace
                for event in events:
                    if event["type"] == "result":
                        return self._value(event)
                    if (
                        event["type"] == "progress"
                        and progress is not None
                        and stop_at is None
                    ):
                        try:
                            progress(_progress_event(event))
                        except ProgressCancelled:
                            stop_at = time.monotonic() + cancel_grace
                            if self._call:
                                self._stop()
                            else:
                                self._cancelled = True
        except (EngineError, CallError, ProgressCancelled):
            raise
        except BaseException:
            # An interrupted call leaves the engine in the middle of it.
            self._failure = "a call was interrupted"
            self._shut()
            raise

    def _value(self, message: dict[str, Any]) -> Any:
        if self._cancelled or message["cancelled"]:
            raise ProgressCancelled
        if not message["ok"]:
            raise CallError(message["error"] or "the call failed")
        return message["value"]


def _progress_event(message: dict[str, Any]) -> ProgressEvent:
    error = message["error"]
    return ProgressEvent(
        phase=message["phase"],
        work=message["work"],
        id=message["work_id"],
        parent=message["parent"],
        resource=message["resource"],
        done=message["done"],
        total=message["total"],
        elapsed=message["elapsed"],
        error=None if error is None else Exception(error),
        cached=message["cached"],
    )
