"""The driver loop: how engine code calls engine code (ADR 0041).

Everything that may run JS is a Python generator, and one loop drives them
with a stack of its own, a Python list. The contract, for whoever writes
engine code:

**A yield is a call.** ``value = yield get(o, key)`` calls the generator that
``get(o, key)`` returns: the driver pushes it on its stack and runs it, then
sends its return value back as the value of the ``yield``. If it raises, the
exception is thrown into the caller at the ``yield``. Never use ``yield from``
to call, since that nests on the Python stack and depth would be limited by
Python's recursion limit. Yield only generators; :class:`Request` is reserved
for requests that are not calls (a JS generator suspending, ``await``).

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

from fastenough.js.python.runtime.completion import JSThrow

__all__ = ["JSThrow", "Request", "drive", "stack_dump"]

_log = logging.getLogger("fastenough.js")


class Request:
    """A request to the driver that is not a call. Reserved: there is none yet."""

    __slots__ = ()


def stack_dump(stack: list[Generator[Any, Any, Any]]) -> list[str]:
    """The names of the generators on a driver's stack, outermost first."""
    return [generator.gi_code.co_qualname for generator in stack]


def _close(generator: Generator[Any, Any, Any]) -> None:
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
                if type(raised) is JSThrow:
                    # Or the traceback would grow with every frame it crosses.
                    raised.__traceback__ = raised.__context__ = None
            else:
                if type(request) is not GeneratorType:
                    raise RuntimeError(f"engine generator yielded {request!r}")
                stack.append(request)
                value = None
    finally:
        while stack:
            _close(stack.pop())
