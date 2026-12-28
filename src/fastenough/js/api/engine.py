"""Engines, agents and realms, and how engines are found (ADR 0040)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any, Protocol

from fastenough.utils.progress import ProgressEvent

from .hooks import HostHooks
from .limits import Limits
from .modules import Module
from .values import Object

__all__ = ["Agent", "Engine", "Realm", "available_engines", "get_engine"]

ENTRY_POINT_GROUP = "fastenough.js_engines"
Progress = Callable[[ProgressEvent], object]


class Realm(Protocol):
    """A global object with its intrinsics and module map."""

    @property
    def global_object(self) -> Object:
        """The global object."""
        ...

    def evaluate_script(
        self,
        source: str,
        *,
        url: str | None = None,
        progress: Progress | None = None,
    ) -> Any:
        """Parse and run a script, giving the value of its last statement."""
        ...

    def compile_module(self, source: str, *, url: str | None = None) -> Module:
        """Parse a module; a ``ThrownError`` (a ``SyntaxError``) if it does
        not parse.
        """
        ...

    def host_function(
        self, fn: Callable[..., Any], name: str | None = None, length: int = 0
    ) -> Object:
        """A JS function that calls ``fn`` with the arguments as API values.

        ``this`` is not passed on. What ``fn`` returns is the result, ``None``
        being ``undefined``; see :mod:`fastenough.js.api.errors` for how it
        throws.
        """
        ...

    def call(
        self,
        function: Object,
        this: Any = None,
        *args: Any,
        progress: Progress | None = None,
    ) -> Any:
        """Call ``function``; like ``function.call`` with progress reports."""
        ...

    # Promises (JS round 3, js-promises step): add below, never above.

    def create_promise(
        self,
    ) -> tuple[Object, Callable[..., None], Callable[..., None]]:
        """A new pending ``%Promise%`` and ``resolve(value=None)`` and
        ``reject(reason=None)`` to settle it from Python.

        Either may be called at any time, only the first call of the two
        counts, and neither runs the microtask queue. ``resolve`` may run JS
        (it reads ``value.then``) and follows a thenable. ``reject`` also
        takes a ``js.ThrowError``, such as ``js.TypeError("...")``, and
        rejects with the error it stands for.
        """
        ...

    def promise_state(self, promise: Object) -> str:
        """``"pending"``, ``"fulfilled"`` or ``"rejected"``; ``TypeError`` if
        ``promise`` is not a promise of this agent. Reading it does not count
        as handling a rejection.
        """
        ...

    def promise_result(self, promise: Object) -> Any:
        """The value or reason of a settled promise, ``Undefined`` while it
        is pending; ``TypeError`` as for :meth:`promise_state`.
        """
        ...

    # Modules (JS round 3, js-modules step): add below, never above.

    def create_json_module(self, source: str, *, url: str | None = None) -> Module:
        """A module whose default export is the parsed JSON
        (``ParseJSONModule``); a ``ThrownError`` for bad JSON.
        """
        ...

    def create_synthetic_module(
        self,
        export_names: Iterable[str],
        evaluate: Callable[[Module], object] | None = None,
        *,
        url: str | None = None,
    ) -> Module:
        """A module made by the host, with these exports, all ``undefined``
        until :meth:`~.modules.Module.set_export`. ``evaluate(module)`` runs
        once, when a module that imports it is evaluated; what it raises is
        what a host function's raising is.
        """
        ...

    # Binary data (JS round 3 wave 2, js-typed-arrays step): add below, never above.

    def create_array_buffer(
        self, data: Any = b"", *, max_byte_length: int | None = None
    ) -> Object:
        """A new ``ArrayBuffer`` holding a copy of ``data``, any bytes-like
        object, resizable up to ``max_byte_length`` if that is given. A
        ``ThrownError`` (a ``RangeError``) past the agent's memory limit, and
        ``ValueError`` if ``data`` is longer than ``max_byte_length``.

        To put a typed array over it, construct one as a script would:
        ``realm.global_object.get("Uint8Array").construct(buffer)``.
        """
        ...

    def buffer_view(self, value: Object) -> memoryview:
        """The bytes of an ``ArrayBuffer``, or those a typed array or
        ``DataView`` covers, as a writable ``memoryview`` of the engine's own
        memory: writes show on both sides without a copy. ``TypedArray`` and
        ``DataView`` offsets are applied, and the items are bytes.

        The view covers what ``value`` covers now. After a resize take a new
        one. After a detach (``transfer`` in JS, or
        :meth:`detach_array_buffer`) the view keeps the old bytes, which
        neither JS nor a new buffer sees.

        ``TypeError`` if ``value`` is not one of these objects of this agent,
        or its buffer is detached or has shrunk past it.
        """
        ...

    def detach_array_buffer(self, buffer: Object) -> None:
        """Detach an ``ArrayBuffer`` (``postMessage`` transfer); detaching one
        twice does nothing. ``TypeError`` if it is not an ``ArrayBuffer`` of
        this agent.
        """
        ...

    def is_detached_buffer(self, buffer: Object) -> bool:
        """Whether an ``ArrayBuffer`` is detached; ``TypeError`` as for
        :meth:`detach_array_buffer`.
        """
        ...

    # Compiled functions (JS round 4 wave 2, js-node-interop step): add below.

    def compile_function(
        self,
        parameters: Sequence[str],
        body: str,
        *,
        url: str | None = None,
    ) -> Object:
        """A function, not called, with the parameters named and ``body`` as
        its *FunctionBody*, parsed by itself: nothing in it can close the
        function around it (``node:vm``'s ``compileFunction``, CommonJS
        wrappers).

        The function is sloppy unless ``body`` starts with ``"use strict"``,
        closes over the global scope only, and has ``url`` in its frames.
        Lines and columns are ``body``'s own: line 1, column 1 is its first
        character. A hashbang line is not allowed. A ``ThrownError`` (a
        ``SyntaxError``) if a parameter is not a binding identifier or the
        body does not parse.
        """
        ...


class Agent(Protocol):
    """One heap, one microtask queue, one thread of execution at a time."""

    def create_realm(self) -> Realm:
        """A new realm of this agent."""
        ...

    def enqueue_microtask(self, callback: Callable[[], Any] | Object) -> None:
        """Queue a Python callable or a JS function as a microtask."""
        ...

    def perform_microtask_checkpoint(self, progress: Progress | None = None) -> None:
        """Run queued microtasks, those they queue too, until none are left.

        An uncaught exception goes to the error reporter and the rest run.
        """
        ...

    def interrupt(self) -> None:
        """Terminate the running script. May be called from any thread."""
        ...

    def set_error_reporter(
        self, reporter: Callable[[BaseException], object] | None
    ) -> None:
        """Where uncaught exceptions of microtasks and of host functions go;
        ``None`` for the ``fastenough.js`` logger.
        """
        ...

    # Promises (JS round 3, js-promises step): add below, never above.


class Engine(Protocol):
    """A JavaScript engine."""

    name: str
    version: str
    #: The optional parts it implements, such as ``"intl"``.
    features: frozenset[str]

    def create_agent(
        self,
        *,
        limits: Limits | None = None,
        hooks: HostHooks | None = None,
        can_block: bool = False,
    ) -> Agent:
        """A new agent; ``can_block`` is ECMA-262's ``[[CanBlock]]``."""
        ...


def _entry_points() -> dict[str, Any]:
    # ``importlib.metadata`` is slow to import and only needed here.
    from importlib.metadata import entry_points

    found: dict[str, Any] = {}
    for entry_point in entry_points(group=ENTRY_POINT_GROUP):
        found.setdefault(entry_point.name, entry_point)
    return found


def available_engines() -> list[str]:
    """The names of the installed engines, sorted."""
    return sorted(_entry_points())


def get_engine(name: str = "python") -> Engine:
    """Load the engine called ``name``. ``ValueError`` if it is not installed."""
    try:
        entry_point = _entry_points()[name]
    except KeyError:
        raise ValueError(f"unknown JavaScript engine {name!r}") from None
    return entry_point.load()()
