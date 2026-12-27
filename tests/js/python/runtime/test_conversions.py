import json
import math
from pathlib import Path

import pytest

from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.runtime import bigints, conversions, numbers, operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.exotics import PrimitiveObject, StringObject
from fastenough.js.python.runtime.functions import create_builtin_function
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.symbols import TO_PRIMITIVE, Symbol

NAN = math.nan
INF = math.inf
TABLE = json.loads((Path(__file__).parent / "number_to_string.json").read_text())


def same(a, b):
    return repr(a) == repr(b)


def test_number_to_string_matches_node():
    wrong = [
        (value, numbers.number_to_string(float(value)), expected)
        for value, expected in TABLE["decimal"]
        if numbers.number_to_string(float(value)) != expected
    ]
    assert wrong == []


def test_radix_to_string_matches_node():
    wrong = [
        (value, radix, numbers.number_to_string(float(value), radix), expected)
        for value, radix, expected in TABLE["radix"]
        if numbers.number_to_string(float(value), radix) != expected
    ]
    assert wrong == []


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("", 0.0),
        ("  \t\n\u3000\ufeff ", 0.0),
        ("  0x1F  ", 31.0),
        ("0o17", 15.0),
        ("0B11", 3.0),
        ("-0x1F", NAN),
        ("0x", NAN),
        ("1_000", NAN),
        ("Infinity", INF),
        ("+Infinity", INF),
        ("-Infinity", -INF),
        ("infinity", NAN),
        ("inf", NAN),
        ("nan", NAN),
        ("NaN", NAN),
        ("-0", -0.0),
        ("+.5", 0.5),
        ("5.", 5.0),
        (".", NAN),
        ("1e3", 1000.0),
        ("1e", NAN),
        ("1e400", INF),
        ("010", 10.0),
        ("\x1c1", NAN),  # not JS white space, though str.strip takes it
        ("\x851", NAN),
        ("\u0661", NAN),  # Arabic-Indic one: ASCII digits only
        ("0x" + "f" * 300, INF),
        ("9" * 5000, INF),
    ],
)
def test_string_to_number(text, number):
    assert same(numbers.string_to_number(text), number)


@pytest.mark.parametrize(
    ("text", "radix", "number"),
    [
        ("  42px", 0, 42.0),
        ("-0x1F", 0, -31.0),
        ("0x1F", 16, 31.0),
        ("0x1F", 10, 0.0),
        ("-0", 0, -0.0),
        ("z", 36, 35.0),
        ("12", 1, NAN),
        ("12", 37, NAN),
        ("", 0, NAN),
        ("1_000", 0, 1.0),
        ("123.9", 0, 123.0),
        ("1" * 5000, 0, INF),
        ("1" * 5000, 7, INF),
        ("0" * 5000 + "1", 7, 1.0),
        ("9" * 30, 0, 1e30),
    ],
)
def test_parse_int(text, radix, number):
    assert same(numbers.parse_int(text, radix), number)


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("  3.14abc", 3.14),
        ("-Infinityx", -INF),
        ("1e+", 1.0),
        (".e1", NAN),
        ("0x10", 0.0),
        ("", NAN),
        ("1_0", 1.0),
    ],
)
def test_parse_float(text, number):
    assert same(numbers.parse_float(text), number)


@pytest.mark.parametrize(
    ("x", "y", "expected"),
    [
        (5.0, 3.0, 2.0),
        (-5.0, 3.0, -2.0),
        (5.0, -3.0, 2.0),
        (-6.0, 3.0, -0.0),
        (5.0, 0.0, NAN),
        (INF, 3.0, NAN),
        (5.0, INF, 5.0),
        (-0.0, 5.0, -0.0),
    ],
)
def test_remainder(x, y, expected):
    assert same(numbers.remainder(x, y), expected)


@pytest.mark.parametrize(
    ("x", "y", "expected"),
    [
        (1.0, 0.0, INF),
        (-1.0, 0.0, -INF),
        (1.0, -0.0, -INF),
        (0.0, 0.0, NAN),
        (NAN, 0.0, NAN),
        (0.1 + 0.2, 1.0, 0.30000000000000004),
    ],
)
def test_divide(x, y, expected):
    assert same(numbers.divide(x, y), expected)


@pytest.mark.parametrize(
    ("base", "exponent", "expected"),
    [
        (2.0, 10.0, 1024.0),
        (1.0, NAN, NAN),
        (NAN, 0.0, 1.0),
        (-1.0, INF, NAN),
        (1.0, -INF, NAN),
        (2.0, -INF, 0.0),
        (-8.0, 1 / 3, NAN),
        (-INF, 3.0, -INF),
        (-INF, -3.0, -0.0),
        (-INF, 2.0, INF),
        (-0.0, -1.0, -INF),
        (-0.0, -2.0, INF),
        (-0.0, 3.0, -0.0),
        (0.0, -1.0, INF),
        (10.0, 400.0, INF),
        (-10.0, 401.0, -INF),
    ],
)
def test_exponentiate(base, exponent, expected):
    assert same(numbers.exponentiate(base, exponent), expected)


@pytest.mark.parametrize(
    ("op", "x", "y", "expected"),
    [
        (numbers.left_shift, 1.0, 31.0, -2147483648.0),
        (numbers.left_shift, 1.0, 32.0, 1.0),
        (numbers.signed_right_shift, -8.0, 1.0, -4.0),
        (numbers.unsigned_right_shift, -1.0, 0.0, 4294967295.0),
        (numbers.bitwise_and, 6.0, 3.0, 2.0),
        (numbers.bitwise_or, NAN, INF, 0.0),
        (numbers.bitwise_xor, 4294967297.0, 0.0, 1.0),
    ],
)
def test_bit_operations(op, x, y, expected):
    assert same(op(x, y), expected)


def test_fixed_width_integers(run):
    cases = [
        (conversions.to_int32, 2147483648.0, -2147483648),
        (conversions.to_int32, -1.9, -1),
        (conversions.to_uint32, -1.0, 4294967295),
        (conversions.to_int16, 32768.0, -32768),
        (conversions.to_uint16, -1.0, 65535),
        (conversions.to_int8, 128.0, -128),
        (conversions.to_uint8, 256.0, 0),
        (conversions.to_uint8_clamp, 2.5, 2),
        (conversions.to_uint8_clamp, 3.5, 4),
        (conversions.to_uint8_clamp, 300.0, 255),
        (conversions.to_uint8_clamp, NAN, 0),
        (conversions.to_length, -5.0, 0),
        (conversions.to_length, INF, 2**53 - 1),
        (conversions.to_index, Undefined, 0),
        (conversions.to_integer_or_infinity, -0.5, 0.0),
        (conversions.to_integer_or_infinity, -INF, -INF),
    ]
    for function, value, expected in cases:
        assert same(run(function(value)), expected), (function.__name__, value)
    with pytest.raises(JSThrow):
        run(conversions.to_index(-1.0))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Undefined, False),
        (Null, False),
        (0.0, False),
        (-0.0, False),
        (NAN, False),
        ("", False),
        (BigInt(0), False),
        (False, False),
        ("0", True),
        (BigInt(1), True),
        (1.5, True),
        (Symbol("s"), True),
        (JSObject(), True),
    ],
)
def test_to_boolean(value, expected):
    assert conversions.to_boolean(value) is expected


@pytest.mark.parametrize(
    ("value", "string"),
    [
        (Undefined, "undefined"),
        (Null, "null"),
        (True, "true"),
        (-0.0, "0"),
        (1e21, "1e+21"),
        (1e-7, "1e-7"),
        (0.1 + 0.2, "0.30000000000000004"),
        (5e-324, "5e-324"),
        (BigInt(-123), "-123"),
        ("x", "x"),
    ],
)
def test_to_string_of_primitives(run, value, string):
    assert run(conversions.to_string(value)) == string


def test_symbol_conversions_throw(run):
    for function in (conversions.to_string, conversions.to_number):
        with pytest.raises(JSThrow):
            run(function(Symbol()))
    with pytest.raises(JSThrow):
        run(conversions.to_number(BigInt(1)))


def test_to_primitive_order_and_exotic(realm, run):
    calls = []

    def method(name, result):
        def behaviour(this, args, new_target):
            calls.append((name, *args))
            return result

        return create_builtin_function(behaviour, 0, name, realm=realm)

    obj = JSObject(realm.intrinsics["%Object.prototype%"])
    obj.define_hidden("valueOf", method("valueOf", 7.0))
    obj.define_hidden("toString", method("toString", "str"))
    assert run(conversions.to_number(obj)) == 7.0
    assert run(conversions.to_string(obj)) == "str"
    assert calls == [("valueOf",), ("toString",)]
    calls.clear()
    obj.define_hidden(TO_PRIMITIVE, method("exotic", "3"))
    assert run(conversions.to_number(obj)) == 3.0
    assert run(conversions.to_string(obj)) == "3"
    assert run(conversions.to_primitive(obj)) == "3"
    assert calls == [("exotic", "number"), ("exotic", "string"), ("exotic", "default")]
    obj.define_hidden(TO_PRIMITIVE, method("bad", obj))
    with pytest.raises(JSThrow):
        run(conversions.to_primitive(obj))


def test_to_primitive_without_methods_throws(run):
    with pytest.raises(JSThrow):
        run(conversions.to_primitive(JSObject()))


def test_to_object(realm):
    wrapper = conversions.to_object("ab")
    assert isinstance(wrapper, StringObject)
    assert wrapper.primitive == "ab"
    for value in (1.0, True, BigInt(1), Symbol()):
        obj = conversions.to_object(value)
        assert isinstance(obj, PrimitiveObject)
        assert obj.primitive is value
    for value in (Undefined, Null):
        with pytest.raises(JSThrow):
            conversions.to_object(value)


def test_get_v_reads_through_the_wrapper(run):
    assert run(operations.get_v("abc", "length")) == 3.0
    assert run(operations.get_v("abc", "1")) == "b"


def test_property_key(run):
    assert run(conversions.to_property_key(1.5)) == "1.5"
    symbol = Symbol("x")
    assert run(conversions.to_property_key(symbol)) is symbol


@pytest.mark.parametrize(
    ("text", "value"),
    [("0", 0.0), ("-0", -0.0), ("1e+21", 1e21), ("01", None), ("x", None)],
)
def test_canonical_numeric_index_string(text, value):
    assert same(conversions.canonical_numeric_index_string(text), value)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("", 0),
        (" 10 ", 10),
        ("-10", -10),
        ("0x1f", 31),
        ("0b101", 5),
        ("-0x1", None),
        ("1.5", None),
        ("1e3", None),
        ("Infinity", None),
        ("1_0", None),
        ("\u0661", None),
    ],
)
def test_string_to_bigint(text, value):
    assert bigints.string_to_bigint(text) == value


def test_long_bigint_round_trip():
    digits = "1234567890" * 2000  # beyond Python's 4300 digit limit
    number = bigints.string_to_bigint(digits)
    assert bigints.bigint_to_string(number) == digits
    assert bigints.bigint_to_string(-number, 7)[0] == "-"
    assert bigints.bigint_to_string(BigInt(255), 16) == "ff"
    assert bigints.bigint_to_string(BigInt(0), 7) == "0"
    assert bigints.string_to_bigint("0x" + "f" * 10000) == 16**10000 - 1


@pytest.mark.parametrize(
    ("op", "x", "y", "expected"),
    [
        (bigints.divide, -7, 2, -3),
        (bigints.remainder, -7, 2, -1),
        (bigints.remainder, 7, -2, 1),
        (bigints.exponentiate, 2, 70, 2**70),
        (bigints.exponentiate, -1, 10**30 + 1, -1),
        (bigints.left_shift, 1, 70, 2**70),
        (bigints.left_shift, -5, -1, -3),
        (bigints.signed_right_shift, -1, 100, -1),
        (bigints.bitwise_and, -1, 255, 255),
    ],
)
def test_bigint_operations(realm, op, x, y, expected):
    result = op(BigInt(x), BigInt(y))
    assert type(result) is BigInt
    assert result == expected


@pytest.mark.parametrize(
    ("op", "x", "y", "error"),
    [
        (bigints.divide, 1, 0, "RangeError"),
        (bigints.remainder, 1, 0, "RangeError"),
        (bigints.exponentiate, 2, -1, "RangeError"),
        (bigints.exponentiate, 2, 10**12, "RangeError"),
        (bigints.left_shift, 1, 10**12, "RangeError"),
        (bigints.unsigned_right_shift, 1, 1, "TypeError"),
    ],
)
def test_bigint_errors(realm, op, x, y, error):
    with pytest.raises(JSThrow) as caught:
        op(BigInt(x), BigInt(y))
    assert caught.value.value.prototype is realm.intrinsics[f"%{error}.prototype%"]
