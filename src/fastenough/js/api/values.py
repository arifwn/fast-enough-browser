"""The values that cross ``js.api`` and are not plain Python (ADR 0040, "Values")."""

from __future__ import annotations

from typing import Any, Final

__all__ = [
    "BigInt",
    "Null",
    "NullType",
    "Object",
    "Symbol",
    "Undefined",
    "UndefinedType",
]


class UndefinedType:
    """The type of :data:`Undefined`, the JS ``undefined``. There is one value."""

    __slots__ = ()
    _instance: UndefinedType | None = None

    def __new__(cls) -> UndefinedType:  # noqa: PYI034
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "js.Undefined"

    def __bool__(self) -> bool:
        return False

    def __reduce__(self) -> str:
        return "Undefined"


class NullType:
    """The type of :data:`Null`, the JS ``null``. There is one value."""

    __slots__ = ()
    _instance: NullType | None = None

    def __new__(cls) -> NullType:  # noqa: PYI034
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "js.Null"

    def __bool__(self) -> bool:
        return False

    def __reduce__(self) -> str:
        return "Null"


Undefined: Final[UndefinedType] = UndefinedType()
Null: Final[NullType] = NullType()


class BigInt(int):
    """A JS BigInt. Arithmetic on it gives plain ``int``, so wrap the result."""

    __slots__ = ()

    def __repr__(self) -> str:
        return f"js.BigInt({int.__repr__(self)})"

    __str__ = int.__repr__


class Object:
    """A handle to a JS object, valid only in the agent that made it.

    Two handles are equal when they refer to the same JS object; each value
    that comes out of the engine may be a new handle.
    """

    __slots__ = ()

    def get(self, key: Any) -> Any:
        """``object[key]``, running getters."""
        raise NotImplementedError

    def set(self, key: Any, value: Any) -> None:
        """``object[key] = value`` in strict mode: a refused write throws."""
        raise NotImplementedError

    def has(self, key: Any) -> bool:
        """``key in object``."""
        raise NotImplementedError

    def delete(self, key: Any) -> bool:
        """``delete object[key]``, giving whether it succeeded."""
        raise NotImplementedError

    def keys(self) -> list[str]:
        """``Object.keys(object)``: its own enumerable string keys."""
        raise NotImplementedError

    def call(self, this: Any = None, *args: Any) -> Any:
        """Call the function with ``this`` and ``args``."""
        raise NotImplementedError

    def construct(self, *args: Any) -> Any:
        """``new object(...args)``."""
        raise NotImplementedError

    @property
    def is_callable(self) -> bool:
        """Whether this is a function."""
        raise NotImplementedError


class Symbol:
    """A JS symbol, valid only in its agent (the well-known ones everywhere)."""

    __slots__ = ()

    @property
    def description(self) -> str | None:
        """The description given when the symbol was made, or ``None``."""
        raise NotImplementedError
