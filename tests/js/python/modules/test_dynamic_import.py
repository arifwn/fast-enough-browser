"""``import()`` with an in-memory host: a dict of URL to source.

The expected orders marked "Node" were printed by Node v26.15.0 running the
same code (files for the modules, a script for the rest). Node's loader takes
extra ticks for each ``import()``, so only orders that do not count those
against other microtasks are compared with it.
"""

from __future__ import annotations

import posixpath

import pytest

from fastenough import js


class Host:
    """Resolves ``./x`` against the referrer's URL (a ``Script``'s too), one
    module map. ``deferred`` keeps the loads for :meth:`flush`.
    """

    def __init__(self, sources, *, deferred=False):
        self.sources = sources
        self.deferred = deferred
        self.modules = {}
        self.pending = []
        self.referrers = []
        hooks = js.HostHooks(
            load_imported_module=self.load,
            get_supported_import_attributes=lambda: ["type"],
        )
        self.agent = js.get_engine().create_agent(hooks=hooks)
        self.realm = self.agent.create_realm()
        self.script("globalThis.log = []")

    def load(self, referrer, specifier, attributes, host_value, finish):
        self.referrers.append(referrer)
        path = posixpath.normpath(
            posixpath.join(posixpath.dirname(referrer.url or "/"), specifier)
        )
        kind = attributes.get("type", "")

        def resolve():
            found = self.modules.get((path, kind))
            if found is None:
                if path not in self.sources:
                    raise js.TypeError(f"Cannot find module '{specifier}'")
                make = (
                    self.realm.create_json_module
                    if kind == "json"
                    else self.realm.compile_module
                )
                found = self.modules[path, kind] = make(self.sources[path], url=path)
            return found

        if not self.deferred:
            return resolve()

        def later():
            try:
                finish(resolve())
            except (js.ThrowError, js.ThrownError) as error:
                finish(error)

        self.pending.append(later)
        return None

    def script(self, source, url="/app/main.js"):
        return self.realm.evaluate_script(source, url=url)

    def run(self, source, url="/app/main.js"):
        self.script(source, url)
        self.agent.perform_microtask_checkpoint()
        return self.log()

    def log(self):
        return self.realm.evaluate_script("globalThis.log.join(' ')")


SOURCES = {
    "/app/a.mjs": "import './c.mjs'; log.push('a');"
    "Promise.resolve().then(() => log.push('a-job')); export const name = 'a';",
    "/app/c.mjs": "log.push('c'); export const name = 'c';",
    "/app/b.mjs": "log.push('b'); export const name = 'b';",
}


@pytest.fixture
def host():
    return Host(dict(SOURCES))


def test_evaluation_order_of_two_imports(host):
    # Node.
    assert (
        host.run(
            "import('./a.mjs').then(ns => log.push('got-' + ns.name));"
            "import('./b.mjs').then(ns => log.push('got-' + ns.name));"
            "log.push('sync')"
        )
        == "sync c a b a-job got-a got-b"
    )


def test_a_second_import_takes_two_jobs_and_gives_the_same_namespace(host):
    # Node, and the specification's two jobs: link and evaluate, then resolve.
    assert (
        host.run(
            "import('./a.mjs').then((ns) => {"
            "  log.push('first');"
            "  import('./a.mjs').then((o) => log.push('same-' + (o === ns)));"
            "  Promise.resolve().then(() => log.push('p1'))"
            "    .then(() => log.push('p2'));"
            "})"
        )
        == "c a a-job first p1 p2 same-true"
    )


def test_import_from_eval_runs_after_the_current_job(host):
    # Node.
    assert (
        host.run(
            "log.push('before');"
            "Promise.resolve().then(() => log.push('job'));"
            "eval('import(\"./a.mjs\")').then(() => log.push('done'));"
            "log.push('after')"
        )
        == "before after job c a a-job done"
    )


def test_rejections_of_bad_arguments_are_synchronous(host):
    # Node (its errors are named the same).
    assert (
        host.run(
            "let q = Promise.resolve();"
            "for (let i = 1; i <= 5; i++) q = q.then(() => log.push('t' + i));"
            "const bad = (label, fn) => {"
            "  fn().catch(e => log.push(label + ':' + (e.name ?? e)));"
            "  log.push(label + '-returned');"
            "};"
            "bad('symbol', () => import(Symbol()));"
            "bad('number', () => import('./b.mjs', 5));"
            "bad('with', () => import('./b.mjs', { with: 5 }));"
            "bad('value', () => import('./b.mjs', { with: { type: 1 } }));"
            "bad('toString', () => import({ toString() { throw 'boom'; } }));"
            "log.push('sync')"
        )
        == "symbol-returned number-returned with-returned value-returned "
        "toString-returned sync t1 symbol:TypeError number:TypeError "
        "with:TypeError value:TypeError toString:boom t2 t3 t4 t5"
    )


def test_the_specifier_is_read_after_the_options(host):
    host.run(
        "const specifier = { toString() { log.push('toString'); return './b.mjs' } };"
        "const options = { get with() { log.push('with'); return undefined } };"
        "import(specifier, (log.push('options'), options))"
    )
    assert host.log().startswith("options toString with b")


def test_attributes_are_read_as_entries(host):
    host.run(
        "const w = new Proxy({ type: 'json' }, {"
        "  ownKeys(t) { log.push('ownKeys'); return Reflect.ownKeys(t) },"
        "  get(t, k) { log.push('get-' + k); return t[k] } });"
        "import('./none', { with: w }).catch(() => log.push('rejected'))"
    )
    assert host.log() == "ownKeys get-type rejected"


def test_import_from_a_module_resolves_against_it(host):
    host.sources["/lib/m.mjs"] = "export const later = () => import('./n.mjs');"
    host.sources["/lib/n.mjs"] = "export default 'n';"
    assert (
        host.run(
            "import('../lib/m.mjs').then(m => m.later())"
            ".then(ns => log.push(ns.default))"
        )
        == "n"
    )
    assert host.referrers[-1].url == "/lib/m.mjs"


@pytest.mark.parametrize(
    "call",
    [
        "eval('import(\"./b.mjs\")')",
        "(0, eval)('import(\"./b.mjs\")')",
        "eval('eval(\"import(\\'./b.mjs\\')\")')",
        "Function('return import(\"./b.mjs\")')()",
        "eval('(() => import(\"./b.mjs\"))')()",
    ],
)
def test_the_referrer_of_dynamic_code_is_its_caller(host, call):
    host.run(call)
    assert host.log() == "b"
    assert [r.url for r in host.referrers] == ["/app/main.js"]


def test_a_function_made_by_eval_keeps_its_referrer_in_a_job(host):
    host.run("globalThis.f = eval('() => import(\"./b.mjs\")')", url="/app/define.js")
    host.run("Promise.resolve().then(f)", url="/elsewhere/call.js")
    assert [r.url for r in host.referrers] == ["/app/define.js"]


def test_a_function_made_by_function_keeps_its_referrer_in_a_job(host):
    host.run(
        "globalThis.f = Function('return import(\"./b.mjs\")')", url="/app/define.js"
    )
    host.run("Promise.resolve().then(f)", url="/elsewhere/call.js")
    assert [r.url for r in host.referrers] == ["/app/define.js"]


def test_a_function_called_from_a_job_keeps_its_scripts_url(host):
    host.run("globalThis.f = () => import('./b.mjs')", url="/app/x.js")
    host.run("Promise.resolve().then(f)", url="/other/y.js")
    assert [r.url for r in host.referrers] == ["/app/x.js"]
    assert host.log() == "b"


def test_a_job_has_the_script_that_queued_it(host):
    host.run("Promise.resolve('import(\"./b.mjs\")').then(eval)", url="/app/q.js")
    assert [r.url for r in host.referrers] == ["/app/q.js"]
    assert host.log() == "b"


def test_a_job_queued_by_a_job_keeps_it(host):
    host.run(
        "Promise.resolve().then(() => 0).then(() => 'import(\"./b.mjs\")').then(eval)",
        url="/app/q.js",
    )
    assert [r.url for r in host.referrers] == ["/app/q.js"]


def test_a_job_the_host_queued_has_the_realm(host):
    promise, resolve, _ = host.realm.create_promise()
    host.realm.global_object.set("p", promise)
    host.realm.evaluate_script("p.then(eval)", url="/app/q.js")
    resolve('import("/app/b.mjs")')
    host.agent.perform_microtask_checkpoint()
    assert [r.url for r in host.referrers] == [None]
    assert host.log() == "b"


def test_json_module_with_attributes(host):
    host.sources["/app/d.json"] = '{"v": 7}'
    assert (
        host.run(
            "import('./d.json', { with: { type: 'json' } })"
            ".then(ns => log.push(ns.default.v))"
        )
        == "7"
    )


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("export default (", "SyntaxError"),
        ("import { nothing } from './b.mjs';", "SyntaxError"),
        ("throw new RangeError('at run')", "RangeError"),
        ("import './missing.mjs';", "TypeError"),
    ],
)
def test_failures_reject_the_promise(host, source, name):
    host.sources["/app/bad.mjs"] = source
    assert (
        host.run(
            "import('./bad.mjs').catch(e => log.push(e.constructor.name))"
        ).split()[-1]
        == name
    )


def test_two_imports_of_a_failing_module_reject_with_one_error(host):
    host.sources["/app/bad.mjs"] = "log.push('run'); throw new Error('x')"
    assert (
        host.run(
            "let first;"
            "import('./bad.mjs').catch(e => { first = e });"
            "import('./bad.mjs').catch(e => log.push(e === first));"
        )
        == "run true"
    )
    assert host.run("import('./bad.mjs').catch(e => log.push(e === first))").endswith(
        "true"
    )


def test_a_module_that_imports_itself_and_is_imported_while_loading():
    host = Host(
        {"/app/s.mjs": "import './t.mjs'; export const v = 1;", "/app/t.mjs": ""},
        deferred=True,
    )
    host.script(
        "import('./s.mjs').then(ns => log.push('a' + ns.v));"
        "import('./s.mjs').then(ns => log.push('b' + ns.v))"
    )
    while host.pending:
        host.pending.pop(0)()
        host.agent.perform_microtask_checkpoint()
    assert host.log() == "a1 b1"


def test_an_exported_then_is_followed(host):
    host.sources["/app/t.mjs"] = "export function then(r) { r('resolved') }"
    assert host.run("import('./t.mjs').then(v => log.push(v))") == "resolved"


@pytest.mark.parametrize("specifier", ["'./b.mjs'", "Symbol()"])
def test_import_in_a_long_loop_is_stopped_by_the_step_budget(specifier):
    agent = js.get_engine().create_agent(limits=js.Limits(steps=5000))
    realm = agent.create_realm()
    with pytest.raises(js.Terminated):
        realm.evaluate_script(f"for (;;) import({specifier}).catch(() => 0)")
