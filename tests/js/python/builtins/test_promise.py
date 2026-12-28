"""Promise: the constructor, ``then``, resolution, jobs, hooks and order.

The expected logs of ``ORDER`` are what Node v26.15.0 printed for the same
scripts.
"""

from __future__ import annotations

import pytest

from fastenough import js


class Script:
    def __init__(self, hooks=None, **limits):
        self.agent = js.get_engine("python").create_agent(
            limits=js.Limits(**limits), hooks=hooks
        )
        self.errors = []
        self.agent.set_error_reporter(self.errors.append)
        self.realm = self.agent.create_realm()
        self.run("var out = []; var log = x => { out.push(String(x)); };")

    def run(self, source):
        return self.realm.evaluate_script(source)

    def drain(self, source=""):
        """Run ``source`` and then a checkpoint; the log."""
        self.run(source)
        self.agent.perform_microtask_checkpoint()
        return self.log()

    def log(self):
        return self.run("out.join('|')").split("|") if self.run("out.length") else []


ORDER = {
    "nested_then": (
        """log('a');
Promise.resolve().then(() => { log(1); Promise.resolve().then(() => log(3)).then(() => log(5)); }).then(() => log(4));
Promise.resolve().then(() => log(2));
log('b');""",
        ["a", "b", "1", "2", "3", "4", "5"],
    ),
    "executor_is_synchronous": (
        """log('before');
new Promise(r => { log('executor'); r(); log('after resolve'); }).then(() => log('then'));
log('after');""",
        ["before", "executor", "after resolve", "after", "then"],
    ),
    "resolve_with_promise_takes_two_more_ticks": (
        """var p = Promise.resolve('x');
new Promise(r => r(p)).then(() => log('resolved with promise'));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3)).then(() => log(4));""",
        ["1", "2", "resolved with promise", "3", "4"],
    ),
    "then_returning_a_promise": (
        """Promise.resolve().then(() => Promise.resolve('r')).then(v => log(v));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3)).then(() => log(4)).then(() => log(5));""",
        ["1", "2", "3", "r", "4", "5"],
    ),
    "resolve_of_promise_is_itself": (
        """var p = new Promise(r => r(1));
log(Promise.resolve(p) === p);
Promise.resolve(p).then(v => log(v));
p.then(v => log(v + 1));""",
        ["true", "1", "2"],
    ),
    "thenable": (
        """var thenable = { then(f) { log('then called'); f(7); } };
Promise.resolve(thenable).then(v => log(v));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3));
log('sync');""",
        ["sync", "then called", "1", "7", "2", "3"],
    ),
    "thenable_returned_from_handler": (
        """Promise.resolve().then(() => ({ then(f) { log('job'); f('t'); } })).then(v => log(v));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3)).then(() => log(4));""",
        ["1", "job", "2", "t", "3", "4"],
    ),
    "thenable_that_resolves_twice": (
        """new Promise(r => r({ then(f, g) { f(1); f(2); g(3); throw 4; } })).then(v => log('f' + v), e => log('r' + e));""",
        ["f1"],
    ),
    "thenable_that_throws": (
        """Promise.resolve({ then() { throw 'oops'; } }).then(null, e => log(e));
Promise.resolve().then(() => log(1)).then(() => log(2));""",
        ["1", "oops", "2"],
    ),
    "then_getter_throws": (
        """var o = {}; Object.defineProperty(o, 'then', { get() { log('get then'); throw 'g'; } });
new Promise(r => r(o)).then(null, e => log('caught ' + e));
log('sync');""",
        ["get then", "sync", "caught g"],
    ),
    "then_read_once_at_resolve_time": (
        """var n = 0;
var o = { get then() { n++; return undefined; } };
Promise.resolve(o).then(v => log(v === o));
log(n);""",
        ["1", "true"],
    ),
    "rejection_passes_through": (
        """Promise.reject('no').then(() => log('not')).then(() => log('not')).then(null, e => log(e));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3)).then(() => log(4));""",
        ["1", "2", "no", "3", "4"],
    ),
    "throwing_handler": (
        """Promise.resolve().then(() => { throw 'x'; }).then(null, e => { log(e); return 'y'; }).then(v => log(v));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3));""",
        ["1", "x", "2", "y", "3"],
    ),
    "reactions_run_in_order_of_registration": (
        """var p = new Promise(r => { globalThis.go = r; });
p.then(() => log(1)); p.then(() => log(2)); p.then(() => log(3));
go();
p.then(() => log(4));""",
        ["1", "2", "3", "4"],
    ),
    "reject_after_resolve_is_ignored": (
        """new Promise((res, rej) => { res('first'); rej('second'); res('third'); }).then(v => log(v), e => log(e));""",
        ["first"],
    ),
    "two_chains_interleave": (
        """var chain = (name) => Promise.resolve().then(() => log(name + 1)).then(() => log(name + 2)).then(() => log(name + 3));
chain('a'); chain('b');""",
        ["a1", "b1", "a2", "b2", "a3", "b3"],
    ),
    "resolve_resolved_with_thenable_order": (
        """var t = { then(f) { f('t'); } };
new Promise(r => r(t)).then(v => log(v));
new Promise(r => r(Promise.resolve('p'))).then(v => log(v));
Promise.resolve('d').then(v => log(v));""",
        ["d", "t", "p"],
    ),
    "subclass": (
        """class P extends Promise { constructor(e) { log('construct'); super(e); } }
var p = P.resolve(1);
var q = p.then(v => log(v));
log(q instanceof P);""",
        ["construct", "construct", "true", "1"],
    ),
    "species": (
        """class P extends Promise { static get [Symbol.species]() { log('species'); return Promise; } }
var q = P.resolve(1).then(() => 2);
log(q instanceof P);""",
        ["species", "false"],
    ),
    "constructor_read_by_resolve": (
        """var p = Promise.resolve(1);
Object.defineProperty(p, 'constructor', { get() { log('constructor'); return Promise; } });
log(Promise.resolve(p) === p);""",
        ["constructor", "true"],
    ),
    "queue_of_handlers_adds_jobs": (
        """Promise.resolve().then(() => { log('a'); Promise.resolve().then(() => log('nested')); }).then(() => log('b'));
Promise.resolve().then(() => log('c')).then(() => log('d'));""",
        ["a", "c", "nested", "b", "d"],
    ),
    "catch": (
        """Promise.reject('x').catch(e => { log('caught ' + e); return 'y'; }).then(v => log(v));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3));""",
        ["caught x", "1", "y", "2", "3"],
    ),
    "finally_passes_the_value_and_waits": (
        """Promise.resolve('v').finally(() => { log('finally'); return new Promise(r => r('ignored')); }).then(v => log(v));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3)).then(() => log(4)).then(() => log(5)).then(() => log(6));""",
        ["finally", "1", "2", "3", "v", "4", "5", "6"],
    ),
    "finally_on_rejection": (
        """Promise.reject('r').finally(x => log('finally ' + x)).catch(e => log(e));
Promise.resolve().then(() => log(1)).then(() => log(2)).then(() => log(3)).then(() => log(4));""",
        ["finally undefined", "1", "2", "3", "r", "4"],
    ),
    "finally_throwing_replaces": (
        """Promise.resolve(1).finally(() => { throw 'f'; }).catch(e => log(e));""",
        ["f"],
    ),
    "all": (
        """Promise.all([Promise.resolve(1), 2, { then(f) { f(3); } }]).then(a => log(a.join()));
Promise.resolve().then(() => log('t1')).then(() => log('t2')).then(() => log('t3'));
Promise.all([]).then(a => log('empty ' + a.length));""",
        ["t1", "empty 0", "t2", "1,2,3", "t3"],
    ),
    "all_rejects_with_the_first": (
        """Promise.all([Promise.resolve(1), Promise.reject('two'), Promise.reject('three')]).catch(e => log(e));""",
        ["two"],
    ),
    "all_settled": (
        """Promise.allSettled([1, Promise.reject(2)]).then(a => log(JSON.stringify(a)));""",
        ['[{"status":"fulfilled","value":1},{"status":"rejected","reason":2}]'],
    ),
    "any": (
        """Promise.any([Promise.reject(1), Promise.resolve('ok')]).then(v => log(v));
Promise.any([Promise.reject(1), Promise.reject(2)]).catch(e => log(e.constructor.name + ' ' + e.errors.join()));""",
        ["ok", "AggregateError 1,2"],
    ),
    "race": (
        """Promise.race([new Promise(() => {}), Promise.resolve('b'), 'c']).then(v => log(v));
Promise.race(['first', Promise.resolve('second')]).then(v => log(v));""",
        ["b", "first"],
    ),
    "try_and_with_resolvers": (
        """Promise.try((a, b) => { log('called'); return a + b; }, 1, 2).then(v => log(v));
Promise.try(() => { throw 'thrown'; }).catch(e => log(e));
var w = Promise.withResolvers(); w.promise.then(v => log(v)); w.resolve('resolved'); log(Object.keys(w).join());""",
        ["called", "promise,resolve,reject", "3", "thrown", "resolved"],
    ),
    "all_calls_resolve_and_then": (
        """var p = class extends Promise { static resolve(x) { log('resolve ' + x); return super.resolve(x); } };
p.all([1, 2]).then(a => log(a.join()));
log('sync');""",
        ["resolve 1", "resolve 2", "sync", "1,2"],
    ),
    "combinators_close_the_iterator": (
        """var it = { [Symbol.iterator]() { return { next() { return { value: 1, done: false }; }, return() { log('return'); return {}; } }; } };
Promise.resolve = () => { throw 'bad'; };
Promise.all(it).catch(e => log('rejected ' + e));""",
        ["return", "rejected bad"],
    ),
}


@pytest.mark.parametrize("name", ORDER)
def test_order_matches_node(name):
    source, expected = ORDER[name]
    assert Script().drain(source) == expected


@pytest.mark.parametrize(
    "expression",
    [
        "Promise()",
        "Promise(() => 1)",
        "new Promise()",
        "new Promise(1)",
        "Promise.prototype.then.call({})",
        "Promise.prototype.then.call(1)",
        "Promise.resolve.call(1)",
        "Promise.reject.call(1)",
        "Promise.reject.call(function () {})",
        "Promise.reject.call(function (executor) { executor(1, 2); })",
        "Promise.reject.call(function (executor) { executor(); executor(); })",
    ],
)
def test_type_errors(expression):
    with pytest.raises(js.ThrownError) as error:
        Script().run(expression)
    assert error.value.name == "TypeError"


def test_an_executor_that_throws_rejects():
    s = Script()
    assert s.drain("new Promise(() => { throw 'x'; }).then(null, log)") == ["x"]


def test_an_executor_that_throws_after_resolving_does_nothing():
    s = Script()
    code = "new Promise(r => { r(1); throw 2; }).then(log, log)"
    assert s.drain(code) == ["1"]


def test_resolving_a_promise_with_itself_rejects_with_a_type_error():
    s = Script()
    code = """
    var go; var p = new Promise(r => { go = r; });
    go(p);
    p.then(null, e => log(e instanceof TypeError));
    """
    assert s.drain(code) == ["true"]


def test_then_of_non_functions_passes_through():
    s = Script()
    code = """
    Promise.resolve(1).then(2, 3).then(log);
    Promise.reject(4).then(5, 6).then(null, log);
    """
    assert s.drain(code) == ["1", "4"]


def test_a_handler_that_throws_in_a_custom_capability_is_reported():
    s = Script()
    s.drain(
        """
        function C(executor) { executor(() => { throw 'bad resolve'; }, () => {}); }
        var p = Promise.resolve(1);
        p.constructor = { [Symbol.species]: C };
        p.then(x => x);
        """
    )
    assert [e.value for e in s.errors] == ["bad resolve"]


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("Promise.length", 1.0),
        ("Promise.name", "Promise"),
        ("Promise.prototype.then.length", 2.0),
        ("Promise.resolve.length", 1.0),
        ("Promise.reject.length", 1.0),
        ("Object.prototype.toString.call(Promise.resolve())", "[object Promise]"),
        ("Promise.prototype[Symbol.toStringTag]", "Promise"),
        ("Promise[Symbol.species] === Promise", True),
        (
            "Object.getOwnPropertyDescriptor(Promise, Symbol.species).get.name",
            "get [Symbol.species]",
        ),
        ("Object.getOwnPropertyNames(Promise.prototype).includes('then')", True),
        (
            "Object.keys(Promise).length + Object.keys(Promise.prototype).length",
            0.0,
        ),
    ],
)
def test_names_and_lengths(expression, expected):
    assert Script().run(expression) == expected


def test_a_job_runs_in_the_realm_of_its_handler():
    s = Script()
    other = s.agent.create_realm()
    s.run("var p = Promise.resolve(1);")
    handler = other.evaluate_script("(x) => x")
    s.realm.global_object.get("p").get("then").call(
        s.realm.global_object.get("p"), handler
    )
    realms = [realm for _, realm in s.agent._microtasks]
    assert realms == [other._realm]


def test_promises_of_two_realms_work_together():
    s = Script()
    other = s.agent.create_realm()
    s.realm.global_object.set("theirs", other.global_object.get("Promise"))
    code = """
    var p = theirs.resolve('v');
    log(p instanceof Promise);
    Promise.resolve(p).then(log);
    """
    assert s.drain(code) == ["false", "v"]


# The statics, catch and finally


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("Promise.all.length", 1.0),
        ("Promise.try.length", 1.0),
        ("Promise.withResolvers.length", 0.0),
        ("Promise.prototype.catch.length", 1.0),
        ("Promise.prototype.finally.name", "finally"),
    ],
)
def test_names_and_lengths_of_the_rest(expression, expected):
    assert Script().run(expression) == expected


@pytest.mark.parametrize(
    "name", ["all", "allSettled", "any", "race", "try", "withResolvers", "reject"]
)
def test_statics_need_a_constructor(name):
    with pytest.raises(js.ThrownError) as error:
        Script().run(f"Promise.{name}.call(1, [])")
    assert error.value.name == "TypeError"


@pytest.mark.parametrize("name", ["all", "allSettled", "any", "race"])
def test_a_non_iterable_rejects(name):
    s = Script()
    code = f"Promise.{name}(1).then(null, e => log(e instanceof TypeError))"
    assert s.drain(code) == ["true"]


def test_an_any_rejection_is_an_aggregate_error():
    s = Script()
    code = """
    Promise.any([]).then(null, e => {
      log(e instanceof AggregateError);
      log(Object.keys(e).length);
      log(e.errors.length);
    });
    """
    assert s.drain(code) == ["true", "0", "0"]


def test_an_element_function_counts_once():
    s = Script()
    code = """
    var twice = { then(f) { f(1); f(2); } };
    Promise.all([twice, 3]).then(a => log(a.join()));
    """
    assert s.drain(code) == ["1,3"]


def test_subclass_methods_give_subclass_promises():
    s = Script()
    code = """
    class P extends Promise {}
    for (const p of [P.resolve(1), P.reject(2), P.all([]), P.race([]),
                     P.allSettled([]), P.any([1]), P.try(() => 1),
                     P.withResolvers().promise, P.resolve(1).finally(() => 0),
                     P.resolve(1).catch(x => x)]) {
      log(p instanceof P);
      p.catch(() => {});
    }
    """
    assert s.drain(code) == ["true"] * 10


def test_try_does_not_wrap_a_promise():
    # The current specification and test262; Node v26.15.0 still wraps.
    assert Script().run("var p = Promise.resolve(); Promise.try(() => p) === p")


def test_statics_of_another_realm_use_its_promise():
    s = Script()
    other = s.agent.create_realm()
    s.realm.global_object.set("theirs", other.global_object.get("Promise"))
    code = """
    theirs.all([1]).then(a => { log(a instanceof Array); log(a.join()); });
    log(theirs.all([]) instanceof theirs);
    """
    assert s.drain(code) == ["true", "false", "1"]


ENDLESS_ITERATOR = """
var it = { [Symbol.iterator]() { return { next() { return { value: 1 }; } }; } };
"""


@pytest.mark.parametrize("name", ["all", "allSettled", "any", "race"])
def test_an_endless_iterator_stops_at_the_budget(name):
    s = Script(steps=20_000)
    with pytest.raises(js.Terminated):
        s.run(ENDLESS_ITERATOR + f"Promise.{name}(it)")


def test_an_endless_iterator_stops_at_an_interrupt():
    s = Script()
    s.realm.global_object.set("stop", s.realm.host_function(s.agent.interrupt))
    code = "var n = 0; " + ENDLESS_ITERATOR
    code += "Promise.resolve = x => { if (++n > 50) stop(); return new Promise(() => {}); };"
    with pytest.raises(js.Terminated):
        s.run(code + "Promise.all(it)")


# Hooks


def test_job_callbacks_go_through_the_hooks():
    made, called = [], []

    def make(callback):
        made.append(callback)
        return len(made)

    def call(host_defined, callback, this, *args):
        called.append((host_defined, args))
        return callback.call(this, *args)

    s = Script(js.HostHooks(make_job_callback=make, call_job_callback=call))
    assert s.drain("Promise.resolve(1).then(x => x + 1).then(log)") == ["2"]
    assert len(made) == 2
    assert called == [(1, (1.0,)), (2, (2.0,))]


def test_an_exception_through_the_call_hook_rejects_with_the_same_value():
    def call(host_defined, callback, this, *args):
        return callback.call(this, *args)

    s = Script(js.HostHooks(call_job_callback=call))
    code = "Promise.resolve().then(() => { throw 'same'; }).then(null, log)"
    assert s.drain(code) == ["same"]


def test_the_thenable_job_uses_the_hooks():
    calls = []

    def call(host_defined, callback, this, *args):
        calls.append(len(args))
        return callback.call(this, *args)

    s = Script(js.HostHooks(call_job_callback=call))
    assert s.drain("Promise.resolve({then(f) { f(5); }}).then(log)") == ["5"]
    assert calls == [2, 1]


def test_the_rejection_tracker_hears_of_rejections_and_handlers():
    heard = []

    def track(promise, operation):
        heard.append((promise, operation))

    s = Script(js.HostHooks(promise_rejection_tracker=track))
    s.run("var p = Promise.reject(1); var q = Promise.reject(2); q.then(null, x => x)")
    p, q = s.run("p"), s.run("q")
    assert heard == [(p, "reject"), (q, "reject"), (q, "handle")]
    heard.clear()
    s.run("p.then(null, x => x); p.then(null, x => x)")
    assert heard == [(p, "handle")]


def test_a_rejection_with_a_handler_is_not_tracked():
    heard = []
    s = Script(js.HostHooks(promise_rejection_tracker=lambda *a: heard.append(a)))
    s.run("var no; new Promise((_, n) => { no = n; }).then(null, x => x); no(1)")
    assert heard == []


def test_a_failing_tracker_is_reported_and_the_reactions_still_run():
    def track(promise, operation):
        raise ZeroDivisionError

    s = Script(js.HostHooks(promise_rejection_tracker=track))
    code = (
        "var no; var p = new Promise((_, n) => { no = n; }); no(1); p.then(null, log)"
    )
    assert s.drain(code) == ["1"]
    assert [type(e) for e in s.errors] == [ZeroDivisionError, ZeroDivisionError]


# Depth and limits


@pytest.mark.slow
def test_a_long_chain_of_thens():
    s = Script()
    code = """
    var p = Promise.resolve(0);
    for (var i = 0; i < 100000; i++) p = p.then(x => x + 1);
    p.then(log);
    """
    assert s.drain(code) == ["100000"]


@pytest.mark.slow
def test_many_reactions_on_one_promise():
    s = Script()
    code = """
    var go, n = 0; var p = new Promise(r => { go = r; });
    for (var i = 0; i < 100000; i++) p.then(() => { n++; });
    go();
    """
    s.drain(code)
    assert s.run("n") == 100000.0


@pytest.mark.slow
def test_thenables_resolving_to_thenables_ten_thousand_deep():
    s = Script()
    code = """
    var make = n => ({ then(f) { f(n === 0 ? 'done' : make(n - 1)); } });
    new Promise(r => r(make(10000))).then(log);
    """
    assert s.drain(code) == ["done"]


ENDLESS = "var f = () => { Promise.resolve().then(f); }; f();"


def test_an_endless_job_loop_stops_at_the_step_budget():
    s = Script(steps=20_000)
    s.run(ENDLESS)
    with pytest.raises(js.Terminated):
        s.agent.perform_microtask_checkpoint()
    assert not s.agent._microtasks
    assert s.drain("Promise.resolve('again').then(log)") == ["again"]


def test_an_endless_job_loop_stops_at_an_interrupt():
    s = Script()
    s.realm.global_object.set("stop", s.realm.host_function(s.agent.interrupt))
    s.run(
        "var n = 0; var f = () => { if (++n > 100) stop(); Promise.resolve().then(f); }; f()"
    )
    with pytest.raises(js.Terminated):
        s.agent.perform_microtask_checkpoint()
    assert not s.agent._microtasks
    assert s.drain("Promise.resolve('again').then(log)") == ["again"]


def test_settling_a_promise_with_many_reactions_is_charged():
    s = Script()
    s.run(
        "var go; var p = new Promise(r => { go = r; });"
        " for (var i = 0; i < 5000; i++) p.then(x => x);"
    )
    s.run("go()")
    assert s.agent._steps >= 5000
