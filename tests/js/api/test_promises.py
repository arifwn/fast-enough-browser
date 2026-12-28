"""Promises as an embedder sees them, through ``js.api`` only."""

from __future__ import annotations

import pytest

from fastenough import js


def state(s, promise):
    return s.realm.promise_state(promise), s.realm.promise_result(promise)


def test_a_created_promise_is_pending(s):
    promise, _, _ = s.realm.create_promise()
    assert state(s, promise) == ("pending", js.Undefined)


def test_it_is_a_promise_of_the_realm(s):
    promise, _, _ = s.realm.create_promise()
    s.realm.global_object.set("p", promise)
    assert s.realm.evaluate_script("p instanceof Promise && p.constructor === Promise")


@pytest.mark.parametrize(
    ("which", "value", "expected"),
    [(0, 1, "fulfilled"), (1, "why", "rejected")],
)
def test_settling(s, which, value, expected):
    promise, *functions = s.realm.create_promise()
    functions[which](value)
    assert state(s, promise) == (expected, 1.0 if value == 1 else value)


def test_only_the_first_call_counts(s):
    promise, resolve, reject = s.realm.create_promise()
    resolve(1)
    reject(2)
    resolve(3)
    assert state(s, promise) == ("fulfilled", 1.0)


def test_no_argument_is_undefined(s):
    promise, resolve, _ = s.realm.create_promise()
    resolve()
    assert state(s, promise) == ("fulfilled", js.Undefined)


def test_reactions_run_at_the_checkpoint_and_not_before(s):
    promise, resolve, _ = s.realm.create_promise()
    seen = []
    then = s.realm.evaluate_script("(p, f) => p.then(f)")
    then.call(None, promise, s.function(lambda x: seen.append(x)))
    resolve("done")
    assert seen == []
    s.agent.perform_microtask_checkpoint()
    assert seen == ["done"]


def test_resolve_follows_a_thenable(s):
    promise, resolve, _ = s.realm.create_promise()
    resolve(s.realm.evaluate_script("({ then(f) { f('inner'); } })"))
    assert s.realm.promise_state(promise) == "pending"
    s.agent.perform_microtask_checkpoint()
    assert state(s, promise) == ("fulfilled", "inner")


def test_reject_takes_a_native_error_to_throw(s):
    promise, _, reject = s.realm.create_promise()
    reject(js.TypeError("bad"))
    s.realm.global_object.set("e", s.realm.promise_result(promise))
    assert s.realm.evaluate_script("e instanceof TypeError && e.message") == "bad"


def test_resolve_may_be_called_from_a_host_function(s):
    promise, resolve, _ = s.realm.create_promise()
    s.realm.global_object.set("done", s.function(lambda: resolve("inside")))
    s.realm.evaluate_script("done()")
    assert state(s, promise) == ("fulfilled", "inside")


def test_reading_a_script_promise(s):
    promise = s.realm.evaluate_script("Promise.resolve(2)")
    assert state(s, promise) == ("fulfilled", 2.0)


@pytest.mark.parametrize(
    "expression", ["({})", "({ [Symbol.toStringTag]: 'Promise' })"]
)
def test_only_promises_have_a_state(s, expression):
    with pytest.raises(TypeError):
        s.realm.promise_state(s.realm.evaluate_script(expression))


def test_a_promise_of_another_agent_is_refused(s, make):
    promise, _, _ = make().realm.create_promise()
    with pytest.raises(TypeError):
        s.realm.promise_state(promise)


def test_reading_a_rejection_does_not_handle_it(make):
    heard = []
    hooks = js.HostHooks(promise_rejection_tracker=lambda *a: heard.append(a[1]))
    engine = js.get_engine()
    agent = engine.create_agent(hooks=hooks)
    realm = agent.create_realm()
    promise, _, reject = realm.create_promise()
    reject(1)
    realm.promise_result(promise)
    assert heard == ["reject"]
