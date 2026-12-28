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

Whoever ran the slice registers those reactions (:func:`await_reactions`),
not :func:`await_value`: only below the slice are its frames known. The two
reactions are all that keeps a waiting slice alive. When the promise it
waits for is dropped, so is the slice: its frames are closed, and no JS
``finally`` of theirs runs.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.functions import (
    BuiltinFunction,
    arg,
    set_function_length,
    set_function_name,
)
from fastenough.js.python.runtime.promises import (
    perform_promise_then,
    promise_resolve,
    reject_promise,
)
from fastenough.js.python.runtime.surrounding import current_realm

from .core import EVAL, RETURN, Abrupt, capture_frames, evaluate
from .driver import Suspend, run_slice
from .generators import close_dropped

__all__ = [
    "Await",
    "async_block_start",
    "async_function_body",
    "await_expression",
    "await_reactions",
    "await_value",
]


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
    # The promise gets no local of its own here. ``value`` is often the same
    # promise: that cycle is left to Python's cycle collector.
    return (
        yield Await(
            (yield promise_resolve(current_realm().intrinsics["%Promise%"], value))
        )
    )


class _Resumer(BuiltinFunction):
    """The ``onFulfilled`` or ``onRejected`` of an ``await``. A shortcut no
    script can tell from a built-in function: it has no execution context of
    its own, so resuming costs no entry of the call depth.
    """

    __slots__ = ()

    def call(self, this: Any, args: list[Any]) -> Any:
        return self.behaviour(this, args, Undefined)


def _resumer(realm: Any, behaviour: Callable[..., Any]) -> _Resumer:
    function = _Resumer(realm.intrinsics["%Function.prototype%"], behaviour, realm)
    set_function_length(function, 1)
    set_function_name(function, "")
    return function


def await_reactions(
    promise: Any, realm: Any, resume: Callable[[Any, Any], Any]
) -> None:
    """The part of ``Await`` after ``PromiseResolve``: when ``promise``
    settles, a job calls ``resume(value, None)`` or ``resume(None,
    JSThrow(reason))``, which returns a generator to run. Plain.
    """

    def fulfilled(this: Any, args: list[Any], new_target: Any) -> Any:
        return resume(arg(args, 0), None)

    def rejected(this: Any, args: list[Any], new_target: Any) -> Any:
        return resume(None, JSThrow(arg(args, 0)))

    perform_promise_then(promise, _resumer(realm, fulfilled), _resumer(realm, rejected))


class _AsyncBody:
    """An async body and what runs it. ``frames`` is its slice while it is
    suspended.
    """

    __slots__ = ("capability", "context", "frames")

    def __init__(
        self, capability: Any, body: Generator[Any, Any, Any], context: Any
    ) -> None:
        self.capability = capability
        self.context = context
        self.frames: list[Generator[Any, Any, Any]] | None = [body]

    def __del__(self) -> None:
        frames = getattr(self, "frames", None)
        if not frames:
            return
        keep = (self.capability, self.context)
        self.frames = self.capability = self.context = None
        close_dropped(frames, keep)

    def run(self, value: Any, error: Exception | None) -> Generator[Any, Any, None]:
        """Run the slice until it awaits or finishes."""
        context = self.context
        capability = self.capability
        agent = context.realm.agent
        frames, self.frames = self.frames, None
        overflow = None
        try:
            agent.push_context(context.function, context.realm)
        except JSThrow as thrown:
            overflow = thrown
        if overflow is not None:
            # The body cannot run again, so this is how it ends. Rejecting
            # without a call, which would need the depth there is none of.
            close_dropped(frames)
            reject_promise(capability.promise, overflow.value)
            return
        agent.contexts[-1] = context
        failed = result = None
        try:
            result = yield run_slice(frames, value, error)
        except JSThrow as thrown:
            capture_frames(agent, thrown)
            failed = thrown
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()
        if failed is not None:
            yield operations.call(capability.reject, Undefined, [failed.value])
        elif type(result) is Await:
            self.frames = result.frames
            await_reactions(result.value, context.realm, self.run)
        else:
            yield operations.call(capability.resolve, Undefined, [result])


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

    A run that finds the call stack full ends the body: the capability is
    rejected with the ``RangeError`` and no JS of the body runs.

    Async functions use it (``AsyncFunctionStart``), and so do modules with
    top-level ``await`` (``ExecuteModule`` with a capability).
    """
    return _AsyncBody(capability, body, context).run(None, None)


def async_function_body(node: Any, cx: Any) -> Any:
    """The bottom frame of an async function's slice: its body
    (``sec-runtime-semantics-evaluateasyncfunctionbody``).
    """
    if type(node) is nodes.ArrowFunctionExpression and node.expression:
        result = evaluate(node.body, cx)
        if type(result) is GeneratorType:
            result = yield result
        return result
    for statement in node.body.body:
        result = EVAL[type(statement)](statement, cx)
        if type(result) is GeneratorType:
            result = yield result
        if type(result) is Abrupt and result.kind is RETURN:
            return result.value
    return Undefined


def await_expression(node: Any, cx: Any) -> Any:
    """The evaluator of ``AwaitExpression``."""
    value = evaluate(node.argument, cx)
    if type(value) is GeneratorType:
        value = yield value
    cx.node = node
    return (yield await_value(value))
