"""``eval``, ``Function``, ``Function.prototype.toString`` and ``with``."""

import pytest

from fastenough import js


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("eval(1)", 1.0),
        ("eval('1; var x = 2')", 1.0),
        ("eval('if (true) { 5 }')", 5.0),
        ("typeof eval('')", "undefined"),
        ("var a = 1; function f() { var a = 2; return eval('a') * 10 + (0, eval)('a') } f()", 21.0),
        ("eval('var q = 1'); q + (delete q)", 2.0),
        ("function f() { eval('var z = 3'); return z } f() + typeof z", "3undefined"),
        ("function f() { eval('var z = 3'); var was = delete z; return was + typeof z } f()", "trueundefined"),
        ("function f() { eval('function g() { return 1 }'); return g() } f() + typeof g", "1undefined"),
        ("function f() { var v = 1; eval('var v = 2'); return v } f()", 2.0),
        ("'use strict'; eval('var s = 1'); typeof s", "undefined"),
        ("eval('\"use strict\"; var s2 = 1'); typeof s2", "undefined"),
        ("eval('let l = 1'); typeof l", "undefined"),
        ("function f() { return eval('arguments[0]') } f(7)", 7.0),
        ("function F() { return {r: eval('new.target') === F} } new F().r", True),
        ("var o = {v: 1, f() { return eval('this.v') }}; o.f()", 1.0),
        ("class A { #x = 4; g() { return eval('this.#x') } }; new A().g()", 4.0),
        ("class B { m() { return 'B' } }; class C extends B { n() { return eval('super.m()') } }; new C().n()", "B"),
        ("class B {}; class C extends B { constructor() { eval('super()') } }; new C() instanceof C", True),
        ("try { throw 1 } catch (e) { eval('var e = 2'); e }", 2.0),
        ("eval('{ function bf() {} }'); typeof bf", "function"),
        ("function f() { eval('{ function bg() {} }'); return typeof bg } f() + typeof bg", "functionundefined"),
        ("var fs = []; for (let i = 0; i < 3; i++) fs.push(eval('() => i')); '' + fs[0]() + fs[2]()", "02"),
        ("var x = 'global'; function f() { var x = 'local'; var e = eval; return e('x') } f()", "global"),
        ("function f(a, b = eval('var c = a; c')) { return b } f(3)", 3.0),
    ],
)  # fmt: skip
def test_eval(run, source, expected):
    value = run(source)
    assert (type(value), value) == (type(expected), expected)


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("eval('return 1')", "SyntaxError"),
        ("eval('break')", "SyntaxError"),
        ("for (;;) eval('continue')", "SyntaxError"),
        ("eval('new.target')", "SyntaxError"),
        ("eval('super.x')", "SyntaxError"),
        ("function f() { eval('super()') } f()", "SyntaxError"),
        ("eval('this.#nope')", "SyntaxError"),
        ("class A { x = eval('arguments') }; new A()", "SyntaxError"),
        ("class A { m() {} }; class B extends A { m() { (0, eval)('super.m()') } }; new B().m()", "SyntaxError"),
        ("let w = 1; eval('var w')", "SyntaxError"),
        ("function f() { let y; eval('var y') } f()", "SyntaxError"),
        ("{ let z; eval('var z') }", "SyntaxError"),
        ("eval('let l2 = 1'); l2", "ReferenceError"),
        ("eval('var )')", "SyntaxError"),
    ],
)  # fmt: skip
def test_eval_errors(run, source, error):
    assert run.throws(source).startswith(error + ": ")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Function('a', 'b', 'return a + b')(1, 2)", 3.0),
        ("new Function('a, b = 2', 'c', 'return b + c')(0, undefined, 1)", 3.0),
        ("Function()()", js.Undefined),
        ("Function('return this')() === this", True),
        ("var x = 'g'; function f() { var x = 'l'; return Function('return x')() } f()", "g"),
        ("typeof Function('return typeof anonymous')()", "string"),
        ("Function('return typeof anonymous')()", "undefined"),
        ("Function('a', 'return 1').length + Function('a', 'return 1').name", "1anonymous"),
        ("'' + Function('a,b', 'return a')", "function anonymous(a,b\n) {\nreturn a\n}"),
        ("'' + function  foo (x) { return x }", "function  foo (x) { return x }"),
        ("'' + (async => 1)", "async => 1"),
        ("'' + class A { x() {} }", "class A { x() {} }"),
        ("class A { static m ( ) {} }; '' + A.m", "m ( ) {}"),
        ("'' + Object.getOwnPropertyDescriptor({get  g() {}}, 'g').get", "get  g() {}"),
        ("'' + ({ [ 'k' ] () {} }).k", "[ 'k' ] () {}"),
        ("'' + eval.toString()", "function eval() { [native code] }"),
        ("'' + eval.bind()", "function () { [native code] }"),
        ("var o = {a: 1}; var a = 2; with (o) a", 1.0),
        ("var o = {a: 1, [Symbol.unscopables]: {a: true}}; var a = 2; with (o) a", 2.0),
        ("var o = {}; with (o) { var v = 1 } v + typeof o.v", "1undefined"),
        ("var o = {f() { return this === o }}; with (o) f()", True),
    ],
)  # fmt: skip
def test_functions_from_text_and_with(run, source, expected):
    assert run(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "Function('){', '')",
        "Function('/*', '*/){')",
        "Function('', '} function g() {')",
        "Function('a', 'return')('', '') ; Function('a) {', '')",
        "'use strict'; Function('a', 'a', '\"use strict\"')",
    ],
)
def test_function_parts_parse_by_themselves(run, source):
    assert run.throws(source).startswith("SyntaxError: ")


def test_recursive_eval_is_bounded(make_run):
    run = make_run(call_depth=200)
    assert run.throws("var s = 'eval(s)'; eval(s)").startswith("RangeError")


def test_budget_stops_a_loop_in_eval(make_run):
    with pytest.raises(js.Terminated):
        make_run(steps=10_000)("eval('for (;;);')")


@pytest.mark.parametrize(
    "source",
    [
        "function f(p = eval('var arguments')) {} f()",
        "function f(p = eval('var arguments'), arguments) {} f()",
        "((p = eval('var arguments'), arguments) => {})()",
        "function f(p = eval('var p')) {} f()",
    ],
)
def test_eval_in_a_parameter_cannot_redeclare_a_parameter_scope_name(run, source):
    assert run.throws(source).startswith("SyntaxError: ")


def test_a_var_from_eval_in_a_parameter_is_in_the_function(run):
    source = "function f(a = eval('var w = 4'), b = () => w) { return b() + w } f()"
    assert run(source) == 8.0


def test_a_derived_constructors_return_error_is_the_callers(run):
    other = run.agent.create_realm()
    foreign = other.evaluate_script(
        "(class extends Object { constructor() { return 1 } })"
    )
    run.realm.global_object.set("C", foreign)
    assert run("try { new C() } catch (e) { e.constructor === TypeError }") is True
