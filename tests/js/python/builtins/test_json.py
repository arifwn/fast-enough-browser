from __future__ import annotations

import math

import pytest

from fastenough import js

U = js.Undefined


def parse(s, *args):
    return s("JSON.parse").call(None, *args)


def stringify(s, *args):
    return s("JSON.stringify").call(None, *args)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1", 1.0),
        ("-0", -0.0),
        (" \t\r\n1.5e+3 ", 1500.0),
        ("1E400", math.inf),
        ("true", True),
        ("false", False),
        ("null", js.Null),
        ('""', ""),
        ('"a\\"\\\\\\/\\b\\f\\n\\r\\t\\u0041"', 'a"\\/\b\f\n\r\tA'),
        ('"\\ud83d\\ude00"', "\U0001f600"),
        ('"\\ud800x"', "\ud800x"),
        ('"\U0001f600\u2028\x7f"', "\U0001f600\u2028\x7f"),
    ],
)
def test_parse_scalars(s, text, expected):
    result = parse(s, text)
    assert result == expected
    assert type(result) is type(expected)
    if expected == 0:
        assert math.copysign(1, result) == math.copysign(1, expected)


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "01",
        "1.",
        ".5",
        "+1",
        "- 1",
        "0x1",
        "NaN",
        "Infinity",
        "undefined",
        "tru",
        "1 2",
        "[1,]",
        "[,1]",
        "[1 2]",
        "{a:1}",
        "{'a':1}",
        '{"a":1,}',
        '{"a" 1}',
        '{"a":}',
        "[",
        "{",
        '"a',
        '"a\nb"',
        '"\\x41"',
        '"\\u12"',
        "\ufeff1",
        "\u00a01",
        "//x\n1",
        "]",
    ],
)
def test_parse_errors(s, text):
    with pytest.raises(js.ThrownError, match="SyntaxError"):
        parse(s, text)


def test_parse_structures(s):
    made = parse(s, '{"b": [1, {}, []], "2": 1, "a": 1, "a": 2, "__proto__": 3}')
    assert made.keys() == ["2", "b", "a", "__proto__"]
    assert made.get("a") == 2.0
    assert s("Object.getPrototypeOf").call(None, made) == s("Object.prototype")
    array = made.get("b")
    assert s("Array.isArray").call(None, array)
    assert array.get("length") == 3.0


def test_parse_converts_its_argument(s):
    log = []
    assert parse(s, s.logger(log, "text", "[1]", "toString")).get("0") == 1.0
    assert log == ["text"]


def test_reviver(s):
    seen = []

    def reviver(name, value):
        seen.append(name)
        if name == "drop":
            return U
        return value * 2 if isinstance(value, float) else value

    made = parse(s, '{"a": [1, 2], "drop": 3, "b": 4}', s.function(reviver))
    assert seen == ["0", "1", "a", "drop", "b", ""]
    assert made.keys() == ["a", "b"]
    assert s.items(made.get("a")) == [2.0, 4.0]
    assert parse(s, "[1]", 5.0).get("0") == 1.0
    with pytest.raises(js.ThrownError, match="boom"):
        parse(s, "[1]", s.throwing())


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1.5, "1.5"),
        (-0.0, "0"),
        (math.nan, "null"),
        (-math.inf, "null"),
        (1e21, "1e+21"),
        (True, "true"),
        (js.Null, "null"),
        (U, U),
        ('a"\\\b\f\n\r\t\x00\x1f\x7f/', '"a\\"\\\\\\b\\f\\n\\r\\t\\u0000\\u001f\x7f/"'),
        ("\U0001f600", '"\U0001f600"'),
        ("\ud800a\udc00", '"\\ud800a\\udc00"'),
        ("\udc00\ud800", '"\\udc00\\ud800"'),
    ],
)
def test_stringify_scalars(s, value, expected):
    assert stringify(s, value) == expected


def test_stringify_structures(s):
    symbol = s("Symbol").call(None, "s")
    made = s.object(a=1.0, u=U, f=s("isNaN"), s=symbol)
    made.set(symbol, 1.0)
    made.set("list", s.array(1.0, U, s("isNaN"), symbol))
    made.set("empty", s.object())
    made.set("none", s.array())
    assert stringify(s, made) == (
        '{"a":1,"list":[1,null,null,null],"empty":{},"none":[]}'
    )
    assert stringify(s, s("isNaN")) is U
    assert stringify(s, symbol) is U


@pytest.mark.parametrize(
    ("space", "gap"),
    [(2.0, "  "), (20.0, " " * 10), (0.5, ""), (-1.0, ""), ("\t", "\t"), (U, "")],
)
def test_stringify_indent(s, space, gap):
    made = s.object(a=s.array(1.0, s.object()), b=2.0)
    result = stringify(s, made, U, space)
    if not gap:
        assert result == '{"a":[1,{}],"b":2}'
    else:
        assert result == (
            f'{{\n{gap}"a": [\n{gap * 2}1,\n{gap * 2}{{}}\n{gap}],\n{gap}"b": 2\n}}'
        )


def test_stringify_space_of_a_long_string_and_objects(s):
    array = s.array(1.0)
    assert stringify(s, array, U, "abcdefghijklm") == "[\nabcdefghij1\n]"
    assert stringify(s, array, U, s("Number").construct(1.0)) == "[\n 1\n]"
    assert stringify(s, array, U, s("String").construct("--")) == "[\n--1\n]"


def test_replacer_function_and_to_json(s):
    log = []

    def replacer(key, value):
        log.append(key)
        return value

    inner = s.object(toJSON=s.function(lambda key: f"json of {key!r}"))
    assert stringify(s, s.object(a=inner), s.function(replacer)) == (
        '{"a":"json of \'a\'"}'
    )
    assert log == ["", "a"]
    assert stringify(s, 1.0, s.function(lambda k, v: U)) is U


def test_replacer_list(s):
    made = s.object(a=1.0, b=2.0, c=s.object(a=3.0, z=4.0))
    made.set("1", 5.0)
    keys = s.array("c", "a", 1.0, "a", s("String").construct("b"), True, js.Null)
    assert stringify(s, made, keys) == '{"c":{"a":3},"a":1,"1":5,"b":2}'
    assert stringify(s, s.array(1.0), s.array()) == "[1]"


def test_wrapper_objects(s):
    values = s.array(
        s("Number").construct(3.0),
        s("String").construct("x"),
        s("Boolean").construct(False),
    )
    assert stringify(s, values) == '[3,"x",false]'


def test_bigint_is_a_type_error(s):
    for value in (js.BigInt(1), s("Object").call(None, js.BigInt(1))):
        with pytest.raises(js.ThrownError, match="BigInt"):
            stringify(s, value)
    s("BigInt.prototype").set("toJSON", s.function(lambda key: "big"))
    assert stringify(s, js.BigInt(1)) == '"big"'


def test_cycles_and_shared_values(s):
    shared = s.object(x=1.0)
    assert stringify(s, s.array(shared, shared)) == '[{"x":1},{"x":1}]'
    made = s.object()
    made.set("self", s.array(made))
    with pytest.raises(js.ThrownError, match="circular"):
        stringify(s, made)


def test_throwing(s):
    made = s.object()
    s.accessor(made, "a", get=s.throwing().call)
    with pytest.raises(js.ThrownError, match="boom"):
        stringify(s, made)
    for args in (
        (s.object(toJSON=s.throwing()),),
        (1.0, s.throwing()),
    ):
        with pytest.raises(js.ThrownError, match="boom"):
            stringify(s, *args)


@pytest.mark.slow
def test_deep_nesting_does_not_recurse(s):
    text = "[" * 100_000 + "]" * 100_000
    made = parse(s, text)
    assert stringify(s, made) == text
    revived = parse(s, text, s.function(lambda key, value: value))
    assert stringify(s, revived) == text
    objects = '{"a":' * 100_000 + "1" + "}" * 100_000
    assert stringify(s, parse(s, objects)) == objects


def test_endless_nesting_is_a_range_error(s):
    def to_json(key):
        return s.array(s.object(toJSON=s.function(to_json)))

    from fastenough.js.python.builtins import json as module

    limit, module.MAX_DEPTH = module.MAX_DEPTH, 100
    try:
        with pytest.raises(js.ThrownError, match="RangeError"):
            stringify(s, s.object(toJSON=s.function(to_json)))
    finally:
        module.MAX_DEPTH = limit


def test_indentation_that_is_too_long_is_a_range_error(s, monkeypatch):
    from fastenough.js.python.runtime import strings

    monkeypatch.setattr(strings, "MAX_STRING_LENGTH", 1000)
    text = "[" * 100 + "]" * 100
    with pytest.raises(js.ThrownError, match="Invalid string length"):
        stringify(s, parse(s, text), U, 10.0)


@pytest.mark.parametrize(
    "text",
    [
        "[" + "1," * 400_000 + "1]",
        '"' + "a" * 2_000_000 + '"',
        '"' + "\\n" * 500_000 + '"',
    ],
)
def test_parse_can_be_stopped(make, text):
    s = make(steps=2000)
    with pytest.raises(js.Terminated):
        parse(s, text)


def test_stringify_can_be_stopped(make):
    s = make(steps=2000)
    with pytest.raises(js.Terminated):
        stringify(s, "a" * 20_000_000)
    with pytest.raises(js.Terminated):
        stringify(s, s.object(length=1.0), s("Array").call(None, 4e9))
    huge = s("Array").call(None, 4e9)
    with pytest.raises(js.Terminated):
        stringify(s, huge)
