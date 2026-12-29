"""The operators on values (``sec-applystringornumericbinaryoperator`` and
the relational and equality operators). Each takes two values and gives a
value, or a generator where it can run JS.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastenough.js.api.strings import from_code_units
from fastenough.js.api.values import BigInt, Undefined
from fastenough.js.python.runtime import bigints, comparison, conversions, numbers
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.operations import (
    instanceof_now,
    instanceof_operator,
)
from fastenough.js.python.runtime.strings import check_string_length

from .references import key_text

__all__ = ["BINARY"]


def _mixed() -> Any:
    return throw_type_error(
        "Cannot mix BigInt and other types, use explicit conversions"
    )


def _numeric(
    left: Any, right: Any, number: Callable[..., Any], bigint: Callable[..., Any]
) -> Any:
    left = yield conversions.to_numeric(left)
    right = yield conversions.to_numeric(right)
    if type(left) is float and type(right) is float:
        return number(left, right)
    if type(left) is BigInt and type(right) is BigInt:
        return bigint(left, right)
    raise _mixed()


def _arithmetic(number: Callable[..., Any], bigint: Callable[..., Any]) -> Any:
    def apply(left: Any, right: Any) -> Any:
        if type(left) is float and type(right) is float:
            return number(left, right)
        return _numeric(left, right, number, bigint)

    return apply


def _concat(left: str, right: str) -> str:
    check_string_length(len(left) + len(right))
    return left + right


def add(left: Any, right: Any) -> Any:
    kind = type(left)
    if kind is type(right):
        if kind is float:
            return left + right
        if kind is str:
            return _concat(left, right)
    return _add(left, right)


def _add(left: Any, right: Any) -> Any:
    left = yield conversions.to_primitive(left)
    right = yield conversions.to_primitive(right)
    if type(left) is str or type(right) is str:
        left = yield conversions.to_string(left)
        right = yield conversions.to_string(right)
        return _concat(left, right)
    return (yield _numeric(left, right, numbers.add, bigints.add))


def _compare(swap: bool, negate: bool, floats: Callable[..., bool]) -> Any:
    def apply(left: Any, right: Any) -> Any:
        if type(left) is float and type(right) is float:
            return floats(left, right)
        return _relational(left, right, swap, negate)

    return apply


def _relational(left: Any, right: Any, swap: bool, negate: bool) -> Any:
    if swap:
        result = yield comparison.is_less_than(right, left, False)
    else:
        result = yield comparison.is_less_than(left, right, True)
    if negate:  # <= and >=
        return not (result is Undefined or result)
    return False if result is Undefined else result


def loosely_equal(left: Any, right: Any) -> Any:
    if comparison.same_type(left, right):
        return comparison.is_strictly_equal(left, right)
    return comparison.is_loosely_equal(left, right)


def loosely_unequal(left: Any, right: Any) -> Any:
    if comparison.same_type(left, right):
        return not comparison.is_strictly_equal(left, right)
    return _negated(left, right)


def _negated(left: Any, right: Any) -> Any:
    return not (yield comparison.is_loosely_equal(left, right))


def strictly_unequal(left: Any, right: Any) -> bool:
    return not comparison.is_strictly_equal(left, right)


def instance_of(left: Any, right: Any) -> Any:
    """The ``instanceof`` operator."""
    result = instanceof_now(left, right)
    return instanceof_operator(left, right) if result is None else result


def has_property_in(left: Any, right: Any) -> Any:
    """The ``in`` operator."""
    if not isinstance(right, JSObject):
        target = from_code_units(right) if type(right) is str else key_text(right)
        raise throw_type_error(
            f"Cannot use 'in' operator to search for '{key_text(left)}' in {target}"
        )
    key = yield conversions.to_property_key(left)
    return (yield right.has_property(key))


BINARY: dict[str, Callable[[Any, Any], Any]] = {
    "+": add,
    "-": _arithmetic(numbers.subtract, bigints.subtract),
    "*": _arithmetic(numbers.multiply, bigints.multiply),
    "/": _arithmetic(numbers.divide, bigints.divide),
    "%": _arithmetic(numbers.remainder, bigints.remainder),
    "**": _arithmetic(numbers.exponentiate, bigints.exponentiate),
    "<<": _arithmetic(numbers.left_shift, bigints.left_shift),
    ">>": _arithmetic(numbers.signed_right_shift, bigints.signed_right_shift),
    ">>>": _arithmetic(numbers.unsigned_right_shift, bigints.unsigned_right_shift),
    "&": _arithmetic(numbers.bitwise_and, bigints.bitwise_and),
    "^": _arithmetic(numbers.bitwise_xor, bigints.bitwise_xor),
    "|": _arithmetic(numbers.bitwise_or, bigints.bitwise_or),
    "<": _compare(False, False, float.__lt__),
    ">": _compare(True, False, float.__gt__),
    "<=": _compare(True, True, float.__le__),
    ">=": _compare(False, True, float.__ge__),
    "==": loosely_equal,
    "!=": loosely_unequal,
    "===": comparison.is_strictly_equal,
    "!==": strictly_unequal,
    "in": has_property_in,
    "instanceof": instance_of,
}
