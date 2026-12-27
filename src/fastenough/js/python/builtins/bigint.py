"""BigInt objects (``sec-bigint-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import BigInt, Undefined
from fastenough.js.python.runtime import bigints, conversions
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.exotics import PrimitiveObject
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.symbols import TO_STRING_TAG

from ._install import constructor, method


def bigint_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-bigint-constructor-number-value``."""
    if new_target is not Undefined:
        raise throw_type_error("BigInt is not a constructor")
    primitive = yield conversions.to_primitive(arg(args, 0), "number")
    if type(primitive) is float:
        if not primitive.is_integer():
            raise throw_range_error("The number is not a safe integer")
        return BigInt(int(primitive))
    return (yield conversions.to_big_int(primitive))


def _operands(args: list[Any]) -> Any:
    bits = yield conversions.to_index(arg(args, 0))
    value = yield conversions.to_big_int(arg(args, 1))
    return bits, value


def as_int_n(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-bigint.asintn``. ``bits`` may be far larger than memory, so
    nothing of that size is built unless the value needs it.
    """
    bits, value = yield _operands(args)
    if value.bit_length() < bits:
        return value
    if not bits:
        return BigInt(0)
    result = int(value) & ((1 << bits) - 1)
    if result >> (bits - 1):
        result -= 1 << bits
    return BigInt(result)


def as_uint_n(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-bigint.asuintn``."""
    bits, value = yield _operands(args)
    if value >= 0 and value.bit_length() <= bits:
        return value
    if bits > bigints.MAX_BITS:
        raise throw_range_error("Maximum BigInt size exceeded")
    return BigInt(int(value) & ((1 << bits) - 1))


def this_bigint_value(value: Any) -> BigInt:
    """``ThisBigIntValue`` (``sec-thisbigintvalue``)."""
    if type(value) is BigInt:
        return value
    if isinstance(value, PrimitiveObject) and type(value.primitive) is BigInt:
        return value.primitive
    raise throw_type_error("Not a BigInt")


def to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-bigint.prototype.tostring``."""
    x = this_bigint_value(this)
    radix = arg(args, 0)
    r = 10.0
    if radix is not Undefined:
        r = yield conversions.to_integer_or_infinity(radix)
    if not 2 <= r <= 36:
        raise throw_range_error("toString() radix must be between 2 and 36")
    return bigints.bigint_to_string(x, int(r))


def to_locale_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-bigint.prototype.tolocalestring``: without ``Intl``, the same
    as ``toString``.
    """
    return bigints.bigint_to_string(this_bigint_value(this))


def value_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-bigint.prototype.valueof``."""
    return this_bigint_value(this)


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%BigInt.prototype%"]
    # Not callable with ``new``, but it has [[Construct]] for ``extends``.
    bigint = constructor(realm, "BigInt", bigint_constructor, 1, prototype)
    method(realm, bigint, "asIntN", as_int_n, 2)
    method(realm, bigint, "asUintN", as_uint_n, 2)
    method(realm, prototype, "toLocaleString", to_locale_string, 0)
    method(realm, prototype, "toString", to_string, 0)
    method(realm, prototype, "valueOf", value_of, 0)
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor(
        "BigInt", False, False, True
    )
