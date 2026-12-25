"""The engine host: the main program of a sandboxed engine process (ADR 0021).

The browser process starts it with ``python -I`` (see ``_client.py``). It speaks the messages of
:mod:`fastenough.sandbox._messages` on its standard input and output, one page
per process. It prepares the engine, takes the fonts, locks itself, says
``ready``, and then serves calls until ``quit`` or the end of its input.

Under the lock no thread can start, so there is only this one: a fetch is a
message out and a loop reading until the answer comes, and Stop is a message
that the progress callback looks for, without blocking, at each report.
"""

from __future__ import annotations

import logging
import math
import os
import select
import signal
import sys
from collections import deque
from collections.abc import Callable
from typing import Any, NoReturn

from fastenough.sandbox._cells import MAX_CELLS, MAX_ROWS
from fastenough.sandbox._lock import LockReport, lock
from fastenough.sandbox._messages import (
    FROM_ENGINE,
    TO_ENGINE,
    MessageError,
    MessageReader,
    encode,
)
from fastenough.sandbox._prepare import prepare_engine
from fastenough.utils.progress import ProgressCancelled, ProgressEvent
from fastenough.utils.resource import Resource

__all__ = ["main"]

_CHUNK = 65536
_MAX_ERROR = 2000


class _Host:
    def __init__(self, input_fd: int, output_fd: int) -> None:
        self.input = input_fd
        self.output = output_fd
        self.reader = MessageReader(TO_ENGINE)
        self.queue: deque[dict[str, Any]] = deque()
        self.poller = select.poll()
        self.poller.register(input_fd, select.POLLIN)
        self.page: Any = None
        self.call = 0
        self.fetches = 0
        self.fonts: Any = None
        self.font_requests = 0
        self.font_files: dict[int, bytes | OSError] = {}

    # The pipes

    def send(self, message: dict[str, Any]) -> None:
        self._write(encode(FROM_ENGINE, message))

    def _write(self, data: bytes) -> None:
        with memoryview(data) as view:
            sent = 0
            while sent < len(view):
                try:
                    sent += os.write(self.output, view[sent:])
                except BrokenPipeError:
                    sys.exit(0)

    def _read(self) -> None:
        data = os.read(self.input, _CHUNK)
        if not data:
            sys.exit(0)
        self.queue.extend(self.reader.feed(data))

    def receive(self) -> dict[str, Any]:
        while not self.queue:
            self._read()
        message = self.queue.popleft()
        if message["type"] == "quit":
            sys.exit(0)
        return message

    def check_cancel(self) -> None:
        """Raise if the browser process has asked to stop this call."""
        while self.poller.poll(0):
            self._read()
        for message in self.queue:
            if message["type"] == "quit":
                sys.exit(0)
            if message["type"] == "cancel" and message["id"] == self.call:
                self.queue.remove(message)
                raise ProgressCancelled

    def _answer(self, kind: str, number: int) -> dict[str, Any]:
        """Wait for the ``kind`` of answer that has ``number``."""
        while True:
            message = self.receive()
            if message["type"] == "cancel" and message["id"] == self.call:
                raise ProgressCancelled
            if message["type"] == kind and message["id"] == number:
                return message
            if message["type"] not in ("cancel", "response", "font"):
                raise MessageError(f"a {message['type']} while waiting for a {kind}")

    # What the page asks for

    def use_fonts(self, index: dict[str, Any]) -> None:
        """System fonts from the browser process's index (ADR 0043)."""
        from fastenough.renderer.fonts.source import SystemFontSource

        self.fonts = SystemFontSource._from_index(index, self.read_font)

    def read_font(self, number: int) -> bytes:
        """The bytes of a font file, asked for once."""
        found = self.font_files.get(number)
        if found is None:
            self.font_requests += 1
            request = self.font_requests
            self.send({"type": "font", "id": request, "file": number})
            answer = self._answer("font", request)
            data = answer["data"]
            if data is None:
                found = OSError(answer["error"] or "no font")
            else:
                found = data
            self.font_files[number] = found
        if isinstance(found, OSError):
            raise found
        return found

    def progress(self, event: ProgressEvent) -> None:
        error = None if event.error is None else str(event.error)[:_MAX_ERROR]
        self.send(
            {
                "type": "progress",
                "phase": event.phase,
                "work": event.work[:100],
                "work_id": event.id,
                "parent": event.parent,
                "resource": None if event.resource is None else event.resource[:4096],
                "done": event.done,
                "total": event.total,
                "elapsed": max(0.0, event.elapsed),
                "error": error,
                "cached": event.cached,
            }
        )
        self.check_cancel()

    def load(self, url: str) -> Any:
        """The page's loader: ask the browser process."""
        self.fetches += 1
        number = self.fetches
        self.send({"type": "fetch", "id": number, "url": url})
        answer = self._answer("response", number)
        kind, data = answer["kind"], answer["data"]
        if kind == "error":
            raise _failure(answer["error"])
        if kind == "none":
            return None
        assert data is not None
        if kind == "bytes":
            return data
        if kind == "tuple":
            return (data, answer["content_type"])
        if kind == "str":
            return data.decode("utf-8", "surrogatepass")
        if kind == "resource_text":
            text = data.decode("utf-8", "surrogatepass")
            return Resource(text, answer["content_type"])
        return Resource(data, answer["content_type"])

    # Calls

    def serve(self) -> None:
        while True:
            message = self.receive()
            kind = message["type"]
            if kind == "open":
                self.run(message["id"], "open", lambda m=message: self.open(m))
            elif kind == "call":
                self.run(
                    message["id"], message["method"], lambda m=message: self.invoke(m)
                )
            elif kind not in ("cancel", "response", "font"):
                raise MessageError(f"unexpected {kind}")

    def open(self, message: dict[str, Any]) -> None:
        from fastenough.driver.page import PageSession

        if self.page is not None:
            raise MessageError("one page per engine process")
        chunks = []
        while True:
            part = self.receive()
            if part["type"] == "body_end":
                break
            if part["type"] == "cancel" and part["id"] == self.call:
                raise ProgressCancelled
            if part["type"] != "body":
                raise MessageError(f"a {part['type']} in the document")
            chunks.append(part["data"])
        self.page = PageSession(
            message["url"],
            message["status"],
            message["headers"],
            chunks,
            loader=self.load,
            width=message["width"],
            height=message["height"],
            fonts=self.fonts,
            progress=self.progress,
        )

    def invoke(self, message: dict[str, Any]) -> Any:
        if self.page is None:
            raise MessageError("no page is open")
        method = message["method"]
        value = getattr(self.page, method)(**message["args"])
        if method == "refresh" and value is not None:
            # A page can write a delay of hundreds of digits.
            delay = value["delay"]
            value["delay"] = min(delay, 1e12) if math.isfinite(delay) else 1e12
        elif method == "frame_cells":
            _cut(value)
        return value

    def run(self, number: int, method: str, work: Callable[[], Any]) -> None:
        """Do one call and always answer it."""
        self.call = number
        answer: dict[str, Any] = {
            "type": "result",
            "id": number,
            "method": method,
            "ok": False,
            "value": None,
            "error": None,
            "cancelled": False,
            "memory": False,
        }
        try:
            answer["value"] = work()
            answer["ok"] = True
        except ProgressCancelled:
            answer["cancelled"] = True
        except MessageError:
            raise
        except MemoryError:
            # What is left is not to be trusted with more work.
            self.page = None
            answer["memory"] = True
            answer["error"] = "MemoryError"
            self.send(answer)
            sys.exit(1)
        except Exception as error:  # noqa: BLE001 - a page must not end the engine
            answer["error"] = f"{type(error).__name__}: {error}"[:_MAX_ERROR]
        try:
            data = encode(FROM_ENGINE, answer)
        except MessageError as error:
            answer.update(ok=False, value=None, error=f"result: {error}"[:_MAX_ERROR])
            data = encode(FROM_ENGINE, answer)
        self._write(data)


def _cut(frame: dict[str, Any]) -> None:
    """Cut a frame that has more cells than a message may hold."""
    cells = 0
    for index, row in enumerate(frame["rows"]):
        cells += len(row)
        if cells > MAX_CELLS or index >= MAX_ROWS:
            del frame["rows"][index:]
            frame["truncated"] = True
            return


def _failure(text: str | None) -> OSError:
    """The loader's exception, under its own name, so that it reads the same."""
    name, separator, message = (text or "the fetch failed").partition(": ")
    if not separator or not name.isidentifier() or len(name) > 100:
        return OSError(text or "the fetch failed")
    return type(name, (OSError,), {})(message)


def _report(report: LockReport) -> dict[str, Any]:
    return {
        "platform": report.platform,
        "sufficient": report.sufficient,
        "no_new_privs": report.no_new_privs,
        "landlock_abi": report.landlock_abi,
        "landlock_handled": list(report.landlock_handled),
        "landlock_missing": list(report.landlock_missing),
        "seccomp": report.seccomp,
        "seccomp_arch": report.seccomp_arch,
        "limits": [[name, soft, hard] for name, (soft, hard) in report.limits.items()],
        "not_applied": [[k, v[:1000]] for k, v in report.not_applied.items()],
    }


def main() -> NoReturn:
    # Ctrl+C reaches the whole process group; the browser process decides.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    host = _Host(0, 1)
    # Nothing but messages may be written to the pipe.
    sys.stdout = sys.stderr
    # The logger's name goes first, so that the browser process can tell the
    # page's ordinary failures (an image that did not load) from the rest.
    logging.basicConfig(level=logging.WARNING, format="%(name)s\x1f%(message)s")
    try:
        message = host.receive()
        if message["type"] != "init":
            raise MessageError("the first message is init")
        prepare_engine()
        if message["fonts"] is not None:
            host.use_fonts(message["fonts"])
        report = lock(keep_fds=(0, 1, 2), memory_limit=message["memory_limit"])
        host.send({"type": "ready", "report": _report(report)})
        host.serve()
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as error:  # noqa: BLE001 - say why before ending
        try:
            host.send({"type": "error", "text": f"{type(error).__name__}: {error}"})
        except Exception:  # noqa: BLE001, S110 - the pipe may be gone
            pass
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
