"""Expressions, operators and references."""

import pytest

from fastenough import js


def table(cases):
    return pytest.mark.parametrize(("source", "expected"), cases)


@table(
    [
        ("1 + 2 * 3", 7.0),
        ("'a' + 1 + 2", "a12"),
        ("1 + 2 + 'a'", "3a"),
        ("7 % -3", 1.0),
        ("2 ** 10", 1024.0),
        ("-7 >>> 0", 4294967289.0),
        ("1 << 31", -2147483648.0),
        ("5 & 3 | 8 ^ 1", 9.0),
        ("10n ** 3n - 1n", js.BigInt(999)),
        ("null + 1", 1.0),
        ("!''", True),
        ("-'3'", -3.0),
        ("~5", -6.0),
        ("void 1", js.Undefined),
        ("1 < 2", True),
        ("'b' > 'a'", True),
        ("NaN <= NaN", False),
        ("undefined >= 0", False),
        ("null == undefined", True),
        ("null === undefined", False),
        ("'1' != 1", False),
        ("({valueOf() { return 4 }}) * 2", 8.0),
        ("({toString() { return 'x' }}) + 'y'", "xy"),
        ("0 || 'a'", "a"),
        ("0 && x", 0.0),
        ("0 ?? 1", 0.0),
        ("null ?? 1", 1.0),
        ("true ? 1 : x", 1.0),
        ("(1, 2)", 2.0),
        ("'a' in {a: 1}", True),
        ("[] instanceof Array", True),
        ("'abc'.length + 'abc'[1]", "3b"),
        ("[1, , 3].length", 3.0),
        ("1 in [1, , 3]", False),
        ("[1, 2, ].length", 2.0),
    ],
)
def test_operators_and_literals(run, source, expected):
    value = run(source)
    assert (type(value), value) == (type(expected), expected)


@table(
    [
        ("typeof undefinedName", "undefined"),
        ("typeof null", "object"),
        ("typeof function () {}", "function"),
        ("typeof (() => 1)", "function"),
        ("typeof 1n", "bigint"),
        ("var o = {a: 1}; delete o.a; 'a' in o", False),
        ("var o = {}; delete o.missing", True),
        ("var x = 1; delete x", False),
        ("y = 1; delete y", True),
        ("delete 1", True),
        ("delete null?.a", True),
        ("var o = {n: 1}; o.n += 5; o.n", 6.0),
        ("var o = {n: 1}; o['n']++; ++o.n", 3.0),
        ("var x = 1; x++ + x", 3.0),
        ("var x = 5; x **= 2; x >>= 1; x", 12.0),
        ("var x = 0; x ||= 3; x &&= x + 1; x ??= 9; x", 4.0),
        ("var o = {a: {b: {c: 1}}}; o?.a?.['b'].c", 1.0),
        ("var o = null; o?.a.b.c", js.Undefined),
        ("var f; f?.()", js.Undefined),
        ("var o = {f() { return this.v }, v: 3}; o?.f()", 3.0),
        ("var o = {f() { return this.v }, v: 3}; (o?.f)()", 3.0),
        ("var o = {a: {f() { return this.v }, v: 4}}; (o.a.f)()", 4.0),
        ("var o = {f() { return this }}; (0, o.f)() === this", True),
    ],
)
def test_references(run, source, expected):
    assert run(source) == expected


@table(
    [
        ("var o = {a: 1, 'b c': 2, 3: 4, 1n: 5}; o['b c'] + o[3] + o[1]", 11.0),
        ("var k = 'x'; ({[k + 'y']: 1}).xy", 1.0),
        ("var x = 2; ({x}).x", 2.0),
        ("var o = {__proto__: {p: 1}}; o.p", 1.0),
        ("var o = {__proto__: 5}; o.__proto__ === 5", False),
        ("var o = {'__proto__': null}; typeof o.toString", "undefined"),
        ("var o = {['__proto__']: 1}; o.__proto__", 1.0),
        ("var o = {get a() { return 1 }, set a(v) { this.b = v }}; o.a = 7; o.b", 7.0),
        ("({m() {}}).m.name", "m"),
        ("({get g() { return 1 }, f: function () {}}).f.name", "f"),
        ("var o = {[1 + 1]: () => 1}; o[2].name", "2"),
        ("var f = function () {}; f.name", "f"),
        ("var f; (f) = function () {}; f.name", ""),
        ("var f; f = (function () {}); f.name", "f"),
    ],
)
def test_object_literals_and_names(run, source, expected):
    assert run(source) == expected


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("nope", "ReferenceError: nope is not defined"),
        ("'use strict'; nope = 1", "ReferenceError: nope is not defined"),
        ("null.x", "TypeError: Cannot read properties of null (reading 'x')"),
        (
            "var u; u.x = 1",
            "TypeError: Cannot set properties of undefined (setting 'x')",
        ),
        ("var o = {}; o.nope()", "TypeError: o.nope is not a function"),
        ("var x = 1; x()", "TypeError: x is not a function"),
        ("new (() => 1)", "TypeError: (intermediate value) is not a constructor"),
        ("const c = 1; c = 2", "TypeError: Assignment to constant variable."),
        ("const c = 1; c++", "TypeError: Assignment to constant variable."),
        ("1n + 1", "TypeError: Cannot mix BigInt and other types, use explicit conversions"),
        ("'a' in 'abc'", "TypeError: Cannot use 'in' operator to search for 'a' in abc"),
        ("1 instanceof 1", "TypeError: Right-hand side of 'instanceof' is not an object"),
    ],
)  # fmt: skip
def test_errors(run, source, error):
    assert run.throws(source) == error


def test_the_target_is_resolved_before_the_value(run):
    assert run("var o = {}; var x = 0; with (o) { x = (o.x = 2, 1) } [x, o.x] + ''") == (
        "1,2"
    )  # fmt: skip


def test_the_key_is_converted_once_and_after_the_value(run):
    source = """
    var log = [], o = {};
    var key = {toString() { log.push('key'); return 'k' }};
    o[key] = (log.push('value'), 1);
    o[key] += 1;
    log + ':' + o.k
    """
    assert run(source) == "value,key,key:2"


def test_a_long_operator_chain_does_not_recurse(run):
    assert run("var a = 1; " + " + ".join(["a"] * 20_000)) == 20_000.0
    assert run("var o = {}; o.o = o; o" + ".o" * 20_000 + " === o") is True
