"""Exceptions that cross ``js.api`` (ADR 0040, "Errors")."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .values import Undefined

__all__ = [
    "AggregateError",
    "EvalError",
    "RangeError",
    "ReferenceError",
    "StackFrame",
    "SyntaxError",
    "Terminated",
    "ThrowError",
    "ThrownError",
    "TypeError",
    "URIError",
]


@dataclass(frozen=True, slots=True)
class StackFrame:
    """Where a JS exception passed through; lines and columns count from 1."""

    function_name: str
    url: str | None
    line: int | None
    column: int | None


class ThrownError(Exception):
    """A JS exception that reached Python.

    ``value`` is the thrown value, ``message`` the ``message`` of an error
    object (or the string form of another value), ``name`` the ``name`` of an
    error object (or ``None``), and ``frames`` the structured stack, which may
    be empty.
    """

    def __init__(
        self,
        value: Any,
        message: str,
        frames: tuple[StackFrame, ...] = (),
        name: str | None = None,
    ) -> None:
        super().__init__(message)
        self.value = value
        self.message = message
        self.frames = frames
        self.name = name

    def __str__(self) -> str:
        if self.name and self.message:
            return f"{self.name}: {self.message}"
        return self.name or self.message


class ThrowError(Exception):
    """Raise this in a host function to throw ``value`` into JS."""

    def __init__(self, value: Any = Undefined) -> None:
        super().__init__(value)
        self.value = value


class _NativeThrow(ThrowError):
    """A native error of the host function's realm, made from a message."""

    name: str

    def __init__(self, message: str = "") -> None:
        super().__init__()
        self.args = (message,)
        self.message = message


class TypeError(_NativeThrow):
    """Throw a JS ``TypeError``."""

    name = "TypeError"


class RangeError(_NativeThrow):
    """Throw a JS ``RangeError``."""

    name = "RangeError"


class SyntaxError(_NativeThrow):
    """Throw a JS ``SyntaxError``."""

    name = "SyntaxError"


class ReferenceError(_NativeThrow):
    """Throw a JS ``ReferenceError``."""

    name = "ReferenceError"


class EvalError(_NativeThrow):
    """Throw a JS ``EvalError``."""

    name = "EvalError"


class URIError(_NativeThrow):
    """Throw a JS ``URIError``."""

    name = "URIError"


class AggregateError(_NativeThrow):
    """Throw a JS ``AggregateError`` with ``errors``."""

    name = "AggregateError"

    def __init__(self, errors: list[Any], message: str = "") -> None:
        super().__init__(message)
        self.errors = list(errors)


class Terminated(BaseException):
    """The running script was stopped: its step budget ran out or the agent
    was interrupted. No ``catch`` or ``finally`` in the script saw it.

    It derives from ``BaseException``, so that a host function's ``except
    Exception`` cannot swallow it on its way out.
    """
