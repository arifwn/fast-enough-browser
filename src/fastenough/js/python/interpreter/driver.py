"""The driver loop: how engine code calls engine code (ADR 0041).

Everything that may run JS is a Python generator, and one loop drives them
with a stack of its own, a Python list. The contract, for whoever writes
engine code:

**A yield is a call.** ``value = yield get(o, key)`` calls the generator that
``get(o, key)`` returns: the driver pushes it on its stack and runs it, then
sends its return value back as the value of the ``yield``. If it raises, the
exception is thrown into the caller at the ``yield``. Never use ``yield from``
to call, since that nests on the Python stack and depth would be limited by
Python's recursion limit. Yield only generators and :class:`Request` objects, the
requests that are not calls.

**Suspending.** A slice is the part of the stack that belongs to one suspended
computation: a generator body's evaluators (and, with ``await``, an async
function's). :func:`run_slice` runs a slice and stays below it. A frame in the
slice suspends it with ``sent = yield Suspend(value)``: the driver cuts the
frames above the nearest ``run_slice`` off its stack into ``Suspend.frames``
and ``run_slice`` returns that ``Suspend``. Resuming is another
``run_slice(frames, value, error)``: the driver puts the frames back and sends
``value`` into the top one, or throws ``error`` into it. The frames are plain
Python generators, so any run of the same agent can resume them: a nested one,
a microtask checkpoint, a later call from Python. If the slice finishes,
``run_slice`` returns what its bottom frame returned, or raises what it raised.

**A frame that can be inside a slice must never change agent state** (the
execution context stack, the call depth, the microtask queue) in a Python
``finally``. A suspended slice that nothing references is collected at any
moment, in the middle of another script, and Python then raises
``GeneratorExit`` in its frames, which runs those blocks. Restoring the
environments of the slice's own execution context is fine. The context itself
is pushed and popped by the caller of ``run_slice``, which is not in the slice.
JS ``finally`` blocks of a collected slice never run.

**Throwing** is the exception :class:`~..runtime.completion.JSThrow`, which
carries the JS value. JS ``catch`` and ``finally`` are completion handling
that catches ``JSThrow`` only::

    try:
        result = yield body()
    except JSThrow as thrown:
        completion = thrown
    else:
        completion = None
    yield finalizer()  # the JS finally: ordinary code, after the try
    if completion is not None:
        raise completion

Record the completion in the ``except`` block and run the handler after it,
so that no exception context is kept while the handler runs. Never implement
a JS ``finally`` with a Python ``finally``, and never catch ``BaseException``
or ``GeneratorExit``. A Python ``finally`` is only for engine bookkeeping that
must also run on termination (popping an execution context), with a comment.

``generator.return()`` is the other exception a ``yield`` can raise,
:class:`~..runtime.completion.GeneratorReturn`: a ``return`` completion, which
JS ``catch`` does not see and JS ``finally`` does.

**Steps.** One step is one resumption of a generator, the first one included,
so a call that runs no further costs one step and each value it gets back
costs one more. A budget of ``n`` steps (``Limits.steps``) allows ``n``
resumptions in one outermost run, nested runs included. The step check is the
only place where the budget, the interrupt flag, the trace hook and progress
reports are looked at. Each step counts and compares with
``agent._check_at``, the next step that needs attention; ``interrupt()`` and
setting ``agent.trace`` set it to zero, so nothing else is read per step.

**Termination.** An exceeded budget or ``agent.interrupt()`` makes the driver
stop, close the generators on its stack from the top (only their Python
``finally`` blocks run) and raise ``js.Terminated``. Nothing the script wrote
runs after that. It is sticky: if a host function swallows it in a nested run,
the runs around it stop at their next step, and the outermost one raises it
however it ends. ``ProgressCancelled``, or any exception of a progress
callback or trace hook, stops a run the same way and is raised unchanged.
``interrupt()`` with no run in progress stops the next one. After a
termination the agent's microtask queue is empty and it can run again.

**Call depth.** ``agent.push_context`` for a function's execution context past
``Limits.call_depth`` throws an ordinary JS ``RangeError``. The generators are
on the driver's list, never on the Python stack, so nothing else limits depth.

**Nested runs.** A host (Python) function that calls back into JS starts a
second driver loop inside the first, which does use the Python stack; past
``Limits.nested_runs`` it gets a ``RangeError``.

**Microtasks** are a queue on the agent; see ``Agent.enqueue_job`` and
``Agent.perform_microtask_checkpoint``.
"""

from __future__ import annotations

import logging
from collections.abc import Generator
from types import GeneratorType
from typing import Any

from fastenough.js.python.runtime.completion import GeneratorReturn, JSThrow

__all__ = [
    "JSThrow",
    "Request",
    "Resume",
    "Suspend",
    "close_frame",
    "drive",
    "run_slice",
    "stack_dump",
]

_log = logging.getLogger("fastenough.js")


class Request:
    """A request to the driver that is not a call."""

    __slots__ = ()


class Suspend(Request):
    """Suspend the slice; ``value`` is for whoever resumed it. The driver
    fills ``frames`` with the slice, bottom first. A subclass can say why
    (``await``).
    """

    __slots__ = ("frames", "value")

    def __init__(self, value: Any) -> None:
        self.value = value
        self.frames: list[Generator[Any, Any, Any]] = []


class Resume(Request):
    """Put a slice on the stack; only :func:`run_slice` yields this."""

    __slots__ = ("error", "frames", "value")

    def __init__(
        self,
        frames: list[Generator[Any, Any, Any]],
        value: Any,
        error: Exception | None,
    ) -> None:
        self.frames = frames
        self.value = value
        self.error = error


def run_slice(
    frames: list[Generator[Any, Any, Any]],
    value: Any = None,
    error: Exception | None = None,
) -> Generator[Any, Any, Any]:
    """Run the slice ``frames`` (bottom first) until it suspends, giving the
    :class:`Suspend`, or finishes, giving what its bottom frame gave. ``value``
    is sent into the top frame, or ``error`` thrown into it. A slice that has
    not started is a list of one unstarted generator, and ``value`` is
    ``None``.
    """
    return (yield Resume(frames, value, error))


#: How the driver finds where a slice begins.
_SLICE_BASE = run_slice.__code__


def _handle(
    stack: list[Generator[Any, Any, Any]], request: Any
) -> tuple[Any, Exception | None]:
    """Do a request that is not a call: what to send, or throw, next."""
    if isinstance(request, Suspend):
        base = len(stack) - 1
        while stack[base].gi_code is not _SLICE_BASE:
            base -= 1
            if base < 0:
                raise RuntimeError("suspended outside a slice")
        request.frames = stack[base + 1 :]
        del stack[base + 1 :]
        return request, None
    if type(request) is Resume:
        stack.extend(request.frames)
        return request.value, request.error
    raise RuntimeError(f"engine generator yielded {request!r}")


def stack_dump(stack: list[Generator[Any, Any, Any]]) -> list[str]:
    """The names of the generators on a driver's stack, outermost first."""
    return [generator.gi_code.co_qualname for generator in stack]


def close_frame(generator: Generator[Any, Any, Any]) -> None:
    """Close an engine generator that will not be run again."""
    try:
        generator.close()
    except Exception:  # noqa: BLE001 - must not hide why the run stopped
        _log.exception("engine generator failed while closing")


def drive(agent: Any, generator: Generator[Any, Any, Any]) -> Any:
    """Run ``generator`` and all it calls for ``agent``; return its value.

    Only ``Agent.run`` calls this: it sets up what the loop reads.
    """
    stack = [generator]
    value: Any = None
    error: Exception | None = None
    try:
        while True:
            agent._steps = steps = agent._steps + 1
            if steps >= agent._check_at:
                agent._check(stack)
            try:
                if error is None:
                    request = stack[-1].send(value)
                else:
                    pending, error = error, None
                    request = stack[-1].throw(pending)
            except StopIteration as stop:
                stack.pop()
                if not stack:
                    return stop.value
                value = stop.value
            except Exception as raised:
                stack.pop()
                if not stack:
                    raise
                error = raised
                if type(raised) is JSThrow or type(raised) is GeneratorReturn:
                    # Or the traceback would grow with every frame it crosses.
                    raised.__traceback__ = raised.__context__ = None
            else:
                if type(request) is GeneratorType:
                    stack.append(request)
                    value = None
                else:
                    value, error = _handle(stack, request)
    finally:
        while stack:
            close_frame(stack.pop())
