"""The Number type's operations (``sec-numeric-types-number``) and the string
forms of numbers. Numbers are always ``float``. Nothing here runs JS.
"""

from __future__ import annotations

import math
import re

__all__ = ["number_to_string", "parse_float", "parse_int", "string_to_number"]

#: ``WhiteSpace`` and ``LineTerminator``: what JS trims. Not ``str.strip``'s set.
WHITESPACE = (
    "\t\n\v\f\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)

_DECIMAL = re.compile(
    r"[+-]?(?:Infinity|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
)
_NON_DECIMAL = re.compile(r"0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+")
_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
NAN = float("nan")
INF = float("inf")


def _to_float(value: int) -> float:
    try:
        return float(value)
    except OverflowError:
        return INF if value > 0 else -INF


def string_to_number(text: str) -> float:
    """``StringToNumber`` (``sec-stringtonumber``)."""
    text = text.strip(WHITESPACE)
    if not text:
        return 0.0
    if _DECIMAL.fullmatch(text):
        return float(text)
    if _NON_DECIMAL.fullmatch(text):
        radix = {"x": 16, "o": 8, "b": 2}[text[1].lower()]
        return _to_float(int(text[2:], radix))
    return NAN


def parse_float(text: str) -> float:
    """The body of ``parseFloat`` (``sec-parsefloat-string``)."""
    match = _DECIMAL.match(text.lstrip(WHITESPACE))
    return NAN if match is None else float(match.group())


def parse_int(text: str, radix: int) -> float:
    """The body of ``parseInt`` (``sec-parseint-string-radix``) after the
    conversions: ``radix`` is ``ToInt32`` of the argument.
    """
    text = text.lstrip(WHITESPACE)
    sign = 1.0
    if text[:1] in ("+", "-"):
        sign = -1.0 if text[0] == "-" else 1.0
        text = text[1:]
    strip_prefix = True
    if radix != 0:
        if radix < 2 or radix > 36:
            return NAN
        strip_prefix = radix == 16
    else:
        radix = 10
    if strip_prefix and text[:2] in ("0x", "0X"):
        text = text[2:]
        radix = 16
    valid = _DIGITS[:radix]
    end = 0
    for char in text:
        if not (char.isascii() and char.lower() in valid):
            break
        end += 1
    if not end:
        return NAN
    digits = text[:end].lstrip("0")
    if not digits:
        return sign * 0.0
    if len(digits) > 1100:  # at least 2**1100, beyond any Number
        return sign * INF
    if radix == 10:
        return sign * float(digits)
    return sign * _to_float(int(digits, radix))


def number_to_string(x: float, radix: int = 10) -> str:
    """``Number::toString`` (``sec-numeric-types-number-tostring``)."""
    if math.isnan(x):
        return "NaN"
    if x == 0:
        return "0"
    if x < 0:
        return "-" + number_to_string(-x, radix)
    if x == INF:
        return "Infinity"
    if radix != 10:
        return _radix_to_string(x, radix)
    # The shortest digits that round-trip, which ``repr`` gives, then the
    # specification's placement of the decimal point.
    mantissa, _, exponent = repr(x).partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = whole + fraction
    stripped = digits.lstrip("0")
    n = len(whole) - (len(digits) - len(stripped)) + int(exponent or 0)
    digits = stripped.rstrip("0")
    k = len(digits)
    if k <= n <= 21:
        return digits + "0" * (n - k)
    if 0 < n <= 21:
        return digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return "0." + "0" * -n + digits
    e = n - 1
    tail = f"e+{e}" if e >= 0 else f"e-{-e}"
    if k == 1:
        return digits + tail
    return digits[0] + "." + digits[1:] + tail


def _radix_to_string(value: float, radix: int) -> str:
    """V8's ``DoubleToRadixCString``; the specification leaves the fraction's
    digits to the implementation. ``value`` is finite and positive.
    """
    integer = math.floor(value)
    fraction = value - integer
    delta = 0.5 * (math.nextafter(value, INF) - value)
    delta = max(math.nextafter(0.0, 1.0), delta)
    after: list[int] = []
    if fraction >= delta:
        while True:
            fraction *= radix
            delta *= radix
            digit = int(fraction)
            after.append(digit)
            fraction -= digit
            if (fraction > 0.5 or (fraction == 0.5 and digit & 1)) and (
                fraction + delta > 1
            ):
                # Round up, carrying into the integer part if need be.
                while after:
                    digit = after.pop()
                    if digit + 1 < radix:
                        after.append(digit + 1)
                        break
                else:
                    integer += 1
                break
            if fraction < delta:
                break
    before: list[str] = []
    while integer / radix >= 2.0**53:
        integer /= radix
        before.append("0")
    while True:
        remainder = math.fmod(integer, radix)
        before.append(_DIGITS[int(remainder)])
        integer = (integer - remainder) / radix
        if integer <= 0:
            break
    result = "".join(reversed(before))
    if after:
        result += "." + "".join(_DIGITS[d] for d in after)
    return result


def add(x: float, y: float) -> float:
    """``Number::add`` (``sec-numeric-types-number-add``)."""
    return x + y


def subtract(x: float, y: float) -> float:
    """``Number::subtract`` (``sec-numeric-types-number-subtract``)."""
    return x - y


def multiply(x: float, y: float) -> float:
    """``Number::multiply`` (``sec-numeric-types-number-multiply``)."""
    return x * y


def divide(x: float, y: float) -> float:
    """``Number::divide`` (``sec-numeric-types-number-divide``)."""
    if y != 0:
        return x / y
    if math.isnan(x) or x == 0:
        return NAN
    return math.copysign(INF, x) * math.copysign(1.0, y)


def remainder(x: float, y: float) -> float:
    """``Number::remainder`` (``sec-numeric-types-number-remainder``)."""
    if math.isnan(x) or math.isnan(y) or x in (INF, -INF) or y == 0:
        return NAN
    if y in (INF, -INF) or x == 0:
        return x
    return math.fmod(x, y)  # the sign of the dividend, as JS


def _is_odd(x: float) -> bool:
    return x.is_integer() and math.fmod(x, 2.0) != 0


def exponentiate(base: float, exponent: float) -> float:
    """``Number::exponentiate`` (``sec-numeric-types-number-exponentiate``)."""
    if math.isnan(exponent):
        return NAN
    if exponent == 0:
        return 1.0
    if math.isnan(base):
        return NAN
    if base == INF:
        return INF if exponent > 0 else 0.0
    if base == -INF:
        if exponent > 0:
            return -INF if _is_odd(exponent) else INF
        return -0.0 if _is_odd(exponent) else 0.0
    if base == 0:
        negative = math.copysign(1.0, base) < 0 and _is_odd(exponent)
        if exponent > 0:
            return -0.0 if negative else 0.0
        return -INF if negative else INF
    if exponent in (INF, -INF):
        if abs(base) == 1:
            return NAN
        return INF if (abs(base) > 1) == (exponent > 0) else 0.0
    if base < 0 and not exponent.is_integer():
        return NAN
    try:
        return math.pow(base, exponent)
    except OverflowError:
        return -INF if base < 0 and _is_odd(exponent) else INF


def to_int32_value(x: float) -> int:
    """The integer of ``ToInt32`` (``sec-toint32``) for a Number."""
    if not math.isfinite(x):
        return 0
    value = int(x) & 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


def to_uint32_value(x: float) -> int:
    """The integer of ``ToUint32`` (``sec-touint32``) for a Number."""
    return int(x) & 0xFFFFFFFF if math.isfinite(x) else 0


def bitwise_not(x: float) -> float:
    """``Number::bitwiseNOT`` (``sec-numeric-types-number-bitwiseNOT``)."""
    return float(~to_int32_value(x))


def unary_minus(x: float) -> float:
    """``Number::unaryMinus`` (``sec-numeric-types-number-unaryMinus``)."""
    return -x


def left_shift(x: float, y: float) -> float:
    """``Number::leftShift`` (``sec-numeric-types-number-leftShift``)."""
    value = to_int32_value(x) << (to_uint32_value(y) % 32)
    return float(to_int32_value(float(value & 0xFFFFFFFF)))


def signed_right_shift(x: float, y: float) -> float:
    """``Number::signedRightShift``."""
    return float(to_int32_value(x) >> (to_uint32_value(y) % 32))


def unsigned_right_shift(x: float, y: float) -> float:
    """``Number::unsignedRightShift``."""
    return float(to_uint32_value(x) >> (to_uint32_value(y) % 32))


def bitwise_and(x: float, y: float) -> float:
    """``Number::bitwiseAND``."""
    return float(to_int32_value(x) & to_int32_value(y))


def bitwise_xor(x: float, y: float) -> float:
    """``Number::bitwiseXOR``."""
    return float(to_int32_value(x) ^ to_int32_value(y))


def bitwise_or(x: float, y: float) -> float:
    """``Number::bitwiseOR``."""
    return float(to_int32_value(x) | to_int32_value(y))


def less_than(x: float, y: float) -> bool | None:
    """``Number::lessThan``; ``None`` where the specification has undefined."""
    if math.isnan(x) or math.isnan(y):
        return None
    return x < y


def equal(x: float, y: float) -> bool:
    """``Number::equal``."""
    return x == y
