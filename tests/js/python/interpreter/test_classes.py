"""Classes and ``super``."""

import pytest

from fastenough import js


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("class A {}; typeof A + A.name + A.length", "functionA0"),
        ("class A { constructor(a, b) {} }; A.length", 2.0),
        ("(class {}).name + (class Q {}).name", "Q"),
        ("var x = class {}; x.name", "x"),
        ("({k: class {}}).k.name", "k"),
        ("var C = class Inner { me() { return Inner } }; new C().me() === C", True),
        (("class A { m() { return 1 } get g() { return 2 } set s(v) { this.v = v } };"
         " var a = new A(); a.s = 3; '' + a.m() + a.g + a.v"), "123"),
        ("class A { static m() { return this.name } }; A.m()", "A"),
        ("class A { m() {} }; Object.getOwnPropertyDescriptor(A.prototype, 'm').enumerable", False),
        ("class A { ['a' + 1]() { return 1 } static ['b'] = 2 }; new A().a1() + A.b", 3.0),
        ("class A { static x = A.name; static y = this.x + '!' }; A.y", "A!"),
        ("class A { a = () => this }; var o = new A(); o.a() === o", True),
        ("class A { f = function () {}; ['g' + 1] = () => 1 }; var a = new A(); a.f.name + a.g1.name", "fg1"),
        ("class A { #f = () => 1; n() { return this.#f.name } }; new A().n()", "#f"),
        ("class A { x = new.target }; new A().x === undefined", True),
        (("class A { #x = 1; get x() { return this.#x } bump() { this.#x += 1; return this.#x++ } };"
         " var a = new A(); a.bump() * 10 + a.x"), 23.0),
        ("class A { #m() { return 1 } static call(o) { return o.#m() } }; A.call(new A())", 1.0),
        (("class A { #v = 0; get #a() { return this.#v } set #a(v) { this.#v = v } t() { this.#a = 4; return this.#a } };"
         " new A().t()"), 4.0),
        (("class A { static #p() { return 1 } static q() { return A.#p() } static has(o) { return #p in o } };"
         " '' + A.q() + A.has(A) + A.has({})"), "1truefalse"),
        ("var log = []; class A { static a = log.push(1); static { log.push(2) } static b = log.push(3) }; log.join()", "1,2,3"),
        ("var log = []; class A { [log.push('k1')] = log.push('v1'); static [log.push('k2')] = 0 }; new A(); log.join()", "k1,k2,v1"),
        ("class A { static { var v = 1; let w = 2; function f() { return v + w } this.r = f() } }; A.r + typeof v", "3undefined"),
        (("class B { constructor(v) { this.v = v } m() { return this.v } };"
         " class C extends B { constructor() { super(5) } m() { return super.m() + 1 } }; new C().m()"), 6.0),
        ("class B { constructor(a, b) { this.s = a + b } }; class C extends B {}; new C(1, 2).s", 3.0),
        ("class B { static s() { return this.name } }; class C extends B { static s() { return super.s() + '!' } }; C.s()", "C!"),
        ("class B {}; class C extends B {}; new C() instanceof B && Object.getPrototypeOf(C) === B", True),
        ("class J extends Array {}; var j = new J(3); '' + j.length + (j instanceof J)", "3true"),
        ("class E extends Error {}; try { throw new E('x') } catch (e) { '' + (e instanceof E) + e.message }", "truex"),
        ("function F() {} class C extends F { constructor() { var f = () => super(); f() } }; new C() instanceof C", True),
        ("class B {}; class C extends B { constructor() { return {r: 1} } }; new C().r", 1.0),
        ("var p = Object.getPrototypeOf; class N extends null {}; p(N.prototype) === null && p(N) === Function.prototype", True),
        ("class B { constructor() { this.t = new.target } }; class C extends B {}; new C().t === C", True),
        ("class B { set v(x) { this.seen = x } }; class C extends B { m() { super.v = 9; return this.seen } }; new C().m()", 9.0),
        ("class B { x = 1 }; class C extends B { y = this.x + 1 }; new C().y", 2.0),
    ],
)  # fmt: skip
def test_values(run, source, expected):
    value = run(source)
    assert (type(value), value) == (type(expected), expected)


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("A; class A {}", "ReferenceError: Cannot access 'A' before initialization"),
        ("class A extends A {}", "ReferenceError: Cannot access 'A' before initialization"),
        ("class A { [A]() {} }", "ReferenceError: Cannot access 'A' before initialization"),
        ("class A { m() { A = 1 } }; new A().m()", "TypeError: Assignment to constant variable."),
        ("class A {}; A()", "TypeError: Class constructor A cannot be invoked without 'new'"),
        ("class A extends 5 {}", "TypeError: Class extends value 5 is not a constructor or null"),
        (
            "class N extends null {}; new N()",
            "TypeError: Super constructor is not a constructor",
        ),
        ("class A { static ['prototype']() {} }", "TypeError: Cannot define property"),
        (
            "class B {}; class C extends B { constructor() { this.x = 1 } }; new C()",
            ("ReferenceError: Must call super constructor in derived class before "
            "accessing 'this' or returning from derived constructor"),
        ),
    ],
)  # fmt: skip
def test_errors(run, source, error):
    assert run.throws(source) == error


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("class A { #x; static r(o) { return o.#x } }; A.r({})", "TypeError"),
        ("class A { #x; static w(o) { o.#x = 1 } }; A.w({})", "TypeError"),
        ("class A { #m() {} w() { this.#m = 1 } }; new A().w()", "TypeError"),
        ("class A { get #g() { return 1 } w() { this.#g = 1 } }; new A().w()", "TypeError"),
        (("class B { constructor(o) { return o } };"
         " class C extends B { #x }; var o = {}; new C(o); new C(o)"), "TypeError"),
        ("class B {}; class C extends B { constructor() { super(); super() } }; new C()", "ReferenceError"),
    ],
)  # fmt: skip
def test_error_names(run, source, name):
    assert run.throws(source).startswith(name + ": ")


def test_a_class_body_is_strict_and_leaves_the_script_sloppy(run):
    source = """
    var thrown = '';
    try { class A { [undeclared = 1]() {} } } catch (e) { thrown = e.name }
    undeclared = 2;
    thrown + undeclared
    """
    assert run(source) == "ReferenceError2"


def test_deep_super_chain_does_not_recurse(make_run):
    source = """
    var C = class {};
    for (var i = 0; i < 2000; i++) C = class extends C {};
    typeof new C()
    """
    assert make_run(call_depth=10_000)(source) == "object"


def test_a_failed_class_leaves_the_environment(run):
    with pytest.raises(js.ThrownError):
        run("var v = 1; { let v = 2; class A { [null.x]() {} } }")
    assert run("v") == 1.0
