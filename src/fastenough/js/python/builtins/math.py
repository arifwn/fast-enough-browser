"""The ``Math`` object (``sec-math-object``).

The transcendental functions give what Python's ``math`` gives; the special
values (``NaN``, ``-0``, the infinities) are those of the specification.
"""

from __future__ import annotations

import math
import os
import random
import struct
from collections.abc import Callable
from typing import Any

from fastenough.js.python.runtime import conversions, numbers
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_agent
from fastenough.js.python.runtime.symbols import TO_STRING_TAG

from ._install import method

_INF = numbers.INF
_NAN = numbers.NAN


def _unary(fn: Callable[[float], float]) -> Callable[..., Any]:
    """A function of one Number."""

    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        return fn((yield conversions.to_number(arg(args, 0))))

    return behaviour


def _guarded(fn: Callable[[float], float]) -> Callable[[float], float]:
    """``fn`` with Python's domain errors as ``NaN`` and its overflows as the
    infinity of the argument's sign.
    """

    def apply(x: float) -> float:
        try:
            return fn(x)
        except ValueError:
            return _NAN
        except OverflowError:
            return math.copysign(_INF, x)

    return apply


def _cosh(x: float) -> float:
    try:
        return math.cosh(x)
    except OverflowError:
        return _INF


def _exp(x: float) -> float:
    try:
        return math.exp(x)
    except OverflowError:
        return _INF


def _log_like(fn: Callable[[float], float], pole: float) -> Callable[[float], float]:
    """A logarithm, ``-Infinity`` at ``pole`` and ``NaN`` below it."""

    def apply(x: float) -> float:
        if x == pole:
            return -_INF
        return _NAN if x < pole else fn(x)

    return apply


def _atanh(x: float) -> float:
    if x in (1.0, -1.0):
        return math.copysign(_INF, x)
    return _guarded(math.atanh)(x)


def _integral(fn: Callable[[float], int]) -> Callable[[float], float]:
    """``floor``, ``ceil`` or ``trunc``, keeping ``-0``."""

    def apply(x: float) -> float:
        if not math.isfinite(x) or x == 0:
            return x
        return math.copysign(float(fn(x)), x)

    return apply


def _round(x: float) -> float:
    """``sec-math.round``: halves go up."""
    if not math.isfinite(x) or x.is_integer():
        return x
    if 0 < x < 0.5:
        return 0.0
    if -0.5 <= x < 0:
        return -0.0
    n = math.floor(x)
    return float(n + 1 if x - n >= 0.5 else n)


def _sign(x: float) -> float:
    if math.isnan(x) or x == 0:
        return x
    return math.copysign(1.0, x)


def _clz32(x: float) -> float:
    return float(32 - numbers.to_uint32_value(x).bit_length())


def _narrow(format_: str) -> Callable[[float], float]:
    """Round to the nearest value of a narrower IEEE format, ties to even."""

    def apply(x: float) -> float:
        try:
            return struct.unpack(format_, struct.pack(format_, x))[0]
        except OverflowError:
            return math.copysign(_INF, x)

    return apply


UNARY: dict[str, Callable[[float], float]] = {
    "abs": math.fabs,
    "acos": _guarded(math.acos),
    "acosh": _guarded(math.acosh),
    "asin": _guarded(math.asin),
    "asinh": math.asinh,
    "atan": math.atan,
    "atanh": _atanh,
    "cbrt": math.cbrt,
    "ceil": _integral(math.ceil),
    "clz32": _clz32,
    "cos": _guarded(math.cos),
    "cosh": _cosh,
    "exp": _exp,
    "expm1": _guarded(math.expm1),
    "f16round": _narrow("<e"),
    "floor": _integral(math.floor),
    "fround": _narrow("<f"),
    "log": _log_like(math.log, 0.0),
    "log10": _log_like(math.log10, 0.0),
    "log1p": _log_like(math.log1p, -1.0),
    "log2": _log_like(math.log2, 0.0),
    "round": _round,
    "sign": _sign,
    "sin": _guarded(math.sin),
    "sinh": _guarded(math.sinh),
    "sqrt": _guarded(math.sqrt),
    "tan": _guarded(math.tan),
    "tanh": math.tanh,
    "trunc": _integral(math.trunc),
}


def _all_numbers(args: list[Any]) -> Any:
    """``ToNumber`` of every argument, before anything is compared."""
    values = []
    for value in args:
        values.append((yield conversions.to_number(value)))
    return values


def math_max(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-math.max``."""
    values = yield _all_numbers(args)
    highest = -_INF
    for number in values:
        if math.isnan(number):
            return number
        if number > highest or (
            number == 0 and highest == 0 and math.copysign(1.0, highest) < 0
        ):
            highest = number
    return highest


def math_min(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-math.min``."""
    values = yield _all_numbers(args)
    lowest = _INF
    for number in values:
        if math.isnan(number):
            return number
        if number < lowest or (
            number == 0 and lowest == 0 and math.copysign(1.0, number) < 0
        ):
            lowest = number
    return lowest


def hypot(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-math.hypot``."""
    values = yield _all_numbers(args)
    current_agent().charge(len(values) >> 10)
    return math.hypot(*values)  # infinity wins over NaN, as in JS


def math_atan2(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-math.atan2``."""
    y = yield conversions.to_number(arg(args, 0))
    x = yield conversions.to_number(arg(args, 1))
    return math.atan2(y, x)


def math_pow(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-math.pow``."""
    base = yield conversions.to_number(arg(args, 0))
    exponent = yield conversions.to_number(arg(args, 1))
    return numbers.exponentiate(base, exponent)


def imul(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-math.imul``."""
    a = yield conversions.to_uint32(arg(args, 0))
    b = yield conversions.to_uint32(arg(args, 1))
    product = (a * b) & 0xFFFFFFFF
    return float(product - (1 << 32) if product >= 1 << 31 else product)


def install(realm: Any) -> None:
    obj = JSObject(realm.intrinsics["%Object.prototype%"])
    realm.intrinsics["%Math%"] = obj
    realm.global_object.define_hidden("Math", obj)
    for name, value in (
        ("E", math.e),
        ("LN10", math.log(10.0)),
        ("LN2", math.log(2.0)),
        ("LOG10E", 1.0 / math.log(10.0)),
        ("LOG2E", 1.0 / math.log(2.0)),
        ("PI", math.pi),
        ("SQRT1_2", math.sqrt(0.5)),
        ("SQRT2", math.sqrt(2.0)),
    ):
        obj.properties[name] = PropertyDescriptor(value, False, False, False)
    obj.properties[TO_STRING_TAG] = PropertyDescriptor("Math", False, False, True)

    generator = random.Random(os.urandom(32))  # one per realm

    def math_random(this: Any, args: list[Any], new_target: Any) -> Any:
        """``sec-math.random``."""
        return generator.random()

    for name, fn in UNARY.items():
        method(realm, obj, name, _unary(fn), 1)
    for name, behaviour, length in (
        ("atan2", math_atan2, 2),
        ("hypot", hypot, 2),
        ("imul", imul, 2),
        ("max", math_max, 2),
        ("min", math_min, 2),
        ("pow", math_pow, 2),
        ("random", math_random, 0),
    ):
        method(realm, obj, name, behaviour, length)
