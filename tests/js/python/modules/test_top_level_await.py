"""Modules with top-level ``await``.

The expected logs of :data:`GRAPHS` were printed by Node v26.15.0 running the
same module files (``import()`` of ``main`` from a script, then the log), with
``sleep`` as a ``setTimeout`` promise.
"""

from __future__ import annotations

import posixpath

import pytest

from fastenough import js


class Host:
    """``sources`` by name (``./a.mjs`` is ``a``), one module map. ``sleep(n)``
    promises are settled by :meth:`run`, the shortest first.
    """

    def __init__(self, sources, **agent_options):
        self.sources = sources
        self.modules = {}
        self.timers = []
        hooks = js.HostHooks(load_imported_module=self.load)
        self.agent = js.get_engine().create_agent(hooks=hooks, **agent_options)
        self.realm = self.agent.create_realm()
        self.realm.evaluate_script(
            "globalThis.log = []; const L = x => log.push(x); globalThis.L = L"
        )
        self.realm.global_object.set("sleep", self.realm.host_function(self.sleep))

    def sleep(self, ms):
        promise, resolve, _ = self.realm.create_promise()
        self.timers.append((ms, len(self.timers), resolve))
        return promise

    def module(self, name):
        found = self.modules.get(name)
        if found is None:
            found = self.modules[name] = self.realm.compile_module(
                self.sources[name], url=name
            )
        return found

    def load(self, referrer, specifier, attributes, host_value, finish):
        return self.module(posixpath.basename(specifier).removesuffix(".mjs"))

    def evaluate(self, name="main"):
        """The promise of evaluating ``name``, loaded and linked."""
        module = self.module(name)
        module.load()
        module.link()
        return module.evaluate()

    def run(self):
        """Run the jobs and the timers until neither has more."""
        self.agent.perform_microtask_checkpoint()
        while self.timers:
            self.timers.sort()
            self.timers.pop(0)[2]()
            self.agent.perform_microtask_checkpoint()

    def log(self):
        return self.realm.evaluate_script("globalThis.log.join(' ')")

    def state(self, promise):
        return self.realm.promise_state(promise)


GRAPHS = {
    "siblings": (
        {
            "main": "import './a.mjs'; import './b.mjs'; L('main')",
            "a": "L('a1'); await null; L('a2'); await null; L('a3')",
            "b": "L('b1'); await null; L('b2')",
        },
        "a1 b1 a2 b2 a3 main",
    ),
    "async under sync": (
        {
            "main": "import './s.mjs'; import './u.mjs'; L('main')",
            "s": "import './t.mjs'; L('s')",
            "t": "L('t1'); await null; L('t2')",
            "u": "L('u')",
        },
        "t1 u t2 s main",
    ),
    "diamond": (
        {
            "main": "import './x.mjs'; import './y.mjs'; L('main')",
            "x": "import './z.mjs'; L('x1'); await null; L('x2')",
            "y": "import './z.mjs'; L('y')",
            "z": "L('z1'); await sleep(1); L('z2')",
        },
        "z1 z2 x1 y x2 main",
    ),
    "order": (
        {
            "main": "import './p.mjs'; import './q.mjs'; L('main')",
            "p": "import './slow.mjs'; L('p')",
            "q": "import './fast.mjs'; L('q')",
            "slow": "L('slow1'); await sleep(20); L('slow2')",
            "fast": "L('fast1'); await null; L('fast2')",
        },
        "slow1 fast1 fast2 q slow2 p main",
    ),
    "released together": (
        {
            "main": "import './p.mjs'; import './q.mjs'; L('main')",
            "p": "import './d.mjs'; L('p')",
            "q": "import './d.mjs'; L('q1'); await null; L('q2')",
            "d": "L('d1'); await null; L('d2')",
        },
        "d1 d2 p q1 q2 main",
    ),
    "async cycle": (
        {
            "main": "import './a.mjs'; L('main')",
            "a": "import './b.mjs'; L('a')",
            "b": "import './a.mjs'; L('b1'); await null; L('b2')",
        },
        "b1 b2 a main",
    ),
    "async cycle root": (
        {
            "main": "import './a.mjs'; import './c.mjs'; L('main')",
            "a": "import './b.mjs'; L('a1'); await null; L('a2')",
            "b": "import './a.mjs'; L('b')",
            "c": "import './b.mjs'; L('c')",
        },
        "b a1 a2 c main",
    ),
    "for await": (
        {
            "main": "import './f.mjs'; L('main')",
            "f": "for await (const v of [Promise.resolve('p'), 'q']) L(v); L('after')",
        },
        "p q after main",
    ),
}


#: ``for await`` is a later step of async support than ``await`` itself.
PARAMETERS = [
    pytest.param(
        *graph,
        id=name,
        marks=[pytest.mark.xfail(raises=NotImplementedError, strict=False)]
        if name == "for await"
        else [],
    )
    for name, graph in GRAPHS.items()
]


@pytest.mark.parametrize(("sources", "expected"), PARAMETERS)
def test_evaluation_order(sources, expected):
    host = Host(sources)
    promise = host.evaluate()
    host.run()
    assert host.state(promise) == "fulfilled"
    assert host.log() == expected
    assert host.module("main").status == "evaluated"


@pytest.mark.parametrize(("sources", "expected"), PARAMETERS)
def test_evaluation_order_through_import(sources, expected):
    host = Host(sources)
    host.realm.evaluate_script("import('main.mjs').then(() => L('done'))")
    host.run()
    assert host.log() == expected + " done"


def test_an_async_module_is_evaluating_async_while_it_waits():
    host = Host({"main": "import './a.mjs';", "a": "await sleep(1)"})
    promise = host.evaluate()
    host.agent.perform_microtask_checkpoint()
    assert (host.module("main").status, host.module("a").status) == (
        "evaluating-async",
        "evaluating-async",
    )
    assert host.state(promise) == "pending"
    host.run()
    assert host.state(promise) == "fulfilled"


def test_a_rejection_reaches_every_importer():
    host = Host(
        {
            "main": "import './x.mjs'; import './w.mjs'; L('main')",
            "other": "import './z.mjs'; L('other')",
            "x": "import './z.mjs'; L('x')",
            "z": "L('z1'); await null; throw new Error('boom')",
            "w": "L('w1'); await null; await null; L('w2')",
        }
    )
    main = host.evaluate()
    other = host.evaluate("other")
    host.run()
    assert (host.state(main), host.state(other)) == ("rejected", "rejected")
    assert host.realm.promise_result(main) == host.realm.promise_result(other)
    assert host.log() == "z1 w1 w2"
    errors = {host.module(name).error.value for name in ("main", "other", "x", "z")}
    assert len(errors) == 1
    assert host.module("w").error is None
    # A module that failed stays failed, for a later import too.
    again = host.evaluate("x")
    host.run()
    assert host.state(again) == "rejected"


def test_a_rejection_in_an_async_cycle():
    host = Host(
        {
            "main": "import './a.mjs';",
            "a": "import './b.mjs'; L('a')",
            "b": "import './a.mjs'; await null; throw new Error('x')",
        }
    )
    promise = host.evaluate()
    host.run()
    assert host.state(promise) == "rejected"
    assert host.log() == ""
    assert host.module("a").error is not None


def test_a_sync_importer_that_throws_after_the_wait_rejects():
    host = Host({"main": "import './a.mjs'; throw new Error('late')", "a": "await 1"})
    promise = host.evaluate()
    host.run()
    assert host.state(promise) == "rejected"
    assert host.module("main").error.message == "late"
    assert host.module("a").error is None


def test_a_member_of_an_async_cycle_evaluates_as_its_root():
    host = Host(
        {
            "main": "import './a.mjs';",
            "a": "import './b.mjs'; await null",
            "b": "import './a.mjs';",
        }
    )
    main = host.evaluate()
    member = host.module("b").evaluate()
    assert member == host.module("a").evaluate()
    host.run()
    assert (host.state(main), host.state(member)) == ("fulfilled", "fulfilled")


def test_a_promise_that_never_settles_leaves_the_importers_pending():
    host = Host(
        {"main": "import './a.mjs'; L('main')", "a": "await new Promise(() => 0)"}
    )
    promise = host.evaluate()
    host.realm.evaluate_script("import('a.mjs').then(() => L('a'), () => L('failed'))")
    host.run()
    assert host.state(promise) == "pending"
    assert host.log() == ""
    assert host.module("main").status == "evaluating-async"


def test_import_waits_for_top_level_await():
    host = Host({"a": "await sleep(1); export const v = 7"})
    host.realm.evaluate_script("import('a.mjs').then(ns => L(ns.v))")
    host.agent.perform_microtask_checkpoint()
    assert host.log() == ""
    host.run()
    assert host.log() == "7"


def test_a_module_awaiting_its_own_import_waits_for_ever():
    host = Host({"a": "L('start'); await import('a.mjs'); L('never')"})
    promise = host.evaluate("a")
    host.run()
    assert (host.state(promise), host.log()) == ("pending", "start")


@pytest.mark.parametrize("how", ["steps", "interrupt"])
def test_termination_while_a_module_resumes(how):
    body = "for (;;);" if how == "steps" else "stop(); for (;;);"
    host = Host(
        {"main": "import './a.mjs'; L('main')", "a": "await null; " + body},
        limits=js.Limits(steps=10_000),
    )
    host.realm.global_object.set(
        "stop", host.realm.host_function(lambda: host.agent.interrupt())
    )
    promise = host.evaluate()
    with pytest.raises(js.Terminated):
        host.agent.perform_microtask_checkpoint()
    assert host.state(promise) == "pending"
    host.agent.perform_microtask_checkpoint()
    assert host.realm.evaluate_script("1 + 1") == 2
    assert host.log() == ""


def _chain(length, last):
    sources = {
        f"m{i}": f"import './m{i + 1}.mjs'; await null; L({i})"
        for i in range(length - 1)
    }
    sources[f"m{length - 1}"] = last
    return Host(sources, limits=js.Limits(steps=None))


@pytest.mark.slow
def test_a_long_chain_of_modules_that_await():
    host = _chain(1000, "await null; L(999)")
    promise = host.evaluate("m0")
    host.run()
    assert host.state(promise) == "fulfilled"
    assert host.log().split() == [str(i) for i in reversed(range(1000))]


@pytest.mark.slow
def test_a_long_chain_of_importers_is_rejected():
    host = _chain(1000, "await null; throw new Error('end')")
    promise = host.evaluate("m0")
    host.run()
    assert host.state(promise) == "rejected"
    assert host.module("m0").error.message == "end"
