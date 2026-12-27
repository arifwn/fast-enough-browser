from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from fastenough import js

NUMBERS = json.loads((Path(__file__).parent / "data/numbers.json").read_text())


def value(text):
    return float({"Infinity": "inf", "-Infinity": "-inf", "NaN": "nan"}.get(text, text))


@pytest.mark.parametrize(
    ("column", "method", "arguments"),
    [
        (1, "toFixed", (0, 1, 2, 5, 20, 100)),
        (2, "toExponential", (js.Undefined, 0, 1, 4, 16, 50)),
        (3, "toPrecision", (1, 2, 5, 17, 100)),
        (4, "toString", (2, 7, 16, 36)),
    ],
)
def test_formatting_as_node(s, column, method, arguments):
    function = s(f"Number.prototype.{method}")
    wrong = []
    for row in NUMBERS:
        x = value(row[0])
        for argument, expected in zip(arguments, row[column], strict=True):
            got = function.call(x, argument)
            if got != expected:
                wrong.append((row[0], argument, got, expected))
    assert not wrong[:10], len(wrong)


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ((), 0.0),
        ((js.Undefined,), math.nan),
        (("  0x10  ",), 16.0),
        ((js.Null,), 0.0),
        ((True,), 1.0),
        ((js.BigInt(2**53 + 1),), float(2**53)),
        ((js.BigInt(10**400),), math.inf),
        ((js.BigInt(-(10**400)),), -math.inf),
    ],
)
def test_number_of(s, args, expected):
    result = s("Number").call(None, *args)
    assert result == expected or (math.isnan(result) and math.isnan(expected))


def test_number_object(s):
    made = s("Number").construct(5.0)
    assert s("Object.prototype.toString").call(made) == "[object Number]"
    assert s("Number.prototype.valueOf").call(made) == 5.0
    assert s("Number.prototype.toString").call(made, 2.0) == "101"
    boolean = s("Boolean").construct(0.0)
    assert s("Boolean.prototype.valueOf").call(boolean) is False
    assert s("Boolean.prototype.toString").call(True) == "true"
    assert s("Boolean").call(None, "") is False
    assert s("Boolean").call(None, s.object()) is True


@pytest.mark.parametrize(
    "path",
    [
        "Number.prototype.valueOf",
        "Number.prototype.toString",
        "Number.prototype.toFixed",
        "Number.prototype.toExponential",
        "Number.prototype.toPrecision",
        "Number.prototype.toLocaleString",
        "Boolean.prototype.valueOf",
        "Boolean.prototype.toString",
        "BigInt.prototype.valueOf",
        "BigInt.prototype.toString",
        "BigInt.prototype.toLocaleString",
    ],
)
def test_this_checks(s, path):
    for this in ("1", s.object(), js.Undefined):
        with pytest.raises(js.ThrownError, match="TypeError"):
            s(path).call(this)


@pytest.mark.parametrize(
    ("method", "argument"),
    [
        ("toString", 1.0),
        ("toString", 37.0),
        ("toFixed", -1.0),
        ("toFixed", 101.0),
        ("toFixed", math.inf),
        ("toExponential", 101.0),
        ("toPrecision", 0.0),
        ("toPrecision", 101.0),
    ],
)
def test_ranges(s, method, argument):
    with pytest.raises(js.ThrownError, match="RangeError"):
        s(f"Number.prototype.{method}").call(1.0, argument)


def test_non_finite_is_formatted_before_the_range_check(s):
    assert s("Number.prototype.toExponential").call(math.nan, 1000.0) == "NaN"
    assert s("Number.prototype.toPrecision").call(math.inf, 1000.0) == "Infinity"
    with pytest.raises(js.ThrownError, match="RangeError"):
        s("Number.prototype.toFixed").call(math.nan, 1000.0)


def test_the_argument_is_converted_after_the_this_check(s):
    log = []
    digits = s.logger(log, "digits", 2.0)
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Number.prototype.toFixed").call("x", digits)
    assert log == []
    assert s("Number.prototype.toFixed").call(1.0, digits) == "1.00"
    assert log == ["digits"]
    with pytest.raises(js.ThrownError, match="boom"):
        s("Number.prototype.toPrecision").call(1.0, s.object(valueOf=s.throwing()))


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("isFinite", "1", False),
        ("isFinite", 1.0, True),
        ("isInteger", -0.0, True),
        ("isInteger", 1.5, False),
        ("isInteger", math.inf, False),
        ("isNaN", "x", False),
        ("isNaN", math.nan, True),
        ("isSafeInteger", 2.0**53, False),
        ("isSafeInteger", 1.0 - 2.0**53, True),
    ],
)
def test_predicates(s, name, value, expected):
    assert s(f"Number.{name}").call(None, value) is expected


def test_parse_functions_are_the_globals(s):
    for name in ("parseInt", "parseFloat"):
        assert s(f"Number.{name}") == s(name)
