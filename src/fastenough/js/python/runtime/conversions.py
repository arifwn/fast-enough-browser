"""Type conversion (ECMA-262 7.1).

What can run JS (``valueOf``, ``toString``, ``@@toPrimitive``) is a generator
for the driver. ``to_boolean``, ``to_object`` and
``canonical_numeric_index_string`` never do and are plain functions.
"""

from __future__ import annotations

import math
from collections.abc import Generator
from typing import Any

from fastenough.js.api.values import BigInt, Null, Undefined

from . import bigints, exotics, objects, operations
from .errors import throw_range_error, throw_syntax_error, throw_type_error
from .numbers import (
    NAN,
    number_to_string,
    string_to_number,
    to_int32_value,
    to_uint32_value,
)
from .surrounding import current_realm
from .symbols import TO_PRIMITIVE, Symbol

Conversion = Generator[Any, Any, Any]
MAX_SAFE_INTEGER = 2.0**53 - 1


def to_primitive(value: Any, preferred_type: str | None = None) -> Conversion:
    """``ToPrimitive`` (``sec-toprimitive``); the hint is ``"string"``,
    ``"number"`` or ``None``.
    """
    if not isinstance(value, objects.JSObject):
        return value
    exotic = yield operations.get_method(value, TO_PRIMITIVE)
    if exotic is not Undefined:
        result = yield exotic.call(value, [preferred_type or "default"])
        if not isinstance(result, objects.JSObject):
            return result
        raise throw_type_error("Cannot convert object to primitive value")
    return (yield ordinary_to_primitive(value, preferred_type or "number"))


def ordinary_to_primitive(obj: Any, hint: str) -> Conversion:
    """``OrdinaryToPrimitive`` (``sec-ordinarytoprimitive``)."""
    names = ("toString", "valueOf") if hint == "string" else ("valueOf", "toString")
    for name in names:
        method = yield obj.get(name, obj)
        if isinstance(method, objects.JSObject) and method.call is not None:
            result = yield method.call(obj, [])
            if not isinstance(result, objects.JSObject):
                return result
    raise throw_type_error("Cannot convert object to primitive value")


def to_boolean(value: Any) -> bool:
    """``ToBoolean`` (``sec-toboolean``)."""
    kind = type(value)
    if kind is bool:
        return value
    if value is Undefined or value is Null:
        return False
    if kind is float:
        return not (value == 0 or math.isnan(value))
    if kind is str or kind is BigInt:
        return bool(value)
    return True  # symbols and objects ([[IsHTMLDDA]] comes with webapi)


def to_numeric(value: Any) -> Conversion:
    """``ToNumeric`` (``sec-tonumeric``): a Number or a BigInt."""
    if type(value) is float:
        return value
    primitive = yield to_primitive(value, "number")
    if type(primitive) is BigInt:
        return primitive
    return (yield to_number(primitive))


def to_number(value: Any) -> Conversion:
    """``ToNumber`` (``sec-tonumber``)."""
    kind = type(value)
    if kind is float:
        return value
    if kind is str:
        return string_to_number(value)
    if kind is bool:
        return 1.0 if value else 0.0
    if value is Undefined:
        return NAN
    if value is Null:
        return 0.0
    if kind is BigInt:
        raise throw_type_error("Cannot convert a BigInt value to a number")
    if isinstance(value, Symbol):
        raise throw_type_error("Cannot convert a Symbol value to a number")
    primitive = yield to_primitive(value, "number")
    return (yield to_number(primitive))


def to_integer_or_infinity(value: Any) -> Conversion:
    """``ToIntegerOrInfinity`` (``sec-tointegerorinfinity``), as a ``float``
    that is never ``-0``.
    """
    number = yield to_number(value)
    if math.isnan(number) or number == 0:
        return 0.0
    if math.isinf(number):
        return number
    return float(math.trunc(number)) + 0.0


def to_int32(value: Any) -> Conversion:
    """``ToInt32``; the integer conversions give ``int``."""
    return to_int32_value((yield to_number(value)))


def to_uint32(value: Any) -> Conversion:
    """``ToUint32``."""
    return to_uint32_value((yield to_number(value)))


def _modulo(number: float, bits: int, signed: bool) -> int:
    if not math.isfinite(number):
        return 0
    value = int(number) & ((1 << bits) - 1)
    if signed and value >= 1 << (bits - 1):
        value -= 1 << bits
    return value


def to_int16(value: Any) -> Conversion:
    """``ToInt16``."""
    return _modulo((yield to_number(value)), 16, True)


def to_uint16(value: Any) -> Conversion:
    """``ToUint16``."""
    return _modulo((yield to_number(value)), 16, False)


def to_int8(value: Any) -> Conversion:
    """``ToInt8``."""
    return _modulo((yield to_number(value)), 8, True)


def to_uint8(value: Any) -> Conversion:
    """``ToUint8``."""
    return _modulo((yield to_number(value)), 8, False)


def to_uint8_clamp(value: Any) -> Conversion:
    """``ToUint8Clamp``: halves round to even."""
    number = yield to_number(value)
    if math.isnan(number) or number <= 0:
        return 0
    if number >= 255:
        return 255
    return round(number)


def to_big_int(value: Any) -> Conversion:
    """``ToBigInt`` (``sec-tobigint``)."""
    primitive = yield to_primitive(value, "number")
    kind = type(primitive)
    if kind is BigInt:
        return primitive
    if kind is bool:
        return BigInt(primitive)
    if kind is str:
        result = bigints.string_to_bigint(primitive)
        if result is None:
            raise throw_syntax_error("Cannot convert string to a BigInt")
        return result
    raise throw_type_error("Cannot convert value to a BigInt")


def to_big_int64(value: Any) -> Conversion:
    """``ToBigInt64``."""
    n = int((yield to_big_int(value))) & 0xFFFFFFFFFFFFFFFF
    return BigInt(n - (1 << 64) if n >= 1 << 63 else n)


def to_big_uint64(value: Any) -> Conversion:
    """``ToBigUint64``."""
    return BigInt(int((yield to_big_int(value))) & 0xFFFFFFFFFFFFFFFF)


def to_string(value: Any) -> Conversion:
    """``ToString`` (``sec-tostring``)."""
    kind = type(value)
    if kind is str:
        return value
    if kind is float:
        return number_to_string(value)
    if kind is bool:
        return "true" if value else "false"
    if value is Undefined:
        return "undefined"
    if value is Null:
        return "null"
    if kind is BigInt:
        return bigints.bigint_to_string(value)
    if isinstance(value, Symbol):
        raise throw_type_error("Cannot convert a Symbol value to a string")
    primitive = yield to_primitive(value, "string")
    return (yield to_string(primitive))


def to_object(value: Any, realm: Any = None) -> Any:
    """``ToObject`` (``sec-toobject``)."""
    if isinstance(value, objects.JSObject):
        return value
    if value is Undefined or value is Null:
        raise throw_type_error("Cannot convert undefined or null to object", realm)
    intrinsics = (realm or current_realm()).intrinsics
    kind = type(value)
    if kind is str:
        return exotics.StringObject(intrinsics["%String.prototype%"], value)
    if kind is bool:
        name, tag = "Boolean", "Boolean"
    elif kind is float:
        name, tag = "Number", "Number"
    elif kind is BigInt:
        name, tag = "BigInt", "Object"
    else:
        name, tag = "Symbol", "Object"
    return exotics.PrimitiveObject(intrinsics[f"%{name}.prototype%"], value, tag)


def to_property_key(value: Any) -> Conversion:
    """``ToPropertyKey`` (``sec-topropertykey``)."""
    if type(value) is str:
        return value
    key = yield to_primitive(value, "string")
    if isinstance(key, Symbol):
        return key
    return (yield to_string(key))


def to_length(value: Any) -> Conversion:
    """``ToLength`` (``sec-tolength``), as an ``int``."""
    length = yield to_integer_or_infinity(value)
    if length <= 0:
        return 0
    return int(min(length, MAX_SAFE_INTEGER))


def to_index(value: Any) -> Conversion:
    """``ToIndex`` (``sec-toindex``), as an ``int``."""
    integer = yield to_integer_or_infinity(value)
    if not 0 <= integer <= MAX_SAFE_INTEGER:
        raise throw_range_error("Invalid index")
    return int(integer)


def canonical_numeric_index_string(argument: str) -> float | None:
    """``CanonicalNumericIndexString``; ``None`` for undefined."""
    if argument == "-0":
        return -0.0
    number = string_to_number(argument)
    return number if number_to_string(number) == argument else None
