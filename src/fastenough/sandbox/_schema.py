"""Checks for the values of messages (ADR 0021), one table for both directions.

A schema is a :class:`Check`. ``enc`` turns a value into what JSON carries,
``dec`` turns it back, and both refuse anything the schema does not allow with a
:class:`MessageError`. Byte strings do not travel in the JSON: each one is a
``{"$b": [offset, length]}`` reference into the raw bytes of the message, and
the references must cover those bytes in order with nothing left over.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

__all__ = [
    "Blob",
    "Bool",
    "Bytes",
    "Check",
    "Choice",
    "Float",
    "Int",
    "List",
    "MessageError",
    "Null",
    "Obj",
    "Opt",
    "Str",
    "Tup",
]


class MessageError(ValueError):
    """A message that does not have the shape it should."""


class Blob:
    """The raw bytes of one message, written or read in order."""

    __slots__ = ("data", "offset", "parts")

    def __init__(self, data: bytes = b"") -> None:
        self.data = data
        self.offset = 0
        self.parts: list[bytes] = []

    def add(self, piece: bytes) -> dict[str, list[int]]:
        reference = {"$b": [self.offset, len(piece)]}
        self.parts.append(piece)
        self.offset += len(piece)
        return reference

    def take(self, value: Any, limit: int) -> bytes:
        if not isinstance(value, dict) or value.keys() != {"$b"}:
            raise MessageError("expected a reference to bytes")
        reference = value["$b"]
        if (
            not isinstance(reference, list)
            or len(reference) != 2
            or any(type(n) is not int for n in reference)
        ):
            raise MessageError("malformed reference to bytes")
        offset, length = reference
        if offset != self.offset or not 0 <= length <= limit:
            raise MessageError("bytes out of order or too long")
        if length > len(self.data) - offset:
            raise MessageError("bytes past the end of the message")
        self.offset += length
        return self.data[offset : offset + length]

    def finish(self) -> None:
        if self.offset != len(self.data):
            raise MessageError("bytes that no field names")


class Check:
    """A value of one shape."""

    def enc(self, value: Any, blob: Blob) -> Any:
        return self.dec_plain(value)

    def dec(self, value: Any, blob: Blob) -> Any:
        return self.dec_plain(value)

    def dec_plain(self, value: Any) -> Any:
        raise NotImplementedError


class Bool(Check):
    def dec_plain(self, value: Any) -> Any:
        if type(value) is not bool:
            raise MessageError("expected a boolean")
        return value


class Int(Check):
    def __init__(self, low: int = 0, high: int = 2**53) -> None:
        self.low, self.high = low, high

    def dec_plain(self, value: Any) -> Any:
        if type(value) is not int or not self.low <= value <= self.high:
            raise MessageError("expected an integer in range")
        return value


class Float(Check):
    """A finite number; an integer counts."""

    def __init__(self, low: float = -1e18, high: float = 1e18) -> None:
        self.low, self.high = low, high

    def dec_plain(self, value: Any) -> Any:
        if type(value) not in (int, float):
            raise MessageError("expected a number")
        # A comparison with NaN is false, so this refuses it too.
        if not self.low <= value <= self.high or not math.isfinite(value):
            raise MessageError("expected a finite number in range")
        return value


class Str(Check):
    def __init__(self, limit: int, *, forbidden: str = "") -> None:
        self.limit = limit
        self.forbidden = forbidden

    def dec_plain(self, value: Any) -> Any:
        if type(value) is not str or len(value) > self.limit:
            raise MessageError("expected a string of bounded length")
        if self.forbidden and any(c in value for c in self.forbidden):
            raise MessageError("a string with a forbidden character")
        return value


class Choice(Check):
    def __init__(self, *values: str) -> None:
        self.values = frozenset(values)

    def dec_plain(self, value: Any) -> Any:
        if type(value) is not str or value not in self.values:
            raise MessageError("not one of the allowed strings")
        return value


class Null(Check):
    def dec_plain(self, value: Any) -> Any:
        if value is not None:
            raise MessageError("expected null")
        return None


class Bytes(Check):
    def __init__(self, limit: int) -> None:
        self.limit = limit

    def enc(self, value: Any, blob: Blob) -> Any:
        if not isinstance(value, (bytes, bytearray)) or len(value) > self.limit:
            raise MessageError("expected bytes of bounded length")
        return blob.add(bytes(value))

    def dec(self, value: Any, blob: Blob) -> Any:
        return blob.take(value, self.limit)


class Opt(Check):
    """``None`` or what ``check`` allows."""

    def __init__(self, check: Check) -> None:
        self.check = check

    def enc(self, value: Any, blob: Blob) -> Any:
        return None if value is None else self.check.enc(value, blob)

    def dec(self, value: Any, blob: Blob) -> Any:
        return None if value is None else self.check.dec(value, blob)


class List(Check):
    def __init__(self, item: Check, limit: int) -> None:
        self.item = item
        self.limit = limit

    def _check(self, value: Any) -> None:
        if not isinstance(value, (list, tuple)) or len(value) > self.limit:
            raise MessageError("expected a list of bounded length")

    def enc(self, value: Any, blob: Blob) -> Any:
        self._check(value)
        return [self.item.enc(v, blob) for v in value]

    def dec(self, value: Any, blob: Blob) -> Any:
        self._check(value)
        return [self.item.dec(v, blob) for v in value]


class Tup(Check):
    """A list with a fixed shape."""

    def __init__(self, *items: Check) -> None:
        self.items = items

    def _check(self, value: Any) -> None:
        if not isinstance(value, (list, tuple)) or len(value) != len(self.items):
            raise MessageError("expected a list of fixed length")

    def enc(self, value: Any, blob: Blob) -> Any:
        self._check(value)
        return [c.enc(v, blob) for c, v in zip(self.items, value, strict=True)]

    def dec(self, value: Any, blob: Blob) -> Any:
        self._check(value)
        return [c.dec(v, blob) for c, v in zip(self.items, value, strict=True)]


class Obj(Check):
    """A dictionary with exactly these keys (``optional`` ones may be absent).

    ``also`` is called with the decoded dictionary to check the fields against
    each other.
    """

    def __init__(
        self,
        fields: dict[str, Check],
        *,
        optional: frozenset[str] = frozenset(),
        also: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.fields = fields
        self.optional = optional
        self.also = also

    def _check(self, value: Any) -> None:
        if not isinstance(value, dict):
            raise MessageError("expected an object")
        if value.keys() - self.fields.keys():
            raise MessageError("unknown field")
        if self.fields.keys() - value.keys() - self.optional:
            raise MessageError("missing field")

    def enc(self, value: Any, blob: Blob) -> Any:
        self._check(value)
        if self.also is not None:
            self.also(value)
        # In the order of the schema, which is the order the bytes are read in.
        return {
            name: check.enc(value[name], blob)
            for name, check in self.fields.items()
            if name in value
        }

    def dec(self, value: Any, blob: Blob) -> Any:
        self._check(value)
        result = {
            name: check.dec(value[name], blob)
            for name, check in self.fields.items()
            if name in value
        }
        if self.also is not None:
            self.also(result)
        return result
