from __future__ import annotations

import math

import pytest

from fastenough import js

FACE = "\U0001f600"
U = js.Undefined


def method(s, name):
    return s(f"String.prototype.{name}")


@pytest.mark.parametrize(
    ("name", "this", "args", "expected"),
    [
        ("at", "abc", (-1,), "c"),
        ("at", "abc", (3,), U),
        ("at", "abc", (U,), "a"),
        ("charAt", "abc", (1.7,), "b"),
        ("charAt", "abc", (-0.5,), "a"),
        ("charAt", "abc", (-1,), ""),
        ("charCodeAt", FACE, (1,), float(0xDE00)),
        ("codePointAt", FACE, (0,), float(0x1F600)),
        ("codePointAt", FACE, (1,), float(0xDE00)),
        ("codePointAt", "\ud800x", (0,), float(0xD800)),
        ("codePointAt", "a", (1,), U),
        ("concat", "a", (1.0, js.Null), "a1null"),
        ("endsWith", "abc", ("bc",), True),
        ("endsWith", "abc", ("ab", 2), True),
        ("endsWith", "abc", ("abcd",), False),
        ("endsWith", "abc", ("", -5), True),
        ("startsWith", "abc", ("b", 1), True),
        ("startsWith", "abc", ("", 10), True),
        ("includes", "abc", ("c", -10), True),
        ("includes", "abc", ("a", 1), False),
        ("indexOf", "abab", ("b",), 1.0),
        ("indexOf", "abab", ("b", 2), 3.0),
        ("indexOf", "abab", ("", 10), 4.0),
        ("indexOf", "ab", ("c",), -1.0),
        ("indexOf", FACE, ("\ude00",), 1.0),
        ("lastIndexOf", "abab", ("b",), 3.0),
        ("lastIndexOf", "abab", ("b", 2), 1.0),
        ("lastIndexOf", "abab", ("ab", math.nan), 2.0),
        ("lastIndexOf", "abab", ("a", -3), 0.0),
        ("lastIndexOf", "abab", ("", U), 4.0),
        ("lastIndexOf", "abab", ("", 1), 1.0),
        ("lastIndexOf", "a", ("ab",), -1.0),
        ("isWellFormed", FACE, (), True),
        ("isWellFormed", "a\ud800", (), False),
        ("isWellFormed", "\udc00\ud800", (), False),
        ("toWellFormed", "a\ud800b\udc00" + FACE, (), "a\ufffdb\ufffd" + FACE),
        ("localeCompare", "a", ("b",), -1.0),
        ("localeCompare", "é", ("e\u0301",), 0.0),
        ("localeCompare", "\uffff", (FACE,), -1.0),
        ("normalize", "e\u0301", (), "é"),
        ("normalize", "é", ("NFD",), "e\u0301"),
        ("normalize", "ﬁ", ("NFKC",), "fi"),
        ("normalize", "\ud800", (), "\ud800"),
        ("padStart", "ab", (5, "12"), "121ab"),
        ("padEnd", "ab", (5, "12"), "ab121"),
        ("padEnd", "ab", (4,), "ab  "),
        ("padEnd", "ab", (1,), "ab"),
        ("padEnd", "ab", (9, ""), "ab"),
        ("repeat", "ab", (3,), "ababab"),
        ("repeat", "ab", (U,), ""),
        ("repeat", "", (2**70,), ""),
        ("slice", "hello", (-3,), "llo"),
        ("slice", "hello", (1, -1), "ell"),
        ("slice", "hello", (3, 1), ""),
        ("substring", "hello", (3, 1), "el"),
        ("substring", "hello", (-3, math.nan), ""),
        ("substr", "hello", (-3, 2), "ll"),
        ("substr", "hello", (1, -1), ""),
        ("substr", "hello", (-math.inf,), "hello"),
        (
            "toUpperCase",
            "straße ﬁ" + FACE + "\ud800",
            (),
            "STRASSE FI" + FACE + "\ud800",
        ),
        ("toLowerCase", "ὈΔΟΣ İ 𐐀", (), "ὀδος i̇ 𐐨"),
        ("toLocaleUpperCase", "a", (), "A"),
        ("toLocaleLowerCase", "A", (), "a"),
        ("trim", "\ufeff\u2028\t a \u3000", (), "a"),
        ("trim", "\x1c\x85a\x1f", (), "\x1c\x85a\x1f"),
        ("trimStart", " a ", (), "a "),
        ("trimEnd", " a ", (), " a"),
        ("anchor", "x", ('a"b',), '<a name="a&quot;b">x</a>'),
        ("fontsize", "x", (3.0,), '<font size="3">x</font>'),
        ("link", "x", (U,), '<a href="undefined">x</a>'),
        ("bold", "x", (), "<b>x</b>"),
        ("fixed", 5.0, (), "<tt>5</tt>"),
    ],
)
def test_methods(s, name, this, args, expected):
    result = method(s, name).call(this, *args)
    assert result == expected
    assert type(result) is type(expected)


def test_char_code_at_out_of_range_is_nan(s):
    assert math.isnan(method(s, "charCodeAt").call("a", 1))


@pytest.mark.parametrize(
    "name", ["at", "charAt", "indexOf", "trim", "concat", "anchor", "toUpperCase"]
)
def test_this_must_be_coercible(s, name):
    for this in (U, js.Null):
        with pytest.raises(js.ThrownError, match="TypeError"):
            method(s, name).call(this)


@pytest.mark.parametrize("name", ["toString", "valueOf"])
def test_this_string_value(s, name):
    assert method(s, name).call(s("String").construct("x")) == "x"
    with pytest.raises(js.ThrownError, match="TypeError"):
        method(s, name).call(1.0)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("repeat", (-1,)),
        ("repeat", (math.inf,)),
        ("repeat", (2**30,)),
        ("padStart", (2**40,)),
        ("normalize", ("nfc",)),
    ],
)
def test_range_errors(s, name, args):
    with pytest.raises(js.ThrownError, match="RangeError"):
        method(s, name).call("abc", *args)


def test_conversion_order(s):
    cases = {
        "indexOf": ["this", "search", "position"],
        "lastIndexOf": ["this", "search", "position"],
        "startsWith": ["this", "search", "position"],
        "padStart": ["this", "length", "filler"],
        "slice": ["this", "start", "end"],
    }
    for name, names in cases.items():
        log = []
        text = s.logger(log, "this", "abc", "toString")
        if name == "padStart":
            args = [
                s.logger(log, "length", 9.0),
                s.logger(log, "filler", "x", "toString"),
            ]
        elif name == "slice":
            args = [s.logger(log, "start", 0.0), s.logger(log, "end", 1.0)]
        else:
            args = [
                s.logger(log, "search", "a", "toString"),
                s.logger(log, "position", 0.0),
            ]
        method(s, name).call(text, *args)
        assert log == names, name


@pytest.mark.parametrize("name", ["includes", "startsWith", "endsWith"])
def test_regexps_are_refused(s, name):
    looks_like = s.object()
    looks_like.set(s("Symbol.match"), True)
    with pytest.raises(js.ThrownError, match="TypeError"):
        method(s, name).call("a", looks_like)
    looks_like.set(s("Symbol.match"), False)
    assert method(s, name).call("[object Object]", looks_like) is True


def test_string_of(s):
    string = s("String")
    assert string.call(None) == ""
    assert string.call(None, U) == "undefined"
    symbol = s("Symbol").call(None, "d")
    assert string.call(None, symbol) == "Symbol(d)"
    with pytest.raises(js.ThrownError, match="TypeError"):
        string.construct(symbol)
    made = string.construct(FACE)
    assert made.get("length") == 2.0
    assert made.get("1") == "\ude00"
    assert s("Object.getPrototypeOf").call(None, made) == s("String.prototype")


def test_from_char_code_and_code_point(s):
    assert s("String.fromCharCode").call(None, 65.0, 65536.0 + 66, -1.0) == "AB\uffff"
    assert s("String.fromCharCode").call(None, 0xD83D, 0xDE00) == FACE
    assert s("String.fromCodePoint").call(None, 0x1F600, 65.0) == FACE + "A"
    assert s("String.fromCodePoint").call(None) == ""
    for bad in (-1.0, 1.5, 0x110000, math.nan, math.inf):
        with pytest.raises(js.ThrownError, match="RangeError"):
            s("String.fromCodePoint").call(None, bad)


def test_raw(s):
    raw = s("String.raw")
    template = s.object(raw=s.array("a", "b", "c"))
    assert raw.call(None, template, 1.0, 2.0, 3.0) == "a1b2c"
    assert raw.call(None, template) == "abc"
    assert raw.call(None, s.object(raw=s.object(length=-1.0))) == ""
    for bad in (js.Null, s.object()):
        with pytest.raises(js.ThrownError, match="TypeError"):
            raw.call(None, bad)
    literals = s.object(length=3.0)
    s.accessor(literals, "0", get=lambda: "x")
    s.accessor(literals, "1", get=lambda: (_ for _ in ()).throw(js.RangeError("boom")))
    with pytest.raises(js.ThrownError, match="boom"):
        raw.call(None, s.object(raw=literals))


def test_iterator(s):
    iterate = s("String.prototype")
    iterator = iterate.get(s("Symbol.iterator")).call("a" + FACE + "\ud800")
    found = []
    while not (result := iterator.get("next").call(iterator)).get("done"):
        found.append(result.get("value"))
    assert found == ["a", FACE, "\ud800"]
    assert iterator.get("next").call(iterator).get("done")
    assert s("Object.prototype.toString").call(iterator) == "[object String Iterator]"
    with pytest.raises(js.ThrownError, match="TypeError"):
        iterator.get("next").call(s.object())


def test_trim_aliases_are_the_same_functions(s):
    assert s("String.prototype.trimLeft") == s("String.prototype.trimStart")
    assert s("String.prototype.trimRight") == s("String.prototype.trimEnd")


def test_raw_over_a_huge_length_can_be_stopped(make):
    s = make(steps=5000)
    template = s.object(raw=s.object(length=2.0**53 - 1))
    with pytest.raises(js.Terminated):
        s("String.raw").call(None, template)


def test_long_work_is_charged(make):
    s = make(steps=1000)
    text = "a" * 1_000_000
    for name, args in (("toUpperCase", ()), ("indexOf", ("b",)), ("repeat", (2,))):
        with pytest.raises(js.Terminated):
            method(s, name).call(text, *args)


def test_raw_can_be_interrupted(s):
    def get():
        s.agent.interrupt()
        return "x"

    literals = s.object(length=1e9)
    s.accessor(literals, "0", get=get)
    with pytest.raises(js.Terminated):
        s("String.raw").call(None, s.object(raw=literals))
