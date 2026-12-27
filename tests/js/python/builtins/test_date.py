from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

import pytest

from fastenough import js

U = js.Undefined
NODE = json.loads((Path(__file__).parent / "data/dates.json").read_text())


@pytest.fixture
def zone(monkeypatch):
    """Set the process's time zone for a test."""

    def set_zone(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    set_zone("UTC")
    yield set_zone
    monkeypatch.undo()
    time.tzset()


pytestmark = pytest.mark.skipif(
    not hasattr(time, "tzset"), reason="TZ needs time.tzset"
)


def date(s, *args):
    return s("Date").construct(*args)


def call(s, obj, name, *args):
    return s(f"Date.prototype.{name}").call(obj, *args)


@pytest.mark.parametrize("name", list(NODE))
def test_parse_as_node(s, zone, name):
    zone(name)
    parse = s("Date.parse")
    got = {text: parse.call(None, text) for text, _ in NODE[name]["parse"]}
    got = {k: "NaN" if math.isnan(v) else v for k, v in got.items()}
    assert got == dict(NODE[name]["parse"])


@pytest.mark.parametrize("name", list(NODE))
def test_format_as_node(s, zone, name):
    zone(name)
    for t, *expected in NODE[name]["format"]:
        d = date(s, t)
        found = [
            re.sub(r" \(.*\)$", "", call(s, d, "toString")),
            call(s, d, "toDateString"),
            call(s, d, "toUTCString"),
            call(s, d, "toISOString"),
            call(s, d, "getTimezoneOffset"),
            call(s, d, "getHours"),
            call(s, d, "getDay"),
        ]
        assert found == expected, t


@pytest.mark.parametrize("name", list(NODE))
def test_construct_as_node(s, zone, name):
    zone(name)
    for args, expected in NODE[name]["construct"]:
        assert call(s, date(s, *args), "getTime") == expected, args


@pytest.mark.parametrize(
    "name", ["UTC", "America/New_York", "Asia/Kolkata", "Australia/Lord_Howe"]
)
def test_strings_parse_back(s, zone, name):
    zone(name)
    parse = s("Date.parse")
    # Whole seconds, and offsets of whole minutes: toString writes no finer.
    times = [0.0, 1.6e12, -2e12, 2.5e14]
    if name == "UTC":
        times += [-1e13, -6.3e13, -6.2198755200000e13]
    for t in times:
        for method in ("toString", "toUTCString", "toISOString"):
            text = call(s, date(s, t), method)
            assert parse.call(None, text) == t, text


def test_zone_names_and_to_time_string(s, zone):
    zone("America/New_York")
    winter, summer = date(s, 0.0), date(s, 1.59e12)
    assert call(s, winter, "toTimeString") == "19:00:00 GMT-0500 (EST)"
    assert call(s, summer, "toString").endswith("GMT-0400 (EDT)")
    assert call(s, winter, "toLocaleString") == call(s, winter, "toString")
    assert call(s, winter, "toLocaleDateString") == "Wed Dec 31 1969"
    assert call(s, winter, "toLocaleTimeString") == call(s, winter, "toTimeString")


def test_called_as_a_function_and_now(s, zone):
    before = time.time_ns() // 1_000_000
    now = s("Date.now").call()
    assert before <= now <= time.time_ns() // 1_000_000
    assert s("Date").call(None, 0.0).endswith("GMT+0000 (UTC)")
    assert abs(call(s, date(s), "valueOf") - now) < 60_000


def test_one_argument(s, zone):
    assert call(s, date(s, "1970-01-02"), "getTime") == 86_400_000.0
    assert call(s, date(s, date(s, 5.0)), "getTime") == 5.0
    assert call(s, date(s, js.Null), "getTime") == 0.0
    assert call(s, date(s, 1.9), "getTime") == 1.0
    for value in (U, 8.64e15 + 1, math.nan):
        assert math.isnan(call(s, date(s, value), "getTime"))


def test_utc(s, zone):
    utc = s("Date.UTC")
    assert utc.call(None, 1970.0) == 0.0
    assert utc.call(None, 70.0, 1.0) == 31 * 86_400_000.0
    for args in ((), (U,), (1970.0, U), (1e300,)):
        assert math.isnan(utc.call(None, *args))


def test_conversion_order(s, zone):
    names = ["y", "mo", "d", "h", "mi", "se", "ms"]
    for name in ("UTC", None):
        log = []
        args = [s.logger(log, n, 1.0) for n in names]
        if name:
            s("Date.UTC").call(None, *args)
        else:
            date(s, *args)
        assert log == names


@pytest.mark.parametrize(
    ("name", "args", "expected"),
    [
        ("setFullYear", (2001, 1, 3), "2001-02-03T04:05:06.007Z"),
        ("setMonth", (13,), "2001-02-15T04:05:06.007Z"),
        ("setDate", (0,), "1999-12-31T04:05:06.007Z"),
        ("setHours", (25, 1, 1, 1), "2000-01-16T01:01:01.001Z"),
        ("setMinutes", (-1,), "2000-01-15T03:59:06.007Z"),
        ("setSeconds", (60, 0), "2000-01-15T04:06:00.000Z"),
        ("setMilliseconds", (1000,), "2000-01-15T04:05:07.000Z"),
    ],
)
@pytest.mark.parametrize("utc", [True, False])
def test_setters(s, zone, name, args, expected, utc):
    d = date(s, "2000-01-15T04:05:06.007Z")
    name = name.replace("set", "setUTC") if utc else name
    result = call(s, d, name, *args)
    assert call(s, d, "toISOString") == expected
    assert result == call(s, d, "getTime")


@pytest.mark.parametrize(
    "field",
    ["FullYear", "Month", "Date", "Hours", "Minutes", "Seconds", "Milliseconds"],
)
def test_getters_of_an_invalid_date(s, field):
    d = date(s, math.nan)
    for name in (f"get{field}", f"getUTC{field}"):
        assert math.isnan(call(s, d, name))


def test_setters_of_an_invalid_date(s, zone):
    d = date(s, math.nan)
    log = []
    assert math.isnan(call(s, d, "setMonth", s.logger(log, "month", 1.0)))
    assert log == ["month"]
    assert math.isnan(call(s, d, "getTime"))
    call(s, d, "setFullYear", 2000.0)
    assert call(s, d, "toISOString") == "2000-01-01T00:00:00.000Z"
    d = date(s, math.nan)
    call(s, d, "setYear", 99.0)
    assert call(s, d, "toISOString") == "1999-01-01T00:00:00.000Z"
    assert call(s, d, "getYear") == 99.0
    call(s, d, "setYear", math.nan)
    assert math.isnan(call(s, d, "getTime"))


def test_set_time_and_missing_arguments(s):
    d = date(s, 0.0)
    assert call(s, d, "setTime", 5.0) == 5.0
    assert math.isnan(call(s, d, "setDate"))


@pytest.mark.parametrize(
    "name", ["getTime", "valueOf", "getDay", "setDate", "toString", "toISOString"]
)
def test_this_must_be_a_date(s, name):
    log = []
    for this in (s.object(), 0.0, s("Date.prototype")):
        with pytest.raises(js.ThrownError, match="TypeError"):
            call(s, this, name, s.logger(log, "arg", 1.0))
    assert log == []


def test_invalid_date_strings(s):
    d = date(s, math.nan)
    for name in ("toString", "toDateString", "toTimeString", "toUTCString"):
        assert call(s, d, name) == "Invalid Date"
    with pytest.raises(js.ThrownError, match="RangeError"):
        call(s, d, "toISOString")
    assert call(s, d, "toJSON") is js.Null
    assert s("JSON.stringify").call(None, s.array(d)) == "[null]"


def test_to_json_and_to_primitive(s, zone):
    d = date(s, 0.0)
    assert s("JSON.stringify").call(None, d) == '"1970-01-01T00:00:00.000Z"'
    like = s.object(toISOString=s.function(lambda: "iso"))
    assert call(s, like, "toJSON") == "iso"
    to_primitive = s("Date.prototype").get(s("Symbol.toPrimitive"))
    assert to_primitive.call(d, "number") == 0.0
    assert to_primitive.call(d, "default") == call(s, d, "toString")
    for this, hint in ((d, "x"), (1.0, "number")):
        with pytest.raises(js.ThrownError, match="TypeError"):
            to_primitive.call(this, hint)
    assert s("Number").call(None, d) == 0.0
    assert s("String").call(None, d) == call(s, d, "toString")
    assert s("Object.prototype.toString").call(d) == "[object Date]"
    assert call(s, d, "getTimezoneOffset") == 0.0
