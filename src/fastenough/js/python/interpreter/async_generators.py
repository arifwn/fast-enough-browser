"""Async generator objects, ``yield`` in them and async iteration
(``sec-asyncgenerator-objects``, ``sec-async-from-sync-iterator-objects``).

The body is a slice of the driver's stack, as a generator's is. It suspends
for two reasons, told apart by the type of the request: an
:class:`~.async_functions.Await`, after which promise reactions run it again,
and a plain :class:`~.driver.Suspend`, a ``yield``, whose value completes the
first request of the queue.

``return(value)`` at a ``yield`` raises ``GeneratorReturn`` in the slice,
where the value is awaited (``AsyncGeneratorUnwrapYieldResumption``).
``return v`` awaits in the ``return`` statement, so that ``try`` sees a
rejection.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Generator
from functools import partial
from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.completion import GeneratorReturn, JSThrow
from fastenough.js.python.runtime.errors import make_error, throw_type_error
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.promises import (
    PromiseCapability,
    new_intrinsic_promise_capability,
    promise_resolve,
    reject_promise,
)
from fastenough.js.python.runtime.surrounding import current_realm
from fastenough.js.python.runtime.symbols import ASYNC_ITERATOR, ITERATOR

from .async_functions import Await, await_reactions, await_value
from .core import capture_frames, evaluate
from .driver import Suspend, run_slice
from .generators import close_dropped
from .generators import yield_expression as sync_yield_expression

__all__ = [
    "AsyncFromSyncIterator",
    "AsyncGeneratorObject",
    "async_generator_request",
    "async_iterator_close",
    "async_iterator_step_value",
    "get_async_iterator",
    "yield_expression",
]

SUSPENDED_START = "suspended-start"
SUSPENDED_YIELD = "suspended-yield"
EXECUTING = "executing"
DRAINING_QUEUE = "draining-queue"
COMPLETED = "completed"


class _Request:
    """An AsyncGeneratorRequest Record. The completion is ``value`` when
    ``error`` is ``None``, else a throw or a ``GeneratorReturn``.
    """

    __slots__ = ("capability", "error", "value")

    def __init__(
        self, value: Any, error: Exception | None, capability: PromiseCapability
    ) -> None:
        self.value = value
        self.error = error
        self.capability = capability


class AsyncGeneratorObject(JSObject):
    """An AsyncGenerator. ``frames`` is the slice while it is suspended, at a
    ``yield`` or at an ``await``.
    """

    __slots__ = ("context", "frames", "queue", "state")

    def __init__(
        self, prototype: Any, context: Any, body: Generator[Any, Any, Any]
    ) -> None:
        """``AsyncGeneratorStart`` (``sec-asyncgeneratorstart``)."""
        super().__init__(prototype)
        self.context = context
        self.frames: list[Generator[Any, Any, Any]] | None = [body]
        self.queue: deque[_Request] = deque()
        self.state = SUSPENDED_START

    def __del__(self) -> None:
        frames = getattr(self, "frames", None)
        if not frames:
            return
        keep = (self.queue, self.context)
        self.frames = self.queue = self.context = None
        close_dropped(frames, keep)

    def complete(self) -> None:
        self.state = COMPLETED
        self.context = self.frames = None

    def abandon(self) -> None:
        """What a terminated run leaves: a completed generator whose waiting
        requests never settle.
        """
        self.complete()
        self.queue.clear()


def _complete_step(
    generator: AsyncGeneratorObject, value: Any, error: Any, done: bool
) -> Any:
    """``AsyncGeneratorCompleteStep`` (``sec-asyncgeneratorcompletestep``). The
    result object is of the current realm, which is the caller's.
    """
    capability = generator.queue.popleft().capability
    if error is not None:
        # No JS runs, so no call and no depth is needed: the promise is one
        # this module made.
        reject_promise(capability.promise, error.value)
    else:
        result = yield operations.create_iter_result_object(value, done)
        yield operations.call(capability.resolve, Undefined, [result])


def _drain_queue(generator: AsyncGeneratorObject) -> Any:
    """``AsyncGeneratorDrainQueue`` (``sec-asyncgeneratordrainqueue``) and
    ``AsyncGeneratorAwaitReturn``, as one loop.
    """
    queue = generator.queue
    settled = False
    try:
        while queue:
            request = queue[0]
            error = request.error
            if type(error) is not GeneratorReturn:
                yield _complete_step(generator, Undefined, error, True)
                continue
            realm = current_realm()
            failed = None
            try:
                promise = yield promise_resolve(
                    realm.intrinsics["%Promise%"], error.value
                )
            except JSThrow as thrown:
                failed = thrown
            if failed is None:
                await_reactions(promise, realm, partial(_return_settled, generator))
                break
            yield _complete_step(generator, None, failed, True)
        else:
            generator.state = COMPLETED
        settled = True
    finally:  # bookkeeping, never inside a suspended slice: on termination
        if not settled:
            generator.abandon()


def _return_settled(
    generator: AsyncGeneratorObject, value: Any, error: Exception | None
) -> Any:
    yield _complete_step(generator, value, error, True)
    yield _drain_queue(generator)


def _resume(
    generator: AsyncGeneratorObject, value: Any, error: Exception | None
) -> Generator[Any, Any, None]:
    """``AsyncGeneratorResume``, and what follows each time the slice stops:
    run it until it awaits, finishes, or yields with no request waiting.
    """
    context = generator.context
    agent = context.realm.agent
    before = generator.state
    try:
        agent.push_context(context.function, context.realm)
    except JSThrow as overflow:
        if before == EXECUTING:  # after an await: it cannot go on
            frames, generator.frames = generator.frames, None
            close_dropped(frames)
            generator.complete()
            generator.state = DRAINING_QUEUE
            yield _complete_step(generator, None, overflow, True)
            yield _drain_queue(generator)
        else:  # it stays where it was, as a generator does
            yield _complete_step(generator, None, overflow, True)
        return
    settled = False
    try:
        while True:
            agent.contexts[-1] = context
            frames, generator.frames = generator.frames, None
            generator.state = EXECUTING
            failed = result = None
            try:
                result = yield run_slice(frames, value, error)
            except JSThrow as thrown:
                capture_frames(agent, thrown)
                failed = thrown
            finally:  # bookkeeping: must run on termination too
                agent.pop_context()
            if failed is not None or not isinstance(result, Suspend):
                generator.complete()
                generator.state = DRAINING_QUEUE
                yield _complete_step(generator, result, failed, True)
                yield _drain_queue(generator)
                break
            generator.frames = result.frames
            if type(result) is Await:
                await_reactions(
                    result.value, context.realm, partial(_resume, generator)
                )
                break
            yield _complete_step(generator, result.value, None, False)
            if not generator.queue:
                generator.state = SUSPENDED_YIELD
                break
            request = generator.queue[0]
            value, error = request.value, request.error
            agent.push_context(context.function, context.realm)
        settled = True
    finally:  # bookkeeping: a terminated generator is finished
        if not settled:
            generator.abandon()


def async_generator_request(this: Any, value: Any, error: Exception | None) -> Any:
    """``next``, ``return`` and ``throw``
    (``sec-asyncgenerator-prototype-next`` and the two after it): ``error`` is
    ``None``, a ``GeneratorReturn`` or a ``JSThrow``. Gives a promise.
    """
    capability = new_intrinsic_promise_capability(current_realm())
    if not isinstance(this, AsyncGeneratorObject):
        reason = make_error(
            "TypeError", "AsyncGenerator method called on incompatible receiver"
        )
        reject_promise(capability.promise, reason)
        return capability.promise
    state = this.state
    if type(error) is JSThrow:
        if state == SUSPENDED_START:
            this.complete()
            state = COMPLETED
        if state == COMPLETED:
            reject_promise(capability.promise, error.value)
            return capability.promise
    elif error is None and state == COMPLETED:
        result = yield operations.create_iter_result_object(Undefined, True)
        yield operations.call(capability.resolve, Undefined, [result])
        return capability.promise
    this.queue.append(_Request(value, error, capability))
    if type(error) is GeneratorReturn and state in (SUSPENDED_START, COMPLETED):
        this.complete()
        this.state = DRAINING_QUEUE
        yield _drain_queue(this)
    elif state == SUSPENDED_YIELD:
        yield _resume(this, value, error)
    elif state == SUSPENDED_START:
        yield _resume(this, None, None)  # an unstarted frame takes no value
    return capability.promise


# yield


def yield_expression(node: Any, cx: Any) -> Any:
    """``YieldExpression`` evaluation in either kind of generator."""
    if not cx.function.async_generator:
        return sync_yield_expression(node, cx)
    if node.delegate:
        return _delegate(node, cx)
    return _yield(node, cx)


def _async_yield(value: Any) -> Any:
    """``AsyncGeneratorYield`` (``sec-asyncgeneratoryield``) and
    ``AsyncGeneratorUnwrapYieldResumption``.
    """
    try:
        return (yield Suspend(value))
    except GeneratorReturn as signal:
        returned = signal.value
    raise GeneratorReturn((yield await_value(returned)))


def _yield(node: Any, cx: Any) -> Any:
    """``Yield`` (``sec-yield``) in an async generator."""
    value: Any = Undefined
    if node.argument is not None:
        value = evaluate(node.argument, cx)
        if type(value) is GeneratorType:
            value = yield value
    cx.node = node
    value = yield await_value(value)
    return (yield _async_yield(value))


def _delegate(node: Any, cx: Any) -> Any:
    """``yield*`` in an async generator
    (``sec-generator-function-definitions-runtime-semantics-evaluation``).
    """
    value = evaluate(node.argument, cx)
    if type(value) is GeneratorType:
        value = yield value
    cx.node = node
    record = yield get_async_iterator(value)
    iterator = record.iterator
    received: Any = Undefined
    mode: type[Exception] | None = None  # or JSThrow, GeneratorReturn
    while True:
        if mode is None:
            inner = yield operations.call(record.next_method, iterator, [received])
        elif mode is JSThrow:
            method = yield operations.get_method(iterator, "throw")
            if method is Undefined:
                yield async_iterator_close(record)
                raise throw_type_error("The iterator does not provide a 'throw' method")
            inner = yield operations.call(method, iterator, [received])
        else:
            method = yield operations.get_method(iterator, "return")
            if method is Undefined:
                raise GeneratorReturn((yield await_value(received)))
            inner = yield operations.call(method, iterator, [received])
        inner = yield await_value(inner)
        if not isinstance(inner, JSObject):
            raise throw_type_error("Iterator result is not an object")
        if (yield operations.iterator_complete(inner)):
            value = yield operations.iterator_value(inner)
            if mode is GeneratorReturn:
                raise GeneratorReturn(value)
            return value
        value = yield operations.iterator_value(inner)
        try:
            received = yield _async_yield(value)
            mode = None
        except (JSThrow, GeneratorReturn) as completion:
            received = completion.value
            mode = type(completion)


# Async iteration


class AsyncFromSyncIterator(JSObject):
    """An Async-from-Sync Iterator object; scripts never hold one."""

    __slots__ = ("record",)

    def __init__(self, prototype: Any, record: Any) -> None:
        super().__init__(prototype)
        self.record = record


def get_async_iterator(value: Any) -> Any:
    """``GetIterator(value, async)`` (``sec-getiterator``) with
    ``CreateAsyncFromSyncIterator``.
    """
    method = yield operations.get_method(value, ASYNC_ITERATOR)
    if method is Undefined:
        sync_method = yield operations.get_method(value, ITERATOR)
        if sync_method is Undefined:
            raise throw_type_error("Value is not async iterable")
        sync = yield _iterator_from_method(value, sync_method)
        prototype = current_realm().intrinsics["%AsyncFromSyncIteratorPrototype%"]
        iterator = AsyncFromSyncIterator(prototype, sync)
        return operations.IteratorRecord(iterator, prototype.properties["next"].value)
    return (yield _iterator_from_method(value, method))


def _iterator_from_method(value: Any, method: Any) -> Any:
    """``GetIteratorFromMethod`` (``sec-getiteratorfrommethod``)."""
    iterator = yield operations.call(method, value)
    if not isinstance(iterator, JSObject):
        raise throw_type_error("Iterator is not an object")
    return operations.IteratorRecord(iterator, (yield operations.get(iterator, "next")))


def async_iterator_step_value(record: Any) -> Any:
    """The step of ``for await``: the next value, or ``None`` when done."""
    result = yield operations.call(record.next_method, record.iterator)
    result = yield await_value(result)
    if not isinstance(result, JSObject):
        raise throw_type_error("Iterator result is not an object")
    if conversions.to_boolean((yield operations.get(result, "done"))):
        return None
    return (yield operations.get(result, "value"))


def async_iterator_close(record: Any, thrown: JSThrow | None = None) -> Any:
    """``AsyncIteratorClose`` (``sec-asynciteratorclose``), with ``thrown`` as
    for ``operations.iterator_close``.
    """
    iterator = record.iterator
    error = None
    result: Any = None
    try:
        method = yield operations.get_method(iterator, "return")
        if method is not Undefined:
            result = yield operations.call(method, iterator)
            result = yield await_value(result)
    except JSThrow as inner:
        error = inner
    if thrown is not None:
        raise thrown
    if error is not None:
        raise error
    if result is not None and not isinstance(result, JSObject):
        raise throw_type_error("Iterator result is not an object")
