"""Aborting ongoing activities (DOM Standard §3).

``AbortSignal.timeout()`` is left out: it needs an event loop, which belongs
to the host.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from .errors import AbortError
from .events import EventTarget, fire_event

# A signal without a reason is not aborted; None is a legitimate reason.
_NO_REASON = object()


class AbortSignal(EventTarget):
    """Tells listeners that an operation was aborted."""

    __slots__ = ("_algorithms", "_dependent", "_dependents", "_reason", "_sources")

    def __init__(self) -> None:
        self._reason: object = _NO_REASON
        self._algorithms: dict[object, Callable[[], None]] = {}
        self._dependent = False
        self._sources: dict[AbortSignal, None] = {}
        self._dependents: dict[AbortSignal, None] = {}

    def __repr__(self) -> str:
        return f"<AbortSignal aborted={self.aborted}>"

    @classmethod
    def abort(cls, reason: object = _NO_REASON) -> AbortSignal:
        """A signal that is already aborted."""
        signal = cls()
        signal._reason = _default_reason(reason)
        return signal

    @classmethod
    def any(cls, signals: Iterable[AbortSignal]) -> AbortSignal:
        """A signal aborted as soon as one of ``signals`` is.

        The source signals keep it alive until they are aborted or collected.
        """
        signals = list(signals)
        for signal in signals:
            if not isinstance(signal, AbortSignal):
                raise TypeError("expected AbortSignal objects")
        result = cls()
        for signal in signals:
            if signal.aborted:
                result._reason = signal._reason
                return result
        result._dependent = True
        for signal in signals:
            for source in signal._sources if signal._dependent else (signal,):
                result._sources[source] = None
                source._dependents[result] = None
        return result

    @property
    def aborted(self) -> bool:
        return self._reason is not _NO_REASON

    @property
    def reason(self) -> object:
        """The abort reason, ``None`` while not aborted."""
        return None if self._reason is _NO_REASON else self._reason

    def throw_if_aborted(self) -> None:
        """Raise the reason if aborted.

        A reason that is not an exception is raised as an ``AbortError`` whose
        ``reason`` attribute holds it.
        """
        if self._reason is _NO_REASON:
            return
        if isinstance(self._reason, BaseException):
            raise self._reason
        raise AbortError(reason=self._reason)

    def _add_algorithm(self, key: object, algorithm: Callable[[], None]) -> None:
        if not self.aborted:
            self._algorithms[key] = algorithm

    def _remove_algorithm(self, key: object) -> None:
        self._algorithms.pop(key, None)

    def _signal_abort(self, reason: object) -> None:
        if self.aborted:
            return
        self._reason = _default_reason(reason)
        dependents = [s for s in self._dependents if not s.aborted]
        for dependent in dependents:
            dependent._reason = self._reason
        self._dependents = {}
        self._run_abort_steps()
        for dependent in dependents:
            dependent._run_abort_steps()

    def _run_abort_steps(self) -> None:
        for key in list(self._algorithms):
            algorithm = self._algorithms.pop(key, None)
            if algorithm is not None:
                algorithm()
        fire_event(self, "abort")


def _default_reason(reason: object) -> object:
    return AbortError() if reason is _NO_REASON else reason


class AbortController:
    """Aborts the operations watching its ``signal``."""

    __slots__ = ("_signal",)

    def __init__(self) -> None:
        self._signal = AbortSignal()

    @property
    def signal(self) -> AbortSignal:
        return self._signal

    def abort(self, reason: object = _NO_REASON) -> None:
        """Abort the signal with ``reason`` (an ``AbortError`` by default)."""
        self._signal._signal_abort(reason)
