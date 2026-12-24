"""The browser process's event loop, on :mod:`selectors` (ADR 0043).

One loop waits on everything the browser process has: file descriptors (the
terminal, a display socket, engine pipes), timers, callbacks posted by other
threads and signals. It runs no engine work, so the status bar keeps
updating. There is no ``asyncio``.

Callbacks run one at a time on the thread that calls :meth:`EventLoop.run`.
An exception in one is logged on the ``fastenough.ui`` logger and the loop
goes on; ``KeyboardInterrupt`` and ``SystemExit`` pass through.

Each turn of the loop runs the callbacks that were ready when it started,
so a callback that keeps scheduling itself cannot starve file descriptors,
timers or signals. On Windows only sockets can be watched (a limit of
``select``); the wake-up and signal channels are socket pairs for that reason.
"""

from __future__ import annotations

import contextlib
import heapq
import itertools
import logging
import selectors
import signal
import socket
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any, Self

__all__ = ["EventLoop", "Handle", "Timer"]

logger = logging.getLogger("fastenough.ui")


class Handle:
    """A callback waiting to run; :meth:`cancel` keeps it from running."""

    __slots__ = ("args", "callback", "cancelled")

    def __init__(self, callback: Callable[..., object], args: tuple[Any, ...]) -> None:
        self.callback = callback
        self.args = args
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class Timer(Handle):
    """A one-shot or repeating timer, returned by the loop's timer methods."""

    __slots__ = ("_loop", "_queued", "deadline", "interval")

    def __init__(
        self,
        loop: EventLoop,
        deadline: float,
        interval: float | None,
        callback: Callable[..., object],
        args: tuple[Any, ...],
    ) -> None:
        super().__init__(callback, args)
        self._loop = loop
        self._queued = False
        self.deadline = deadline
        self.interval = interval

    def cancel(self) -> None:
        if not self.cancelled:
            self.cancelled = True
            if self._queued:
                self._loop._timer_cancelled()


class EventLoop:
    """Readers, writers, timers, posted callbacks and signals on one thread."""

    def __init__(self) -> None:
        self._selector = selectors.DefaultSelector()
        self._readers: dict[int, Handle] = {}
        self._writers: dict[int, Handle] = {}
        self._ready: deque[Handle] = deque()
        self._timers: list[tuple[float, int, Timer]] = []
        self._sequence = itertools.count()
        self._cancelled_timers = 0
        self._stopping = False
        self._running = False
        self._closed = False
        # Held while writing to or closing the wake-up socket, so a thread
        # that posts late cannot write to a descriptor number used again.
        self._lock = threading.Lock()

        self._wake_read, self._wake_write = _socket_pair()
        self._selector.register(self._wake_read, selectors.EVENT_READ, None)

        self._signal_read: socket.socket | None = None
        self._signal_write: socket.socket | None = None
        self._signal_handlers: dict[int, Handle] = {}
        self._previous_handlers: dict[int, Any] = {}
        self._previous_wakeup_fd = -1

    # File descriptors.

    def add_reader(self, fd: int, callback: Callable[..., object], *args: Any) -> None:
        """Run ``callback(*args)`` whenever ``fd`` is readable."""
        self._watch(self._readers, fd, Handle(callback, args))

    def add_writer(self, fd: int, callback: Callable[..., object], *args: Any) -> None:
        """Run ``callback(*args)`` whenever ``fd`` is writable."""
        self._watch(self._writers, fd, Handle(callback, args))

    def remove_reader(self, fd: int) -> bool:
        return self._unwatch(self._readers, fd)

    def remove_writer(self, fd: int) -> bool:
        return self._unwatch(self._writers, fd)

    def _watch(self, table: dict[int, Handle], fd: int, handle: Handle) -> None:
        old = table.get(fd)
        if old is not None:
            old.cancel()
        table[fd] = handle
        try:
            self._update(fd)
        except (OSError, ValueError, KeyError):
            del table[fd]
            raise

    def _unwatch(self, table: dict[int, Handle], fd: int) -> bool:
        handle = table.pop(fd, None)
        if handle is None:
            return False
        handle.cancel()
        self._update(fd)
        return True

    def _update(self, fd: int) -> None:
        events = 0
        if fd in self._readers:
            events |= selectors.EVENT_READ
        if fd in self._writers:
            events |= selectors.EVENT_WRITE
        try:
            key = self._selector.get_key(fd)
        except KeyError:
            if events:
                self._selector.register(fd, events, fd)
            return
        if not events:
            self._selector.unregister(fd)
        elif key.events != events:
            self._selector.modify(fd, events, fd)

    # Timers and posted callbacks.

    def time(self) -> float:
        """The monotonic clock the timers use, in seconds."""
        return time.monotonic()

    def call_soon(self, callback: Callable[..., object], *args: Any) -> Handle:
        """Run ``callback(*args)`` on the next turn. Loop thread only."""
        handle = Handle(callback, args)
        self._ready.append(handle)
        return handle

    def call_soon_threadsafe(
        self, callback: Callable[..., object], *args: Any
    ) -> Handle:
        """Post ``callback(*args)`` from any thread and wake the loop.

        After :meth:`close` the callback is dropped.
        """
        handle = Handle(callback, args)
        with self._lock:
            if self._closed:
                handle.cancel()
            else:
                # deque.append is atomic; the loop thread only pops.
                self._ready.append(handle)
                self._wake()
        return handle

    def call_later(
        self, delay: float, callback: Callable[..., object], *args: Any
    ) -> Timer:
        """Run ``callback(*args)`` once, ``delay`` seconds from now."""
        timer = Timer(self, self.time() + max(0.0, delay), None, callback, args)
        self._push(timer)
        return timer

    def call_every(
        self, interval: float, callback: Callable[..., object], *args: Any
    ) -> Timer:
        """Run ``callback(*args)`` every ``interval`` seconds until cancelled.

        A loop that falls behind skips the missed runs instead of catching up.
        """
        if not interval > 0:
            raise ValueError("the interval of a repeating timer must be positive")
        timer = Timer(self, self.time() + interval, interval, callback, args)
        self._push(timer)
        return timer

    def _push(self, timer: Timer) -> None:
        timer._queued = True
        heapq.heappush(self._timers, (timer.deadline, next(self._sequence), timer))

    def _timer_cancelled(self) -> None:
        # Cancelled timers stay in the heap until due; rebuild it when they
        # are most of it, so that re-armed timeouts cannot pile up.
        self._cancelled_timers += 1
        if self._cancelled_timers > 64 and (
            self._cancelled_timers * 2 > len(self._timers)
        ):
            self._timers = [item for item in self._timers if not item[2].cancelled]
            heapq.heapify(self._timers)
            self._cancelled_timers = 0

    def _collect_timers(self) -> None:
        now = self.time()
        due = []
        while self._timers and self._timers[0][0] <= now:
            timer = heapq.heappop(self._timers)[2]
            timer._queued = False
            if timer.cancelled:
                self._cancelled_timers = max(0, self._cancelled_timers - 1)
            else:
                due.append(timer)
        # Queued after popping them all, so a short interval cannot loop here.
        for timer in due:
            self._ready.append(timer)

    # Signals.

    def add_signal(
        self, signum: int, callback: Callable[..., object], *args: Any
    ) -> None:
        """Run ``callback(*args)`` on the loop after ``signum`` arrives.

        Uses :func:`signal.set_wakeup_fd`, so it works only on the main thread.
        Signals that arrive together before the loop sees them run the
        callback once.
        """
        if self._signal_read is None:
            self._signal_read, self._signal_write = _socket_pair()
            try:
                self._previous_wakeup_fd = signal.set_wakeup_fd(
                    self._signal_write.fileno(), warn_on_full_buffer=False
                )
            except ValueError:
                self._close_signal_sockets()
                raise
            self._selector.register(self._signal_read, selectors.EVENT_READ, None)
        if signum not in self._previous_handlers:
            self._previous_handlers[signum] = signal.signal(signum, _ignore_signal)
        self._signal_handlers[signum] = Handle(callback, args)

    def remove_signal(self, signum: int) -> bool:
        handle = self._signal_handlers.pop(signum, None)
        if handle is None:
            return False
        handle.cancel()
        previous = self._previous_handlers.pop(signum)
        # None means a handler installed outside Python, which cannot be put back.
        signal.signal(signum, signal.SIG_DFL if previous is None else previous)
        return True

    def _read_signals(self) -> None:
        self.poll_signals()

    def poll_signals(self) -> list[int]:
        """The signals that arrived, for code that runs long without the loop.

        Their callbacks are queued for the next turn, as usual.
        """
        if self._signal_read is None:
            return []
        seen: dict[int, None] = {}
        for data in _drain(self._signal_read):
            seen.update(dict.fromkeys(data))
        for signum in seen:
            handle = self._signal_handlers.get(signum)
            if handle is not None:
                self._ready.append(Handle(handle.callback, handle.args))
        return list(seen)

    def _close_signal_sockets(self) -> None:
        for sock in (self._signal_read, self._signal_write):
            if sock is not None:
                sock.close()
        self._signal_read = self._signal_write = None

    # Running.

    def run(self) -> None:
        """Run callbacks until :meth:`stop`."""
        if self._closed:
            raise RuntimeError("the event loop is closed")
        if self._running:
            raise RuntimeError("the event loop is already running")
        self._running = True
        try:
            while not self._stopping:
                self._turn()
        finally:
            self._running = False
            self._stopping = False

    def stop(self) -> None:
        """Make :meth:`run` return after the current callback. Thread safe.

        Callbacks still queued stay queued for the next :meth:`run`.
        """
        with self._lock:
            self._stopping = True
            if not self._closed:
                self._wake()

    def _turn(self) -> None:
        if self._ready:
            timeout: float | None = 0.0
        else:
            while self._timers and self._timers[0][2].cancelled:
                heapq.heappop(self._timers)
                self._cancelled_timers = max(0, self._cancelled_timers - 1)
            if self._timers:
                timeout = max(0.0, self._timers[0][0] - self.time())
            else:
                timeout = None
        for key, mask in self._selector.select(timeout):
            if key.fileobj is self._wake_read:
                for _ in _drain(self._wake_read):
                    pass
            elif key.fileobj is self._signal_read:
                self._read_signals()
            else:
                for bit, table in (
                    (selectors.EVENT_READ, self._readers),
                    (selectors.EVENT_WRITE, self._writers),
                ):
                    if mask & bit:
                        handle = table.get(key.data)
                        if handle is not None:
                            self._ready.append(handle)
        self._collect_timers()
        for _ in range(len(self._ready)):
            if self._stopping:
                break
            self._run_handle(self._ready.popleft())

    def _run_handle(self, handle: Handle) -> None:
        if handle.cancelled:
            return
        try:
            handle.callback(*handle.args)
        except Exception:
            logger.exception("exception in event loop callback %r", handle.callback)
        if isinstance(handle, Timer) and handle.interval and not handle.cancelled:
            now = self.time()
            handle.deadline += handle.interval
            if handle.deadline <= now:
                handle.deadline = now + handle.interval
            self._push(handle)

    def close(self) -> None:
        """Restore signal handlers and close the loop's own descriptors."""
        if self._running:
            raise RuntimeError("cannot close a running event loop")
        if self._closed:
            return
        for signum in list(self._signal_handlers):
            self.remove_signal(signum)
        if self._signal_read is not None:
            signal.set_wakeup_fd(self._previous_wakeup_fd)
        with self._lock:
            self._closed = True
            self._selector.close()
            self._wake_read.close()
            self._wake_write.close()
            self._close_signal_sockets()
        self._ready.clear()
        self._timers.clear()
        self._readers.clear()
        self._writers.clear()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _wake(self) -> None:
        # A full buffer already holds a wake-up.
        with contextlib.suppress(BlockingIOError, InterruptedError):
            self._wake_write.send(b"\0")


def _socket_pair() -> tuple[socket.socket, socket.socket]:
    read, write = socket.socketpair()
    read.setblocking(False)
    write.setblocking(False)
    return read, write


def _drain(sock: socket.socket):
    while True:
        try:
            data = sock.recv(4096)
        except (BlockingIOError, InterruptedError):
            return
        if not data:
            return
        yield data


def _ignore_signal(signum: int, frame: object) -> None:
    """A Python handler must exist for the wake-up descriptor to be written."""
