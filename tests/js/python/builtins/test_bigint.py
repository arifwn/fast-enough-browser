from __future__ import annotations

import pytest

from fastenough import js

B = js.BigInt


@pytest.mark.parametrize(
    ("value", "expected"),
    [(5.0, 5), (-0.0, 0), (1e300, int(1e300)), ("0x10", 16), ("  ", 0), (True, 1)],
)
def test_bigint_of(s, value, expected):
    result = s("BigInt").call(None, value)
    assert type(result) is B
    assert result == expected


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (1.5, "RangeError"),
        (float("inf"), "RangeError"),
        (float("nan"), "RangeError"),
        ("1.5", "SyntaxError"),
        (js.Undefined, "TypeError"),
        (js.Null, "TypeError"),
    ],
)
def test_bigint_errors(s, value, error):
    with pytest.raises(js.ThrownError, match=error):
        s("BigInt").call(None, value)


def test_not_with_new(s):
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("BigInt").construct(1.0)


@pytest.mark.parametrize(
    ("name", "bits", "value", "expected"),
    [
        ("asIntN", 8, 127, 127),
        ("asIntN", 8, 128, -128),
        ("asIntN", 8, -129, 127),
        ("asIntN", 0, 5, 0),
        ("asIntN", 1, 1, -1),
        ("asIntN", 64, 2**64 - 1, -1),
        ("asIntN", 2**53 - 1, -5, -5),
        ("asUintN", 8, -1, 255),
        ("asUintN", 0, -1, 0),
        ("asUintN", 2**53 - 1, 5, 5),
        ("asUintN", 64, -(2**64) - 1, 2**64 - 1),
    ],
)
def test_as_n(s, name, bits, value, expected):
    assert s(f"BigInt.{name}").call(None, float(bits), B(value)) == expected


def test_as_n_limits_and_order(s):
    with pytest.raises(js.ThrownError, match="RangeError"):
        s("BigInt.asUintN").call(None, 2.0**53 - 1, B(-1))
    with pytest.raises(js.ThrownError, match="RangeError"):
        s("BigInt.asIntN").call(None, -1.0, B(1))
    log = []
    bits = s.logger(log, "bits", 8.0)
    value = s.logger(log, "value", B(1))
    assert s("BigInt.asIntN").call(None, bits, value) == 1
    assert log == ["bits", "value"]
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("BigInt.asIntN").call(None, 8.0, 1.0)


def test_prototype(s):
    to_string = s("BigInt.prototype.toString")
    assert to_string.call(B(-255), 16.0) == "-ff"
    assert to_string.call(B(10**30)) == "1" + "0" * 30
    assert s("BigInt.prototype.toLocaleString").call(B(7)) == "7"
    wrapper = s("Object").call(None, B(3))
    assert s("BigInt.prototype.valueOf").call(wrapper) == 3
    assert s("Object.prototype.toString").call(wrapper) == "[object BigInt]"
    with pytest.raises(js.ThrownError, match="RangeError"):
        to_string.call(B(1), 1.0)
