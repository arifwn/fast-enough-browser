"""The BigInt type's operations (``sec-numeric-types-bigint``). Nothing here
runs JS.

Every result is wrapped in ``BigInt``, since ``int`` arithmetic gives ``int``.
Results are held to ``MAX_BITS``, because one huge operation would never come
back to the step check. Python limits decimal conversion to 4300 digits, so
long conversions are done in pieces.
"""

from __future__ import annotations

from fastenough.js.api.values import BigInt

from .errors import throw_range_error, throw_type_error
from .numbers import _DIGITS, WHITESPACE

#: Every operation on numbers this size takes under a second, on CPython 3.11
#: too (16 times as many bits made one division take 95 s), so that Stop works.
MAX_BITS = 1 << 20
_CHUNK = 3000  # digits, well under Python's limit


def _checked(value: int) -> BigInt:
    if value.bit_length() > MAX_BITS:
        raise throw_range_error("Maximum BigInt size exceeded")
    return BigInt(value)


def _digits_to_int(digits: str, radix: int) -> int:
    if len(digits) <= _CHUNK:
        return int(digits, radix)
    half = len(digits) // 2
    high = _digits_to_int(digits[:-half], radix)
    return high * radix**half + _digits_to_int(digits[-half:], radix)


def string_to_bigint(text: str) -> BigInt | None:
    """``StringToBigInt`` (``sec-stringtobigint``); ``None`` if not one."""
    text = text.strip(WHITESPACE)
    if not text:
        return BigInt(0)
    radix = 10
    sign = 1
    if text[:2].lower() in ("0x", "0o", "0b"):
        radix = {"x": 16, "o": 8, "b": 2}[text[1].lower()]
        text = text[2:]
    elif text[0] in "+-":
        sign = -1 if text[0] == "-" else 1
        text = text[1:]
    valid = _DIGITS[:radix]
    if not text or not all(c.isascii() and c.lower() in valid for c in text):
        return None
    text = text.lstrip("0") or "0"
    if len(text) * (radix.bit_length() - 1) > MAX_BITS:
        raise throw_range_error("Maximum BigInt size exceeded")
    return _checked(sign * _digits_to_int(text, radix))


def _int_to_digits(value: int, radix: int) -> str:
    """The digits of a non-negative ``value``."""
    if value.bit_length() <= 2000:
        if radix == 10:
            return str(value)
        result = []
        while True:
            value, digit = divmod(value, radix)
            result.append(_DIGITS[digit])
            if not value:
                return "".join(reversed(result))
    # About half the digits: log(radix, 2) is at most radix.bit_length().
    half = value.bit_length() // radix.bit_length() // 2
    high, low = divmod(value, radix**half)
    return _int_to_digits(high, radix) + _int_to_digits(low, radix).rjust(half, "0")


def bigint_to_string(x: int, radix: int = 10) -> str:
    """``BigInt::toString`` (``sec-numeric-types-bigint-tostring``)."""
    if x < 0:
        return "-" + _int_to_digits(-int(x), radix)
    return _int_to_digits(int(x), radix)


def unary_minus(x: int) -> BigInt:
    return BigInt(-x)


def bitwise_not(x: int) -> BigInt:
    return BigInt(~x)


def add(x: int, y: int) -> BigInt:
    return _checked(int(x) + int(y))


def subtract(x: int, y: int) -> BigInt:
    return _checked(int(x) - int(y))


def multiply(x: int, y: int) -> BigInt:
    if x.bit_length() + y.bit_length() > MAX_BITS + 1:
        raise throw_range_error("Maximum BigInt size exceeded")
    return _checked(int(x) * int(y))


def divide(x: int, y: int) -> BigInt:
    """``BigInt::divide``: truncates toward zero."""
    if not y:
        raise throw_range_error("Division by zero")
    quotient = abs(int(x)) // abs(int(y))
    return BigInt(quotient if (x < 0) == (y < 0) else -quotient)


def remainder(x: int, y: int) -> BigInt:
    """``BigInt::remainder``: the sign of the dividend."""
    if not y:
        raise throw_range_error("Division by zero")
    result = abs(int(x)) % abs(int(y))
    return BigInt(-result if x < 0 else result)


def exponentiate(x: int, y: int) -> BigInt:
    if y < 0:
        raise throw_range_error("Exponent must be non-negative")
    if abs(x) > 1 and (abs(x).bit_length() - 1) * int(y) > MAX_BITS:
        raise throw_range_error("Maximum BigInt size exceeded")
    if abs(x) <= 1:
        return BigInt(int(x) ** (int(y) if y < 3 else 2 + int(y) % 2))
    return _checked(int(x) ** int(y))


def left_shift(x: int, y: int) -> BigInt:
    if not x:
        return BigInt(0)
    if y < 0:
        return BigInt(int(x) >> min(-int(y), MAX_BITS + 1))
    if x.bit_length() + int(y) > MAX_BITS:
        raise throw_range_error("Maximum BigInt size exceeded")
    return BigInt(int(x) << int(y))


def signed_right_shift(x: int, y: int) -> BigInt:
    return left_shift(x, -int(y))


def unsigned_right_shift(x: int, y: int) -> BigInt:
    raise throw_type_error("BigInts have no unsigned right shift")


def less_than(x: int, y: int) -> bool:
    return x < y


def equal(x: int, y: int) -> bool:
    return x == y


def bitwise_and(x: int, y: int) -> BigInt:
    return BigInt(int(x) & int(y))


def bitwise_xor(x: int, y: int) -> BigInt:
    return BigInt(int(x) ^ int(y))


def bitwise_or(x: int, y: int) -> BigInt:
    return BigInt(int(x) | int(y))
