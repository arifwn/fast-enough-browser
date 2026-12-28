"""Async generators, async iteration and ``for await``, through ``js.api``.

The expected values are what Node 26.15.0 printed for the same sources.
"""

from __future__ import annotations

import gc

import pytest

from fastenough import js

#: Jobs that count the turns of the microtask queue next to what is tested.
TICKS = "Promise.resolve().then(() => log.push('t1')).then(() => log.push('t2')).then(() => log.push('t3')).then(() => log.push('t4')).then(() => log.push('t5')).then(() => log.push('t6')).then(() => log.push('t7')).then(() => log.push('t8'));"
#: Loggers of results and rejections.
PRELUDE = "const show = (n) => (r) => log.push(n + ':' + r.value + ':' + r.done); const fail = (n) => (e) => log.push(n + '!' + e);\n"

ORDER = [
    pytest.param(
        "async function* g() { yield 1 } const it = g(); it.next().then(show('a')); it.next().then(show('b'));",
        '["t1","a:1:false","b:undefined:true","t2","t3","t4","t5","t6","t7","t8"]',
        id="one value",
    ),
    pytest.param(
        "async function* g() { log.push('s'); yield await 1; log.push('m'); yield 2 } const it = g(); for (const n of 'abcd') it.next().then(show(n)); log.push('sync');",
        '["s","sync","t1","m","t2","a:1:false","t3","b:2:false","c:undefined:true","d:undefined:true","t4","t5","t6","t7","t8"]',
        id="queued requests before the first settles",
    ),
    pytest.param(
        "async function* g() { const x = yield Promise.resolve('p'); log.push('got ' + x) } const it = g(); it.next().then(show('a')); it.next('v').then(show('b'));",
        '["got v","t1","a:p:false","b:undefined:true","t2","t3","t4","t5","t6","t7","t8"]',
        id="yield of a promise",
    ),
    pytest.param(
        "async function* g() { try { yield Promise.reject('no') } catch (e) { yield 'caught ' + e } } const it = g(); it.next().then(show('a'), fail('a')); it.next().then(show('b'), fail('b'));",
        '["t1","t2","a:caught no:false","b:undefined:true","t3","t4","t5","t6","t7","t8"]',
        id="yield of a rejected promise",
    ),
    pytest.param(
        "async function* g() { return Promise.resolve('r') } g().next().then(show('a'));",
        '["t1","a:r:true","t2","t3","t4","t5","t6","t7","t8"]',
        id="return a promise",
    ),
    pytest.param(
        "async function* g() { return } g().next().then(show('a'));",
        '["a:undefined:true","t1","t2","t3","t4","t5","t6","t7","t8"]',
        id="bare return",
    ),
    pytest.param(
        "async function* g() { yield 1; yield 2 } (async () => { for await (const x of g()) log.push(x); log.push('end') })();",
        '["t1",1,"t2","t3",2,"t4","end","t5","t6","t7","t8"]',
        id="for await over an async generator",
    ),
    pytest.param(
        "(async () => { for await (const x of [Promise.resolve(1), 2, {then(r) { r(3) }}]) log.push(x); log.push('end') })();",
        '["t1",1,"t2","t3",2,"t4","t5","t6",3,"t7","t8","end"]',
        id="for await over promises",
    ),
    pytest.param(
        "async function* g() { try { yield 1; yield 2 } finally { log.push('closed'); await 0; log.push('closed2') } } (async () => { for await (const x of g()) { log.push(x); break } log.push('end') })();",
        '["t1",1,"t2","closed","t3","closed2","t4","end","t5","t6","t7","t8"]',
        id="for await with break",
    ),
    pytest.param(
        "async function* g() { try { yield 1 } finally { log.push('closed') } } (async () => { try { for await (const x of g()) throw 'body' } catch (e) { log.push(e) } })();",
        '["t1","t2","closed","t3","body","t4","t5","t6","t7","t8"]',
        id="for await with a throw",
    ),
    pytest.param(
        "const it = { [Symbol.iterator]() { return this }, next() { return {value: Promise.reject('bad'), done: false} }, return() { log.push('return'); return {done: true} } }; (async () => { try { for await (const x of it) {} } catch (e) { log.push(e) } })();",
        '["return","t1","bad","t2","t3","t4","t5","t6","t7","t8"]',
        id="for await of a rejected value closes the sync iterator",
    ),
    pytest.param(
        "async function* inner() { const x = yield 1; log.push('x ' + x); return 'r' } async function* g() { log.push('result ' + (yield* inner())) } const it = g(); it.next().then(show('a')); it.next(5).then(show('b'));",
        '["t1","x 5","t2","a:1:false","t3","result r","t4","b:undefined:true","t5","t6","t7","t8"]',
        id="yield* an async generator",
    ),
    pytest.param(
        "async function* g() { yield* [Promise.resolve(1), 2] } const it = g(); for (const n of 'abc') it.next().then(show(n));",
        '["t1","t2","a:1:false","t3","t4","b:2:false","t5","t6","c:undefined:true","t7","t8"]',
        id="yield* a sync iterable",
    ),
    pytest.param(
        "async function* g() { try { yield 1 } finally { log.push('finally') } } const it = g(); it.next().then(show('a')); it.return(Promise.resolve('z')).then(show('b'));",
        '["t1","a:1:false","finally","t2","b:z:true","t3","t4","t5","t6","t7","t8"]',
        id="return at a yield awaits its value",
    ),
    pytest.param(
        "async function* g() { try { yield 1 } catch (e) { log.push('caught ' + e); return 'ok' } } const it = g(); it.next().then(show('a')); it.return(Promise.reject('r')).then(show('b'), fail('b'));",
        '["t1","a:1:false","caught r","t2","t3","b:ok:true","t4","t5","t6","t7","t8"]',
        id="return with a rejected promise is thrown at the yield",
    ),
    pytest.param(
        "async function* g() { log.push('never') } const it = g(); it.return(Promise.resolve(1)).then(show('a')); it.next().then(show('b'));",
        '["t1","a:1:true","b:undefined:true","t2","t3","t4","t5","t6","t7","t8"]',
        id="return before the start",
    ),
    pytest.param(
        "async function* g() {} const it = g(); it.next().then(show('a')); it.return(2).then(show('b')); it.next(3).then(show('c')); it.throw('t').then(show('d'), fail('d'));",
        '["a:undefined:true","t1","b:2:true","c:undefined:true","d!t","t2","t3","t4","t5","t6","t7","t8"]',
        id="return and next after completion",
    ),
    pytest.param(
        "async function* g() { await 0 } const it = g(); it.next().then(show('a')); it.return(Promise.resolve(2)).then(show('b')); it.throw('t').then(show('c'), fail('c')); it.next().then(show('d')); it.return(4).then(show('e'));",
        '["t1","a:undefined:true","t2","b:2:true","c!t","d:undefined:true","t3","e:4:true","t4","t5","t6","t7","t8"]',
        id="queued return after completion",
    ),
]

VALUES = [
    pytest.param(
        "async function* g() { log.push('never') } const it = g(); it.throw('t').then(show('a'), fail('a')); it.next().then(show('b'));",
        '["a!t","b:undefined:true"]',
        id="throw before the start",
    ),
    pytest.param(
        "async function* g() { try { yield 1 } catch (e) { yield 'caught ' + e } } const it = g(); it.next().then(show('a')); it.throw('t').then(show('b')); it.next().then(show('c'));",
        '["a:1:false","b:caught t:false","c:undefined:true"]',
        id="throw at a yield",
    ),
    pytest.param(
        "async function* g() { yield 1; throw 'u' } const it = g(); it.next().then(show('a')); it.next().then(show('b'), fail('b')); it.next().then(show('c'));",
        '["a:1:false","b!u","c:undefined:true"]',
        id="an uncaught throw",
    ),
    pytest.param(
        "async function* g() { await 0; yield 1 } const it = g(); it.next().then(show('a')); it.throw('t').then(show('b'), fail('b'));",
        '["a:1:false","b!t"]',
        id="throw while executing is queued",
    ),
    pytest.param(
        "async function* g() { await 0; try { yield 1 } finally { log.push('f') } } const it = g(); it.next().then(show('a')); it.return(9).then(show('b'));",
        '["a:1:false","f","b:9:true"]',
        id="return while executing is queued",
    ),
    pytest.param(
        "async function* g() { try { yield 1 } finally { yield 2 } } const it = g(); it.next().then(show('a')); it.return(3).then(show('b')); it.next().then(show('c'));",
        '["a:1:false","b:2:false","c:3:true"]',
        id="finally can override return",
    ),
    pytest.param(
        "async function* g() { yield 1; yield 2 } const it = g(); let once = true; Object.defineProperty(Object.prototype, 'then', {configurable: true, get() { if (once && this.value === 1) { once = false; it.next().then(show('inner')) } return undefined }}); it.next().then(show('a'));",
        '["a:1:false","inner:2:false"]',
        id="next from a then getter of a result",
    ),
    pytest.param(
        "async function* g() {} const P = Object.getPrototypeOf(g.prototype); for (const m of ['next', 'return', 'throw']) P[m].call({}).catch(e => log.push(e.name)); function* s() {} P.next.call(s()).catch(e => log.push(e.name)); try { Object.getPrototypeOf(s.prototype).next.call(g()) } catch (e) { log.push('sync ' + e.name) }",
        '["sync TypeError","TypeError","TypeError","TypeError","TypeError"]',
        id="a bad receiver rejects",
    ),
    pytest.param(
        "const make = () => ({ [Symbol.asyncIterator]() { return this }, next() { return {value: 'n', done: false} }, throw(e) { return Promise.resolve({value: 'T ' + e, done: false}) }, return(v) { return {value: 'R ' + v, done: true} } }); async function* g() { yield* make() } const it = g(); it.next().then(show('a')); it.throw('x').then(show('b')); it.return('y').then(show('c'));",
        '["a:n:false","b:T x:false","c:R y:true"]',
        id="yield* throw and return are delegated",
    ),
    pytest.param(
        "const inner = { [Symbol.asyncIterator]() { return this }, next() { return {value: 1} }, return() { log.push('closed'); return {} } }; async function* g() { yield* inner } const it = g(); it.next().then(show('a')); it.throw('x').then(show('b'), (e) => log.push(e.name));",
        '["closed","a:1:false","TypeError"]',
        id="yield* without throw closes the iterator",
    ),
    pytest.param(
        "async function* g() { yield* [1, 2] } const it = g(); it.next().then(show('a')); it.return(Promise.resolve(7)).then(show('b'));",
        '["a:1:false","b:7:true"]',
        id="yield* without return",
    ),
    pytest.param(
        "async function* g() { yield* 1 } g().next().catch(e => log.push(e.name));",
        '["TypeError"]',
        id="yield* of a value that is not iterable",
    ),
    pytest.param(
        "const o = {}; (async () => { let v; for await (v of [1]) log.push(v); for await (o.p of [2]) log.push(o.p); for await (const [a, b = await 3] of [[4]]) log.push(a + ':' + b); for await (var {c} of [Promise.resolve({c: 5})]) log.push(c); outer: for await (const x of [6, 7]) for await (const y of [8]) { if (x === 6) continue outer; log.push(x + y) } })();",
        '[1,2,"4:3",5,15]',
        id="for await heads and labels",
    ),
    pytest.param(
        "(async () => { try { for await (const x of 1) {} } catch (e) { log.push(e.name) } const bad = { [Symbol.asyncIterator]() { return { next() { return 1 }, return() { log.push('no') } } } }; try { for await (const x of bad) {} } catch (e) { log.push(e.name) } })();",
        '["TypeError","TypeError"]',
        id="for await errors",
    ),
    pytest.param(
        "const it = { [Symbol.asyncIterator]() { return this }, next() { return {value: 1} }, return() { log.push('return'); return Promise.resolve({}) } }; (async () => { for await (const x of it) return x })().then(v => log.push(v));",
        '["return",1]',
        id="return inside for await",
    ),
    pytest.param(
        "const it = { [Symbol.asyncIterator]() { return this }, next() { return {value: null} }, return() { log.push('return'); return {} } }; (async () => { try { for await (const {a} of it) {} } catch (e) { log.push(e.name) } })();",
        '["return","TypeError"]',
        id="a destructuring error closes the iterator",
    ),
    pytest.param(
        "const it = { [Symbol.asyncIterator]() { return this }, next() { return {value: 1} }, return() { return 2 } }; (async () => { try { for await (const x of it) break } catch (e) { log.push(e.name) } })();",
        '["TypeError"]',
        id="a return that does not give an object",
    ),
    pytest.param(
        "const k = 'c'; class C { static async *s() { yield 's' } async *#p() { yield 'p' } async *[k]() { yield* this.#p() } } const o = { async *m() { yield super.toString === Object.prototype.toString } }; (async () => { for (const it of [C.s(), new C().c(), o.m()]) for await (const v of it) log.push(v) })();",
        '["s","p",true]',
        id="methods",
    ),
    pytest.param(
        "async function* g(a, b) {} const G = Object.getPrototypeOf(g); log.push(G.constructor.name, G[Symbol.toStringTag], g.length, Object.keys(g.prototype).length, Object.getPrototypeOf(g.prototype) === G.prototype, Object.prototype.toString.call(g()), typeof G.prototype[Symbol.asyncIterator]); try { new g() } catch (e) { log.push(e.name) } const AI = Object.getPrototypeOf(G.prototype); log.push(AI[Symbol.asyncIterator].name, AI[Symbol.asyncIterator]() === undefined, G.prototype.next.length);",
        '["AsyncGeneratorFunction","AsyncGeneratorFunction",2,0,true,"[object AsyncGenerator]","function","TypeError","[Symbol.asyncIterator]",false,1]',
        id="function properties",
    ),
    pytest.param(
        "async function* g() {} const proto = {}; g.prototype = proto; log.push(Object.getPrototypeOf(g()) === proto); g.prototype = 1; log.push(Object.getPrototypeOf(g()) === Object.getPrototypeOf(async function*(){}).prototype);",
        "[true,true]",
        id="the prototype property is used",
    ),
    pytest.param(
        "async function* g(a = null.x) {} try { g() } catch (e) { log.push(e.name) }",
        '["TypeError"]',
        id="parameters throw synchronously",
    ),
    pytest.param(
        "const F = Object.getPrototypeOf(async function*(){}).constructor; const f = F('a', 'yield await a'); log.push(F.name, F.length, String(f)); f(Promise.resolve(3)).next().then(show('a'));",
        '["AsyncGeneratorFunction",1,"async function* anonymous(a\\n) {\\nyield await a\\n}","a:3:false"]',
        id="the constructor",
    ),
    pytest.param(
        "const o = { async * m ( ) {} }; log.push(String(o.m), String(async function*(){}));",
        '["async * m ( ) {}","async function*(){}"]',
        id="source text",
    ),
]


def logged(run, source):
    """What ``log`` holds after ``source`` and its microtasks."""
    run("var log = [];" + PRELUDE.replace("const ", "var "))
    run(source)
    run.agent.perform_microtask_checkpoint()
    return run("JSON.stringify(log)")


@pytest.mark.parametrize(("source", "expected"), ORDER)
def test_microtask_order(run, source, expected):
    assert logged(run, source + TICKS) == expected


@pytest.mark.parametrize(("source", "expected"), VALUES)
def test_async_generators(run, source, expected):
    assert logged(run, source) == expected


# Errors, length and limits


@pytest.mark.parametrize(
    "source",
    [
        "async function* f(a = yield) {}",
        "async function* f(a = await 1) {}",
        "function f() { for await (const x of []) {} }",
        "async function f() { for await (const x in {}) {} }",
    ],
)
def test_early_errors(run, source):
    assert run.throws(source).startswith("SyntaxError: ")


CHAIN = """
async function* g(n) {
  if (typeof n === "number") { if (n === 0) yield 1; else yield* g(n - 1) }
  else yield* n
}
"""


@pytest.mark.slow
def test_a_long_delegation_chain(make_run):
    run = make_run(call_depth=100_000)
    run(CHAIN)
    source = "g(10000).next().then(r => log.push(r.value))"
    assert logged(run, source) == "[1]"


@pytest.mark.slow
def test_dropping_a_long_chain_closes_it_without_recursion(make_run):
    run = make_run(call_depth=100_000)
    run(CHAIN)
    run("var it = g(20000); it.next()")
    run.agent.perform_microtask_checkpoint()
    run("it = null")
    gc.collect()
    assert not any(type(o).__name__ == "AsyncGeneratorObject" for o in gc.get_objects())


def test_a_dropped_generator_runs_no_finally(run):
    run(
        "var log = []; var it = (async function* () "
        "{ try { yield 1 } finally { log.push('f') } })(); it.next()"
    )
    run.agent.perform_microtask_checkpoint()
    run("it = null")
    gc.collect()
    assert run("log.length") == 0.0
    assert not run.agent.contexts


@pytest.mark.parametrize("first", [True, False], ids=["first run", "after await"])
def test_the_budget_stops_the_body(make_run, first):
    run = make_run(steps=20_000)
    wait = "" if first else "await 0;"
    run(
        f"var log = []; var it = (async function* () {{ try {{ {wait} for (;;) {{}} }} "
        "catch (e) { log.push('c') } finally { log.push('f') } })()"
    )
    source = "it.next().then(() => log.push('then'), () => log.push('no'))"
    if first:
        with pytest.raises(js.Terminated):
            run(source)
    else:
        run(source)
        with pytest.raises(js.Terminated):
            run.agent.perform_microtask_checkpoint()
    run("it.next().then(r => log.push(r.done))")
    run.agent.perform_microtask_checkpoint()
    assert run("log.join()") == "true"


def test_interrupt_while_suspended_stops_the_next_run(run):
    run("var it = (async function* () { yield 1; yield 2 })(); it.next()")
    run.agent.perform_microtask_checkpoint()
    run.agent.interrupt()
    with pytest.raises(js.Terminated):
        run("it.next()")
    assert logged(run, "it.next().then(show('a'))") == '["a:2:false"]'


@pytest.mark.parametrize(
    "source",
    [
        "for await (const x of endless) {}",
        "async function* g() { yield* endless } for await (const x of g()) {}",
    ],
    ids=["for await", "yield*"],
)
def test_an_endless_async_iteration_is_stopped(make_run, source):
    run = make_run(steps=20_000)
    run(
        "var endless = { [Symbol.asyncIterator]() { return this }, "
        "next() { return {value: 1} } }"
    )
    run(f"(async () => {{ {source} }})()")
    with pytest.raises(js.Terminated):
        run.agent.perform_microtask_checkpoint()


def test_a_long_queue_is_drained(run):
    source = "const it = (async function* () {})(); let n = 0; "
    source += "for (let i = 0; i < 3000; i++) it.next().then(() => n++); "
    source += "it.next().then(() => log.push(n))"
    assert logged(run, source) == "[3000]"


def test_without_room_on_the_stack_it_stays_suspended(make_run):
    # script, a, b and the built-in next fill the call depth.
    run = make_run(call_depth=4)
    run("var log = []; var it = (async function* () { yield 1 })()")
    run("var p; function a() { b() } function b() { p = it.next() } a()")
    run("p.then(null, e => log.push(e.name))")
    run("it.next().then(r => log.push(r.value))")
    run.agent.perform_microtask_checkpoint()
    assert run("[...log].sort().join()") == "1,RangeError"


def test_without_room_after_an_await_it_ends(make_run):
    # script, a, b and the host function fill the call depth.
    run = make_run(call_depth=4)
    run.realm.global_object.set(
        "checkpoint",
        run.realm.host_function(run.agent.perform_microtask_checkpoint),
    )
    run("var log = []; var it = (async function* () { await 0; log.push('body') })()")
    run("var p = it.next(); function a() { b() } function b() { checkpoint() } a()")
    run("p.then(null, e => log.push(e.name))")
    run("it.next().then(r => log.push(r.done))")
    run.agent.perform_microtask_checkpoint()
    assert run("[...log].sort().join()") == "RangeError,true"


@pytest.mark.parametrize(
    "source",
    [
        "var it = (async function* () { for (;;) {} })(); it.next()",
        (
            "var p = Promise.resolve(); Object.defineProperty(p, 'constructor', "
            "{ get() { for (;;) {} } }); var it = (async function* () {})(); "
            "it.next(); it.return(p)"
        ),
    ],
    ids=["in the body", "while draining"],
)
def test_terminated_requests_never_settle(make_run, source):
    run = make_run(steps=20_000)
    run("var log = [];")
    with pytest.raises(js.Terminated):
        run(source)
    run("it.next().then(r => log.push(r.done))")
    run("it.return(1).then(r => log.push(r.value))")
    run.agent.perform_microtask_checkpoint()
    assert run("log.join()") == "true,1"
