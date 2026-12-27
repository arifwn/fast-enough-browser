"""Functions: parameters, ``this``, ``arguments``, closures and ``new``."""

import pytest


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("function f(a, b) { return b } f(1)", None),
        ("function f(a, a) { return a } f(1, 2)", 2.0),
        ("function f(a, b = a + 1, ...c) { return b * 10 + c.length } f(1)", 20.0),
        ("function f(a, b = 2) {} function g(a, ...r) {} f.length + g.length", 2.0),
        ("var x = 1; function f(a = () => x) { var x = 2; return a() } f()", 1.0),
        ("function f(a, g = () => a) { var a = 2; return g() + a } f(1)", 3.0),
        ("function f(a) { a = 2; return arguments[0] } f(1)", 2.0),
        ("function f(a) { arguments[0] = 3; return a } f(1)", 3.0),
        ("function f(a) { 'use strict'; a = 2; return arguments[0] } f(1)", 1.0),
        ("function f(a = 0) { a = 2; return arguments[0] } f(1)", 1.0),
        ("function f() { return arguments.length } f(1, 2, 3)", 3.0),
        ("function f() { var g = () => arguments[0]; return g(9) } f(5)", 5.0),
        ("function f() { return this === globalThis } f()", True),
        ("function f() { 'use strict'; return this } f() === undefined", True),
        ("function f() { return typeof this } f.call(1)", "object"),
        ("function f() { 'use strict'; return typeof this } f.call(1)", "number"),
        ("var o = {v: 1, f() { return (() => this.v)() }}; o.f()", 1.0),
        ("function F() { this.a = 1 } new F().a", 1.0),
        ("function F() { return {a: 2} } new F().a", 2.0),
        ("function F() { this.a = 3; return 5 } new F().a", 3.0),
        ("function F() {} new F() instanceof F && F.prototype.constructor === F", True),
        ("function F() { return new.target === F } F()", False),
        ("function F() { this.t = new.target === F } new F().t", True),
        ("function f() { return () => new.target } f()() === undefined", True),
        ("var g = function h() { return h === g }; g()", True),
        ("var g = function h() { h = 1; return typeof h }; g()", "function"),
        ("typeof h; var g = function h() {}; typeof h", "undefined"),
        ("function c() { var n = 0; return () => ++n } var a = c(), b = c(); a(); a() * 10 + b()", 21.0),
        ("function f(n) { return n < 2 ? n : f(n - 1) + f(n - 2) } f(12)", 144.0),
        ("(x => y => x + y)(1)(2)", 3.0),
        ("var f = (a, b) => ({s: a + b}); f(1, 2).s", 3.0),
    ],
)  # fmt: skip
def test_calls(run, source, expected):
    value = run(source)
    if expected is None:
        assert repr(value) == "js.Undefined"
    else:
        assert value == expected


def test_a_named_function_expression_cannot_be_reassigned_in_strict_mode(run):
    assert run.throws("'use strict'; (function h() { h = 1 })()") == (
        "TypeError: Assignment to constant variable."
    )


@pytest.mark.parametrize(
    "source",
    ["(function () { 'use strict'; arguments.callee })()", "(function () {}).caller"],
)
def test_restricted_properties(run, source):
    assert run.throws(source).startswith("TypeError: 'caller', 'callee'")


def test_host_functions_call_back_into_scripts(run):
    run.realm.global_object.set(
        "twice", run.realm.host_function(lambda f: f.call(None, f.call(None, 1)))
    )
    assert run("twice(x => x * 3)") == 9.0
