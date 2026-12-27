from __future__ import annotations

import math

import pytest

from fastenough import js

INF = math.inf
NAN = math.nan


def same(got, expected):
    if math.isnan(expected):
        return math.isnan(got)
    return got == expected and math.copysign(1, got) == math.copysign(1, expected)


#: name, argument, result: the special cases of the specification.
UNARY = [
    ("abs", -0.0, 0.0),
    ("abs", -INF, INF),
    ("acos", 2.0, NAN),
    ("acos", 1.0, 0.0),
    ("acosh", 0.5, NAN),
    ("acosh", INF, INF),
    ("asin", -0.0, -0.0),
    ("asin", INF, NAN),
    ("asinh", -INF, -INF),
    ("asinh", -0.0, -0.0),
    ("atan", -0.0, -0.0),
    ("atan", INF, math.pi / 2),
    ("atanh", 1.0, INF),
    ("atanh", -1.0, -INF),
    ("atanh", 2.0, NAN),
    ("atanh", -0.0, -0.0),
    ("cbrt", -8.0, -2.0),
    ("cbrt", -0.0, -0.0),
    ("ceil", -0.5, -0.0),
    ("ceil", 0.5, 1.0),
    ("ceil", -INF, -INF),
    ("clz32", 0.0, 32.0),
    ("clz32", 1.0, 31.0),
    ("clz32", -1.0, 0.0),
    ("clz32", NAN, 32.0),
    ("cos", INF, NAN),
    ("cosh", -INF, INF),
    ("cosh", 1000.0, INF),
    ("exp", -INF, 0.0),
    ("exp", 1000.0, INF),
    ("expm1", -0.0, -0.0),
    ("expm1", 1000.0, INF),
    ("expm1", -INF, -1.0),
    ("floor", -0.0, -0.0),
    ("floor", 0.5, 0.0),
    ("floor", -0.5, -1.0),
    ("floor", 1e300, 1e300),
    ("fround", 5.5, 5.5),
    ("fround", 5.05, 5.050000190734863),
    ("fround", 1e39, INF),
    ("fround", -1e39, -INF),
    ("fround", -0.0, -0.0),
    ("fround", NAN, NAN),
    ("f16round", 1.337, 1.3369140625),
    ("f16round", 65519.0, 65504.0),
    ("f16round", 65520.0, INF),
    ("f16round", -65520.0, -INF),
    ("f16round", 2.0**-25, 0.0),
    ("f16round", 1.0 + 2.0**-11, 1.0),
    ("f16round", 1.0 + 3 * 2.0**-11, 1.0 + 2.0**-9),
    ("log", -0.0, -INF),
    ("log", -1.0, NAN),
    ("log", INF, INF),
    ("log10", 0.0, -INF),
    ("log2", 8.0, 3.0),
    ("log1p", -1.0, -INF),
    ("log1p", -2.0, NAN),
    ("log1p", -0.0, -0.0),
    ("round", 2.5, 3.0),
    ("round", -2.5, -2.0),
    ("round", -3.5, -3.0),
    ("round", 0.49999999999999994, 0.0),
    ("round", -0.5, -0.0),
    ("round", -0.0, -0.0),
    ("round", 4503599627370497.0, 4503599627370497.0),
    ("round", NAN, NAN),
    ("sign", -3.0, -1.0),
    ("sign", -0.0, -0.0),
    ("sign", INF, 1.0),
    ("sin", -0.0, -0.0),
    ("sin", INF, NAN),
    ("sinh", -1000.0, -INF),
    ("sqrt", -0.0, -0.0),
    ("sqrt", -1.0, NAN),
    ("tan", -INF, NAN),
    ("tanh", -INF, -1.0),
    ("trunc", -0.5, -0.0),
    ("trunc", -1.5, -1.0),
    ("trunc", INF, INF),
]


@pytest.mark.parametrize(("name", "x", "expected"), UNARY)
def test_unary(s, name, x, expected):
    assert same(s(f"Math.{name}").call(None, x), expected)


@pytest.mark.parametrize(
    ("name", "args", "expected"),
    [
        ("max", (), -INF),
        ("min", (), INF),
        ("max", (-0.0, 0.0), 0.0),
        ("max", (0.0, -0.0), 0.0),
        ("min", (0.0, -0.0), -0.0),
        ("min", (-0.0, 0.0), -0.0),
        ("max", (1.0, NAN, 3.0), NAN),
        ("min", ("2", 3.0), 2.0),
        ("hypot", (), 0.0),
        ("hypot", (-0.0,), 0.0),
        ("hypot", (NAN, -INF), INF),
        ("hypot", (NAN, 1.0), NAN),
        ("hypot", (3.0, 4.0), 5.0),
        ("hypot", (1e308, 1e308), 1.4142135623730951e308),
        ("atan2", (0.0, -0.0), math.pi),
        ("atan2", (-0.0, 0.0), -0.0),
        ("pow", (1.0, INF), NAN),
        ("pow", (-0.0, -3.0), -INF),
        ("pow", (2.0, 10.0), 1024.0),
        ("imul", (0xFFFFFFFF, 5.0), -5.0),
        ("imul", (3.0, 4.0), 12.0),
    ],
)
def test_several_arguments(s, name, args, expected):
    assert same(s(f"Math.{name}").call(None, *args), expected)


def test_every_argument_is_converted_before_comparing(s):
    for name in ("max", "min", "hypot"):
        log = []
        args = (
            math.nan,
            s.logger(log, "a", 1.0),
            s.logger(log, "b", 2.0),
        )
        assert math.isnan(s(f"Math.{name}").call(None, *args))
        assert log == ["a", "b"]
        with pytest.raises(js.ThrownError, match="boom"):
            s(f"Math.{name}").call(None, math.nan, s.object(valueOf=s.throwing()))
    for name in ("pow", "atan2", "imul"):
        log = []
        s(f"Math.{name}").call(None, s.logger(log, "a", 1.0), s.logger(log, "b", 2.0))
        assert log == ["a", "b"]


def test_constants_and_random(s):
    assert s("Math.PI") == math.pi
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Math").set("PI", 3.0)
    random = s("Math.random")
    values = {random.call() for _ in range(50)}
    assert len(values) == 50
    assert all(0 <= v < 1 for v in values)
    assert s("Object.prototype.toString").call(s("Math")) == "[object Math]"
