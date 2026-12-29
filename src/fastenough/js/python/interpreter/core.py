"""What every evaluation module shares (ADR 0041).

**The convention.** ``evaluate(node, cx)`` runs a node in the execution
context ``cx`` and returns either the result or a generator for the driver
that gives it::

    value = evaluate(node, cx)
    if type(value) is GeneratorType:
        value = yield value

Literals, ``this``, reads of bindings and data properties, and much else that
runs no JS are results at once (``quick``, the shortcut ADR 0041 allows: no
script can tell). No engine value is a Python generator, so the test is
safe.

**Completions.** A statement's result is its completion value when it
completes normally, ``None`` meaning *empty*, or an :class:`Abrupt` record for
``break``, ``continue`` and ``return``. Only a throw is an exception
(``JSThrow``). ``None`` never leaves statement evaluation as a value.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastenough.js.api.errors import StackFrame
from fastenough.js.api.strings import from_code_units
from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.runtime.completion import JSThrow

__all__ = [
    "BREAK",
    "CONTINUE",
    "EVAL",
    "MAX_FRAMES",
    "RETURN",
    "Abrupt",
    "ScriptRecord",
    "capture_frames",
    "evaluate",
    "update_empty",
]

BREAK = "break"
CONTINUE = "continue"
RETURN = "return"

#: At most this many innermost frames are kept for an error, so that throwing
#: and catching at great depth stays linear.
MAX_FRAMES = 100

#: Node class -> evaluation function, filled by the evaluation modules.
EVAL: dict[type, Callable[[Any, Any], Any]] = {}


class Abrupt:
    """An abrupt completion that is not a throw. Never changed after it is made."""

    __slots__ = ("kind", "target", "value")

    def __init__(self, kind: str, value: Any = None, target: str | None = None) -> None:
        self.kind = kind
        self.value = value
        self.target = target


def update_empty(completion: Any, value: Any) -> Any:
    """``UpdateEmpty`` (``sec-updateempty``)."""
    if type(completion) is Abrupt:
        if completion.value is None:
            return Abrupt(completion.kind, value, completion.target)
        return completion
    return value if completion is None else completion


def evaluate(node: Any, cx: Any) -> Any:
    return EVAL[type(node)](node, cx)


class ScriptRecord:
    """A Script Record, also made for each ``eval`` and ``Function`` code: the
    realm, the source text and URL, and the template objects of its sites.
    """

    __slots__ = ("realm", "source", "templates", "url")

    def __init__(self, realm: Any, source: str, url: str | None) -> None:
        self.realm = realm
        self.source = source
        self.url = url
        self.templates: dict[Any, Any] = {}


def _function_name(function: Any) -> str:
    prop = function.properties.get("name") if function is not None else None
    name = None if prop is None else prop.value
    return from_code_units(name) if type(name) is str else ""


def capture_frames(agent: Any, thrown: JSThrow) -> None:
    """Note on ``thrown`` where each active script and function is, unless an
    inner frame already did. Called while the contexts are still there.
    """
    if thrown.frames is not None:
        return
    frames = []
    for cx in reversed(agent.contexts):
        node, script = cx.node, cx.script
        if script is None:
            continue
        line = column = None
        if node is not None:
            line, column = node.loc.start
            column += 1
        frames.append(StackFrame(_function_name(cx.function), script.url, line, column))
        if len(frames) >= MAX_FRAMES:
            break
    thrown.frames = tuple(frames)


def literal_value(node: Any) -> Any:
    """The value of a ``Literal`` that is not a regular expression."""
    value = node.value
    if value is None:
        return Null
    if type(value) is int:
        return BigInt(value)
    return value


def as_value(value: Any) -> Any:
    """A completion value as an ECMAScript value."""
    return Undefined if value is None else value
