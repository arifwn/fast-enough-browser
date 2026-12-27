"""The page factory that runs each page in a locked engine process."""

from __future__ import annotations

import threading
import weakref
from collections.abc import Callable, Iterable, Sequence
from typing import Any
from urllib.parse import urldefrag

from fastenough.utils.progress import ProgressCancelled, ProgressEvent

from ._api import METHODS, Method
from ._client import DEFAULT_MEMORY_LIMIT, EngineError, EngineProcess
from ._lock import LockReport

__all__ = ["SandboxPage", "SandboxPages"]

_BODY_CHUNK = 1024 * 1024


class SandboxPage:
    """A page in an engine process of its own.

    It has the methods of :class:`~fastenough.driver.page.PageSession`, with the
    same plain data in and out, and :meth:`close`, which ends the process. Each
    call waits for its result, answering the engine's fetches meanwhile. It
    raises :class:`~fastenough.sandbox.EngineError` when the engine is gone and
    :class:`~fastenough.sandbox.CallError` when only the call failed.

    The URL that the browser process opened is kept here: an engine that was
    taken over cannot say that it shows another page, or name another referrer.
    """

    def __init__(self, engine: EngineProcess, url: str, **wait: Any) -> None:
        self._engine = engine
        self._url = urldefrag(url).url
        self._wait = wait

    def close(self) -> None:
        self._engine.close()

    def _call(self, name: str, arguments: dict[str, Any]) -> Any:
        engine = self._engine
        number = engine.begin(name)
        try:
            engine.send(
                {"type": "call", "id": number, "method": name, "args": arguments}
            )
        except ValueError:
            engine._call = 0  # nothing was sent
            raise
        value = engine.wait(**self._wait)
        return self._pin(name, arguments, value)

    def _pin(self, name: str, arguments: dict[str, Any], value: Any) -> Any:
        if name == "go_to":
            self._url = urldefrag(arguments["url"]).url
        elif name == "info":
            if urldefrag(value["url"]).url != self._url:
                self._engine.fail("the engine said it shows another page")
        elif name == "context_at":
            url = value["url"]
            if url is not None and urldefrag(url).url != self._url:
                self._engine.fail("the engine said it shows another page")
            if value["reaction"]["navigate"] is not None:
                self._engine.fail("the engine navigated from a context menu")
        elif name == "refresh":
            if value is not None:
                value["request"]["referrer"] = self._url
        elif isinstance(value, dict) and value.get("navigate") is not None:
            value["navigate"]["referrer"] = self._url
        return value


def _method(name: str, method: Method) -> Callable[..., Any]:
    def call(self: SandboxPage, *args: Any, **kwargs: Any) -> Any:
        return self._call(name, method.bind(args, kwargs))

    call.__name__ = name
    call.__qualname__ = f"SandboxPage.{name}"
    call.__doc__ = f"``PageSession.{name}`` in the engine process."
    return call


for _name, _spec in METHODS.items():
    setattr(SandboxPage, _name, _method(_name, _spec))


class SandboxPages:
    """Make :class:`SandboxPage` objects, the sandboxed ``InProcessPages``.

    ``color_scheme`` (``"light"`` or ``"dark"``) is the user's preference for
    the pages made from now on; the attribute may be changed.
    ``fonts`` turns on system fonts: ``True`` for the system's directories, or
    the directories to index. The index is built once, in this process.
    ``progress`` hears of the engine's work during every call and may raise
    :class:`~fastenough.utils.progress.ProgressCancelled` to stop it. Call
    :meth:`close` when done. A page is refused when the engine's lock is not
    sufficient.
    """

    def __init__(
        self,
        *,
        width: float = 1024.0,
        height: float = 720.0,
        fonts: bool | Iterable[Any] = False,
        progress: Callable[[ProgressEvent], object] | None = None,
        call_timeout: float = 300.0,
        start_timeout: float = 30.0,
        cancel_grace: float = 5.0,
        memory_limit: int | None = DEFAULT_MEMORY_LIMIT,
        color_scheme: str = "light",
        _command: Sequence[str] | None = None,
    ) -> None:
        if color_scheme not in ("light", "dark"):
            raise ValueError(
                f'color_scheme must be "light" or "dark", got {color_scheme!r}'
            )
        self.color_scheme = color_scheme
        self._size = (float(width), float(height))
        if fonts:
            from fastenough.utils.fontfiles import FontIndex

            directories = None if fonts is True else fonts
            self._fonts = FontIndex(directories, progress=progress)
        else:
            self._fonts = None
        self._wait = {
            "progress": progress,
            "timeout": call_timeout,
            "cancel_grace": cancel_grace,
        }
        self._start = {
            "fonts": self._fonts,
            "memory_limit": memory_limit,
            "start_timeout": start_timeout,
            "command": _command,
        }
        # Navigators on several threads may share one factory: this guards the
        # spare engine and the set of engines.
        self._lock = threading.RLock()
        self._spare: EngineProcess | None = None
        self._engines: weakref.WeakSet[EngineProcess] = weakref.WeakSet()

    def _spawn(self) -> EngineProcess:
        engine = EngineProcess(**self._start)
        with self._lock:
            self._engines.add(engine)
        return engine

    def report(self) -> LockReport:
        """How well an engine locks itself here.

        Starts one, which the next page then uses.
        """
        with self._lock:
            if self._spare is None or not self._spare.alive:
                self._spare = self._spawn()
            return self._spare.ready()

    def prepare(self) -> None:
        """Start the engine of the next page now, without waiting for it."""
        with self._lock:
            if self._spare is None or not self._spare.alive:
                self._spare = self._spawn()
                self._spare.flush()

    def __call__(
        self,
        url: str,
        status: int,
        headers: Sequence[tuple[str, str]],
        body: Iterable[bytes],
        loader: Callable[[str], Any],
    ) -> SandboxPage:
        with self._lock:
            engine, self._spare = self._spare, None
        if engine is None or not engine.alive:
            engine = self._spawn()
        try:
            report = engine.ready()
            if not report.sufficient:
                raise EngineError(
                    "the sandbox is not sufficient here: "
                    + "; ".join(f"{k}: {v}" for k, v in report.not_applied.items())
                )
            engine.loader = loader
            number = engine.begin("open")
            engine.send(
                {
                    "type": "open",
                    "id": number,
                    "url": url,
                    "status": status,
                    "headers": [[str(k), str(v)] for k, v in headers],
                    "width": self._size[0],
                    "height": self._size[1],
                    "color_scheme": self.color_scheme,
                }
            )
            chunks = (body,) if isinstance(body, (bytes, bytearray)) else body
            for chunk in chunks:
                for start in range(0, len(chunk), _BODY_CHUNK):
                    piece = bytes(chunk[start : start + _BODY_CHUNK])
                    engine.send({"type": "body", "data": piece})
            engine.send({"type": "body_end"})
            engine.wait(**self._wait)
        except (Exception, ProgressCancelled, KeyboardInterrupt):
            engine.close()
            raise
        return SandboxPage(engine, url, **self._wait)

    def close(self) -> None:
        """End every engine process this made."""
        with self._lock:
            self._spare = None
            engines = list(self._engines)
        for engine in engines:
            engine.close()
