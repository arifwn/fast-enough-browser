"""HTML common microsyntaxes used by presentational attributes.

The parsing rules from the HTML Standard's "Common microsyntaxes" section
that presentational hints need: integers, non-negative integers, dimension
values (with and without zero) and legacy color values. Shared by
``css`` (which turns attributes such as ``width`` and ``bgcolor`` into
presentational hints) and ``renderer``. Standard library only, and no
dependency on the CSS value types, so results are plain tuples and numbers.
"""

from __future__ import annotations

import math
import re

__all__ = [
    "is_valid_floating_point",
    "parse_dimension",
    "parse_floating_point",
    "parse_integer",
    "parse_legacy_color",
    "parse_non_negative_integer",
    "parse_nonzero_dimension",
]

_ASCII_WHITESPACE = " \t\n\f\r"
# Integers with more significant digits than this are treated as parse
# errors, as browsers reject values outside their integer range; it also
# keeps ``int()`` away from CPython's 4,300-digit conversion limit.
_MAX_INTEGER_DIGITS = 18
_DIGITS = "0123456789"
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
# ``[0-9]`` rather than ``\d``, which also matches non-ASCII digits. A dot
# needs a digit on one side: ``"1."`` and ``".5"`` parse, ``"."`` does not.
_FLOAT = re.compile(
    r"[\t\n\f\r ]*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
)
_VALID_FLOAT = re.compile(r"-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def parse_integer(value: str) -> int | None:
    """The rules for parsing integers; ``None`` on error.

    Leading ASCII whitespace and one sign are allowed, at least one digit is
    required, and anything after the digits is ignored (``"12px"`` is 12).
    A value with more than 18 significant digits is an error, as an
    out-of-range integer is in browsers.
    """
    text = value.lstrip(_ASCII_WHITESPACE)
    sign = 1
    if text[:1] == "-":
        sign = -1
        text = text[1:]
    elif text[:1] == "+":
        text = text[1:]
    end = 0
    while end < len(text) and text[end] in _DIGITS:
        end += 1
    if end == 0:
        return None
    digits = text[:end].lstrip("0")
    if len(digits) > _MAX_INTEGER_DIGITS:
        return None
    return sign * int(digits or "0")


def parse_non_negative_integer(value: str) -> int | None:
    """The rules for parsing non-negative integers; ``None`` on error."""
    number = parse_integer(value)
    if number is None or number < 0:
        return None
    return number


def parse_dimension(value: str) -> tuple[float, bool] | None:
    """The rules for parsing dimension values.

    Returns ``(number, is_percentage)`` or ``None`` on error. The value must
    start (after ASCII whitespace) with a digit; a fraction and a trailing
    ``%`` are optional, and anything after them is ignored, so ``"50%x"`` is
    50 percent and ``"10px"`` is 10 pixels.
    """
    text = value.lstrip(_ASCII_WHITESPACE)
    end = 0
    while end < len(text) and text[end] in _DIGITS:
        end += 1
    if end == 0:
        return None
    if end < len(text) and text[end] == ".":
        end += 1
        while end < len(text) and text[end] in _DIGITS:
            end += 1
    # ``float`` of the digit text (not of an ``int``) has no digit limit and
    # gives ``inf`` past the float range, which is rejected.
    number = float(text[:end])
    if number == float("inf"):
        return None
    return number, end < len(text) and text[end] == "%"


def parse_nonzero_dimension(value: str) -> tuple[float, bool] | None:
    """The rules for parsing nonzero dimension values (zero is an error)."""
    result = parse_dimension(value)
    if result is None or result[0] == 0:
        return None
    return result


def parse_legacy_color(
    value: str, named_colors: dict[str, tuple[int, int, int]]
) -> tuple[int, int, int] | None:
    """The rules for parsing a legacy color value; ``None`` on failure.

    ``named_colors`` maps lowercase CSS named colors to RGB triples (the
    caller owns the table, so this module stays free of CSS data). Returns
    an ``(r, g, b)`` triple of integers 0-255. ``transparent`` and system
    colors are failures, and any other text is read as a mangled hex color,
    as the Standard requires (``"chucknorris"`` is ``(192, 0, 0)``).
    """
    text = value.strip(_ASCII_WHITESPACE)
    if not text:
        return None
    lowered = "".join(c.lower() if c.isascii() else c for c in text)
    if lowered == "transparent":
        return None
    named = named_colors.get(lowered)
    if named is not None:
        return named
    if len(text) == 4 and text[0] == "#" and all(c in _HEX_DIGITS for c in text[1:]):
        return (
            int(text[1], 16) * 17,
            int(text[2], 16) * 17,
            int(text[3], 16) * 17,
        )
    text = "".join("00" if ord(c) > 0xFFFF else c for c in text)
    text = text[:128]
    if text[:1] == "#":
        text = text[1:]
    text = "".join(c if c in _HEX_DIGITS else "0" for c in text)
    while len(text) == 0 or len(text) % 3:
        text += "0"
    length = len(text) // 3
    parts = [text[i * length : (i + 1) * length] for i in range(3)]
    if length > 8:
        parts = [part[length - 8 :] for part in parts]
        length = 8
    while length > 2 and all(part[0] == "0" for part in parts):
        parts = [part[1:] for part in parts]
        length -= 1
    if length > 2:
        parts = [part[:2] for part in parts]
    return int(parts[0], 16), int(parts[1], 16), int(parts[2], 16)


def parse_floating_point(value: str) -> float | None:
    """The rules for parsing floating-point number values; ``None`` on error.

    Leading ASCII whitespace and one sign are allowed and anything after the
    number is ignored. A number too large for a double is an error, so the
    result is always finite. ``nan`` and ``inf``, which ``float()`` accepts,
    are errors.
    """
    match = _FLOAT.match(value)
    if match is None:
        return None
    number = float(match[1])
    if not math.isfinite(number):
        return None
    return number or 0.0


def is_valid_floating_point(value: str) -> bool:
    """Whether ``value`` is a valid floating-point number with a finite value.

    Stricter than :func:`parse_floating_point`: no whitespace, no ``+`` sign,
    nothing after the number and a digit after the dot.
    """
    return (
        _VALID_FLOAT.fullmatch(value) is not None
        and parse_floating_point(value) is not None
    )
