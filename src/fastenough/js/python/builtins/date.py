"""``Date`` (``sec-date-objects``).

Local time is the host's, read through :func:`time.localtime`, so it follows
``TZ``. Without ``Intl`` the ``toLocale...`` methods give what the plain ones
do, and the zone name in ``toString`` is the host's abbreviation (``EST``),
where V8 writes a long name.
"""

from __future__ import annotations

import math
import re
import time
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime import conversions, numbers, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.functions import arg, create_builtin_function
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.symbols import TO_PRIMITIVE

from ._install import constructor, method

_NAN = numbers.NAN
MS_PER_SECOND = 1000
MS_PER_MINUTE = 60_000
MS_PER_HOUR = 3_600_000
MS_PER_DAY = 86_400_000
_WEEKDAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


class DateObject(JSObject):
    """An object with ``[[DateValue]]``."""

    __slots__ = ("date_value",)
    builtin_tag = "Date"

    def __init__(self, prototype: Any, date_value: float = _NAN) -> None:
        super().__init__(prototype)
        self.date_value = date_value


# Time values (``sec-time-values-and-time-range``), on the proleptic
# Gregorian calendar.


def days_from_civil(year: int, month: int, day: int) -> int:
    """Days from 1970-01-01; ``month`` counts from 1."""
    year -= month <= 2
    era, year_of_era = divmod(year, 400)
    day_of_year = (153 * ((month + 9) % 12) + 2) // 5 + day - 1
    day_of_era = year_of_era * 365 + year_of_era // 4 - year_of_era // 100
    return era * 146_097 + day_of_era + day_of_year - 719_468


def _civil_from_days(days: int) -> tuple[int, int, int]:
    era, day_of_era = divmod(days + 719_468, 146_097)
    year_of_era = (
        day_of_era - day_of_era // 1460 + day_of_era // 36524 - day_of_era // 146_096
    ) // 365
    day_of_year = day_of_era - (
        365 * year_of_era + year_of_era // 4 - year_of_era // 100
    )
    march_month = (5 * day_of_year + 2) // 153
    day = day_of_year - (153 * march_month + 2) // 5 + 1
    month = march_month + 3 if march_month < 10 else march_month - 9
    return era * 400 + year_of_era + (month <= 2), month, day


def fields(t: float) -> list[int]:
    """Year, month (from 0), date, hours, minutes, seconds and milliseconds of
    a finite time value.
    """
    days, rest = divmod(int(t), MS_PER_DAY)
    year, month, day = _civil_from_days(days)
    hour, rest = divmod(rest, MS_PER_HOUR)
    minute, rest = divmod(rest, MS_PER_MINUTE)
    second, ms = divmod(rest, MS_PER_SECOND)
    return [year, month - 1, day, hour, minute, second, ms]


def _week_day(t: float) -> int:
    return (int(t) // MS_PER_DAY + 4) % 7


def _truncate(x: float) -> float:
    return float(math.trunc(x)) + 0.0


def make_time(hour: float, minute: float, second: float, ms: float) -> float:
    """``MakeTime`` (``sec-maketime``)."""
    if not all(map(math.isfinite, (hour, minute, second, ms))):
        return _NAN
    return (
        _truncate(hour) * MS_PER_HOUR
        + _truncate(minute) * MS_PER_MINUTE
        + _truncate(second) * MS_PER_SECOND
        + _truncate(ms)
    )


def make_day(year: float, month: float, date: float) -> float:
    """``MakeDay`` (``sec-makeday``)."""
    if not all(map(math.isfinite, (year, month, date))):
        return _NAN
    years, month_index = divmod(int(month), 12)
    day = days_from_civil(int(year) + years, month_index + 1, 1)
    try:
        return float(day) + _truncate(date) - 1.0
    except OverflowError:
        return _NAN


def make_date(day: float, time_: float) -> float:
    """``MakeDate`` (``sec-makedate``)."""
    value = day * MS_PER_DAY + time_
    return value if math.isfinite(value) else _NAN


def make_full_year(year: float) -> float:
    """``MakeFullYear`` (``sec-makefullyear``)."""
    if math.isnan(year):
        return _NAN
    truncated = _truncate(year) if math.isfinite(year) else year
    return 1900.0 + truncated if 0 <= truncated <= 99 else truncated


def time_clip(t: float) -> float:
    """``TimeClip`` (``sec-timeclip``)."""
    if not math.isfinite(t) or abs(t) > 8.64e15:
        return _NAN
    return _truncate(t)


def _make(parts: list[float]) -> float:
    """A time value from the seven fields, not yet clipped."""
    return make_date(make_day(*parts[:3]), make_time(*parts[3:]))


# Local time


def _zone(t: float) -> tuple[int, str]:
    """The host's offset from UTC in milliseconds and the zone's name, at
    the UTC time ``t``.
    """
    try:
        local = time.localtime(int(t // MS_PER_SECOND))
    except (OverflowError, ValueError, OSError):
        return 0, "UTC"
    return local.tm_gmtoff * MS_PER_SECOND, local.tm_zone


def local_time(t: float) -> float:
    """``LocalTime`` (``sec-localtime``)."""
    return t + _zone(t)[0]


def utc_from_local(t: float) -> float:
    """``UTC`` (``sec-utc-t``): a local time that is skipped or repeated uses
    the offset from before the transition.
    """
    if not math.isfinite(t):
        return _NAN
    before = _zone(t - MS_PER_DAY)[0]
    after = _zone(t + MS_PER_DAY)[0]
    found = [t - o for o in (before, after) if _zone(t - o)[0] == o]
    return min(found) if found else t - before


def _now() -> float:
    return float(time.time_ns() // 1_000_000)


# Strings


def _year(year: int) -> str:
    return f"{'-' if year < 0 else ''}{abs(year):04d}"


def _date_string(t: float) -> str:
    year, month, day = fields(t)[:3]
    return f"{_WEEKDAYS[_week_day(t)]} {_MONTHS[month]} {day:02d} {_year(year)}"


def _time_string(t: float) -> str:
    hour, minute, second = fields(t)[3:6]
    return f"{hour:02d}:{minute:02d}:{second:02d} GMT"


def _zone_string(tv: float) -> str:
    offset, name = _zone(tv)
    sign = "-" if offset < 0 else "+"
    hours, minutes = divmod(abs(offset) // MS_PER_MINUTE, 60)
    return f"{sign}{hours:02d}{minutes:02d} ({name})"


def to_date_string(tv: float) -> str:
    """``ToDateString`` (``sec-todatestring``)."""
    if math.isnan(tv):
        return "Invalid Date"
    t = local_time(tv)
    return f"{_date_string(t)} {_time_string(t)}{_zone_string(tv)}"


# Parsing

_ISO = re.compile(
    r"([0-9]{4}|[+-][0-9]{6})(?:-([0-9]{2})(?:-([0-9]{2}))?)?"
    r"(?:[Tt ]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]+))?)?"
    r"([Zz]|[+-][0-9]{2}:?[0-9]{2})?)?"
)
_TOKEN = re.compile(
    r"(?P<time>([0-9]{1,2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]+))?)?)"
    r"|(?P<signed>[+-][0-9]{1,2}:[0-9]{2}|[+-][0-9]+)"
    r"|(?P<number>[0-9]+)"
    r"|(?P<word>[A-Za-z]+)"
    r"|(?P<gap>(?:[\s,./]|-(?![0-9]))+)"
)
#: The longest string worth looking at: no date is near it.
_MAX_DATE_TEXT = 200


def _checked_time(
    year: int, month: int, day: int, hour: int, minute: int, second: int, ms: int
) -> float:
    """A time value from parsed fields, ``NaN`` if one is out of range."""
    last = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    if not (1 <= month <= 12 and 1 <= day <= last[month - 1]):
        return _NAN
    if not (minute < 60 and second < 60 and hour <= 24):
        return _NAN
    if hour == 24 and (minute or second or ms):
        return _NAN
    parts = [year, month - 1, day, hour, minute, second, ms]
    return _make([float(p) for p in parts])


def _milliseconds(fraction: str | None) -> int:
    return int((fraction or "").ljust(3, "0")[:3])


def _offset(text: str) -> int | None:
    """``+HH:mm``, ``+HHmm`` or ``+H`` in milliseconds."""
    digits = text[1:]
    if ":" in digits:
        hours, _, minutes = digits.partition(":")
    elif len(digits) <= 2:
        hours, minutes = digits, "0"
    else:
        hours, minutes = digits[:-2], digits[-2:]
    if int(hours) > 24 or int(minutes) > 59:
        return None
    total = int(hours) * MS_PER_HOUR + int(minutes) * MS_PER_MINUTE
    return -total if text[0] == "-" else total


def _parse_iso(match: re.Match[str]) -> float:
    """The Date Time String Format (``sec-date-time-string-format``)."""
    year, month, day, hour, minute, second, fraction, zone = match.groups()
    if year == "-000000":
        return _NAN
    value = _checked_time(
        int(year),
        int(month or 1),
        int(day or 1),
        int(hour or 0),
        int(minute or 0),
        int(second or 0),
        _milliseconds(fraction),
    )
    if math.isnan(value):
        return value
    if zone is None:
        # A date alone is UTC, a date and time is local.
        return value if hour is None else utc_from_local(value)
    if zone in "Zz":
        return value
    offset = _offset(zone)
    return _NAN if offset is None else value - offset


def _parse_other(text: str) -> float:
    """The forms of ``toString`` and ``toUTCString``, and the common ones
    that V8 reads: a month name or numbers, a time, a zone.
    """
    numbers_: list[str] = []
    month = None
    clock: tuple[int, int, int, int] | None = None
    zone: int | None = None
    half = None
    after_zone_name = False
    negative_year = None
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            return _NAN
        position = match.end()
        kind = match.lastgroup
        value = match.group()
        if kind == "gap":
            continue
        if kind == "time":
            if clock is not None:
                return _NAN
            hour, minute, second, fraction = match.group(2, 3, 4, 5)
            clock = (
                int(hour),
                int(minute),
                int(second or 0),
                _milliseconds(fraction),
            )
        elif kind == "signed":
            if after_zone_name or clock is not None:
                zone = _offset(value)
                if zone is None:
                    return _NAN
            elif (
                value[0] == "-"
                and month is not None
                and len(value) > 4
                and text[match.start() - 1 : match.start()] == " "
            ):
                negative_year = -int(value[1:])
            elif value[0] == "-":
                numbers_.append(value[1:])  # the dashes of 01-Jan-2020
            else:
                return _NAN
        elif kind == "number":
            numbers_.append(value)
        elif kind == "word":
            word = value.lower()
            if word in ("gmt", "utc", "ut", "z"):
                zone = 0
                after_zone_name = True
                continue
            if word in ("am", "pm"):
                half = word
            elif word[:3].title() in _MONTHS and len(word) >= 3:
                month = _MONTHS.index(word[:3].title()) + 1
            elif word[:3].title() not in _WEEKDAYS:
                return _NAN
        after_zone_name = False
    year_text = None
    if negative_year is not None:
        if month is None or len(numbers_) != 1:
            return _NAN
        year, day = negative_year, int(numbers_[0])
    elif month is not None:
        if len(numbers_) != 2:
            return _NAN
        first, second_ = numbers_
        if len(first) > 2 or int(first) > 31:
            first, second_ = second_, first
        day, year_text = int(first), second_
    else:
        if len(numbers_) != 3:
            return _NAN
        first, middle, last = numbers_
        if len(first) > 2 or int(first) > 31:
            year_text, month, day = first, int(middle), int(last)
        else:
            month, day, year_text = int(first), int(middle), last
    if year_text is not None:
        if len(year_text) > 6:
            return _NAN
        year = int(year_text)
        if len(year_text) <= 2:
            year += 2000 if year < 50 else 1900
    hour, minute, second, ms = clock or (0, 0, 0, 0)
    if half is not None:
        if clock is None or hour > 12:
            return _NAN
        hour = hour % 12 + (12 if half == "pm" else 0)
    result = _checked_time(year, month, day, hour, minute, second, ms)
    if math.isnan(result):
        return result
    return utc_from_local(result) if zone is None else result - zone


def parse_date(text: str) -> float:
    """The time value ``Date.parse`` gives for an engine string."""
    if len(text) > _MAX_DATE_TEXT or not text.isascii():
        return _NAN
    text = text.strip()
    match = _ISO.fullmatch(text)
    if match:
        return time_clip(_parse_iso(match))
    if "(" in text:  # the zone name that toString writes
        text = re.sub(r"\([^()]*\)", " ", text)
    return time_clip(_parse_other(text))


# The constructor and its functions


def _numbers(args: list[Any]) -> Any:
    result = []
    for value in args:
        result.append((yield conversions.to_number(value)))
    return result


def _from_arguments(args: list[Any]) -> Any:
    """Year, month and the rest as the constructor and ``UTC`` take them."""
    parts = yield _numbers(args[:7])
    parts += [0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0][len(parts) :]
    parts[0] = make_full_year(parts[0])
    return _make(parts)


def date_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date``."""
    if new_target is Undefined:
        return to_date_string(_now())
    if not args:
        value = _now()
    elif len(args) == 1:
        value = args[0]
        if isinstance(value, DateObject):
            value = value.date_value
        else:
            value = yield conversions.to_primitive(value)
            if type(value) is str:
                value = parse_date(value)
            else:
                value = yield conversions.to_number(value)
        value = time_clip(value)
    else:
        value = time_clip(utc_from_local((yield _from_arguments(args))))
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%Date.prototype%"
    )
    return DateObject(prototype, value)


def now(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.now``."""
    return _now()


def parse(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.parse``."""
    return parse_date((yield conversions.to_string(arg(args, 0))))


def utc(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.utc``."""
    if not args:
        return _NAN
    return time_clip((yield _from_arguments(args)))


# The prototype


def this_time_value(value: Any) -> DateObject:
    """The check of ``thisTimeValue``."""
    if not isinstance(value, DateObject):
        raise throw_type_error("this is not a Date object.")
    return value


def _getter(index: int, local: bool) -> Any:
    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        t = this_time_value(this).date_value
        if math.isnan(t):
            return t
        if local:
            t = local_time(t)
        return float(_week_day(t) if index == 7 else fields(t)[index])

    return behaviour


def _setter(first: int, count: int, local: bool) -> Any:
    """``setFullYear`` to ``setMilliseconds``: ``count`` fields from
    ``first``.
    """

    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        date = this_time_value(this)
        t = date.date_value
        given = yield _numbers([arg(args, 0), *args[1:count]])
        if math.isnan(t):
            if first:
                return t
            t = 0.0  # setFullYear starts from the epoch, not its local time
        elif local:
            t = local_time(t)
        parts: list[float] = fields(t)  # type: ignore[assignment]
        parts[first : first + len(given)] = given
        value = _make(parts)
        if local:
            value = utc_from_local(value)
        date.date_value = value = time_clip(value)
        return value

    return behaviour


def set_time(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.settime``."""
    date = this_time_value(this)
    value = time_clip((yield conversions.to_number(arg(args, 0))))
    date.date_value = value
    return value


def set_year(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.setyear`` (Annex B)."""
    date = this_time_value(this)
    t = date.date_value
    year = yield conversions.to_number(arg(args, 0))
    parts: list[float] = fields(0 if math.isnan(t) else local_time(t))  # type: ignore
    parts[0] = make_full_year(year)
    date.date_value = value = time_clip(utc_from_local(_make(parts)))
    return value


def get_year(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.getyear`` (Annex B)."""
    t = this_time_value(this).date_value
    return t if math.isnan(t) else float(fields(local_time(t))[0] - 1900)


def value_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.valueof`` and ``getTime``."""
    return this_time_value(this).date_value


def get_timezone_offset(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.gettimezoneoffset``, in whole minutes as V8 gives
    it: the seconds of a local mean time (before 1900 or so) are dropped.
    """
    t = this_time_value(this).date_value
    if math.isnan(t):
        return t
    return _truncate((t - local_time(t)) / MS_PER_MINUTE)


def to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.tostring``."""
    return to_date_string(this_time_value(this).date_value)


def to_date_only_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.todatestring``."""
    t = this_time_value(this).date_value
    return "Invalid Date" if math.isnan(t) else _date_string(local_time(t))


def to_time_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.totimestring``."""
    t = this_time_value(this).date_value
    if math.isnan(t):
        return "Invalid Date"
    return _time_string(local_time(t)) + _zone_string(t)


def to_utc_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.toutcstring``."""
    t = this_time_value(this).date_value
    if math.isnan(t):
        return "Invalid Date"
    year, month, day = fields(t)[:3]
    return (
        f"{_WEEKDAYS[_week_day(t)]}, {day:02d} {_MONTHS[month]} {_year(year)} "
        f"{_time_string(t)}"
    )


def to_iso_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.toisostring``."""
    t = this_time_value(this).date_value
    if math.isnan(t):
        raise throw_range_error("Invalid time value")
    year, month, day, hour, minute, second, ms = fields(t)
    text = f"{year:04d}" if 0 <= year <= 9999 else f"{year:+07d}"
    return (
        f"{text}-{month + 1:02d}-{day:02d}T"
        f"{hour:02d}:{minute:02d}:{second:02d}.{ms:03d}Z"
    )


def to_json(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-date.prototype.tojson``."""
    obj = conversions.to_object(this)
    value = yield conversions.to_primitive(obj, "number")
    if type(value) is float and not math.isfinite(value):
        return Null
    return (yield operations.invoke(obj, "toISOString"))


def date_to_primitive(this: Any, args: list[Any], new_target: Any) -> Any:
    """``Date.prototype[@@toPrimitive]``."""
    if not isinstance(this, JSObject):
        raise throw_type_error("Date.prototype[Symbol.toPrimitive] needs an object")
    hint = arg(args, 0)
    if hint in ("string", "default"):
        hint = "string"
    elif hint != "number":
        raise throw_type_error("Invalid hint")
    return (yield conversions.ordinary_to_primitive(this, hint))


def install(realm: Any) -> None:
    prototype = JSObject(realm.intrinsics["%Object.prototype%"])
    realm.intrinsics["%Date.prototype%"] = prototype
    date = constructor(realm, "Date", date_constructor, 7, prototype)
    method(realm, date, "UTC", utc, 7)
    method(realm, date, "now", now, 0)
    method(realm, date, "parse", parse, 1)
    # ``index`` is the field's place in ``fields``; 7 is the week day.
    for name, index in (
        ("Date", 2),
        ("Day", 7),
        ("FullYear", 0),
        ("Hours", 3),
        ("Milliseconds", 6),
        ("Minutes", 4),
        ("Month", 1),
        ("Seconds", 5),
    ):
        method(realm, prototype, f"get{name}", _getter(index, True), 0)
        method(realm, prototype, f"getUTC{name}", _getter(index, False), 0)
    for name, first, count in (
        ("Date", 2, 1),
        ("FullYear", 0, 3),
        ("Hours", 3, 4),
        ("Milliseconds", 6, 1),
        ("Minutes", 4, 3),
        ("Month", 1, 2),
        ("Seconds", 5, 2),
    ):
        method(realm, prototype, f"set{name}", _setter(first, count, True), count)
        method(realm, prototype, f"setUTC{name}", _setter(first, count, False), count)
    for name, behaviour, length in (
        ("getTime", value_of, 0),
        ("getTimezoneOffset", get_timezone_offset, 0),
        ("getYear", get_year, 0),
        ("setTime", set_time, 1),
        ("setYear", set_year, 1),
        ("toDateString", to_date_only_string, 0),
        ("toISOString", to_iso_string, 0),
        ("toJSON", to_json, 1),
        ("toLocaleDateString", to_date_only_string, 0),
        ("toLocaleString", to_string, 0),
        ("toLocaleTimeString", to_time_string, 0),
        ("toString", to_string, 0),
        ("toTimeString", to_time_string, 0),
        ("valueOf", value_of, 0),
    ):
        method(realm, prototype, name, behaviour, length)
    function = method(realm, prototype, "toUTCString", to_utc_string, 0)
    prototype.define_hidden("toGMTString", function)
    function = create_builtin_function(date_to_primitive, 1, TO_PRIMITIVE, realm=realm)
    prototype.properties[TO_PRIMITIVE] = PropertyDescriptor(
        function, False, False, True
    )
