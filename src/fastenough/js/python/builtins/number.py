"""Number objects (``sec-number-objects``).

``toFixed``, ``toExponential`` and ``toPrecision`` work on the exact value of
the double, as integers, so that "the larger n" of two equally close ones is
the one the specification asks for.
"""

from __future__ import annotations

import math
from typing import Any

from fastenough.js.api.values import BigInt, Undefined
from fastenough.js.python.runtime import conversions, numbers, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.exotics import PrimitiveObject
from fastenough.js.python.runtime.functions import arg

from ._install import constructor, method

MAX_SAFE_INTEGER = 2.0**53 - 1


def number_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number-constructor-number-value``."""
    number = 0.0
    if args:
        primitive = yield conversions.to_numeric(args[0])
        if type(primitive) is BigInt:
            try:
                number = float(int(primitive))
            except OverflowError:
                number = numbers.INF if primitive > 0 else -numbers.INF
        else:
            number = primitive
    if new_target is Undefined:
        return number
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%Number.prototype%"
    )
    return PrimitiveObject(prototype, number, "Number")


def is_finite(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.isfinite``."""
    value = arg(args, 0)
    return type(value) is float and math.isfinite(value)


def is_integer(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.isinteger``."""
    value = arg(args, 0)
    return type(value) is float and value.is_integer()


def is_nan(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.isnan``."""
    value = arg(args, 0)
    return type(value) is float and math.isnan(value)


def is_safe_integer(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.issafeinteger``."""
    value = arg(args, 0)
    return (
        type(value) is float and value.is_integer() and abs(value) <= MAX_SAFE_INTEGER
    )


def this_number_value(value: Any) -> float:
    """``ThisNumberValue`` (``sec-thisnumbervalue``)."""
    if type(value) is float:
        return value
    if isinstance(value, PrimitiveObject) and type(value.primitive) is float:
        return value.primitive
    raise throw_type_error("Not a number")


def _rounded(x: float, k: int) -> int:
    """``x * 10**k`` rounded to an integer, halves up; ``x`` is not negative."""
    num, den = x.as_integer_ratio()
    if k >= 0:
        num *= 10**k
    else:
        den *= 10**-k
    return (2 * num + den) // (2 * den)


def _exponent(x: float) -> int:
    """The ``e`` with ``10**e <= x < 10**(e + 1)``, for positive finite ``x``."""
    num, den = x.as_integer_ratio()
    e = len(str(num)) - len(str(den))
    below = num < den * 10**e if e >= 0 else num * 10**-e < den
    return e - 1 if below else e


def _significant(x: float, count: int) -> tuple[str, int]:
    """``count`` digits of positive ``x`` and the exponent of the first."""
    e = _exponent(x)
    n = _rounded(x, count - 1 - e)
    if n >= 10**count:
        n //= 10
        e += 1
    return str(n), e


def _exponential_form(digits: str, e: int) -> str:
    if len(digits) > 1:
        digits = digits[0] + "." + digits[1:]
    return f"{digits}e{'+' if e >= 0 else '-'}{abs(e)}"


def to_exponential(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.prototype.toexponential``."""
    x = this_number_value(this)
    fraction_digits = arg(args, 0)
    f = yield conversions.to_integer_or_infinity(fraction_digits)
    if not math.isfinite(x):
        return numbers.number_to_string(x)
    if not 0 <= f <= 100:
        raise throw_range_error("toExponential() argument must be between 0 and 100")
    sign = ""
    if x < 0:
        sign, x = "-", -x
    if fraction_digits is Undefined:
        if x == 0:
            digits, e = "0", 0
        else:
            # The shortest digits that round-trip.
            text = repr(x)
            mantissa, _, exponent = text.partition("e")
            whole, _, fraction = mantissa.partition(".")
            joined = whole + fraction
            stripped = joined.lstrip("0")
            e = len(whole) - (len(joined) - len(stripped)) + int(exponent or 0) - 1
            digits = stripped.rstrip("0")
    elif x == 0:
        digits, e = "0" * (int(f) + 1), 0
    else:
        digits, e = _significant(x, int(f) + 1)
    return sign + _exponential_form(digits, e)


def to_fixed(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.prototype.tofixed``."""
    x = this_number_value(this)
    f = yield conversions.to_integer_or_infinity(arg(args, 0))
    if not 0 <= f <= 100:
        raise throw_range_error("toFixed() digits argument must be between 0 and 100")
    if not math.isfinite(x):
        return numbers.number_to_string(x)
    f = int(f)
    sign = ""
    if x < 0:
        sign, x = "-", -x
    if x >= 1e21:
        return sign + numbers.number_to_string(x)
    digits = str(_rounded(x, f))
    if f:
        digits = digits.rjust(f + 1, "0")
        digits = digits[:-f] + "." + digits[-f:]
    return sign + digits


def to_precision(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.prototype.toprecision``."""
    x = this_number_value(this)
    precision = arg(args, 0)
    if precision is Undefined:
        return numbers.number_to_string(x)
    p = yield conversions.to_integer_or_infinity(precision)
    if not math.isfinite(x):
        return numbers.number_to_string(x)
    if not 1 <= p <= 100:
        raise throw_range_error("toPrecision() argument must be between 1 and 100")
    p = int(p)
    sign = ""
    if x < 0:
        sign, x = "-", -x
    digits, e = ("0" * p, 0) if x == 0 else _significant(x, p)
    if e < -6 or e >= p:
        return sign + _exponential_form(digits, e)
    if e == p - 1:
        return sign + digits
    if e >= 0:
        return f"{sign}{digits[: e + 1]}.{digits[e + 1 :]}"
    return f"{sign}0.{'0' * -(e + 1)}{digits}"


def to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.prototype.tostring``."""
    x = this_number_value(this)
    radix = arg(args, 0)
    r = 10.0
    if radix is not Undefined:
        r = yield conversions.to_integer_or_infinity(radix)
    if not 2 <= r <= 36:
        raise throw_range_error("toString() radix must be between 2 and 36")
    return numbers.number_to_string(x, int(r))


def to_locale_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.prototype.tolocalestring``: without ``Intl``, the same
    as ``toString``.
    """
    return numbers.number_to_string(this_number_value(this))


def value_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-number.prototype.valueof``."""
    return this_number_value(this)


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%Number.prototype%"]
    number = constructor(realm, "Number", number_constructor, 1, prototype)
    for name, value in (
        ("EPSILON", 2.0**-52),
        ("MAX_SAFE_INTEGER", MAX_SAFE_INTEGER),
        ("MAX_VALUE", 1.7976931348623157e308),
        ("MIN_SAFE_INTEGER", -MAX_SAFE_INTEGER),
        ("MIN_VALUE", 5e-324),
        ("NaN", numbers.NAN),
        ("NEGATIVE_INFINITY", -numbers.INF),
        ("POSITIVE_INFINITY", numbers.INF),
    ):
        number.properties[name] = PropertyDescriptor(value, False, False, False)
    for name, behaviour in (
        ("isFinite", is_finite),
        ("isInteger", is_integer),
        ("isNaN", is_nan),
        ("isSafeInteger", is_safe_integer),
    ):
        method(realm, number, name, behaviour, 1)
    # The same function objects as the globals.
    for name in ("parseFloat", "parseInt"):
        number.define_hidden(name, realm.global_object.properties[name].value)
    for name, behaviour, length in (
        ("toExponential", to_exponential, 1),
        ("toFixed", to_fixed, 1),
        ("toLocaleString", to_locale_string, 0),
        ("toPrecision", to_precision, 1),
        ("toString", to_string, 1),
        ("valueOf", value_of, 0),
    ):
        method(realm, prototype, name, behaviour, length)
