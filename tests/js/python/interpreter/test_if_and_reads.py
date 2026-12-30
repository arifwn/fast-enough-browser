"""``if`` blocks run without a generator, and reads from typed arrays that
take the short path. The expected strings are from Node v26.15.0.
"""

from __future__ import annotations

import pytest

from fastenough import js


def evaluate(source, **limits):
    agent = js.get_engine("python").create_agent(limits=js.Limits(**limits))
    realm = agent.create_realm()
    value = realm.evaluate_script(source)
    return realm.global_object.get("String").call(None, value)


CASES = [
    # Completion values.
    ("1; if (true) { }", "undefined"),
    ("1; if (true) { 2; 3 }", "3"),
    ("1; if (true) { 2; var a = 5; }", "2"),
    ("1; if (true) { 2; if (false) { 3 } }", "undefined"),
    ("1; if (true) { 2; if (true) { ; } }", "undefined"),
    ("1; if (false) 2; else if (true) { 4 } else 5", "4"),
    ("1; if (false) 2; else if (false) 3", "undefined"),
    ("1; do { if (true) { 7; break } } while (0)", "7"),
    ("1; do { if (true) { break } } while (0)", "undefined"),
    ("1; do { 3; if (true) { if (true) { break } } } while (0)", "undefined"),
    ("var f = () => 8; 1; if (true) { f(); var b = 2; if (false) {} }", "undefined"),
    ("var f = () => 8; 1; if (true) { 2; f(); var b = f() }", "8"),
    ("1; if (true) { 2; { 3 } }", "3"),
    ("1; if (true) { let x = 4; x }", "4"),
    # Leaving from inside, before and after something needed a generator.
    ("(() => { if (1) { if (1) { return 'a' } } return 'b' })()", "a"),
    ("(() => { if (1) { eval('1'); if (1) { return 'a' } } return 'b' })()", "a"),
    (
        (
            "let s = ''; for (let i = 0; i < 4; i++) {"
            " if (i === 1) { s += 'x'; continue } if (i === 3) { break } s += i } s"
        ),
        "0x2",
    ),
    (
        "let r; try { if (1) { r = 1; null.x } } catch (e) { r = e.name + r } r",
        "TypeError1",
    ),
    (
        "function* g() { if (1) { yield 1; if (1) { yield 2 } yield 3 } } [...g()].join()",
        "1,2,3",
    ),
    ("if (1) { function h() { return 6 } } h()", "6"),
    # Conditions: the value, not a boolean, of a logical expression.
    (
        "var o = { a: true, b: false, c: 0, d: '' }; [o.a && o.c, o.b || o.d].join('|')",
        "0|",
    ),
    (
        "var z = [false ?? 1, true ?? 1, null ?? false, false || null].join()",
        "undefined",
    ),
    (
        "[false ?? 1, true ?? 1, null ?? false, false || 2, true && 3].join()",
        "false,true,false,2,3",
    ),
    (
        "[NaN === NaN, 0 === -0, 1 === '1', true === 1, 'a' === 'a'].join()",
        "false,true,false,false,true",
    ),
    (
        "[1n === 1n, 1n === 1, null === undefined, null === null].join()",
        "true,false,false,true",
    ),
    ("const q = {}; [q === q, q === {}, q !== q].join()", "true,false,false"),
    # Reads from typed arrays.
    (
        "var t = new Uint16Array([5, 6]); [t.length, t.byteLength, t.byteOffset, t[1]].join()",
        "2,4,0,6",
    ),
    (
        "var t = new Uint8Array(2); [t[2], t['-0'], t['1.5'], t.nothing, t[-1]].join('|')",
        "||||",
    ),
    ("var t = new BigInt64Array(1); typeof t[0]", "bigint"),
    (
        "var t = new Uint8Array(3); Object.defineProperty(t, 'length', { value: 9 }); t.length",
        "9",
    ),
    (
        (
            "var t = new Uint8Array(3);"
            "Object.defineProperty(t, 'length', { get() { return this === t } }); t.length"
        ),
        "true",
    ),
    ("class T extends Uint8Array { get length() { return 42 } } new T(3).length", "42"),
    (
        "var o = Object.create(new Uint8Array(3)); try { o.length } catch (e) { e.name }",
        "TypeError",
    ),
    ("var o = Object.create(new Uint8Array([7])); [o[0], o[1]].join()", "7,"),
    ("Uint8Array.prototype[3] = 1; new Uint8Array(1)[3]", "undefined"),
    (
        "var t = new Uint8Array(3); Object.setPrototypeOf(t, null); [t.length, t[0]].join()",
        ",0",
    ),
    (
        "var t = new Uint8Array(3); t.__proto__ = new Proxy({}, { get: (a, k) => k }); t.abc",
        "abc",
    ),
    (
        (
            "var b = new ArrayBuffer(4, { maxByteLength: 8 }), t = new Uint8Array(b, 2);"
            "var r = [t.length]; b.resize(8); r.push(t.length); b.resize(1);"
            "r.push(t.length, t.byteOffset, t[0]); r.join()"
        ),
        "2,6,0,0,",
    ),
    ("var t = new Uint8Array([1, 2]); t[0]++; t[1] += 5; t.join()", "2,7"),
    ("new Uint8Array(3).constructor.name", "Uint8Array"),
]


@pytest.mark.parametrize(("source", "expected"), CASES)
def test_matches_node(source, expected):
    assert evaluate(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "if (1) {" * 45 + "7" + "}" * 45,  # the parser takes 100 levels
        "if (0) { 1 } else " * 1500 + "7",
        "(() => { " + "if (1) {" * 45 + "return 7" + "}" * 45 + " })()",
    ],
    ids=["blocks", "else-if", "return"],
)
def test_deep_nesting_does_not_recurse(source):
    assert evaluate(source) == "7"


def test_a_loop_of_if_blocks_is_stopped():
    with pytest.raises(js.Terminated):
        evaluate("for (var i = 0; ; i++) { if (i) { if (i) { i = 1 } } }", steps=10_000)
