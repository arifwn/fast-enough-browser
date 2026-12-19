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
from decimal import Decimal, localcontext

__all__ = [
    "date_to_ms",
    "has_step_mismatch",
    "is_valid_floating_point",
    "local_datetime_to_ms",
    "month_to_number",
    "parse_date",
    "parse_dimension",
    "parse_floating_point",
    "parse_integer",
    "parse_legacy_color",
    "parse_local_datetime",
    "parse_month",
    "parse_non_negative_integer",
    "parse_nonzero_dimension",
    "parse_step",
    "parse_time",
    "parse_week",
    "snap_to_step",
    "time_to_ms",
    "week_to_ms",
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


_DAYS_IN_MONTH = (0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_MS_PER_DAY = 86_400_000


def _is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _days_in_month(year: int, month: int) -> int:
    return 29 if month == 2 and _is_leap_year(year) else _DAYS_IN_MONTH[month]


def _days_from_civil(year: int, month: int, day: int) -> int:
    """Exact days elapsed since 1970-01-01 in the proleptic Gregorian calendar."""
    y = year - (1 if month <= 2 else 0)
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def _parse_ascii_digits(text: str, pos: int) -> tuple[str, int]:
    end = pos
    length = len(text)
    while end < length and text[end] in _DIGITS:
        end += 1
    return text[pos:end], end


def _parse_year(text: str, pos: int) -> tuple[int, int] | None:
    raw, pos = _parse_ascii_digits(text, pos)
    if len(raw) < 4:
        return None
    stripped = raw.lstrip("0")
    if not stripped or len(stripped) > _MAX_INTEGER_DIGITS:
        return None
    return int(stripped), pos


def _parse_month_component(text: str, pos: int) -> tuple[int, int, int] | None:
    parsed_year = _parse_year(text, pos)
    if parsed_year is None:
        return None
    year, pos = parsed_year
    if pos >= len(text) or text[pos] != "-":
        return None
    pos += 1
    month_digits, pos = _parse_ascii_digits(text, pos)
    if len(month_digits) != 2:
        return None
    month = int(month_digits)
    if not 1 <= month <= 12:
        return None
    return year, month, pos


def _parse_date_component(text: str, pos: int) -> tuple[int, int, int, int] | None:
    parsed_month = _parse_month_component(text, pos)
    if parsed_month is None:
        return None
    year, month, pos = parsed_month
    if pos >= len(text) or text[pos] != "-":
        return None
    pos += 1
    day_digits, pos = _parse_ascii_digits(text, pos)
    if len(day_digits) != 2:
        return None
    day = int(day_digits)
    if not 1 <= day <= _days_in_month(year, month):
        return None
    return year, month, day, pos


def _parse_time_component(text: str, pos: int) -> tuple[int, int, float, int] | None:
    hour_digits, pos = _parse_ascii_digits(text, pos)
    if len(hour_digits) != 2:
        return None
    hour = int(hour_digits)
    if not 0 <= hour <= 23:
        return None
    if pos >= len(text) or text[pos] != ":":
        return None
    pos += 1
    minute_digits, pos = _parse_ascii_digits(text, pos)
    if len(minute_digits) != 2:
        return None
    minute = int(minute_digits)
    if not 0 <= minute <= 59:
        return None
    second = 0.0
    if pos < len(text) and text[pos] == ":":
        pos += 1
        if (
            pos + 1 >= len(text)
            or text[pos] not in _DIGITS
            or text[pos + 1] not in _DIGITS
        ):
            return None
        end = pos
        length = len(text)
        while end < length and (text[end] in _DIGITS or text[end] == "."):
            end += 1
        seq = text[pos:end]
        pos = end
        if len(seq) == 3 or (len(seq) > 3 and seq[2] != ".") or seq.count(".") > 1:
            return None
        second = float(seq)
        if not 0.0 <= second < 60.0:
            return None
    return hour, minute, second, pos


def parse_month(value: str) -> tuple[int, int] | None:
    """HTML's rules for parsing a month string: ``(year, month)`` or ``None``."""
    parsed = _parse_month_component(value, 0)
    if parsed is None or parsed[2] != len(value):
        return None
    return parsed[0], parsed[1]


def parse_date(value: str) -> tuple[int, int, int] | None:
    """HTML's rules for parsing a date string: ``(year, month, day)`` or ``None``."""
    parsed = _parse_date_component(value, 0)
    if parsed is None or parsed[3] != len(value):
        return None
    return parsed[0], parsed[1], parsed[2]


def parse_week(value: str) -> tuple[int, int] | None:
    """HTML's rules for parsing a week string: ``(week_year, week)`` or ``None``."""
    parsed_year = _parse_year(value, 0)
    if parsed_year is None:
        return None
    year, pos = parsed_year
    if pos + 1 >= len(value) or value[pos : pos + 2] != "-W":
        return None
    pos += 2
    week_digits, pos = _parse_ascii_digits(value, pos)
    if len(week_digits) != 2 or pos != len(value):
        return None
    week = int(week_digits)
    jan1_wd = (_days_from_civil(year, 1, 1) + 3) % 7
    max_week = 53 if jan1_wd == 3 or (jan1_wd == 2 and _is_leap_year(year)) else 52
    if not 1 <= week <= max_week:
        return None
    return year, week


def parse_time(value: str) -> tuple[int, int, float] | None:
    """HTML's rules for parsing a time string: ``(hour, minute, second)`` or ``None``."""
    parsed = _parse_time_component(value, 0)
    if parsed is None or parsed[3] != len(value):
        return None
    return parsed[0], parsed[1], parsed[2]


def parse_local_datetime(
    value: str,
) -> tuple[int, int, int, int, int, float] | None:
    """HTML's rules for parsing a local date and time string, or ``None``."""
    parsed_date = _parse_date_component(value, 0)
    if parsed_date is None:
        return None
    year, month, day, pos = parsed_date
    if pos >= len(value) or value[pos] not in ("T", " "):
        return None
    parsed_time = _parse_time_component(value, pos + 1)
    if parsed_time is None or parsed_time[3] != len(value):
        return None
    return year, month, day, parsed_time[0], parsed_time[1], parsed_time[2]


def date_to_ms(year: int, month: int, day: int) -> int:
    """Milliseconds from 1970-01-01T00:00:00Z to ``year-month-day``."""
    return _days_from_civil(year, month, day) * _MS_PER_DAY


def month_to_number(year: int, month: int) -> int:
    """Months elapsed since January 1970."""
    return (year - 1970) * 12 + (month - 1)


def week_to_ms(year: int, week: int) -> int:
    """Milliseconds from 1970-01-01T00:00:00Z to the Monday of ``year-Wweek``."""
    jan4_days = _days_from_civil(year, 1, 4)
    monday_week1 = jan4_days - ((jan4_days + 3) % 7)
    return (monday_week1 + (week - 1) * 7) * _MS_PER_DAY


def time_to_ms(hour: int, minute: int, second: float) -> float:
    """Milliseconds elapsed since 00:00:00."""
    return ((hour * 60 + minute) * 60 + second) * 1000.0


def local_datetime_to_ms(
    year: int, month: int, day: int, hour: int, minute: int, second: float
) -> float:
    """Milliseconds from 1970-01-01T00:00:00 to the given local date-time."""
    return date_to_ms(year, month, day) + time_to_ms(hour, minute, second)


def parse_step(
    raw: str | None, default_step: float = 1.0, scale: float = 1.0
) -> float | None:
    """The HTML allowed value step, or ``None`` for ``step="any"``."""
    if raw is not None and raw.isascii() and raw.lower() == "any":
        return None
    step = None if raw is None else parse_floating_point(raw)
    if step is None or step <= 0.0:
        step = default_step
    return step * scale


def snap_to_step(
    value: float, step: float | None, base: float, low: float, high: float
) -> float:
    """The nearest number on the step grid within ``[low, high]`` (ties go up)."""
    if step is None or step <= 0.0 or not math.isfinite(step):
        return value
    steps = (value - base) / step
    if not math.isfinite(steps):
        return value
    # The tolerance makes ``0.35`` on steps of ``0.1`` a tie, as in decimal.
    below = math.floor(steps)
    nearest = below + 1 if steps - below >= 0.5 - 1e-9 else below
    # If the nearest one is outside the range, the other neighbour may fit.
    for count in (nearest, below, below + 1):
        candidate = base + count * step
        if candidate >= low and (high < low or candidate <= high):
            return candidate
    return value


def has_step_mismatch(value: float, base: float, step: float | None) -> bool:
    """Whether ``value - base`` is not an integral multiple of ``step``."""
    if step is None or step <= 0.0 or value == base:
        return False
    if not math.isfinite(step):
        return True
    d_val = Decimal(str(value))
    d_base = Decimal(str(base))
    d_step = Decimal(str(step))
    diff = d_val - d_base
    if diff == 0:
        return False
    # When step is below float precision relative to diff, every float around
    # value is indistinguishable from a step multiple (e.g. 1e308 / 1e-300).
    if diff.adjusted() - d_step.adjusted() > 16:
        return False
    with localcontext() as ctx:
        ctx.prec = 34
        return (diff % d_step) != 0
