"""Generator functions, ``yield`` and ``yield*``, through ``js.api``.

The expected values are what Node 26 gives.
"""

import gc
import sys
import threading

import pytest

from fastenough import js

#: An endless generator, and one that reports what it was sent.
PRELUDE = """
function* count() { for (let i = 0;; i++) yield i }
function take(it, ...sent) {
  return JSON.stringify([it.next(), ...sent.map((v) => it.next(v))])
}
var log = [];
"""


def results(*values, done=None):
    """What ``take`` gives: values, ``done`` being the index of the first
    finished result.
    """
    done = len(values) if done is None else done
    parts = []
    for index, value in enumerate(values):
        finished = "true" if index >= done else "false"
        field = "" if value is None else f'"value":{value},'
        parts.append(f'{{{field}"done":{finished}}}')
    return f"[{','.join(parts)}]"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("take((function* () {})(), 1)", results(None, None, done=0)),
        ("take((function* () { return 1 })(), 1)", results(1, None, done=0)),
        (
            "take((function* () { yield 1; yield; })(), 1, 2)",
            results(1, None, None, done=2),
        ),
        ("take((function* () { const x = yield 1; yield x })(), 7)", results(1, 7)),
        (
            "take((function* () { yield (yield 1) + (yield 2) })(), 10, 20)",
            results(1, 2, 30),
        ),
        (
            "take((function* (a, b = a + 1, ...c) { yield [a, b, c.length] })(1))",
            '[{"value":[1,2,0],"done":false}]',
        ),
        (
            (
                "take((function* () { yield arguments.length; yield this === globalThis "
                "})(1, 2), 0)"
            ),
            results(2, "true"),
        ),
        (
            'take((function* () { "use strict"; yield this === undefined })())',
            results("true"),
        ),
        (
            (
                "take((function* () { eval('var y = 2'); yield eval('y') + "
                "eval('arguments.length') })(1))"
            ),
            results(3),
        ),
        ("(function () { var yield = 4; return String(yield + 1) })()", "5"),
        (
            "take((function* () { yield eval('var yield = 5; yield') })())",
            results(5),
        ),
        (
            (
                "take((function* () { class A { [yield 1]() {} } "
                "yield Object.getOwnPropertyNames(A.prototype)[1] })(), 'k')"
            ),
            results(1, '"k"'),
        ),
        (
            (
                "class B { g = function* () { yield 1 }; static v; "
                "static { this.v = (function* () { yield 2 })().next().value } } "
                "take(new B().g(), 0) + B.v"
            ),
            results(1, None, done=1) + "2",
        ),
        (
            "take((function* () { for (const k in {a: 1, b: 2}) yield k })(), 0, 0)",
            results('"a"', '"b"', None, done=2),
        ),
        (
            (
                "take((function* () { switch (yield 1) { case 2: let z = yield 3; "
                "yield z } })(), 2, 9)"
            ),
            results(1, 3, 9),
        ),
        (
            "take((function* () { with ({w: 5}) { yield w; yield w + 1 } })(), 0)",
            results(5, 6),
        ),
    ],
)
def test_yield(run, source, expected):
    assert run(PRELUDE + source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Parameters run at the call, the body at the first next().
        (
            (
                "function* f(a = log.push('p')) { log.push('b') } var it = f(); "
                "log.push('called'); it.next(); log.join()"
            ),
            "p,called,b",
        ),
        ("function* f(a = null.x) {} try { f() } catch (e) { e.name }", "TypeError"),
        ("var it = count(); it[Symbol.iterator]() === it", True),
        ("Object.getPrototypeOf(count()) === count.prototype", True),
        ("Object.getOwnPropertyNames(count.prototype).length", 0.0),
        ("count.prototype = 1; String(count())", "[object Generator]"),
        ("try { new count() } catch (e) { e.message }", "count is not a constructor"),
        ("try { new ({*m() {}}).m } catch (e) { e.name }", "TypeError"),
        ("String(count)", "function* count() { for (let i = 0;; i++) yield i }"),
        ("({ * ['a' + 1] () {} }).a1.toString()", "* ['a' + 1] () {}"),
        (
            "({*[Symbol.iterator]() { yield 1 }})[Symbol.iterator].name",
            "[Symbol.iterator]",
        ),
        (
            "var o = {*m() { yield super.x }, __proto__: {x: 3}}; o.m().next().value",
            3.0,
        ),
        (
            (
                "class C { *#p() { yield 1 } static *s() { yield 2 } "
                "q() { return this.#p().next().value } } "
                "new C().q() + C.s().next().value"
            ),
            3.0,
        ),
        (
            (
                "var GF = Object.getPrototypeOf(count).constructor; "
                "[GF.name, GF.length, Object.getPrototypeOf(GF) === Function, "
                "GF('a', 'b', 'yield a + b')(1, 2).next().value, "
                "new GF()().next().done].join()"
            ),
            "GeneratorFunction,1,true,3,true",
        ),
        (
            "Object.getPrototypeOf(count).constructor('a', 'yield a').toString()",
            "function* anonymous(a\n) {\nyield a\n}",
        ),
        (
            (
                "try { Object.getPrototypeOf(count).constructor('x = yield', '') } "
                "catch (e) { e.name }"
            ),
            "SyntaxError",
        ),
        ("typeof GeneratorFunction", "undefined"),
        (
            (
                "function* f() { try { f.it.next() } catch (e) { yield e.message } } "
                "(f.it = f()).next().value"
            ),
            "Generator is already running",
        ),
        ("try { count().next.call({}) } catch (e) { e.name }", "TypeError"),
    ],
)
def test_generator_functions_and_objects(run, source, expected):
    assert run(PRELUDE + source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # throw() and return() before the start and after the end.
        (
            (
                "var it = count(); try { it.throw(1) } catch (e) { log.push(e) } "
                "log.push(it.next().done); log.join()"
            ),
            "1,true",
        ),
        (
            "var it = count(); JSON.stringify([it.return(1), it.next(), it.return(2)])",
            '[{"value":1,"done":true},{"done":true},{"value":2,"done":true}]',
        ),
        (
            (
                "function* f() { try { yield 1 } catch (e) { yield 'caught ' + e } } "
                "var it = f(); it.next(); [it.throw('x').value, it.next().done].join()"
            ),
            "caught x,true",
        ),
        (
            (
                "function* f() { yield 1 } var it = f(); it.next(); "
                "try { it.throw(2) } catch (e) { [e, it.next().done].join() }"
            ),
            "2,true",
        ),
        # return() unwinds through expressions and past catch.
        (
            (
                "function* f() { try { log.push(1 + (yield)) } catch (e) { log.push('c') } "
                "finally { log.push('f') } } var it = f(); it.next(); "
                "[JSON.stringify(it.return(5)), log].join()"
            ),
            '{"value":5,"done":true},f',
        ),
        (
            (
                "function* f() { log.push(String(yield)) } var it = f(); it.next(); "
                "[it.return(5).value, it.next().done, log.length].join()"
            ),
            "5,true,0",
        ),
        # A finally may yield, throw, return or continue.
        (
            (
                "function* f() { try { yield 1 } finally { yield 2; log.push('after') } } "
                "var it = f(); it.next(); "
                "JSON.stringify([it.return(3), it.next(), log])"
            ),
            '[{"value":2,"done":false},{"value":3,"done":true},["after"]]',
        ),
        (
            (
                "function* f() { try { yield 1 } finally { return 9 } } var it = f(); "
                "it.next(); it.return(3).value"
            ),
            9.0,
        ),
        (
            (
                "function* f() { try { yield 1 } finally { throw 'z' } } var it = f(); "
                "it.next(); try { it.return(3) } catch (e) { [e, it.next().done].join() }"
            ),
            "z,true",
        ),
        (
            (
                "function* f() { for (;;) { try { yield 1 } finally { continue } } } "
                "var it = f(); it.next(); it.return(3).done"
            ),
            False,
        ),
        (
            (
                "function* f() { a: try { yield 1 } finally { break a } yield 'on' } "
                "var it = f(); it.next(); it.return(3).value"
            ),
            "on",
        ),
        (
            (
                "function* f() { try { try { throw 1 } catch { yield 'in catch' } } "
                "finally { log.push('f') } } var it = f(); it.next(); "
                "[it.return(4).value, log].join()"
            ),
            "4,f",
        ),
        (
            (
                "function* f() { try { return 1 } finally { yield 2 } } var it = f(); "
                "[it.next().value, it.next().value, it.next().done].join()"
            ),
            "2,1,true",
        ),
        (
            (
                "function* f() { try { let x = 'x'; for (const y of [1]) { yield } } "
                "finally { log.push(typeof x, typeof y) } } var it = f(); it.next(); "
                "it.return(); log.join()"
            ),
            "undefined,undefined",
        ),
    ],
)
def test_throw_and_return(run, source, expected):
    assert run(PRELUDE + source) == expected


#: An iterable that logs what is done with it.
ITERABLE = """
function iterable(extra) {
  return {[Symbol.iterator]() { return this },
    next() { log.push('next'); return {value: 1, done: false} },
    return() { log.push('return'); return extra ? extra() : {done: true} }}
}
"""


@pytest.mark.parametrize(
    "body",
    [
        "for (const x of iterable()) yield x",
        "for ({a: (yield).a} of iterable()) {}",
        "var b; [(yield).a, b] = iterable()",
        "const [{[yield]: a}] = iterable()",
        "var a; [a, ...(yield).b] = iterable()",
        "for (const x of iterable()) { for (const y of [1]) yield y }",
    ],
)
def test_return_closes_iterators(run, body):
    source = (
        f"function* f() {{ {body} }} var it = f(); it.next(); log.length = 0; "
        "[it.return(8).value, log.filter((x) => x === 'return')].join()"
    )
    assert run(PRELUDE + ITERABLE + source) == "8,return"


@pytest.mark.parametrize(
    ("close", "expected"),
    [
        ("() => { throw 'from return' }", "from return"),
        ("() => 1", "TypeError"),
    ],
)
def test_an_error_of_the_iterator_replaces_the_return(run, close, expected):
    source = (
        f"function* f() {{ for (const x of iterable({close})) yield }} "
        "var it = f(); it.next(); "
        "try { it.return(8) } catch (e) { e.name ?? e }"
    )
    assert run(PRELUDE + ITERABLE + source) == expected


def test_a_throw_closes_the_iterator_and_wins(run):
    source = (
        "function* f() { for (const x of iterable(() => { throw 2 })) yield } "
        "var it = f(); it.next(); try { it.throw(1) } catch (e) { [e, log].join() }"
    )
    assert run(PRELUDE + ITERABLE + source) == "1,next,return"


#: Expressions with a ``yield`` where an evaluator takes another's result.
POSITIONS = [
    "[yield, ...(yield), yield]",
    "({[yield]: yield, ...(yield), a: yield})",
    "`a${yield}b${yield}`",
    "String.raw`a${yield}b`",
    "(yield) ? yield : yield",
    "((yield) && (yield)) || ((yield) ?? (yield))",
    "((yield), (yield))",
    "-(yield) + +(yield) + !(yield) + ~(yield) + typeof (yield) + void (yield)",
    "((yield) ** (yield)) < ((yield) in {a: yield})",
    "(yield) instanceof Object",
    "(yield)?.a?.[yield]",
    "Math.max(yield, ...(yield))",
    "new Array(yield, yield)",
    "new (yield)(yield)",
    "delete (yield)[yield]",
    "++(yield).a + (yield)[yield]--",
    "(yield).a += yield",
    "(yield)[yield] ||= yield",
    "(x = yield, x += yield, x **= yield, x &&= yield)",
    "([x, o[yield] = yield] = yield, x)",
    "({[yield]: x = yield, ...o[yield]} = yield, x)",
    "new (class extends (yield) { static [yield] = 1 })(yield).constructor.name",
    "yield yield yield",
]


@pytest.mark.parametrize("expression", POSITIONS)
def test_yield_in_every_position(run, expression):
    # Every yield is sent the same kind of thing: a function that is also
    # iterable, so that it serves as whatever it is used as.
    source = f"""
    var x, o = {{}};
    function Thing() {{ this.a = 1 }}
    Thing.a = 1;
    Thing[Symbol.iterator] = function* () {{ yield Thing }};
    function* f() {{ return {expression} }}
    var it = f(), r = it.next(), n = 0;
    while (!r.done) {{ r = it.next(Thing); n++ }}
    n > 0
    """
    assert run(source) is True


@pytest.mark.parametrize("expression", POSITIONS)
def test_return_and_throw_at_every_position(run, expression):
    source = f"""
    var x, o = {{}};
    function Thing() {{ this.a = 1 }}
    Thing.a = 1;
    Thing[Symbol.iterator] = function* () {{ yield Thing }};
    function* f() {{ return {expression} }}
    var bad = [], points = 0;
    for (;; points++) {{
      var it = f(), other = f(), r = it.next(), s = other.next();
      for (let i = 0; i < points && !r.done; i++) {{
        r = it.next(Thing); s = other.next(Thing)
      }}
      if (r.done) break;
      r = it.return(9);
      if (!r.done || r.value !== 9 || !it.next().done) bad.push('return ' + points);
      try {{ other.throw(8); bad.push('no throw ' + points) }}
      catch (e) {{ if (e !== 8) bad.push('throw ' + points + ' ' + e) }}
      if (!other.next().done) bad.push('alive ' + points);
    }}
    points + ':' + bad.join()
    """
    points, _, bad = run(source).partition(":")
    assert int(points) > 0
    assert bad == ""


# yield*


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            (
                "function* a() { const r = yield* b(); yield r } "
                "function* b() { const s = yield 1; yield s; return 'end' } "
                "take(a(), 5, 0, 0)"
            ),
            results(1, 5, '"end"', None, done=3),
        ),
        ("[...(function* () { yield* 'ab'; yield* [1] })()].join()", "a,b,1"),
        # The inner result objects are passed out as they are.
        (
            (
                "var r = {value: 1, done: false, more: 2}; var o = {[Symbol.iterator]() "
                "{ return {next: () => r} }}; "
                "(function* () { yield* o })().next() === r"
            ),
            True,
        ),
        # next() is always given one argument.
        (
            (
                "var o = {[Symbol.iterator]() { return this }, next(...a) "
                "{ log.push(a.length); return {done: true, value: 0} }}; "
                "(function* () { yield* o })().next(); log.join()"
            ),
            "1",
        ),
        # throw() and return() go to the inner generator.
        (
            (
                "function* b() { try { yield 1 } catch (e) { yield 'b ' + e } } "
                "var it = (function* () { yield* b() })(); it.next(); it.throw('t').value"
            ),
            "b t",
        ),
        (
            (
                "function* b() { try { yield 1 } finally { log.push('b') } } "
                "function* a() { try { yield* b() } finally { log.push('a') } } "
                "var it = a(); it.next(); [it.return(3).value, log].join()"
            ),
            "3,b,a",
        ),
        (
            (
                "function* b() { try { yield 1 } finally { yield 2 } } "
                "var it = (function* () { yield* b() })(); it.next(); "
                "JSON.stringify([it.return(3), it.next()])"
            ),
            '[{"value":2,"done":false},{"done":true}]',
        ),
        # An inner iterator without them.
        (
            (
                "var it = (function* () { yield* [1, 2] })(); it.next(); "
                "it.return(4).value"
            ),
            4.0,
        ),
        (
            (
                "var it = (function* () { yield* iterable() })(); it.next(); "
                "try { it.throw(1) } catch (e) { [e.name, log].join() }"
            ),
            "TypeError,next,return",
        ),
        (
            (
                "var o = iterable(); o.return = () => ({done: true, value: 'r'}); "
                "var it = (function* () { yield* o })(); it.next(); it.return(1).value"
            ),
            "r",
        ),
        (
            (
                "var o = iterable(() => ({done: false, value: 'not yet'})); "
                "var it = (function* () { yield* o })(); it.next(); "
                "JSON.stringify(it.return(1))"
            ),
            '{"done":false,"value":"not yet"}',
        ),
        (
            (
                "var it = (function* () { yield* iterable(() => 1) })(); it.next(); "
                "try { it.return(1) } catch (e) { e.name }"
            ),
            "TypeError",
        ),
        (
            (
                "var o = {[Symbol.iterator]() { return {next: () => 1} }}; "
                "try { (function* () { yield* o })().next() } catch (e) { e.name }"
            ),
            "TypeError",
        ),
    ],
)
def test_delegation(run, source, expected):
    assert run(PRELUDE + ITERABLE + source) == expected


CHAIN = "function* g(n) { if (n) yield* g(n - 1); else { yield 1; yield 2 } }"


@pytest.mark.slow
def test_a_long_delegation_chain(make_run):
    run = make_run(call_depth=100_000)
    run(CHAIN)
    assert run("var it = g(10000); it.next().value + it.next().value") == 3.0
    assert run("it.next().done") is True


def test_a_long_delegation_chain_reaches_the_call_depth(run):
    run(CHAIN)
    source = "try { g(10000).next() } catch (e) { e.name }"
    assert run(source) == "RangeError"


def test_a_long_delegation_chain_is_stopped_by_the_budget(make_run):
    run = make_run(steps=20_000, call_depth=100_000)
    run(CHAIN)
    with pytest.raises(js.Terminated):
        run("g(10000).next()")
    assert run("g(3).next().value") == 1.0


@pytest.mark.slow
@pytest.mark.parametrize("started", [True, False])
def test_dropping_a_long_chain_closes_it_without_recursion(
    make_run, monkeypatch, started
):
    errors = []
    monkeypatch.setattr(sys, "unraisablehook", errors.append)
    run = make_run(call_depth=100_000)
    run(CHAIN)
    if started:
        run("var it = g(20000); it.next()")
    else:
        run("var it; for (let i = 0; i < 20000; i++) it = g(it)")
    run("it = null")
    gc.collect()
    assert not errors


# Depth, length and limits


def test_a_deep_slice(run):
    # The parser limits nested blocks; a long ``else if`` chain is a slice as
    # deep as it is long.
    arms = " else ".join(f"if (k === {i}) yield {i};" for i in range(1000))
    blocks = "{" * 50 + "for (;;) { " + arms + " k++ }" + "}" * 50
    run(f"function* f(k) {{ {blocks} }}; var it = f(999)")
    assert run("it.next().value") == 999.0
    total = " + (yield)" * 1000
    run(f"function* s() {{ return 0{total} }}; var t = s(); t.next()")
    run("for (let i = 1; i < 1000; i++) t.next(1)")
    assert run("t.next(1).value") == 1000.0


@pytest.mark.slow
def test_many_yields(run):
    source = (
        PRELUDE + "var s = 0; for (const x of count()) { if (x === 100000) break; "
        "s += x } s"
    )
    assert run(source) == 4999950000.0


def test_break_closes_an_endless_generator(run):
    source = (
        "var it = (function* () { try { for (;;) yield 1 } finally { log.push('f') } "
        "})(); for (const x of it) break; [log, it.next().done].join()"
    )
    assert run(PRELUDE + source) == "f,true"


def test_endless_yield_star_and_spread_are_stopped(make_run):
    for source in (
        "[...count()]",
        (
            "(function* () { yield* count() })().next(); "
            "for (const x of (function* () { yield* count() })()) ;"
        ),
    ):
        run = make_run(steps=5_000)
        with pytest.raises(js.Terminated):
            run(PRELUDE + source)
        assert run("count().next().value") == 0.0


NESTED = """
var outer = (function* outer() { yield inner.next().value })();
var inner = (function* inner() { for (;;) {} })();
"""


def test_the_budget_stops_a_generator_inside_another(make_run):
    run = make_run(steps=5_000)
    run(NESTED)
    with pytest.raises(js.Terminated):
        run("outer.next()")
    # Both were running, so both are finished.
    assert run("[outer.next().done, inner.next().done].join()") == "true,true"


def test_interrupt_stops_a_generator(run):
    run(NESTED)
    timer = threading.Timer(0.05, run.agent.interrupt)
    timer.start()
    try:
        with pytest.raises(js.Terminated):
            run("outer.next()")
    finally:
        timer.cancel()
    assert run("outer.next().done") is True


def test_a_suspended_generator_survives_a_termination(make_run):
    run = make_run(steps=5_000)
    run(PRELUDE + "var it = count(); it.next()")
    with pytest.raises(js.Terminated):
        run("for (;;) {}")
    assert run("it.next().value") == 1.0


def test_termination_runs_no_js_finally(run):
    run(
        PRELUDE + "var it = (function* () { try { for (;;) {} } "
        "finally { log.push('f') } })()"
    )
    timer = threading.Timer(0.05, run.agent.interrupt)
    timer.start()
    try:
        with pytest.raises(js.Terminated):
            run("it.next()")
    finally:
        timer.cancel()
    assert run("log.length") == 0.0


def test_a_range_error_at_the_call_depth_leaves_it_suspended(make_run):
    run = make_run(call_depth=50)
    run(PRELUDE + "var it = count(); it.next()")
    run(
        "function deep() { try { deep() } catch (e) { try { it.next() } "
        "catch (e2) { log.push(e2.name) } throw e } } "
        "try { deep() } catch {}"
    )
    assert run("log[0]") == "RangeError"
    assert run("it.next().done") is False


# Nested runs and Python


def test_resumed_by_a_host_function_and_by_python(run):
    run(PRELUDE + "var it = count(); it.next()")

    def step():
        return run("it.next().value")

    run.realm.global_object.set("step", run.realm.host_function(step))
    assert run("[step(), it.next().value, step()].join()") == "1,2,3"
    iterator = run("it")
    assert iterator.get("next").call(iterator).get("value") == 4.0


def test_a_host_function_in_a_generator_cannot_reenter_it(run):
    def reenter():
        return run("try { it.next() } catch (e) { e.message }")

    run.realm.global_object.set("reenter", run.realm.host_function(reenter))
    run("var it = (function* () { yield reenter() })()")
    assert run("it.next().value") == "Generator is already running"


def test_collecting_a_suspended_generator_touches_nothing(run):
    agent = run.agent
    seen = []

    def generators():
        return sum(type(o).__name__ == "GeneratorObject" for o in gc.get_objects())

    def collect():
        before = (len(agent.contexts), agent._call_depth)
        alive = generators()
        gc.collect()
        seen.append((alive - generators(), before))
        seen.append((1, (len(agent.contexts), agent._call_depth)))

    run.realm.global_object.set("collect", run.realm.host_function(collect))
    run(
        PRELUDE
        + """
        function* f() {
          try {
            for (let i = 0; i < 3; i++) { { let inner = i; yield inner } }
          } finally { log.push('js finally') }
        }
    """
    )
    source = "(function () { let a = 1; { let b = 2; collect(); return a + b } })()"
    # No automatic collection, so that collect() is what frees the generator;
    # it is in a cycle, so that nothing but the collector can.
    gc.collect()
    gc.disable()
    try:
        run("var it = f(); it.next(); it.self = it; it = null")
        assert run(source) == 3.0
    finally:
        gc.enable()
    # One generator was freed, inside collect(), and the state is as before.
    assert [freed for freed, _ in seen] == [1, 1]
    assert seen[0][1] == seen[1][1]
    assert run("log.length") == 0.0
    assert (agent.contexts, agent._call_depth) == ([], 0)
