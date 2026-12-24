"""Progress reports and cancellation for the engine's slow work (ADR 0020).

The public names are :class:`ProgressEvent`, :class:`ProgressCancelled` and
:class:`ProgressLog`. An entry point with a ``progress=`` argument calls it
with a :class:`ProgressEvent` when a piece of work starts, now and then while
it runs, and when it ends. The callback stops the work by raising
:class:`ProgressCancelled`.

The rest is private and shared by the engine modules, so that the rules live
in one place: :class:`_Reporter` belongs to one call (or to one ``Page``) and
keeps the open work, :class:`_Work` is one piece of it, and :class:`_Guard`
stands between a decoder and whoever listens to it.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass
from itertools import count
from types import TracebackType
from typing import Self

__all__ = ["ProgressCancelled", "ProgressEvent", "ProgressLog"]

# Tests replace these three, so that they need neither sleep nor big pages.
_clock: Callable[[], float] = time.perf_counter
# Seconds between two ``step`` events of one piece of work.
_INTERVAL = 0.1
# The most units a loop counts between two looks at the clock.
_STRIDE_LIMIT = sys.maxsize

_ids = count(1)
_ids_lock = threading.Lock()
# The ``fetch`` work the caller of a loader is inside, for ``net`` to add to.
_fetching: ContextVar[_Work | None] = ContextVar("fetching", default=None)


def _stride(units: int) -> int:
    """How many units a loop that asks for ``units`` counts between reports."""
    return min(_STRIDE_LIMIT, units)


class ProgressCancelled(BaseException):
    """Raised by a progress callback to stop the work that is running.

    It derives from ``BaseException``, so that the handlers which turn a
    failed load or a broken image into data cannot swallow it.
    """


@dataclass(frozen=True, slots=True)
class ProgressEvent:
    """One report about one piece of work.

    ``phase`` is ``"start"``, ``"step"`` or ``"end"``, and ``work`` says what
    is done (``"fetch"``, ``"parse-document"``, ``"parse-stylesheet"``,
    ``"decode-image"``, ``"style"``, ``"layout"``, ``"paint"``; more may be
    added). ``id`` is the same for all events of one piece of work and
    ``parent`` is the ``id`` of the work it is nested in. ``done`` is set in
    ``step`` events, ``total`` when it is known, ``elapsed`` is the seconds
    since the start and ``error``, in ``end`` events, says why it failed.
    ``cached`` says that a ``fetch`` was answered from the HTTP cache.
    """

    phase: str
    work: str
    id: int
    parent: int | None
    resource: str | None
    done: int | None = None
    total: int | None = None
    elapsed: float = 0.0
    error: Exception | None = None
    cached: bool = False


class _Work:
    """One piece of work: from its ``start`` event to its ``end``.

    As a context manager it ends the work: with the exception that leaves
    the block, if there is one. Work nested in it that is still open ends
    first. Any other exception than an ``Exception`` ends nothing.
    """

    __slots__ = (
        "_count",
        "_elapsed",
        "_every",
        "_last",
        "_left",
        "_reporter",
        "_started",
        "_token",
        "cached",
        "id",
        "is_open",
        "name",
        "parent",
        "resource",
        "seen",
        "total",
    )

    def __init__(
        self,
        reporter: _Reporter,
        name: str,
        resource: str | None,
        total: int | None,
        parent: int | None,
    ) -> None:
        self._reporter = reporter
        self.name = name
        self.resource = resource
        self.total = total
        self.parent = parent
        self.cached = False
        with _ids_lock:
            self.id = next(_ids)
        self.is_open = True
        self._count = 0
        self._every = self._left = _stride(64)
        self._started = self._last = _clock()
        self._elapsed = 0.0
        #: ``id``s of what has been counted, for work that visits things twice.
        self.seen: set[int] = set()
        self._token: Token[_Work | None] | None = None

    def _event(self, phase: str, done: int | None, error: Exception | None = None):
        # A clock that a test replaces may stand still or be odd.
        self._elapsed = max(self._elapsed, _clock() - self._started)
        return ProgressEvent(
            phase,
            self.name,
            self.id,
            self.parent,
            self.resource,
            done,
            self.total,
            0.0 if phase == "start" else self._elapsed,
            error,
            self.cached,
        )

    def every(self, units: int) -> None:
        """Look at the clock every ``units`` calls of :meth:`advance` or :meth:`tick`."""
        self._every = self._left = _stride(units)

    def step(self, done: int | None = None, total: int | None = None) -> None:
        """Report ``done`` units, or "still working" without it.

        A ``step`` event is sent at most every ``_INTERVAL`` seconds. ``done``
        never goes down nor past ``total``, and the first ``total`` stays.
        """
        if not self.is_open:
            return
        if total is not None and self.total is None:
            self.total = max(total, self._count)
        if done is not None and done > self._count:
            self._count = done
        if self.total is not None and self._count > self.total:
            self._count = self.total
        now = _clock()
        if now - self._last < _INTERVAL:
            return
        self._last = now
        self._reporter._send(self._event("step", self._count))

    def flush(self) -> None:
        """Send a ``step`` now, for a final count that must not be lost."""
        if self.is_open:
            self._last = _clock()
            self._reporter._send(self._event("step", self._count))

    def advance(self, units: int = 1) -> None:
        """Count ``units`` more, and report when it is time to look."""
        self._count += units
        self._left -= units
        if self._left <= 0:
            self._left = self._every
            self.step()

    def tick(self) -> None:
        """Say "still working" from inside one unit."""
        self._left -= 1
        if self._left <= 0:
            self._left = self._every
            self.step()

    def visit(self, key: int) -> None:
        """Count ``key`` the first time it is seen, and tick after that."""
        # Written out, because layout and paint call it for every box.
        seen = self.seen
        seen.add(key)
        self._count = len(seen)
        self._left -= 1
        if self._left <= 0:
            self._left = self._every
            self.step()

    def end(self, error: Exception | None = None) -> None:
        """End this work, after any work nested in it that is still open."""
        if not self.is_open:
            return
        stack = self._reporter._open
        while self.is_open and stack:
            work = stack.pop()
            work.is_open = False
            self._reporter._send(work._event("end", None, error))

    def __enter__(self) -> Self:
        if self.name == "fetch":
            self._token = _fetching.set(self)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._token is not None:
            _fetching.reset(self._token)
            self._token = None
        if exc is None or isinstance(exc, Exception):
            self.end(exc)
        else:
            self._reporter._abort(exc)


class _Reporter:
    """The open work of one call, or of one ``Page``, and its callback."""

    __slots__ = ("_callback", "_open", "failure")

    def __init__(self, callback: Callable[[ProgressEvent], object]) -> None:
        self._callback = callback
        self._open: list[_Work] = []
        #: The exception that last silenced this reporter.
        self.failure: BaseException | None = None

    def start(
        self, name: str, resource: str | None = None, total: int | None = None
    ) -> _Work:
        """Send ``start`` for new work, nested in the innermost open one."""
        if not self._open:
            self.failure = None
        parent = self._open[-1].id if self._open else None
        work = _Work(self, name, resource, total, parent)
        self._open.append(work)
        self._send(work._event("start", None))
        return work

    def check(self, error: BaseException) -> None:
        """Raise ``error`` again if it came from the callback.

        Handlers that turn an exception into data call this first.
        """
        if error is self.failure:
            raise error

    def _send(self, event: ProgressEvent) -> None:
        try:
            self._callback(event)
        except BaseException as error:
            self._abort(error)
            raise

    def _abort(self, error: BaseException) -> None:
        """Forget the open work without ``end`` events: nothing more is sent."""
        self.failure = error
        for work in self._open:
            work.is_open = False
        self._open.clear()


def _current_fetch(resource: str) -> _Work | None:
    """The open ``fetch`` work for ``resource`` that the caller is inside."""
    work = _fetching.get()
    if work is None or not work.is_open or work.resource != resource:
        return None
    return work


def _reporter(callback: Callable[[ProgressEvent], object] | None) -> _Reporter | None:
    return None if callback is None else _Reporter(callback)


class _Guard:
    """The ``progress(done, total)`` function a decoder is given.

    The decoder is not trusted: what it reports is checked, calls after it
    returned are ignored, and an exception from ``function`` is kept, so that
    :meth:`close` can raise it again even if the decoder swallowed it.
    """

    __slots__ = ("_closed", "_failure", "_function", "raised")

    def __init__(self, function: Callable[[int, int | None], object]) -> None:
        self._function = function
        self._closed = False
        self._failure: BaseException | None = None
        #: What :meth:`close` raised again.
        self.raised: BaseException | None = None

    def __call__(self, done: object = None, total: object = None) -> None:
        if self._closed:
            return
        if self._failure is not None:
            # Stop a decoder that swallowed it, if it lets us.
            raise self._failure
        try:
            done = int(done)  # type: ignore[call-overload]
            total = None if total is None else int(total)  # type: ignore[call-overload]
        except Exception:  # noqa: BLE001 - nonsense from a decoder
            return
        if done < 0:
            return
        if total is not None and total < 0:
            total = None
        try:
            self._function(done, total)
        except BaseException as error:
            self._failure = error
            raise

    def close(self) -> None:
        """The decoder is finished. Raise what ``function`` raised, if it did."""
        self._closed = True
        failure, self._failure = self._failure, None
        if failure is not None:
            self.raised = failure
            try:
                raise failure
            finally:
                del failure


class _Counter:
    """A decoder's running count, passed on to its ``progress`` function."""

    __slots__ = ("_progress", "done", "total")

    def __init__(
        self,
        progress: Callable[[int, int | None], object],
        total: int | None = None,
    ) -> None:
        self._progress = progress
        self.total = total
        self.done = 0

    def __call__(self, units: int = 1) -> None:
        self.done += units
        self._progress(self.done, self.total)


@dataclass(frozen=True, slots=True)
class _Entry:
    """One finished piece of work, as :class:`ProgressLog` keeps it."""

    work: str
    resource: str | None
    id: int
    parent: int | None
    elapsed: float
    own: float
    error: Exception | None


class ProgressLog:
    """A progress callback that keeps the finished work and its timings.

    Pass it as ``progress=``, to as many calls and pages as you like.
    ``forward`` is called with every event afterwards, so a status display and
    the log can listen together.

    :attr:`entries` and :meth:`slowest` give objects with the attributes
    ``work``, ``resource``, ``id``, ``parent``, ``elapsed``, ``own`` (the
    elapsed time without that of nested work, in seconds) and ``error``.
    Work that never ended, because it was cancelled, is not listed.
    """

    __slots__ = ("_entries", "_forward", "_nested")

    def __init__(
        self, forward: Callable[[ProgressEvent], object] | None = None
    ) -> None:
        self._forward = forward
        self._entries: list[_Entry] = []
        # The time of finished nested work, by the id of the running work.
        self._nested: dict[int, float] = {}

    def __call__(self, event: ProgressEvent) -> None:
        if event.phase == "start":
            self._nested[event.id] = 0.0
        elif event.phase == "end":
            nested = self._nested.pop(event.id, 0.0)
            if event.parent in self._nested:
                self._nested[event.parent] += event.elapsed
            self._entries.append(
                _Entry(
                    event.work,
                    event.resource,
                    event.id,
                    event.parent,
                    event.elapsed,
                    max(0.0, event.elapsed - nested),
                    event.error,
                )
            )
        if self._forward is not None:
            self._forward(event)

    @property
    def entries(self) -> list[_Entry]:
        """The finished work, in the order it ended (a copy)."""
        return list(self._entries)

    def slowest(self, count: int = 10) -> list[_Entry]:
        """The ``count`` finished pieces of work with the longest own time."""
        ordered = sorted(self._entries, key=lambda entry: entry.own, reverse=True)
        return ordered[: max(0, count)]
