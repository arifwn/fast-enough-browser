"""Async functions and ``await``, through ``js.api``.

The expected values are what Node 26.15.0 printed for the same sources.
"""

from __future__ import annotations

import gc

import pytest

from fastenough import js

#: Jobs that count the turns of the microtask queue next to what is tested.
TICKS = "Promise.resolve().then(() => log.push('t1')).then(() => log.push('t2')).then(() => log.push('t3')).then(() => log.push('t4')).then(() => log.push('t5')).then(() => log.push('t6'));"

ORDER = [
    pytest.param(
        "async function f() { log.push('a'); const v = await 1; log.push(v) } f(); log.push('sync');",
        '["a","sync",1,"t1","t2","t3","t4","t5","t6"]',
        id="await a value",
    ),
    pytest.param(
        "async function f() { log.push(await Promise.resolve('v')) } f();",
        '["v","t1","t2","t3","t4","t5","t6"]',
        id="await a native promise",
    ),
    pytest.param(
        "let r; const p = new Promise(x => r = x); async function f() { log.push(await p) } f(); r('v');",
        '["v","t1","t2","t3","t4","t5","t6"]',
        id="await a pending promise",
    ),
    pytest.param(
        "async function f() { log.push(await {then(r) { log.push('then'); r('v') }}) } f();",
        '["then","t1","v","t2","t3","t4","t5","t6"]',
        id="await a thenable",
    ),
    pytest.param(
        "async function f() { try { await Promise.reject('no') } catch (e) { log.push('caught ' + e) } } f();",
        '["caught no","t1","t2","t3","t4","t5","t6"]',
        id="a rejection caught by try",
    ),
    pytest.param(
        "async function f() { return Promise.resolve('v') } f().then(v => log.push(v));",
        '["t1","t2","v","t3","t4","t5","t6"]',
        id="return a promise",
    ),
    pytest.param(
        "async function f() { return await Promise.resolve('v') } f().then(v => log.push(v));",
        '["t1","v","t2","t3","t4","t5","t6"]',
        id="return await a promise",
    ),
    pytest.param(
        "async function f(n) { for (let i = 0; i < 3; i++) { log.push(n + i); await i } } f('a'); f('b');",
        '["a0","b0","a1","b1","t1","a2","b2","t2","t3","t4","t5","t6"]',
        id="two functions interleaving",
    ),
    pytest.param(
        "async function f() { let s = 0; for (let i = 0; i < 4; i++) s += await i; log.push(s) } f();",
        '["t1","t2","t3",6,"t4","t5","t6"]',
        id="await in a loop",
    ),
    pytest.param(
        "const f = async x => (await x) + 1; f(1).then(v => log.push(v));",
        '["t1",2,"t2","t3","t4","t5","t6"]',
        id="async arrow",
    ),
    pytest.param(
        "async function g() { await 0; log.push('g'); return 'r' } async function f() { log.push(await g()) } f();",
        '["g","t1","r","t2","t3","t4","t5","t6"]',
        id="async calls async",
    ),
]

VALUES = [
    pytest.param(
        "const o = {x: 5, m() { return (async () => { await 0; return this.x + arguments[0] })() }}; o.m(1).then(v => log.push(v));",
        "[6]",
        id="this and arguments of an arrow",
    ),
    pytest.param(
        "function F() { (async () => { await 0; log.push(new.target === F) })() } new F();",
        "[true]",
        id="new.target of an arrow",
    ),
    pytest.param(
        "class A { m() { return 'A' } } class B extends A { n() { return (async () => { await 0; return super.m() })() } } new B().n().then(v => log.push(v));",
        '["A"]',
        id="super in an arrow",
    ),
    pytest.param(
        "const o = {x: 2, async m(y) { await 0; return this.x + y }}; o.m(1).then(v => log.push(v));",
        "[3]",
        id="async method",
    ),
    pytest.param(
        "class A { static s() { return 'S' } } class B extends A { static async s() { await 0; return super.s() } } B.s().then(v => log.push(v));",
        '["S"]',
        id="super in an async method",
    ),
    pytest.param(
        "const k = 'c'; class C { async [k]() { return await this.#p() } async #p() { return 'p' } static async [k + 'd']() { return 'd' } } new C().c().then(v => log.push(v)); C.cd().then(v => log.push(v));",
        '["d","p"]',
        id="computed and private methods",
    ),
    pytest.param(
        "async function f(a = (() => { throw 'bad' })()) { log.push('body') } f().catch(e => log.push(e)); log.push('sync');",
        '["sync","bad"]',
        id="a parameter default that throws rejects",
    ),
    pytest.param(
        "async function f({a}) {} f(null).catch(e => log.push(e.name));",
        '["TypeError"]',
        id="a destructured parameter that throws rejects",
    ),
    pytest.param(
        "async function f() { throw 'x' } f().catch(e => log.push(e)); log.push('sync');",
        '["sync","x"]',
        id="a throw rejects",
    ),
    pytest.param(
        "async function f() { await 0; null.x } f().catch(e => log.push(e.name));",
        '["TypeError"]',
        id="a throw after await rejects",
    ),
    pytest.param(
        "async function f() { try { await Promise.reject(1) } finally { await 0; log.push('finally') } } f().catch(e => log.push(e));",
        '["finally",1]',
        id="finally runs after await",
    ),
    pytest.param(
        "async function f() { try { await Promise.reject(1) } finally { return 'o' } } f().then(v => log.push(v));",
        '["o"]',
        id="finally overrides with return",
    ),
    pytest.param(
        "async function f() { try { throw 1 } catch (e) { return (await e) + 1 } } f().then(v => log.push(v));",
        "[2]",
        id="catch awaits",
    ),
    pytest.param(
        "async function f() { let s = []; for (const x of [1,2,3,4]) { if (await x === 2) continue; if (x === await 4) break; s.push(x) } return s.join() } f().then(v => log.push(v));",
        '["1,3"]',
        id="break and continue",
    ),
    pytest.param(
        "async function f(x) { switch (await x) { case await 1: return 'one'; default: return 'other' } } f(1).then(v => log.push(v));",
        '["one"]',
        id="switch",
    ),
    pytest.param(
        "async function f() { const [a = await 1] = []; const {b = await 2} = {}; let c; [c = await 3] = []; return [a, b, c].join() } f().then(v => log.push(v));",
        '["1,2,3"]',
        id="destructuring defaults",
    ),
    pytest.param(
        "async function f() { return `<${await 1}-${await 2}>` } f().then(v => log.push(v));",
        '["<1-2>"]',
        id="template literal",
    ),
    pytest.param(
        "async function f() { class C { [await 'k'] = 1; static [await 's'] = 2 } return JSON.stringify([new C(), C.s]) } f().then(v => log.push(v));",
        '["[{\\"k\\":1},2]"]',
        id="class fields inside an async function",
    ),
    pytest.param(
        "async function f() { class C extends (await Array) {} return new C() instanceof Array } f().then(v => log.push(v));",
        "[true]",
        id="class heritage",
    ),
    pytest.param(
        "async function f() { let x = 1; await 0; eval('x += 1; var y = x'); return y } f().then(v => log.push(v));",
        "[2]",
        id="eval",
    ),
    pytest.param(
        "class A { constructor(a, b) { this.v = a + b } } async function f() { class B extends A { constructor() { super(1, 2) } } const g = async () => new A(await 3, await 4); return [new B().v, (await g()).v].join() } f().then(v => log.push(v));",
        '["3,7"]',
        id="super arguments",
    ),
    pytest.param(
        "class A {} class B extends A { constructor() { const g = async () => { super(await 0); log.push(this instanceof B) }; g(); } } try { new B() } catch (e) { log.push(e.name) }",
        '["ReferenceError",true]',
        id="super call in an async arrow",
    ),
    pytest.param(
        "async function f() { return Math.max(...[await 1, 5], await 3) } f().then(v => log.push(v));",
        "[5]",
        id="spread and array",
    ),
    pytest.param(
        "async function f() { const t = (s, v) => v; return JSON.stringify({a: await 1, [await 'b']: t`x${await 2}`}) } f().then(v => log.push(v));",
        '["{\\"a\\":1,\\"b\\":2}"]',
        id="object literal and tagged template",
    ),
    pytest.param(
        "async function f() { const o = {n: 1}; o.n += await 2; o[await 'n'] *= await 3; return o.n } f().then(v => log.push(v));",
        "[9]",
        id="assignment targets",
    ),
    pytest.param(
        "async function f(a, b) {} log.push(f.name, f.length, 'prototype' in f, Object.getPrototypeOf(f) === Object.getPrototypeOf(async () => 1), Object.prototype.toString.call(f)); try { new f() } catch (e) { log.push(e.name) }",
        '["f",2,false,true,"[object AsyncFunction]","TypeError"]',
        id="function properties",
    ),
    pytest.param(
        "const A = (async () => {}).constructor; log.push(A.name, A.length, A.prototype[Symbol.toStringTag], Object.getPrototypeOf(A) === Function, Object.getPrototypeOf(A.prototype) === Function.prototype, typeof AsyncFunction); const f = A('a', 'b = 2', 'return a + await b'); log.push(String(f), f.name); f(1).then(v => log.push(v));",
        '["AsyncFunction",1,"AsyncFunction",true,true,"undefined","async function anonymous(a,b = 2\\n) {\\nreturn a + await b\\n}","anonymous",3]',
        id="the AsyncFunction constructor",
    ),
    pytest.param(
        "const o = { async m ( ) { }, async [ 'x' ] (a) {} }; log.push(String(o.m), String(o.x), String(async function g () {}), String(async(a)=>a)); class C { static async s ( ) {} async #p() {} get p() { return String(this.#p) } } log.push(String(C.s), new C().p);",
        '["async m ( ) { }","async [ \'x\' ] (a) {}","async function g () {}","async(a)=>a","async s ( ) {}","async #p() {}"]',
        id="source text",
    ),
    pytest.param(
        "const e = {}; async function f() { await 0; throw e } f().catch(x => log.push(x === e));",
        "[true]",
        id="a thrown value after await has its identity",
    ),
]


def logged(run, source):
    """What ``log`` holds after ``source`` and its microtasks."""
    run("var log = [];")
    run(source)
    run.agent.perform_microtask_checkpoint()
    return run("JSON.stringify(log)")


@pytest.mark.parametrize(("source", "expected"), ORDER)
def test_microtask_order(run, source, expected):
    assert logged(run, source + TICKS) == expected


@pytest.mark.parametrize(("source", "expected"), VALUES)
def test_async_functions(run, source, expected):
    assert logged(run, source) == expected


# Errors, length and limits


@pytest.mark.parametrize(
    "source",
    [
        "async function f() { await }",
        "async function f(a = await 1) {}",
        "async () => { await => 1 }",
        "function f() { await 1 }",
    ],
)
def test_early_errors(run, source):
    assert run.throws(source).startswith("SyntaxError: ")


def test_many_awaits_in_a_loop(run):
    source = "(async () => { let s = 0; for (let i = 0; i < N; i++) s += await 1; "
    source += "log.push(s) })()"
    assert logged(run, source.replace("N", "2000")) == "[2000]"


@pytest.mark.slow
def test_a_hundred_thousand_awaits_under_the_default_limits(run):
    source = "(async () => { let s = 0; for (let i = 0; i < 100000; i++) "
    source += "s += await 1; log.push(s) })()"
    assert logged(run, source) == "[100000]"


@pytest.mark.slow
def test_a_long_chain_of_functions_awaiting_each_other(make_run):
    run = make_run(call_depth=100_000)
    source = "async function f(n) { if (n === 0) return 0; return 1 + await f(n - 1) }"
    source += "f(10000).then(v => log.push(v))"
    assert logged(run, source) == "[10000]"


@pytest.mark.slow
def test_a_long_chain_of_promises_under_the_default_limits(run):
    source = "let p = Promise.resolve(0); for (let i = 0; i < 10000; i++) "
    source += "p = (async q => 1 + await q)(p); p.then(v => log.push(v))"
    assert logged(run, source) == "[10000]"


def test_the_call_depth_ends_a_recursion(run):
    source = "async function f() { await f() } f().catch(e => log.push(e.name))"
    assert logged(run, source) == '["RangeError"]'


def test_a_resumption_without_room_on_the_stack_rejects(make_run):
    # A host function runs the queue with the call depth used up: none is left
    # for the body.
    run = make_run(call_depth=4)
    run.realm.global_object.set(
        "checkpoint",
        run.realm.host_function(run.agent.perform_microtask_checkpoint),
    )
    run("var log = []; async function f() { await 0; log.push('body') }")
    run("var p = f(); function a() { b() } function b() { checkpoint() } a()")
    run("p.catch(e => log.push(e.name))")
    run.agent.perform_microtask_checkpoint()
    assert run("log.join()") == "RangeError"


def terminated(run, source, first):
    """Check that ``source`` is terminated in the call named by ``first``,
    ``True`` for its first run and ``False`` for a resumption.
    """
    if first:
        with pytest.raises(js.Terminated):
            run(source)
    else:
        run(source)
        with pytest.raises(js.Terminated):
            run.agent.perform_microtask_checkpoint()
    run.agent.perform_microtask_checkpoint()
    assert run("log.join()") == ""
    assert logged(run, "(async () => log.push(await 'again'))()") == '["again"]'


ENDLESS = "var log = []; (async () => { try { BEFORE for (;;) {} } "
ENDLESS += "catch (e) { log.push('c') } finally { log.push('f') } })()"
ENDLESS += ".then(() => log.push('then'), () => log.push('rejected'))"


@pytest.mark.parametrize("first", [True, False], ids=["first run", "resumption"])
def test_the_budget_is_not_a_rejection(make_run, first):
    run = make_run(steps=20_000)
    terminated(run, ENDLESS.replace("BEFORE", "" if first else "await 0;"), first)


@pytest.mark.parametrize("first", [True, False], ids=["first run", "resumption"])
def test_interrupt_is_not_a_rejection(run, first):
    run.realm.global_object.set("stop", run.realm.host_function(run.agent.interrupt))
    before = "stop();" if first else "await 0; stop();"
    terminated(run, ENDLESS.replace("BEFORE", before), first)


@pytest.mark.parametrize("first", [True, False], ids=["first run", "resumption"])
@pytest.mark.parametrize("hooked", [True, False], ids=["hooked", "plain"])
def test_what_is_not_written_is_not_a_rejection(first, hooked):
    def call_job(host_defined, callback, this, *args):
        return callback.call(this, *args)

    hooks = js.HostHooks(call_job_callback=call_job if hooked else None)
    agent = js.get_engine().create_agent(hooks=hooks)
    realm = agent.create_realm()

    def missing():
        error = NotImplementedError("a feature")
        error.from_engine = True  # as the engine's own is
        raise error

    realm.global_object.set("missing", realm.host_function(missing))
    before = "" if first else "await 0;"
    source = f"var log = []; (async () => {{ {before} missing() }})()"
    source += ".catch(() => log.push('rejected'))"
    if first:
        with pytest.raises(NotImplementedError):
            realm.evaluate_script(source)
    else:
        realm.evaluate_script(source)
        with pytest.raises(NotImplementedError):
            agent.perform_microtask_checkpoint()
    agent.perform_microtask_checkpoint()
    assert realm.evaluate_script("log.join()") == ""
    assert not agent.contexts


def test_resumed_under_a_job_hook():
    def call_job(host_defined, callback, this, *args):
        return callback.call(this, *args)

    agent = js.get_engine().create_agent(hooks=js.HostHooks(call_job_callback=call_job))
    realm = agent.create_realm()
    realm.evaluate_script(
        "var log = []; (async () => { log.push(await 1); "
        "try { await Promise.reject(2) } catch (e) { log.push(e) } })()"
    )
    agent.perform_microtask_checkpoint()
    assert realm.evaluate_script("log.join()") == "1,2"


def test_the_stack_of_an_error_after_await(run):
    run("async function f() { await 0;\n null.x }\nvar p = f(); p.catch(() => {})")
    run.agent.perform_microtask_checkpoint()
    assert run.realm.promise_state(run("p")) == "rejected"


# Dropped functions


def alive(name):
    return sum(type(o).__name__ == name for o in gc.get_objects())


def test_a_dropped_function_is_collected_without_touching_anything(run):
    agent = run.agent
    seen = []

    def collect():
        state = (len(agent.contexts), agent._call_depth)
        before = alive("_AsyncBody")
        gc.collect()
        seen.append(before - alive("_AsyncBody"))
        seen.append(state == (len(agent.contexts), agent._call_depth))

    run.realm.global_object.set("collect", run.realm.host_function(collect))
    gc.collect()  # what earlier tests left
    run(
        "var log = []; (async () => { try { await new Promise(() => {}) } "
        "finally { log.push('finally') } })()"
    )
    run("function f() { collect() } f()")
    assert seen == [1, True]
    assert run("log.length") == 0.0


@pytest.mark.slow
def test_dropping_a_long_chain_closes_it_without_recursion(make_run):
    run = make_run(call_depth=100_000)
    run("var never = new Promise(() => {});")
    run("let p = never; for (let i = 0; i < 20000; i++) p = (async q => await q)(p);")
    run("p = null")
    run.agent.perform_microtask_checkpoint()
    gc.collect()
    before = alive("_AsyncBody")
    run("never = null")
    gc.collect()
    assert before >= 20000
    assert alive("_AsyncBody") == 0
