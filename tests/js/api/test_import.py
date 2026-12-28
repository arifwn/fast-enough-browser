"""``import()`` through ``js.api``: the referrer the load hook gets, loads
finished later, and hosts that fail.
"""

from __future__ import annotations

import pytest

from fastenough import js


def make(hook=None, **hooks):
    if hook is not None:
        hooks["load_imported_module"] = hook
    agent = js.get_engine().create_agent(hooks=js.HostHooks(**hooks))
    realm = agent.create_realm()
    realm.evaluate_script("globalThis.out = []")
    return agent, realm


def out(realm):
    return realm.evaluate_script("out.join(' ')")


CATCH = "import('./x').then(ns => out.push(ns.v), e => out.push(e.message))"


def test_the_referrer_of_a_script_has_its_url_and_realm():
    seen = []

    def hook(referrer, specifier, attributes, host_value, finish):
        seen.append((referrer, specifier, attributes, host_value))
        return referrer.realm.compile_module("export const v = 1", url="x")

    agent, realm = make(hook)
    realm.evaluate_script(CATCH, url="/s.js")
    agent.perform_microtask_checkpoint()
    referrer, specifier, attributes, host_value = seen[0]
    assert (referrer.url, specifier, attributes, host_value) == (
        "/s.js",
        "./x",
        {},
        None,
    )
    assert out(realm) == "1"


def test_handles_of_one_script_are_equal():
    seen = []

    def hook(referrer, *_):
        seen.append(referrer)
        raise js.TypeError("no")

    _, realm = make(hook)
    realm.evaluate_script("import('a'); import('b')", url="/s.js")
    realm.evaluate_script("import('a')", url="/s.js")
    assert seen[0] == seen[1]
    assert len({seen[0], seen[1]}) == 1
    assert seen[0] != seen[2]


def test_without_a_hook_the_promise_is_rejected():
    agent, realm = make()
    realm.evaluate_script(CATCH, url="/s.js")
    agent.perform_microtask_checkpoint()
    assert out(realm) == (
        "Cannot find module './x' imported from /s.js (there is no module loader)"
    )


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (js.TypeError("Cannot find module './x'"), "Cannot find module './x'"),
        (OSError("disk"), "Host function failed"),
    ],
)
def test_a_hook_that_raises_rejects_the_promise(error, message):
    def hook(*_):
        raise error

    agent, realm = make(hook)
    agent.set_error_reporter(lambda e: None)
    realm.evaluate_script(CATCH)
    agent.perform_microtask_checkpoint()
    assert out(realm) == message


def test_finishing_later_settles_the_promise():
    finishes = []

    def hook(referrer, specifier, attributes, host_value, finish):
        finishes.append(finish)

    agent, realm = make(hook)
    realm.evaluate_script(CATCH)
    agent.perform_microtask_checkpoint()
    assert out(realm) == ""
    finishes[0](realm.compile_module("export const v = 2"))
    finishes[0](js.TypeError("only the first counts"))
    agent.perform_microtask_checkpoint()
    assert out(realm) == "2"


def test_a_failure_finished_later_rejects():
    finishes = []
    agent, realm = make(lambda *args: finishes.append(args[-1]))
    realm.evaluate_script(CATCH)
    finishes[0](js.TypeError("gone"))
    agent.perform_microtask_checkpoint()
    assert out(realm) == "gone"


def test_a_host_that_gives_two_modules_for_one_request_rejects():
    def hook(*_):
        return realm.compile_module("export const v = 3")

    agent, realm = make(hook)
    module = realm.compile_module(
        "import './x'; import('./x').catch(e => out.push(e.message))", url="m"
    )
    module.load()
    module.link()
    module.evaluate()
    agent.perform_microtask_checkpoint()
    assert out(realm) == "The host gave two modules for one request"


def test_an_unsupported_attribute_is_a_type_error():
    agent, realm = make()
    realm.evaluate_script(
        "import('x', { with: { type: 'json' } })"
        ".catch(e => out.push(e.name, e.message))"
    )
    agent.perform_microtask_checkpoint()
    assert out(realm) == "TypeError Import attribute with key 'type' is not supported"


def test_import_in_a_rejected_promise_is_tracked_until_handled():
    tracked = []
    agent, realm = make(
        promise_rejection_tracker=lambda promise, operation: tracked.append(operation)
    )
    realm.evaluate_script("globalThis.p = import('x')")
    agent.perform_microtask_checkpoint()
    realm.evaluate_script("p.catch(() => 0)")
    assert tracked == ["reject", "handle"]
