"""Destructuring, spread, ``for-in``, ``for-of``, templates and ``super`` in
object literals.
"""

import threading

import pytest

from fastenough import js

#: An iterable of endless ones that counts how often it was closed.
ENDLESS = """
var closed = 0;
var it = {[Symbol.iterator]() {
  return {
    next() { return {value: 1, done: false} },
    return() { closed++; return {} },
  };
}};
"""


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("var [a, b = 2, ...c] = [1, undefined, 3, 4]; '' + a + b + c", "123,4"),
        ("var [, a, , b = 9] = [1, 2, 3]; a + b", 11.0),
        ("var {x, y: z = 3, ...r} = {x: 1, q: 2, w: 3}; '' + x + z + r.q + r.w", "1323"),
        ("var k = 'x'; var {[k + 'y']: v, ...r} = {xy: 1, z: 2}; v * 10 + r.z", 12.0),
        ("let [a, [b, {c}]] = [1, [2, {c: 3}]]; a * 100 + b * 10 + c", 123.0),
        ("const {a: {b}} = {a: {b: 4}}; b", 4.0),
        ("var o = {}; [o.a, {b: o.b}] = [1, {b: 2}]; o.a + o.b", 3.0),
        ("var a = 1, b = 2; [a, b] = [b, a]; a * 10 + b", 21.0),
        ("var x; var v = [x] = [7]; v.length + x", 8.0),
        ("function f({a}, [b], c = a + b) { return c } f({a: 1}, [2])", 3.0),
        ("try { throw {m: 'no'} } catch ({m}) { m }", "no"),
        ("var f = ([a] = [5]) => a; f()", 5.0),
        ("var [f = () => 1] = []; f.name", "f"),
        ("function f(...[a, b]) { return a + b } f(1, 2)", 3.0),
        ("function f(...a) { return a.length } f(...[1, 2, 3], 4)", 4.0),
        ("[0, ...[1, 2], , ...[]].length", 4.0),
        ("function F(a, b) { this.s = a + b } new F(...[1, 2]).s", 3.0),
        ("var o = {a: 1, ...{b: 2}, ...null, ...'hi'}; '' + o.a + o.b + o['1']", "12i"),
        ("var s = ''; for (var k in {a: 1, b: 2}) s += k; s", "ab"),
        ("var s = ''; for (var k in null) s += k; s", ""),
        ("var s = 0; for (const x of [1, 2, 3]) s += x; s", 6.0),
        ("var f = []; for (let k in {a: 1, b: 2}) f.push(() => k); f[0]() + f[1]()", "ab"),
        ("var s = 0; for (const [k, v] of [[1, 2], [3, 4]]) s += k * v; s", 14.0),
        ("var x; for ({a: x} of [{a: 9}]); x", 9.0),
        ("var o = {}; for (o.k of [1, 2]); o.k", 2.0),
        ("for (var a = 'init' in {}); a", "init"),
        ("`a${1}b${'c'}d`", "a1bcd"),
        ("`${{toString() { return 'T' }, valueOf() { return 1 }}}`", "T"),
        ("`line\r\nnext`.length", 9.0),
        ("function t(s, ...v) { return s.raw[0] + s[1] + v[0] } t`\\n${1}x`", "\\nx1"),
        ("function t(s) { return s[0] === undefined && s.raw[0] } t`\\u`", "\\u"),
        ("var o = {p: 'o', t() { return this.p }}; o.t``", "o"),
        (
            ("var p = {hi() { return 'p' + this.v }};"
            "var o = {__proto__: p, v: 1, hi() { return 'o' + super.hi() }}; o.hi()"),
            "op1",
        ),
        (
            ("var p = {get v() { return this.w }};"
            "var o = {__proto__: p, w: 5, f() { return (() => super.v)() }}; o.f()"),
            5.0,
        ),
        (
            ("var p = {}; var o = {__proto__: p, f() { super.x = 1; super.x += 1 }};"
            "o.f(); '' + o.x + p.x"),
            "NaNundefined",
        ),
    ],
)  # fmt: skip
def test_values(run, source, expected):
    assert run(source) == expected


@pytest.mark.parametrize(
    ("source", "closed"),
    [
        ("var [a] = it;", 1),
        ("var [] = it;", 1),
        ("for (var x of it) break;", 1),
        ("(function () { for (var x of it) return })();", 1),
        ("try { for (var x of it) throw 1 } catch {}", 1),
        ("a: for (var i = 0; i < 2; i++) for (var x of it) continue a;", 2),
        ("try { var [{a = missing}] = it } catch {}", 1),
        ("try { for (const {a: {b}} of it); } catch {}", 1),
        ("try { [null.x] = it } catch {}", 1),
        ("for (var i = 0, x; i < 1; i++) { for (x of it) { break } }", 1),
    ],
)
def test_iterators_are_closed(run, source, closed):
    assert run(ENDLESS + source + "; closed") == closed


def test_a_throw_wins_over_the_error_of_return(run):
    source = """
    var it = {[Symbol.iterator]() {
      return {next() { return {done: false} }, return() { throw 'return' }};
    }};
    var seen = '';
    try { for (var x of it) throw 'body' } catch (e) { seen += e }
    try { for (var x of it) break } catch (e) { seen += e }
    seen
    """
    assert run(source) == "bodyreturn"


def test_for_in_order_shadowing_and_deletion(run):
    source = """
    var proto = {p: 1, shadowed: 1, gone: 1};
    var o = {__proto__: proto, b: 1, 2: 1, a: 1, 1: 1, later: 1};
    Object.defineProperty(o, 'shadowed', {value: 1, enumerable: false});
    var s = [];
    for (var k in o) { s.push(k); delete o.later; delete proto.gone; o.added = 1 }
    s.join()
    """
    assert run(source) == "1,2,b,a,p"


def test_templates_are_frozen_and_one_per_site_and_script(run):
    run("var t = s => s; function g() { return t`x` }")
    assert run("g() === g() && Object.isFrozen(g()) && Object.isFrozen(g().raw)")
    run("var first = g()")
    assert run("t`x` !== t`x`") is True
    assert run("t`y`") != run("t`y`")
    assert run("g() === first") is True


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("var {} = null", "TypeError: Cannot destructure 'null' as it is null."),
        ("var [a] = {}", "TypeError: Value is not iterable"),
        ("[...1]", "TypeError: Value is not iterable"),
        ("let [a = b, b] = []", "ReferenceError: Cannot access 'b' before initialization"),
        ("let x = 1; for (const x of x) {}", "ReferenceError: Cannot access 'x' before initialization"),
    ],
)  # fmt: skip
def test_errors(run, source, error):
    assert run.throws(source) == error


#: Loops whose setup needs no script run of its own.
ENDLESS_LOOPS = [
    ENDLESS + "for (var x of it);",
    ENDLESS + "[...it]",
    ENDLESS + "var [...a] = it",
    ENDLESS + "(function () {})(...it)",
]


@pytest.mark.parametrize("source", ENDLESS_LOOPS)
def test_the_step_budget_stops_iteration(make_run, source):
    with pytest.raises(js.Terminated):
        make_run(steps=100_000)(source)


def huge_object(run, keys=200_000):
    """A global ``o`` with many keys, made from Python: no script steps."""
    run("var o = {}")
    handle = run("o")
    for i in range(keys):
        handle.set(str(i), 1.0)


@pytest.mark.slow
def test_the_step_budget_stops_for_in_over_a_huge_object(make_run):
    run = make_run(steps=5000)
    huge_object(run, 20_000)
    with pytest.raises(js.Terminated):
        run("for (var k in o);")
    assert run("k") != "19999"


@pytest.mark.slow
@pytest.mark.parametrize("source", ["for (var k in o) for (;;) break;", *ENDLESS_LOOPS])
def test_interrupt_stops_iteration(run, source):
    if "in o" in source:
        huge_object(run)
    timer = threading.Timer(0.05, run.agent.interrupt)
    timer.start()
    try:
        with pytest.raises(js.Terminated):
            run(source)
    finally:
        timer.cancel()
