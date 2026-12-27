import math

import pytest

from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.runtime import comparison
from fastenough.js.python.runtime.functions import create_builtin_function
from fastenough.js.python.runtime.objects import JSObject

NAN = math.nan


@pytest.mark.parametrize(
    ("x", "y", "same", "zero", "strict"),
    [
        (NAN, NAN, True, True, False),
        (0.0, -0.0, False, True, True),
        (1.0, 1.0, True, True, True),
        (1.0, True, False, False, False),
        (1.0, BigInt(1), False, False, False),
        (BigInt(1), BigInt(1), True, True, True),
        ("a", "a", True, True, True),
        (Undefined, Null, False, False, False),
        (Null, Null, True, True, True),
    ],
)
def test_equality(x, y, same, zero, strict):
    assert comparison.same_value(x, y) is same
    assert comparison.same_value_zero(x, y) is zero
    assert comparison.is_strictly_equal(x, y) is strict


@pytest.mark.parametrize(
    ("x", "y", "equal"),
    [
        (Null, Undefined, True),
        (Null, 0.0, False),
        (1.0, "1", True),
        ("0x10", 16.0, True),
        (True, "1", True),
        (BigInt(1), "1", True),
        ("x", BigInt(1), False),
        (BigInt(1), 1.0, True),
        (1.5, BigInt(1), False),
        (NAN, BigInt(1), False),
        (BigInt(2**53 + 1), 2.0**53, False),
        ("", 0.0, True),
    ],
)
def test_loose_equality(run, x, y, equal):
    assert run(comparison.is_loosely_equal(x, y)) is equal
    assert run(comparison.is_loosely_equal(y, x)) is equal


def test_loose_equality_converts_objects(realm, run):
    obj = JSObject(realm.intrinsics["%Object.prototype%"])
    obj.define_hidden(
        "valueOf",
        create_builtin_function(lambda t, a, n: 5.0, 0, "valueOf", realm=realm),
    )
    assert run(comparison.is_loosely_equal(obj, 5.0)) is True
    assert run(comparison.is_loosely_equal("5", obj)) is True
    assert run(comparison.is_loosely_equal(obj, obj)) is True
    assert run(comparison.is_loosely_equal(obj, Null)) is False


@pytest.mark.parametrize(
    ("x", "y", "less"),
    [
        (1.0, 2.0, True),
        (NAN, 1.0, Undefined),
        ("a", "b", True),
        ("\ud800", "\ue000", True),  # code unit order, not code points
        ("10", "9", True),
        ("10", 9.0, False),
        (BigInt(1), "2", True),
        (BigInt(1), "x", Undefined),
        (BigInt(2**53 + 1), 2.0**53, False),
        (2.0**53, BigInt(2**53 + 1), True),
        (BigInt(1), math.inf, True),
    ],
)
def test_less_than(run, x, y, less):
    assert run(comparison.is_less_than(x, y)) is less
