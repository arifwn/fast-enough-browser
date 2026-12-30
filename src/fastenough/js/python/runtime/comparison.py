"""Testing and comparison operations (ECMA-262 7.2)."""

from __future__ import annotations

import math
from collections.abc import Generator
from typing import Any

from fastenough.js.api.values import BigInt, Null, Undefined

from . import bigints, conversions, objects, surrounding
from .samevalue import same_value, same_value_non_number
from .symbols import Symbol

__all__ = [
    "is_array",
    "is_callable",
    "is_constructor",
    "is_integral_number",
    "is_less_than",
    "is_loosely_equal",
    "is_property_key",
    "is_strictly_equal",
    "same_type",
    "same_value",
    "same_value_non_number",
    "same_value_zero",
]


def is_callable(value: Any) -> bool:
    """``IsCallable`` (``sec-iscallable``)."""
    return isinstance(value, objects.JSObject) and value.call is not None


def is_constructor(value: Any) -> bool:
    """``IsConstructor`` (``sec-isconstructor``)."""
    return isinstance(value, objects.JSObject) and value.construct is not None


def is_array(value: Any) -> bool:
    """``IsArray`` (``sec-isarray``); ``TypeError`` for a revoked proxy.

    It sees through a chain of proxies with a loop, charged to the budget.
    """
    from . import proxy  # it imports this module

    links = 0
    while isinstance(value, proxy.ProxyObject):
        value = value.validate()[0]
        links += 1
    if links >= 1000:
        surrounding.current_agent().charge(links)
    return isinstance(value, objects.JSObject) and value.builtin_tag == "Array"


def is_property_key(value: Any) -> bool:
    """``IsPropertyKey`` (``sec-ispropertykey``)."""
    return type(value) is str or isinstance(value, Symbol)


def is_integral_number(value: Any) -> bool:
    """``IsIntegralNumber`` (``sec-isintegralnumber``)."""
    return type(value) is float and value.is_integer()


def _kind(value: Any) -> type:
    if isinstance(value, objects.JSObject):
        return objects.JSObject
    return type(value)


def same_type(x: Any, y: Any) -> bool:
    """``SameType`` (``sec-sametype``)."""
    return _kind(x) is _kind(y)


def same_value_zero(x: Any, y: Any) -> bool:
    """``SameValueZero`` (``sec-samevaluezero``)."""
    if type(x) is float:
        return type(y) is float and (x == y or (math.isnan(x) and math.isnan(y)))
    return same_value_non_number(x, y)


def is_strictly_equal(x: Any, y: Any) -> bool:
    """``IsStrictlyEqual`` (``sec-isstrictlyequal``)."""
    kind = type(x)
    if kind is float:
        return type(y) is float and x == y
    if x is y:
        return True
    if kind is str:
        return type(y) is str and x == y
    return same_type(x, y) and same_value_non_number(x, y)


def is_loosely_equal(x: Any, y: Any) -> Generator[Any, Any, bool]:
    """``IsLooselyEqual`` (``sec-islooselyequal``)."""
    while True:
        if same_type(x, y):
            return is_strictly_equal(x, y)
        if (x is Null and y is Undefined) or (x is Undefined and y is Null):
            return True
        tx, ty = type(x), type(y)
        if tx is float and ty is str:
            y = conversions.string_to_number(y)
        elif tx is str and ty is float:
            x = conversions.string_to_number(x)
        elif tx is BigInt and ty is str:
            n = bigints.string_to_bigint(y)
            return n is not None and x == n
        elif tx is str and ty is BigInt:
            x, y = y, x
        elif tx is bool:
            x = 1.0 if x else 0.0
        elif ty is bool:
            y = 1.0 if y else 0.0
        elif _is_primitive_operand(x) and isinstance(y, objects.JSObject):
            y = yield conversions.to_primitive(y)
        elif _is_primitive_operand(y) and isinstance(x, objects.JSObject):
            x = yield conversions.to_primitive(x)
        elif (tx is BigInt and ty is float) or (tx is float and ty is BigInt):
            return x == y  # exact in Python; NaN and infinities are unequal
        else:
            return False


def _is_primitive_operand(value: Any) -> bool:
    return type(value) in (float, str, BigInt) or isinstance(value, Symbol)


def is_less_than(x: Any, y: Any, left_first: bool = True) -> Generator[Any, Any, Any]:
    """``IsLessThan`` (``sec-islessthan``): a bool, or ``undefined``."""
    if left_first:
        px = yield conversions.to_primitive(x, "number")
        py = yield conversions.to_primitive(y, "number")
    else:
        py = yield conversions.to_primitive(y, "number")
        px = yield conversions.to_primitive(x, "number")
    if type(px) is str and type(py) is str:
        return px < py  # code unit order
    if type(px) is BigInt and type(py) is str:
        ny = bigints.string_to_bigint(py)
        return Undefined if ny is None else px < ny
    if type(px) is str and type(py) is BigInt:
        nx = bigints.string_to_bigint(px)
        return Undefined if nx is None else nx < py
    nx = yield conversions.to_numeric(px)
    ny = yield conversions.to_numeric(py)
    if (type(nx) is float and math.isnan(nx)) or (type(ny) is float and math.isnan(ny)):
        return Undefined
    return nx < ny
