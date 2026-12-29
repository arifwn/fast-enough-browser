"""The paths that do work without a generator (``interpreter/quick.py``,
``runtime.objects.get_now`` and ``set_now``) cannot be told from the full ones.

A script here gives a value that depends on everything it observed, mostly a
log of the order of its side effects.
"""

import threading

import pytest

from fastenough import js

LOG = "var log = []; function note(x) { log.push(x); return x }"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Reads along the prototype chain.
        (
            (
                "var o = Object.create({get a() { return this.b }}); o.b = 1;"
                " String([o.a, o.b, o.c])"
            ),
            "1,1,",
        ),
        (
            (
                "var n = 0, o = {p: {get a() { return ++n }}};"
                " o.p.a + o.p.a * 10 + n * 100"
            ),
            221,
        ),
        ("var o = {a: {b: {set c(v) {}}}}; typeof o.a.b.c", "undefined"),
        ("'ab'.length + 'ab'[1] + typeof 'ab'[2] + [1, 2][1]", "2bundefined2"),
        ("(5).constructor.name + true.toString.name", "NumbertoString"),
        ("var a = [7, 8]; a[1.5] = 1; a[-0] + a[1] + a['1.5']", 16),
        # Proxies as the object, a prototype and the receiver.
        (
            LOG + "var p = new Proxy({a: 1}, {get(t, k) { note('get ' + k);"
            " return t[k] }}); var c = Object.create(p); c.a; p.a; String(log)",
            "get a,get a",
        ),
        (
            LOG + "var t = {}; var p = new Proxy(t, {set(t, k, v, r) {"
            " note('set ' + k); return Reflect.set(t, k, v, r) },"
            " defineProperty(t, k, d) { note('define ' + k);"
            " return Reflect.defineProperty(t, k, d) }});"
            " var c = Object.create(p); c.x = 1; p.y = 2; p.y += 1; p.y++;"
            " log.join() + ' ' + Object.keys(c) + ' ' + t.y",
            "set x,set y,define y,set y,define y,set y,define y x 4",
        ),
        # Setters and read-only properties along the chain.
        (
            LOG + "var proto = {set x(v) { note('setter ' + v + ' ' + this.id) }};"
            " var o = Object.create(Object.create(proto)); o.id = 'o'; o.x = 3;"
            " o.x = 4; String([log, Object.keys(o)])",
            "setter 3 o,setter 4 o,id",
        ),
        (
            (
                "var p = Object.freeze({x: 1}), o = Object.create(p); o.x = 2;"
                " p.x = 3; String([o.x, p.x, Object.keys(o).length])"
            ),
            "1,1,0",
        ),
        (
            (
                "var o = Object.preventExtensions({a: 1}); o.a = 2; o.b = 3;"
                " String([o.a, o.b])"
            ),
            "2,",
        ),
        (
            (
                "var o = {}; Object.defineProperty(o, 'a', {value: 1}); o.a = 2;"
                " o.a++; o.a"
            ),
            1,
        ),
        (
            (
                "var o = {a: 1}; var d = Object.getOwnPropertyDescriptor(o, 'a');"
                " o.a = 2; d.value + ':' + o.a"
            ),
            "1:2",
        ),
        (
            "var o = {b: 1, a: 1}; o.b = 2; o.c = 3; Object.keys(o).join()",
            "b,a,c",
        ),
        # Array length and indices.
        ("var a = [1]; a[3] = 4; a.length + ':' + Object.keys(a)", "4:0,3"),
        (
            "var a = [1, 2, 3]; a.length = 1; a.length + a[0] + String(a[1])",
            "2undefined",
        ),
        (
            (
                "var a = [1]; Object.defineProperty(a, 'length', {writable: false});"
                " a[0] = 2; a[1] = 3; a.length = 0; String([a, a.length])"
            ),
            "2,1",
        ),
        ("var a = []; a.name = 'n'; a[4294967295] = 1; a.length", 0),
        ("var a = []; var c = Object.create(a); c[2] = 1; c.length", 0),
        (
            "var a = [0]; a[0]++; a[0] += 2; a[1] = a[0]; String([a, a.length])",
            "3,3,2",
        ),
        # Typed arrays and strings as receivers or prototypes.
        (
            (
                "var t = new Uint8Array(2); t[0] = 257; t[5] = 1; t.x = 1; t[0]++;"
                " String([t[0], t[5], t.x, t.length])"
            ),
            "2,,1,2",
        ),
        (
            (
                "var c = Object.create(new Uint8Array(1)); c[0] = 9; c[3] = 1;"
                " String([Object.keys(c), c[0], c[3]])"
            ),
            "0,9,",
        ),
        (
            "var s = new String('ab'); s[0] = 'z'; s.x = 1; String([s[0], s.x])",
            "a,1",
        ),
        # Mapped arguments stay mapped.
        (
            (
                "(function (a) { arguments[0] = 2; var b = a; a = 3;"
                " return b + ':' + arguments[0] })(1)"
            ),
            "2:3",
        ),
        # ``with`` and the global object.
        (
            (
                "var x = 'g', o = {x: 'o', f: function () { return this === o }};"
                " var r; with (o) { r = x + f(); x = 'w' } r + o.x + x"
            ),
            "otruewg",
        ),
        (
            (
                "var o = {y: 1, [Symbol.unscopables]: {y: true}}, y = 2;"
                " with (o) { y += 1; y++ } y + ':' + o.y"
            ),
            "4:1",
        ),
        (
            (
                "var n = 0; Object.defineProperty(globalThis, 'g',"
                " {get() { return ++n }, set(v) { n = v * 100 }, configurable: true});"
                " var a = g + g; g = 1; a + ':' + g + ':' + typeof g"
            ),
            "3:101:number",
        ),
        ("typeof nothing === 'undefined' && !this.nothing", True),
        ("globalThis.z = 1; z += 2; z++; z", 4),
        # Modes.
        (
            (
                "(function () { 'use strict'; return this === undefined })()"
                " && (function () { return this === globalThis })()"
            ),
            True,
        ),
        (
            (
                "(function () { var x = 1; { let x = 2; x++ } return x })()"
                " + (function () { eval('var v = 1'); return v })()"
                " + (function () { let y = 1; var f = () => y; y = 2; return f() })()"
            ),
            4,
        ),
        # Order of side effects.
        (
            LOG + "var o = {m(a, b) { return note('call') }};"
            " function f() { note('f'); return o }"
            " f().m(note('a'), note('b')); String(log)",
            "f,a,b,call",
        ),
        (
            LOG + "var o = {get m() { note('get'); return function () {} }};"
            " o.m(note('arg')); o.m(...[note('spread')]); String(log)",
            "get,arg,get,spread",
        ),
        (
            LOG + "var o = {get a() { note('a'); return 1 }}, b = {c: 2};"
            " if (b.c === 2 && o.a === 1 && b.c) note('in');"
            " b.c = o.a; b.c += o.a; var v = b.c || o.a; String([log, v])",
            "a,in,a,a,2",
        ),
        (
            LOG + "var x = 0; var o = {get k() { note('k'); x = 5; return 1 }};"
            " var y = x + o.k; var z = (x = 1) + x; String([y, z, log])",
            "1,2,k",
        ),
        (
            ("var o = {a: 1}; var p = o; o.a = (o = {a: 9}, 2); p.a + ':' + o.a"),
            "2:9",
        ),
        (
            (
                "var a = false, b = null, c = 0;"
                " String([a || b || c, a ?? 1, b ?? 2, c && x])"
            ),
            "0,false,2,0",
        ),
        (
            (
                "var f = function () { return 1 }; var g = a => a ? f() : -a;"
                " g(1) + g(0) * 10 + (f ? f : 2)() * 100"
            ),
            101,
        ),
        # A call's ``this`` is the object as it was when the callee was read.
        (
            ("var o = {n: 1, m() { return this.n }}; var p = o; o.m((o = null)) + p.n"),
            2,
        ),
        # Object literals.
        (
            (
                "var o = {get a() { return 1 }, a: 2, b: 3, b: 4, '1': 5, 0: 6};"
                " String([o.a, o.b, Object.keys(o)])"
            ),
            "2,4,0,1,a,b",
        ),
        ("var p = {q: 1}; var o = {__proto__: p, r: p.q}; o.q + o.r", 2),
        (
            (
                "var o = {a: 1, b: this.nothing, ['c']: 2, d: 3, __proto__: {e: 4}};"
                " String([Object.keys(o), o.e])"
            ),
            "a,b,c,d,4",
        ),
        # ``instanceof``.
        (
            (
                "function A() {} function B() {} B.prototype = Object.create(A.prototype);"
                " var b = new B(), bound = A.bind();"
                " String([b instanceof B, b instanceof A, ({}) instanceof A,"
                " 1 instanceof A, b instanceof bound, b instanceof Object])"
            ),
            "true,true,false,false,true,true",
        ),
        (
            LOG + "function A() {} Object.defineProperty(A, Symbol.hasInstance,"
            " {value: v => note(v)}); var t = 0 instanceof A; var u = 1 instanceof A;"
            " String([t, u, log])",
            "false,true,0,1",
        ),
        (
            LOG + "function A() {} var p = new Proxy({}, {getPrototypeOf() {"
            " note('trap'); return A.prototype }});"
            " String([p instanceof A, Object.create(p) instanceof A, log])",
            "true,true,trap,trap",
        ),
        # Parameters that are not only names.
        (
            LOG + "function f(a, b = note(a + 1), ...rest) { return [a, b, rest] }"
            " String([f(1), f(1, 5, 6, 7), log, f.length])",
            "1,2,,1,5,6,7,2,1",
        ),
        (
            "(function (a, b = () => a, c = a) { a = 2; return b() + ':' + c })(1)",
            "2:1",
        ),
        (
            "function f(a = b, b) {} try { f() } catch (e) { e.name }",
            "ReferenceError",
        ),
        # ``return`` of every shape, and blocks under ``if``.
        (
            (
                "function f(n) { if (n > 1) { n--; return f(n) } if (n) return f(0);"
                " return } String([f(3), (function () { return })()])"
            ),
            ",",
        ),
        (
            (
                "var r = []; for (var i = 0; i < 4; i++) { if (i === 1) { continue }"
                " if (i === 3) { r.push('b'); break } r.push(i) } String(r)"
            ),
            "0,2,b",
        ),
        ("eval('var x = 1; if (x) { x; var y = 2 }')", 1),
        ("String(eval('1; if (true) { }'))", "undefined"),
    ],
)
def test_values(run, source, expected):
    assert run(source) == expected


@pytest.mark.parametrize(
    ("source", "error"),
    [
        ("'use strict'; var o = Object.freeze({a: 1}); o.a = 2", "read only"),
        ("'use strict'; var o = Object.freeze({a: 1}); o.a++", "read only"),
        ("'use strict'; var o = Object.preventExtensions({}); o.a = 1", "read only"),
        ("'use strict'; var o = {get a() { return 1 }}; o.a = 1", "read only"),
        ("const c = 1; c = 2", "Assignment to constant variable."),
        ("const c = 1; c += 1", "Assignment to constant variable."),
        ("x = 1; let x", "Cannot access 'x' before initialization"),
        ("(function () { if (a) {} let a })()", "before initialization"),
        ("(function () { var y = z.q; let z })()", "before initialization"),
        ("(function () { let a = a || 1 })()", "before initialization"),
        ("({}) instanceof 1", "not an object"),
        ("({}) instanceof {}", "not callable"),
        ("function A() {} A.prototype = 1; ({}) instanceof A", "non-object"),
        ("new (class extends Object { constructor() { this.a } })", "super"),
        ("var o; o.a = 1", "Cannot set properties of undefined (setting 'a')"),
        ("var o = null; o.a.b", "Cannot read properties of null (reading 'a')"),
        ("var o = {}; o.p[0]", "Cannot read properties of undefined (reading '0')"),
        ("var o = {p: {}}; o.p.q.r()", "Cannot read properties of undefined"),
        ("var o = {p: {}}; o.p.q()", "o.p.q is not a function"),
        ("nothing.a = 1", "nothing is not defined"),
        ("var o = {}; if (o.a && nothing) ; else nothing()", "nothing is not defined"),
    ],
)
def test_errors(run, source, error):
    assert error in run.throws(source)


@pytest.mark.parametrize(
    ("source", "line", "column"),
    [
        ("var s = Symbol(), o = {a: 1};\nif (o.a) o.a + s;", 2, 10),
        ("var o = {a: 1};\n  o.b.c = 1;", 2, 3),
        ("var o = {a: 1};\no.a = o.a +\n  o.b.c;", 3, 3),
        ("var o = {};\no.f(1, o.g.h);", 2, 8),
        ("var o = {};\nfoo(o.g);", 2, 1),
        ("var f = 1, s = Symbol(), o = {s};\nf(o.s, +o.s);", 2, 9),
        ("const c = 1;\n  c += 1;", 2, 3),
        ("var t = true;\nvar v = t && t &&\n missing;", 3, 2),
    ],
)
def test_error_positions(run, source, line, column):
    with pytest.raises(js.ThrownError) as caught:
        run(source)
    frame = caught.value.frames[0]
    assert (frame.line, frame.column) == (line, column)


def test_module_namespace_is_read_and_not_written():
    modules = {}
    hooks = js.HostHooks(
        load_imported_module=lambda referrer, name, *rest: rest[-1](modules[name])
    )
    realm = js.get_engine().create_agent(hooks=hooks).create_realm()
    module = modules["self"] = realm.compile_module(
        "import * as self from 'self'; export let a = 1; a = 2;"
        " var r = [self.a, self.b]; try { self.a = 3 } catch (e) { r.push(e.name) }"
        " globalThis.r = String([r, self.a])",
        url="self",
    )
    module.load()
    module.link()
    module.evaluate()
    assert realm.evaluate_script("r") == "2,,TypeError,2"


@pytest.mark.parametrize(
    "source",
    [
        "var o = {a: true}; for (;;) if (o.a && o.a) o.n = o.a",
        "var o = {n: 0}; while (true) { o.n++; o.n += 1 }",
        "var a = [0]; for (var i = 0; ; i++) a[0] = i",
    ],
)
def test_a_loop_of_short_paths_can_be_stopped(make_run, source):
    with pytest.raises(js.Terminated):
        make_run(steps=20_000)(source)
    run = make_run()
    timer = threading.Timer(0.2, run.agent.interrupt)
    timer.start()
    try:
        with pytest.raises(js.Terminated):
            run(source)
    finally:
        timer.cancel()


def test_long_chains_do_not_recurse(run):
    members = "var o = {}; o.o = o; o" + ".o" * 5000 + " === o"
    assert run(members) is True
    assert run("var a = 0; " + "a || " * 5000 + "7") == 7
    assert run("var i = 0; " + "if (i) {} else " * 90 + "i = 3") == 3
    assert run("var t = 0; " + "t ? 1 : " * 2000 + "2") == 2
