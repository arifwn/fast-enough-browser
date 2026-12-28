"""Async functions and ``await`` (``sec-async-function-definitions``,
``sec-await``, ``sec-asyncblockstart``).

These signatures are a contract of JS round 3's second wave: the js-async
step fills them in, and the js-import step calls :func:`async_block_start`
for a module body with top-level ``await``. Keep the names and parameters;
add to the module freely.

An async body is a slice of the driver's stack (``driver``), as a
generator's is. ``await`` yields an :class:`Await`, a :class:`Suspend` whose
type tells an async generator's resumer an ``await`` from a ``yield``; a
promise reaction runs the slice again in a later job.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from .driver import Suspend

__all__ = ["Await", "async_block_start", "await_expression", "await_value"]


class Await(Suspend):
    """Suspend the running async body until ``value`` (already passed
    through ``PromiseResolve``) settles.
    """

    __slots__ = ()


def await_value(value: Any) -> Generator[Any, Any, Any]:
    """``Await(value)`` (``sec-await``), a driver call: the fulfilled value,
    or ``JSThrow`` of the rejection reason. It must be called from inside a
    slice that :func:`async_block_start` started (or an async generator's).
    """
    raise NotImplementedError("async functions")
    yield  # a generator


def async_block_start(
    capability: Any, body: Generator[Any, Any, Any], context: Any
) -> Generator[Any, Any, None]:
    """``AsyncBlockStart`` (``sec-asyncblockstart``), a driver call.

    ``body`` is an unstarted engine generator whose return value is the
    body's completion value (``Undefined`` for none) and whose ``JSThrow`` is
    a throw completion; ``context`` is the execution context it runs in.
    The body runs at once, as a slice: this pushes ``context`` for each run
    of the slice (the first, and each resumption after an ``await``) with
    the call-depth check, and pops it when the slice suspends or finishes,
    as ``generators._run`` does. ``capability`` (a
    ``promises.PromiseCapability``) is resolved with the return value or
    rejected with the thrown value. It returns when the body first awaits
    or finishes; ``Terminated`` and ``NotImplementedError`` pass through and
    never settle the capability.

    Async functions use it (``AsyncFunctionStart``), and so do modules with
    top-level ``await`` (``ExecuteModule`` with a capability).
    """
    raise NotImplementedError("async functions")
    yield  # a generator


def await_expression(node: Any, cx: Any) -> Any:
    """The evaluator of ``AwaitExpression``."""
    raise NotImplementedError("async functions")
