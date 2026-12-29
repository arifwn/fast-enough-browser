"""Node's event loop: timers, poll (I/O and worker completions), then immediates,
with the ``process.nextTick`` queue and the microtasks run after each callback;
and what becomes of an uncaught exception or an unhandled rejection.

The timer, I/O and completion queues are kept here and the callbacks are called
from here, so that no host function calls JS that calls back into it (the
nesting rule of ``runtime.py``). JS hands over its functions once
(``lib/internal/process``, ``lib/timers.js``). Worker threads never run JS and
never touch the realm: they compute a Python result and post it to the
completion queue, waking the loop through a non-blocking pipe.

``clock`` (milliseconds) and ``sleep`` (milliseconds) are attributes, so that
a test can run timers on a clock of its own.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import os
import re
import selectors
import threading
import time
import weakref
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["EventLoop", "IoHandle", "JobHandle"]

_log = logging.getLogger("fastenough.js")

#: ``url:line:column`` of the first frame of a stack.
_FRAME = re.compile(r"^ {4}at (?:.*\()?(.+?):(\d+):(\d+)\)?$", re.MULTILINE)


#: What a hook of ``process`` that threw gives.
_THREW = object()

#: Sentinel registered in the selector for the wake-up pipe.
_WAKEUP = object()


class _Timer:
    __slots__ = ("due", "ref", "seq", "value")

    def __init__(self, value: Any, due: float, seq: int, ref: bool) -> None:
        self.value = value
        self.due = due
        self.seq = seq
        self.ref = ref


class IoHandle:
    """An active file descriptor watched by :class:`EventLoop`."""

    __slots__ = ("_callback", "_closed", "_events", "_fd", "_loop", "_ref")

    def __init__(
        self,
        loop: EventLoop,
        fd: int,
        events: int,
        callback: Callable[[int], Any],
        ref: bool,
    ) -> None:
        self._loop = loop
        self._fd = fd
        self._events = events
        self._callback = callback
        self._ref = ref
        self._closed = False

    def ref(self) -> IoHandle:
        if not self._closed:
            self._ref = True
        return self

    def unref(self) -> IoHandle:
        self._ref = False
        return self

    def has_ref(self) -> bool:
        return self._ref

    def update(self, events: int) -> None:
        """Change the watched ``selectors`` event mask."""
        if self._closed:
            raise ValueError("I/O handle is closed")
        self._loop._update_io(self, events)

    def close(self) -> None:
        """Stop watching this descriptor."""
        if self._closed:
            return
        self._closed = True
        self._loop._remove_io(self)


class JobHandle:
    """A pending background job tracked by :class:`EventLoop`."""

    __slots__ = ("_callback", "_completed", "_loop", "_ref")

    def __init__(
        self,
        loop: EventLoop,
        callback: Callable[[Any, BaseException | None], Any],
        ref: bool,
    ) -> None:
        self._loop = loop
        self._callback = callback
        self._ref = ref
        self._completed = False

    def ref(self) -> JobHandle:
        if not self._completed:
            self._ref = True
        return self

    def unref(self) -> JobHandle:
        self._ref = False
        return self

    def has_ref(self) -> bool:
        return self._ref

    def complete(self, result: Any = None, error: BaseException | None = None) -> None:
        """Post ``(result, error)`` to the loop's completion queue and wake it.
        Safe to call from any thread; only the first call has effect.
        """
        self._loop._complete_job(self, result, error)


class _PollIO:
    """Selector and non-blocking wake-up pipe, closed on ``close()`` or GC."""

    def __init__(self) -> None:
        self.selector = selectors.DefaultSelector()
        r_fd, w_fd = os.pipe()
        os.set_blocking(r_fd, False)
        os.set_blocking(w_fd, False)
        self.wake_r = r_fd
        self.wake_w = w_fd
        self.selector.register(r_fd, selectors.EVENT_READ, _WAKEUP)

    def close(self, lock: threading.Lock) -> None:
        with lock:
            r_fd, w_fd = self.wake_r, self.wake_w
            self.wake_r = -1
            self.wake_w = -1
        if r_fd >= 0:
            try:
                self.selector.unregister(r_fd)
            except (KeyError, ValueError, OSError):
                pass
            try:
                os.close(r_fd)
            except OSError:
                pass
        if w_fd >= 0:
            try:
                os.close(w_fd)
            except OSError:
                pass
        try:
            self.selector.close()
        except OSError:
            pass


def _drain_pipe(fd: int) -> None:
    while True:
        try:
            chunk = os.read(fd, 4096)
        except (BlockingIOError, OSError):
            break
        if not chunk:
            break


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
        self._io: dict[int, IoHandle] = {}
        self._jobs: set[JobHandle] = set()
        self._completions: deque[tuple[JobHandle, Any, BaseException | None]] = deque()
        self._lock = threading.Lock()
        self._poll: _PollIO | None = None
        self._poll_finalizer: weakref.finalize | None = None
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
        self._error_and_string = realm.evaluate_script("[Error, String]")
        self._error_to_string = realm.evaluate_script(
            "((apply, text) => value => apply(text, value, []))"
            "(Reflect.apply, Error.prototype.toString)"
        )

    def _is_error(self, value: Any) -> bool:
        try:
            return bool(self.runtime.realm.call(self._is_error_value, None, value))
        except js.ThrownError:  # a proxy, or a getter of the value, threw
            return False

    # Poll I/O and completion queue --------------------------------------

    def _ensure_poll(self) -> _PollIO:
        if self._poll is None:
            poll = _PollIO()
            self._poll = poll
            self._poll_finalizer = weakref.finalize(self, poll.close, self._lock)
        return self._poll

    def add_io(
        self,
        fileobj: int | Any,
        events: int,
        callback: Callable[[int], Any],
        *,
        ref: bool = True,
    ) -> IoHandle:
        """Watch ``fileobj`` for ``events`` (``selectors.EVENT_*``) on the
        poll phase. ``callback(ready_events)`` runs on the loop thread.
        """
        fd = fileobj if isinstance(fileobj, int) else fileobj.fileno()
        if fd in self._io:
            raise ValueError(f"File descriptor {fd} is already registered")
        handle = IoHandle(self, fd, events, callback, ref)
        poll = self._ensure_poll()
        if events:
            poll.selector.register(fd, events, handle)
        self._io[fd] = handle
        return handle

    def _update_io(self, handle: IoHandle, events: int) -> None:
        poll = self._ensure_poll()
        old = handle._events
        handle._events = events
        if old and events:
            poll.selector.modify(handle._fd, events, handle)
        elif old and not events:
            try:
                poll.selector.unregister(handle._fd)
            except (KeyError, ValueError, OSError):
                pass
        elif not old and events:
            poll.selector.register(handle._fd, events, handle)

    def _remove_io(self, handle: IoHandle) -> None:
        self._io.pop(handle._fd, None)
        if self._poll is not None and handle._events:
            try:
                self._poll.selector.unregister(handle._fd)
            except (KeyError, ValueError, OSError):
                pass

    def start_job(
        self,
        callback: Callable[[Any, BaseException | None], Any],
        *,
        ref: bool = True,
    ) -> JobHandle:
        """Register a background job whose completion runs ``callback`` on
        the loop thread.
        """
        self._ensure_poll()
        job = JobHandle(self, callback, ref)
        self._jobs.add(job)
        return job

    def _complete_job(
        self, job: JobHandle, result: Any, error: BaseException | None
    ) -> None:
        with self._lock:
            if job._completed:
                return
            job._completed = True
            self._completions.append((job, result, error))
            poll = self._poll
            if poll is not None and poll.wake_w >= 0:
                try:
                    os.write(poll.wake_w, b"\x00")
                except (BlockingIOError, OSError):
                    pass

    def _has_completions(self) -> bool:
        with self._lock:
            return bool(self._completions)

    def _pop_completions(self) -> list[tuple[JobHandle, Any, BaseException | None]]:
        with self._lock:
            if not self._completions:
                return []
            items = list(self._completions)
            self._completions.clear()
            return items

    def close(self) -> None:
        """Close any registered I/O handles, the selector and wake-up pipe."""
        for handle in list(self._io.values()):
            handle.close()
        if self._poll_finalizer is not None:
            self._poll_finalizer()
            self._poll_finalizer = None
        self._poll = None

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
        return (
            any(self._immediates.values())
            or any(timer.ref for timer in self._timers.values())
            or any(source._ref for source in self._io.values())
            or any(job._ref for job in self._jobs)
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
                if not self._alive():
                    break
                self._wait()
                if not self._alive():
                    break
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

    def _flush_output(self) -> None:
        """Before the loop waits: what the program wrote shows now, as Node
        writes at once (a pipe's buffer would hold it back, or lose it to a
        kill), without a system call for every write.
        """
        for stream in (self.runtime.stdout, self.runtime.stderr):
            try:
                stream.flush()
            except (OSError, ValueError):  # a closed or broken pipe
                pass

    def _wait(self) -> None:
        """Node's poll phase: block in ``select`` for I/O and worker completions."""
        has_completions = self._has_completions()
        if not self._alive() and not has_completions:
            return
        if not self._io and not self._jobs and not has_completions:
            if self._immediates:
                return
            first = self._first_timer()
            if first is not None:
                delay = first.due - self.clock()
                if delay > 0:
                    self._flush_output()
                    self.sleep(delay)
            return

        poll = self._ensure_poll()
        if self._immediates or has_completions or not self._alive():
            timeout: float | None = 0.0
        else:
            first = self._first_timer()
            if first is None:
                timeout = None
            else:
                delay = first.due - self.clock()
                timeout = max(0.0, delay / 1000.0)

        if timeout != 0.0:
            self._flush_output()
        ready = poll.selector.select(timeout)
        wakeup = False
        io_ready: list[tuple[IoHandle, int]] = []
        for key, mask in ready:
            if key.data is _WAKEUP:
                wakeup = True
            else:
                io_ready.append((key.data, mask))

        if wakeup:
            _drain_pipe(poll.wake_r)

        completions = self._pop_completions()

        for handle, mask in io_ready:
            if handle._closed:
                continue
            active = mask & handle._events
            if active:
                self._invoke(handle._callback, active)

        for job, result, error in completions:
            self._jobs.discard(job)
            self._invoke(job._callback, result, error)

    def _run_immediates(self) -> None:
        # Those that the callbacks add run in the next turn.
        for value in list(self._immediates):
            if self._immediates.pop(value, None) is not None:
                self._call(self.run_immediate, value)

    def _invoke(self, fn: Callable[..., Any], *args: Any) -> None:
        try:
            fn(*args)
        except js.ThrownError as error:
            self.uncaught(error.value, error.frames)
        self.drain()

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
                error, string = (self._error_and_string.get(i) for i in (0, 1))
                reason = realm.call(maker, None, reason, error, string)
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
        except js.ThrownError:  # a getter of the value threw: as Node,
            lines = self._fallback_lines(value, frames)  # its toString
        text = "\n".join(lines) + f"\n\nNode.js v{_node_version()}\n"
        self.runtime.stdout.flush()
        stream.write(text.encode("utf-8", "replace").decode("utf-8"))
        stream.flush()

    def _fallback_lines(self, value: Any, frames: Any) -> list[str]:
        """An error whose ``stack`` or ``inspect`` throws: its place, its
        ``Error.prototype.toString`` and the hint, as Node writes them.
        """
        if not self._is_error(value):
            return ["Uncaught exception that cannot be shown"]
        try:
            text = self.runtime.realm.call(self._error_to_string, None, value)
        except js.ThrownError:
            return ["Uncaught exception that cannot be shown"]
        place = self._locate(None, frames) or []
        hint = (
            "(Use `node --trace-uncaught ...` to show where the exception was thrown)"
        )
        return [*place, *([""] if place else []), str(text), hint]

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
            # (A stack Error.prepareStackTrace made another value keeps them.)
            bare = isinstance(stack, str) and "\n    at " not in stack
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
