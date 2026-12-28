"""Generator objects and ``yield`` (``sec-generator-objects``,
``sec-generator-function-definitions``).

A generator's body is a slice of the driver's stack (``driver``): a ``yield``
suspends it, and ``next``, ``throw`` and ``return`` run it again.
"""

from __future__ import annotations

import threading
from collections.abc import Generator
from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import operations
from fastenough.js.python.runtime.completion import GeneratorReturn, JSThrow
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.objects import JSObject

from .core import EVAL, RETURN, Abrupt, capture_frames, evaluate
from .driver import Suspend, close_frame, run_slice

__all__ = [
    "GeneratorObject",
    "close_dropped",
    "generator_body",
    "generator_resume",
    "generator_resume_abrupt",
    "yield_expression",
]

SUSPENDED_START = "suspended-start"
SUSPENDED_YIELD = "suspended-yield"
EXECUTING = "executing"
COMPLETED = "completed"


class _Collected(threading.local):
    """The slices of collected computations that are waiting to be closed."""

    def __init__(self) -> None:
        self.slices: list[tuple[list[Generator[Any, Any, Any]], Any]] = []
        self.closing = False


_collected = _Collected()


def close_dropped(frames: list[Generator[Any, Any, Any]], keep: Any = None) -> None:
    """Close the slice of a generator or async body nothing refers to any
    more, then let go of ``keep``, what its owner still referred to.

    Closing a frame drops what it referred to, which may be another such
    computation: a ``yield*`` chain, or async functions awaiting each other.
    Left to Python each would close inside the one before and overflow its
    stack, so only the outermost closes, one slice after another.
    """
    queue = _collected
    queue.slices.append((frames, keep))
    del keep
    if queue.closing:
        return
    queue.closing = True
    try:
        while queue.slices:
            frames, keep = queue.slices.pop()
            while frames:  # top first
                close_frame(frames.pop())
            del keep
    finally:
        queue.closing = False


class GeneratorObject(JSObject):
    """A Generator. ``context`` is its execution context and ``frames`` the
    suspended slice; both are ``None`` once it is completed, and ``frames``
    also while it is executing.
    """

    __slots__ = ("context", "frames", "state")

    def __init__(
        self, prototype: Any, context: Any, body: Generator[Any, Any, Any]
    ) -> None:
        """``GeneratorStart`` (``sec-generatorstart``)."""
        super().__init__(prototype)
        self.context = context
        self.frames: list[Generator[Any, Any, Any]] | None = [body]
        self.state = SUSPENDED_START

    def __del__(self) -> None:
        """Close the slice of a generator nothing refers to any more."""
        frames = getattr(self, "frames", None)
        if not frames:
            return
        self.frames = None
        close_dropped(frames)

    def complete(self) -> None:
        self.state = COMPLETED
        self.context = self.frames = None


def generator_body(node: Any, cx: Any) -> Any:
    """The bottom frame of a generator's slice: its FunctionBody."""
    try:
        for statement in node.body.body:
            result = EVAL[type(statement)](statement, cx)
            if type(result) is GeneratorType:
                result = yield result
            if type(result) is Abrupt and result.kind is RETURN:
                return result.value
    except GeneratorReturn as signal:
        return signal.value
    return Undefined


def _validate(value: Any) -> GeneratorObject:
    """``GeneratorValidate`` (``sec-generatorvalidate``)."""
    if not isinstance(value, GeneratorObject):
        raise throw_type_error("Generator method called on incompatible receiver")
    if value.state == EXECUTING:
        raise throw_type_error("Generator is already running")
    return value


def _run(generator: GeneratorObject, value: Any, error: Exception | None) -> Any:
    """``RunSuspendedContext``: run the slice until it yields or finishes;
    what ``next`` returns.
    """
    context = generator.context
    agent = context.realm.agent
    # The call-depth check. A RangeError leaves the generator as it was.
    agent.push_context(context.function, context.realm)
    agent.contexts[-1] = context
    frames = generator.frames
    generator.frames = None
    generator.state = EXECUTING
    result = None
    try:
        result = yield run_slice(frames, value, error)
    except JSThrow as thrown:
        capture_frames(agent, thrown)
        raise
    finally:  # bookkeeping: must run on termination too
        if type(result) is Suspend:
            generator.frames = result.frames
            generator.state = SUSPENDED_YIELD
        else:
            generator.complete()
        agent.pop_context()
    if type(result) is Suspend:
        return result.value
    return (yield operations.create_iter_result_object(result, True))


def generator_resume(value: Any, sent: Any) -> Any:
    """``GeneratorResume`` (``sec-generatorresume``)."""
    generator = _validate(value)
    state = generator.state
    if state == COMPLETED:
        return (yield operations.create_iter_result_object(Undefined, True))
    if state == SUSPENDED_START:
        sent = None  # an unstarted frame takes no value
    return (yield _run(generator, sent, None))


def generator_resume_abrupt(value: Any, completion: Exception) -> Any:
    """``GeneratorResumeAbrupt`` (``sec-generatorresumeabrupt``);
    ``completion`` is a ``JSThrow`` or a ``GeneratorReturn``.
    """
    generator = _validate(value)
    if generator.state == SUSPENDED_START:
        generator.complete()
    if generator.state == COMPLETED:
        if type(completion) is GeneratorReturn:
            return (yield operations.create_iter_result_object(completion.value, True))
        raise completion
    return (yield _run(generator, None, completion))


# yield


def yield_expression(node: Any, cx: Any) -> Any:
    """``YieldExpression`` evaluation
    (``sec-generator-function-definitions-runtime-semantics-evaluation``).
    """
    if node.delegate:
        return _delegate(node, cx)
    return _yield(node, cx)


def _yield(node: Any, cx: Any) -> Any:
    """``Yield`` (``sec-yield``)."""
    value: Any = Undefined
    if node.argument is not None:
        value = evaluate(node.argument, cx)
        if type(value) is GeneratorType:
            value = yield value
    cx.node = node
    result = yield operations.create_iter_result_object(value, False)
    return (yield Suspend(result))


def _delegate(node: Any, cx: Any) -> Any:
    """``yield*``: what is received goes to the inner iterator, and its
    result objects are passed out as they are.
    """
    value = evaluate(node.argument, cx)
    if type(value) is GeneratorType:
        value = yield value
    cx.node = node
    record = yield operations.get_iterator(value)
    iterator = record.iterator
    received: Any = Undefined
    mode: type[Exception] | None = None  # or JSThrow, GeneratorReturn
    while True:
        if mode is None:
            inner = yield operations.call(record.next_method, iterator, [received])
        elif mode is JSThrow:
            method = yield operations.get_method(iterator, "throw")
            if method is Undefined:
                yield operations.iterator_close(record)
                raise throw_type_error("The iterator does not provide a 'throw' method")
            inner = yield operations.call(method, iterator, [received])
        else:
            method = yield operations.get_method(iterator, "return")
            if method is Undefined:
                raise GeneratorReturn(received)
            inner = yield operations.call(method, iterator, [received])
        if not isinstance(inner, JSObject):
            raise throw_type_error("Iterator result is not an object")
        if (yield operations.iterator_complete(inner)):
            value = yield operations.iterator_value(inner)
            if mode is GeneratorReturn:
                raise GeneratorReturn(value)
            return value
        try:
            received = yield Suspend(inner)
            mode = None
        except (JSThrow, GeneratorReturn) as completion:
            received = completion.value
            mode = type(completion)
