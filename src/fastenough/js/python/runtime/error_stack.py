"""The structured frames behind ``error.stack`` (V8's, not ECMA-262's).

Making an error only notes where it was made, one tuple a frame; the text is
formatted on the first read (``builtins/error.py``). The record is kept in the
object's private elements under a key no script can name, so that any object
can have one (``Error.captureStackTrace``).

This module reads only ``agent.contexts``, so that ``runtime/errors.py`` can
use it without importing the interpreter.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined

from .descriptors import PropertyDescriptor

__all__ = ["KEY", "StackRecord", "capture", "define_stack", "find_record"]


class _Key:
    __slots__ = ()


#: The key of the record in ``private_elements``.
KEY = _Key()


class StackRecord:
    """What ``stack`` of one object answers with. ``text`` is the value once it
    is made or assigned; until then ``holder`` and ``frames`` make it.
    """

    __slots__ = ("frames", "holder", "text")

    def __init__(self, holder: Any, frames: Any, text: Any = None) -> None:
        self.holder = holder
        #: ``(function, script, node, environment)`` a frame, innermost first.
        self.frames = frames
        self.text = text


def _limit(realm: Any) -> int | None:
    """``Error.stackTraceLimit``, read without running JS; ``None`` for no
    stack at all.
    """
    error = realm.intrinsics.get("%Error%")
    prop = None if error is None else error.properties.get("stackTraceLimit")
    if prop is None or prop.is_accessor():
        return None
    value = prop.value
    if type(value) not in (float, int):
        return None
    if not value > 0:  # zero, negative and NaN
        return 0
    return int(value) if value < 1_000_000 else 1_000_000


def capture(realm: Any, skip_until: Any = None) -> tuple[Any, ...] | None:
    """The active script frames, innermost first, at most the limit. With
    ``skip_until``, only those below the topmost call of that function.
    """
    limit = _limit(realm)
    if limit is None:
        return None
    frames: list[Any] = []
    if limit:
        for cx in reversed(realm.agent.contexts):
            if skip_until is not None:
                if cx.function is skip_until:
                    skip_until = None
                continue
            script = cx.script
            if script is None:
                continue
            function = cx.function
            env = None if function is None else cx.variable_environment
            frames.append((function, script, cx.node, env))
            if len(frames) == limit:
                break
    return tuple(frames)


def define_stack(obj: Any, realm: Any, skip_until: Any = None) -> Any:
    """Note where ``obj`` is being made and give the record; the caller
    defines the ``stack`` property. ``None`` while the realm is being set up.
    """
    if "%ErrorStackGetter%" not in realm.intrinsics:
        return None
    frames = capture(realm, skip_until)
    record = StackRecord(obj, frames, Undefined if frames is None else None)
    elements = obj.private_elements
    if elements is None:
        elements = obj.private_elements = {}
    elements[KEY] = record
    return record


def stack_property(realm: Any) -> PropertyDescriptor:
    """The accessor every error has as its own ``stack``."""
    return PropertyDescriptor(
        get=realm.intrinsics["%ErrorStackGetter%"],
        set=realm.intrinsics["%ErrorStackSetter%"],
        enumerable=False,
        configurable=True,
    )


def find_record(obj: Any) -> StackRecord | None:
    """The record of ``obj`` or of the first of its prototypes that has one."""
    while obj is not None:
        elements = getattr(obj, "private_elements", None)
        if elements is not None:
            record = elements.get(KEY)
            if record is not None:
                return record
        obj = getattr(obj, "prototype", None)
    return None
