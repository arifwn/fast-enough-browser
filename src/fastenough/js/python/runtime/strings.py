"""Limits and helpers for engine strings (UTF-16 code units, ADR 0040)."""

from __future__ import annotations

from .errors import throw_range_error

__all__ = ["MAX_STRING_LENGTH", "check_string_length"]

#: The longest string, in code units: V8's on 64-bit machines (Node 26's
#: ``buffer.constants.MAX_STRING_LENGTH``). ``Limits.memory`` is not enforced
#: yet, so this is what stops ``s += s`` from taking all memory.
MAX_STRING_LENGTH = 536_870_888


def check_string_length(length: int) -> None:
    """Throw V8's ``RangeError`` for a string longer than the limit.

    Call it before building a string whose length a script controls
    (concatenation, ``repeat``, ``padStart``, ``join`` and the like).
    """
    if length > MAX_STRING_LENGTH:
        raise throw_range_error("Invalid string length")
