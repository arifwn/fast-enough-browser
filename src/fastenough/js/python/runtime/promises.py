"""The promise abstract operations (``sec-promise-abstract-operations``,
``sec-promise-jobs``).

These signatures are a contract of JS round 3: async functions and await
(wave 2) and module evaluation (the js-modules step) call them, and the
js-promises step implements them. Keep the names and parameters; add to the
module freely. Until then every one raises ``NotImplementedError``.

Generator functions are driver calls (``value = yield op(...)``); plain
functions never run JS.
"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

__all__ = [
    "PromiseCapability",
    "create_resolving_functions",
    "is_promise",
    "new_promise_capability",
    "perform_promise_then",
    "promise_resolve",
]


@dataclass(slots=True)
class PromiseCapability:
    """A PromiseCapability Record (``sec-promisecapability-records``)."""

    promise: Any
    resolve: Any
    reject: Any


def is_promise(value: Any) -> bool:
    """``IsPromise`` (``sec-ispromise``). Plain: runs no JS."""
    raise NotImplementedError("promises")


def new_promise_capability(c: Any) -> Generator[Any, Any, PromiseCapability]:
    """``NewPromiseCapability(C)`` (``sec-newpromisecapability``).

    Calls ``C`` as a constructor, so it may run JS. With ``C`` the realm's
    ``%Promise%`` no script can tell a shortcut from the spec's steps.
    """
    raise NotImplementedError("promises")
    yield  # a generator


def promise_resolve(c: Any, x: Any) -> Generator[Any, Any, Any]:
    """``PromiseResolve(C, x)`` (``sec-promise-resolve``): may run JS (it
    reads ``x.constructor``).
    """
    raise NotImplementedError("promises")
    yield  # a generator


def perform_promise_then(
    promise: Any,
    on_fulfilled: Any,
    on_rejected: Any,
    result_capability: PromiseCapability | None = None,
) -> Any:
    """``PerformPromiseThen`` (``sec-performpromisethen``). Plain: it only
    records reactions or queues jobs. ``on_fulfilled``/``on_rejected`` are JS
    values (a non-callable means the default handler); ``result_capability``
    ``None`` is the spec's ``undefined``. Returns the capability's promise, or
    ``Undefined`` without one.
    """
    raise NotImplementedError("promises")


def create_resolving_functions(promise: Any) -> tuple[Any, Any]:
    """``CreateResolvingFunctions`` (``sec-createresolvingfunctions``):
    the ``(resolve, reject)`` built-in functions of ``promise``. Plain.
    """
    raise NotImplementedError("promises")
