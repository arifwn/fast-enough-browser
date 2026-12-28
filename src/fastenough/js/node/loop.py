"""Node's event loop, without an I/O phase yet: timers, then immediates, with
the ``process.nextTick`` queue and the microtasks run after each callback; and
what becomes of an uncaught exception or an unhandled rejection.

The timer queue is kept here and the callbacks are called from here, so that
no host function calls JS that calls back into it (the nesting rule of
``runtime.py``). JS hands over its functions once (``lib/internal/process``,
``lib/timers.js``).

``clock`` (milliseconds) and ``sleep`` (milliseconds) are attributes, so that
a test can run timers on a clock of its own.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["EventLoop"]

_log = logging.getLogger("fastenough.js")

#: ``url:line:column`` of the first frame of a stack.
_FRAME = re.compile(r"^ {4}at (?:.*\()?(.+?):(\d+):(\d+)\)?$", re.MULTILINE)


#: What a hook of ``process`` that threw gives.
_THREW = object()


class _Timer:
    __slots__ = ("due", "ref", "seq", "value")

    def __init__(self, value: Any, due: float, seq: int, ref: bool) -> None:
        self.value = value
        self.due = due
        self.seq = seq
        self.ref = ref


class EventLoop:
    """The loop of one :class:`~fastenough.js.node.runtime.Runtime`."""

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.clock = lambda: time.monotonic() * 1000
        self.sleep = lambda milliseconds: time.sleep(milliseconds / 1000)
        #: The source of code that is not a file (``-e``), for error reports.
        self.sources: dict[str, str] = {}
        #: ``process``'s functions for the loop, once it is loaded.
        self.process: js.Object | None = None
        self.run_timer: js.Object | None = None
        self.run_immediate: js.Object | None = None
        self._timers: dict[Any, _Timer] = {}
        self._heap: list[tuple[float, int, _Timer]] = []
        self._immediates: dict[Any, bool] = {}
        self._sequence = itertools.count()
        self._exit_code = 0
        #: Asked when nothing is left to do, before ``exit``; a status that is
        #: not ``None`` is the exit status (js-node-esm: an entry module still
        #: waiting).
        self.at_end: Callable[[], int | None] | None = None
        realm = runtime.realm
        # Taken before the program runs, so that it cannot replace them.
        self._is_error_value = realm.evaluate_script(
            "((E, apply, tag) => value => value instanceof E ||"
            " apply(tag, value, []) === '[object Error]')"
            "(Error, Reflect.apply, Object.prototype.toString)"
        )

    def _is_error(self, value: Any) -> bool:
        try:
            return bool(self.runtime.realm.call(self._is_error_value, None, value))
        except js.ThrownError:  # a proxy, or a getter of the value, threw
            return False

    # Timers and immediates ----------------------------------------------

    def arm(self, value: Any, delay: float, ref: bool) -> None:
        """Run timer ``value`` in ``delay`` milliseconds."""
        timer = _Timer(value, self.clock() + delay, next(self._sequence), ref)
        self._timers[value] = timer
        heapq.heappush(self._heap, (timer.due, timer.seq, timer))

    def disarm(self, value: Any) -> None:
        self._timers.pop(value, None)

    def set_ref(self, value: Any, ref: bool) -> None:
        timer = self._timers.get(value)
        if timer is not None:
            timer.ref = ref
        elif value in self._immediates:
            self._immediates[value] = ref

    def add_immediate(self, value: Any, ref: bool) -> None:
        self._immediates[value] = ref

    def remove_immediate(self, value: Any) -> None:
        self._immediates.pop(value, None)

    def _alive(self) -> bool:
        return any(self._immediates.values()) or any(
            timer.ref for timer in self._timers.values()
        )

    def _first_timer(self) -> _Timer | None:
        heap = self._heap
        while heap:
            timer = heap[0][2]
            if self._timers.get(timer.value) is timer:
                return timer
            heapq.heappop(heap)
        return None

    # The loop -----------------------------------------------------------

    def run(self) -> int:
        """Run until nothing referenced is left; the exit status.
        ``process.exit`` and a fatal exception raise ``ProcessExit``.
        """
        self.drain()
        while True:
            while self._alive():
                self._run_timers()
                self._wait()
                self._run_immediates()
            if self.process is None:
                return self._end() or 0
            self._call_hook("beforeExit")
            self.drain()
            if not self._alive():
                break
        self._end()
        code = self._call_hook("exit")
        if code is _THREW:  # an ``uncaughtException`` listener took it
            code = self._call_hook("exit")
        # As Node: microtasks run after ``exit``, ``nextTick``s do not.
        self.runtime.agent.perform_microtask_checkpoint()
        return int(code) if isinstance(code, float) else 0

    def _end(self) -> int | None:
        return self.at_end() if self.at_end is not None else None

    def _run_timers(self) -> None:
        now = self.clock()
        first = self._first_timer()
        due = []
        while first is not None and first.due <= now:
            heapq.heappop(self._heap)
            due.append(first)
            first = self._first_timer()
        for timer in due:
            # A callback before this one may have cleared or restarted it.
            if self._timers.get(timer.value) is timer:
                del self._timers[timer.value]
                self._call(self.run_timer, timer.value)

    def _wait(self) -> None:
        """Node's poll phase, with nothing to poll: sleep to the next timer."""
        if self._immediates or not self._alive():
            return
        first = self._first_timer()
        if first is not None:
            delay = first.due - self.clock()
            if delay > 0:
                self.sleep(delay)

    def _run_immediates(self) -> None:
        # Those that the callbacks add run in the next turn.
        for value in list(self._immediates):
            if self._immediates.pop(value, None) is not None:
                self._call(self.run_immediate, value)

    def _call(self, function: Any, *args: Any) -> None:
        try:
            self.runtime.realm.call(function, None, *args)
        except js.ThrownError as error:
            self.uncaught(error.value, error.frames)
        self.drain()

    def drain(self) -> None:
        """What runs after each callback: ``nextTick``s, then microtasks,
        until there are neither, then the rejections nothing handles.
        """
        agent = self.runtime.agent
        realm = self.runtime.realm
        while True:
            if self.process is not None:
                try:
                    realm.call(self.process.get("runTicks"), None)
                except js.ThrownError as error:
                    self.uncaught(error.value, error.frames)
                    continue
            agent.perform_microtask_checkpoint()
            if self.process is not None and realm.call(
                self.process.get("hasTicks"), None
            ):
                continue
            if not self.runtime.unhandled:
                return
            self._rejections()

    def _rejections(self) -> None:
        unhandled = self.runtime.unhandled
        realm = self.runtime.realm
        while unhandled:
            promise = next(iter(unhandled))
            del unhandled[promise]
            reason = realm.promise_result(promise)
            if self.process is not None and self._call_hook(
                "unhandledRejection", reason, promise
            ):  # a listener took it, or threw and that was dealt with
                continue
            if not self._is_error(reason):
                maker = self.runtime.require_builtin("internal/process/rejection")
                reason = realm.call(maker, None, reason)
            self.uncaught(reason, (), origin="unhandledRejection")

    def _call_hook(self, name: str, *args: Any) -> Any:
        assert self.process is not None
        try:
            return self.runtime.realm.call(self.process.get(name), None, *args)
        except js.ThrownError as error:
            self.uncaught(error.value, error.frames)
            return _THREW

    # Uncaught exceptions ------------------------------------------------

    def report_error(self, error: BaseException) -> None:
        """The agent's error reporter: a throw that reached the host."""
        if isinstance(error, js.ThrownError):
            self.uncaught(error.value, error.frames)
        else:
            _log.error("uncaught exception in a host function", exc_info=error)

    def uncaught(
        self, value: Any, frames: Any = (), *, origin: str = "uncaughtException"
    ) -> None:
        """Give ``value`` to the ``uncaughtException`` listeners; with none,
        report it and end the program (``ProcessExit``).
        """
        from .runtime import ProcessExit

        realm = self.runtime.realm
        if self.process is not None:
            try:
                if realm.call(
                    self.process.get("uncaughtException"), None, value, origin
                ):
                    return
                code = realm.call(self.process.get("fatal"), None)
            except js.ThrownError as error:
                self._report(error.value, error.frames)
                raise ProcessExit(7) from None
        else:
            code = 1.0
        self._report(value, frames)
        raise ProcessExit(int(code))

    def _report(self, value: Any, frames: Any) -> None:
        """What Node writes to standard error for an uncaught exception."""
        stream = self.runtime.stderr
        try:
            lines = self._report_lines(value, frames)
        except js.ThrownError:  # a getter of the value threw
            lines = ["Uncaught exception that cannot be shown"]
        text = "\n".join(lines) + f"\n\nNode.js v{_node_version()}\n"
        self.runtime.stdout.flush()
        stream.write(text.encode("utf-8", "replace").decode("utf-8"))
        stream.flush()

    def _report_lines(self, value: Any, frames: Any) -> list[str]:
        runtime = self.runtime
        realm = runtime.realm
        is_error = self._is_error(value)
        lines = []
        # A file that did not parse is named, however the error got here
        # (js-node-esm: a rejected ``import()`` has no frames of its own).
        frames = runtime.syntax_frames(value) or frames
        place = self._locate(value if is_error else None, frames)
        if place is not None:
            if not is_error:
                lines.append("")
            lines += place
            if is_error:
                lines.append("")
        if isinstance(value, str):
            text = value
        else:
            inspect = runtime.require_builtin("internal/util/inspect")
            text = realm.call(inspect.get("inspect"), None, value)
        if is_error:
            stack = value.get("stack")
            # Node's own frames are always there; without any, no brackets.
            bare = not isinstance(stack, str) or "\n    at " not in stack
            if bare and text.startswith("[") and "]" in text:
                head, _, tail = text[1:].rpartition("]")
                text = head + tail
        lines.append(text)
        if not is_error and not isinstance(value, js.Object):
            lines.append(
                "(Use `node --trace-uncaught ...` to show where the exception was "
                "thrown)"
            )
        return lines

    def _locate(self, error: Any, frames: Any) -> list[str] | None:
        """The file, line and caret of where it was thrown."""
        thrown = None
        if frames:
            frame = frames[0]
            thrown = (frame.url, frame.line, frame.column)
        # A syntax error's frames are its place in the file (runtime.py
        # keeps them for errors of the loader's compile).
        if error is not None and error not in self.runtime._syntax_frames:
            line = self._source_line(thrown)
            # A ``throw`` statement says where; otherwise where the error was
            # made (a built-in's error, a rejection).
            if line is None or not line[thrown[2] - 1 :].startswith("throw"):
                stack = error.get("stack")
                found = _FRAME.search(stack) if isinstance(stack, str) else None
                if found:
                    thrown = (found[1], int(found[2]), int(found[3]))
        line = self._source_line(thrown)
        if line is None:
            return None
        url, number, column = thrown
        return [f"{url}:{number}", line, " " * (column - 1) + "^"]

    def _source_line(self, place: tuple[Any, Any, Any] | None) -> str | None:
        if place is None or not all(place):
            return None
        url, number, _ = place
        source = self.sources.get(url)
        if source is None:
            if url.startswith(("node:", "[")):
                return None
            try:
                with open(url, encoding="utf-8") as file:
                    source = file.read()
            except (OSError, UnicodeError, ValueError):
                return None
        lines = re.split("\r\n|[\n\r\u2028\u2029]", source, maxsplit=number)
        return lines[number - 1] if number <= len(lines) else None


def _node_version() -> str:
    from .runtime import NODE_VERSION

    return NODE_VERSION
