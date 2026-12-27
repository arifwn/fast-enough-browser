"""Statements, completion values, scopes and declarations."""

import pytest

from fastenough import js


def table(cases):
    return pytest.mark.parametrize(("source", "expected"), cases)


U = js.Undefined


@table(
    [
        ("", U),
        ("1; var x = 2", 1.0),
        ("1; if (true) {}", U),
        ("1; if (false) 2", U),
        ("1; { }", 1.0),
        ("do { 7; continue } while (false)", 7.0),
        ("for (var i = 0; i < 3; i++) i", 2.0),
        ("var i = 0; while (i < 3) { i++; if (i == 2) continue; i }", 3.0),
        ("1; while (false) {}", U),
        ("a: { 1; break a; 2 }", 1.0),
        ("switch (1) { case 1: 'x'; break }", "x"),
        ("switch (1) { case 2: 'x' }", U),
        ("1; try { 2 } finally { 3 }", 2.0),
        ("try { throw 1 } catch { 2 } finally { 3 }", 2.0),
        ("a: try { 1 } finally { break a }", U),
        ("1; with ({}) { }", U),
    ],
)
def test_completion_values(run, source, expected):
    assert run(source) == expected


@table(
    [
        ("function f() { try { return 1 } finally { return 2 } } f()", 2.0),
        ("function f() { try { throw 1 } finally { return 3 } } f()", 3.0),
        ("function f() { var r = 1; try { return r } finally { r = 2 } } f()", 1.0),
        ("function f() { for (;;) { try { return 1 } finally { break } } return 2 } f()", 2.0),
        ("var n = 0; a: for (var i = 0; i < 3; i++) for (var j = 0; j < 3; j++) { if (j == 1) continue a; n += 10 * i + j } n", 30.0),
        ("var n = 0; a: b: while (n < 3) { n++; continue a } n", 3.0),
        ("var r = ''; switch (2) { case 1: r += 1; case 2: r += 2; case 3: r += 3 } r", "23"),
        ("var r = ''; switch (9) { case 1: r += 1; default: r += 'd'; case 3: r += 3 } r", "d3"),
        ("var f = []; for (let i = 0; i < 3; i++) f.push(() => i); f[0]() + f[1]() * 10 + f[2]() * 100", 210.0),
        ("var f = []; for (var i = 0; i < 3; i++) f.push(() => i); f[0]()", 3.0),
        ("var f = []; for (let i = 0; i < 3; i++) { f.push(() => i); i++ } f[0]() + f[1]()", 4.0),
        ("var f; for (let i = 0; f === undefined; i++) f = () => i++; f(); f()", 1.0),
        ("let x = 1; { let x = 2 } x", 1.0),
        ("var x = 1; { var x = 2 } x", 2.0),
        ("try { null.x } catch (e) { e.constructor === TypeError }", True),
        ("var e = 1; try { throw 2 } catch (e) { var f = e } f * 10 + e", 21.0),
        ("function f() { return g(); function g() { return 1 } } f()", 1.0),
        ("x; var x = 1", U),
    ],
)  # fmt: skip
def test_control_flow(run, source, expected):
    assert run(source) == expected


@table(
    [
        ("x; let x = 1", "ReferenceError: Cannot access 'x' before initialization"),
        ("typeof x; let x", "ReferenceError: Cannot access 'x' before initialization"),
        ("f(); let y = 1; function f() { y }", "ReferenceError: Cannot access 'y' before initialization"),
        ("x = 1; let x", "ReferenceError: Cannot access 'x' before initialization"),
        ("let x = x", "ReferenceError: Cannot access 'x' before initialization"),
        ("switch (1) { case 0: let z; break; case 1: z }", "ReferenceError: Cannot access 'z' before initialization"),
        ("for (let i = i;;) {}", "ReferenceError: Cannot access 'i' before initialization"),
    ],
)  # fmt: skip
def test_temporal_dead_zone(run, source, expected):
    assert run.throws(source) == expected


def test_scripts_share_the_global_environment(run):
    run("var a = 1; let b = 2; const c = 3; function d() {}")
    assert run("a + b + c + typeof d") == "6function"
    assert run("this.a === a && this.b === undefined && this.d === d") is True
    for source in ("let a", "var b", "const d = 1", "function c() {}"):
        assert run.throws(source).startswith("SyntaxError: Identifier '")


def test_a_failed_declaration_check_declares_nothing(run):
    run("let taken")
    run.throws("var other; let taken")
    assert run("typeof other + ('other' in this)") == "undefinedfalse"


@table(
    [
        # Annex B: a block's function is also a var in sloppy code.
        ("{ function f() {} } typeof f", "function"),
        ("var seen = typeof f; { function f() {} } seen", "undefined"),
        ("'use strict'; { function f() {} } typeof f", "undefined"),
        ("let g = 1; { function g() {} } g", 1.0),
        ("if (true) function h() {} typeof h", "function"),
        (
            "function f() { { function k() { return 1 } } return k() } f()",
            1.0,
        ),
        ("l: function m() {} typeof m", "function"),
    ],
)
def test_block_functions(run, source, expected):
    assert run(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "function* f() {}",
        "(function* () {})",
        "({*m() {}})",
        "async function f() {}",
        "async () => 1",
        "import('a')",
    ],
)
def test_generators_async_and_modules_are_not_supported(run, source):
    with pytest.raises(NotImplementedError):
        run(source)
