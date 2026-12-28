"""Modules through ``js.api``: compile, load, link, evaluate, synthetic and
JSON modules, and the host hooks.
"""

from __future__ import annotations

import os.path

import pytest

from fastenough import js
from fastenough.js.api import errors


class Loader:
    """Resolves ``./x`` against the referrer's URL, a path, and ``node:`` names
    to synthetic modules; ``deferred`` keeps the finishing callables.
    """

    def __init__(self, directory=None, *, deferred=False, **hooks):
        self.directory = directory
        self.modules = {}
        self.pending = []
        self.requests = []
        self.deferred = deferred
        hooks.setdefault("load_imported_module", self.load)
        hooks.setdefault("get_supported_import_attributes", lambda: ["type"])
        self.agent = js.get_engine().create_agent(hooks=js.HostHooks(**hooks))
        self.realm = self.agent.create_realm()
        self.realm.global_object.set("log", self.evaluate("[]"))

    def evaluate(self, source):
        return self.realm.evaluate_script(source)

    def log(self):
        return self.evaluate("log.join(' ')")

    def file(self, path):
        with open(path, encoding="utf-8") as stream:
            return stream.read()

    def load(self, referrer, specifier, attributes, host_value, finish):
        self.requests.append((specifier, attributes, host_value))

        def resolve():
            if specifier.startswith("node:"):
                return self.modules[specifier]
            path = os.path.normpath(
                os.path.join(os.path.dirname(referrer.url), specifier)
            )
            if path not in self.modules:
                try:
                    source = self.file(path)
                except OSError:
                    raise js.TypeError(f"Cannot find module {specifier}") from None
                make = (
                    self.realm.create_json_module
                    if attributes.get("type") == "json"
                    else self.realm.compile_module
                )
                self.modules[path] = make(source, url=path)
            return self.modules[path]

        if not self.deferred:
            return resolve()

        def later():
            try:
                finish(resolve())
            except js.ThrowError as error:
                finish(error)

        self.pending.append(later)
        return None

    def main(self, source):
        url = os.path.join(str(self.directory), "main.mjs")
        module = self.realm.compile_module(source, url=url)
        self.modules[url] = module
        return module

    def run(self, source):
        module = self.main(source)
        module.load()
        assert module.load_error is None
        module.link()
        module.evaluate()
        assert module.error is None, module.error
        return module


def write(directory, **files):
    for name, text in files.items():
        (directory / name.replace("_", ".")).write_text(text, encoding="utf-8")


def test_files_from_a_directory(tmp_path):
    write(
        tmp_path,
        a_mjs="import b from './b.json' with {type: 'json'};"
        "export const a = b.x + 1; export default 'A'",
        b_json='{"x": 1}',
    )
    loader = Loader(tmp_path)
    module = loader.run("import d, {a} from './a.mjs'; log.push(d, a)")
    assert loader.log() == "A 2"
    assert module.status == "evaluated"
    assert [r.specifier for r in module.requests] == ["./a.mjs"]
    assert loader.requests[1] == ("./b.json", {"type": "json"}, None)


@pytest.mark.parametrize("deferred", [False, True])
def test_load_gives_the_host_value(tmp_path, deferred):
    write(tmp_path, a_mjs="import './b.mjs'", b_mjs="")
    loader = Loader(tmp_path, deferred=deferred)
    module = loader.main("import './a.mjs'")
    promise = module.load("fetch-options")
    if deferred:
        assert module.status == "new"
        while loader.pending:
            loader.pending.pop()()
    assert module.status == "unlinked"
    assert isinstance(promise, js.Object)
    assert {value for *_, value in loader.requests} == {"fetch-options"}
    module.link()
    assert module.status == "linked"


@pytest.mark.parametrize("deferred", [False, True])
def test_a_missing_file_fails_the_load(tmp_path, deferred):
    loader = Loader(tmp_path, deferred=deferred)
    module = loader.main("import './no.mjs'")
    module.load()
    while loader.pending:
        loader.pending.pop()()
    assert "Cannot find module ./no.mjs" in module.load_error.message
    assert module.load_error.name == "TypeError"
    assert module.status == "new"


def test_parse_errors(tmp_path):
    write(tmp_path, a_mjs="export x")
    loader = Loader(tmp_path)
    with pytest.raises(js.ThrownError) as caught:
        loader.realm.compile_module("return", url="bad.mjs")
    assert caught.value.name == "SyntaxError"
    assert caught.value.frames[0].url == "bad.mjs"
    module = loader.main("import './a.mjs'")
    module.load()
    assert module.load_error.name == "SyntaxError"


def test_without_a_load_hook():
    agent = js.get_engine().create_agent()
    module = agent.create_realm().compile_module("import 'a'")
    module.load()
    assert module.load_error.name == "TypeError"
    assert "no module loader" in module.load_error.message


def test_link_and_evaluation_errors(tmp_path):
    write(tmp_path, a_mjs="export let a; throw new RangeError('boom')")
    loader = Loader(tmp_path)
    missing = loader.main("import {zz} from './a.mjs'")
    missing.load()
    with pytest.raises(js.ThrownError) as caught:
        missing.link()
    assert caught.value.name == "SyntaxError"
    module = loader.main("import './a.mjs'")
    module.load()
    module.link()
    module.evaluate()
    assert module.status == "evaluated"
    assert (module.error.name, module.error.message) == ("RangeError", "boom")
    assert module.error.frames[0].url.endswith("a.mjs")


def test_the_evaluate_promise_is_the_same_each_time(tmp_path):
    loader = Loader(tmp_path)
    module = loader.run("log.push(1)")
    assert module.evaluate() == module.evaluate()
    assert loader.log() == "1"


def test_namespace(tmp_path):
    write(tmp_path, a_mjs="export let n = 1; export function inc() { n++ }")
    loader = Loader(tmp_path)
    module = loader.main("export * from './a.mjs'")
    module.load()
    with pytest.raises(ValueError, match="not linked"):
        _ = module.namespace
    module.link()
    with pytest.raises(js.ThrownError, match="before initialization"):
        module.namespace.get("n")
    module.evaluate()
    namespace = module.namespace
    assert namespace.keys() == ["inc", "n"]
    namespace.get("inc").call()
    assert namespace.get("n") == 2.0


def test_synthetic_builtin(tmp_path):
    loader = Loader(tmp_path)
    realm = loader.realm
    calls = []

    def evaluate(module):
        calls.append(module)
        module.set_export("default", "fs")
        module.set_export("join", realm.host_function(lambda *a: "/".join(a), "join"))

    loader.modules["node:path"] = builtin = realm.create_synthetic_module(
        ["default", "join"], evaluate, url="node:path"
    )
    write(tmp_path, a_mjs="import {join} from 'node:path'; export const x = 1")
    module = loader.run(
        "import p, {join} from 'node:path'; import './a.mjs';"
        "import * as ns from 'node:path'; log.push(p, join('a', 'b'), ns.join === join)"
    )
    assert loader.log() == "fs a/b true"
    assert calls == [builtin]
    builtin.set_export("default", "changed")
    assert module.status == "evaluated"
    assert builtin.namespace.get("default") == "changed"
    assert builtin.requests == ()
    with pytest.raises(KeyError):
        builtin.set_export("nothing", 1)
    with pytest.raises(TypeError, match="synthetic"):
        module.set_export("x", 1)


def test_synthetic_exports_can_be_set_before_evaluation(tmp_path):
    loader = Loader(tmp_path)
    builtin = loader.realm.create_synthetic_module(["a"])
    builtin.set_export("a", 5)
    loader.modules["node:x"] = builtin
    loader.run("import {a} from 'node:x'; log.push(a)")
    assert loader.log() == "5"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (js.RangeError("no"), "RangeError: no"),
        (ValueError("secret"), "Error: Host function failed"),
    ],
)
def test_synthetic_evaluation_errors(tmp_path, error, expected):
    loader = Loader(tmp_path)
    reported = []
    loader.agent.set_error_reporter(reported.append)

    def evaluate(module):
        raise error

    loader.modules["node:x"] = loader.realm.create_synthetic_module([], evaluate)
    module = loader.main("import 'node:x'")
    module.load()
    module.link()
    module.evaluate()
    assert f"{module.error.name}: {module.error.message}" == expected
    assert bool(reported) is isinstance(error, ValueError)


def test_bad_json():
    realm = js.get_engine().create_agent().create_realm()
    with pytest.raises(js.ThrownError) as caught:
        realm.create_json_module("{", url="a.json")
    assert caught.value.name == "SyntaxError"


def test_synthetic_names_are_a_list():
    realm = js.get_engine().create_agent().create_realm()
    with pytest.raises(TypeError):
        realm.create_synthetic_module("abc")


def test_import_meta(tmp_path):
    def properties(module):
        return {"url": "file://" + module.url, "dirname": os.path.dirname(module.url)}

    def finalize(meta, module):
        meta.set("filename", module.url)

    loader = Loader(
        tmp_path,
        get_import_meta_properties=properties,
        finalize_import_meta=finalize,
    )
    loader.run(
        "log.push(import.meta.url.endsWith('/main.mjs'), import.meta.filename"
        ".endsWith('main.mjs'), import.meta === import.meta,"
        "Object.getPrototypeOf(import.meta), Object.keys(import.meta),"
        "(function () { return import.meta.dirname.length > 0 })())"
    )
    assert loader.log() == "true true true  url,dirname,filename true"


def test_import_meta_without_hooks(tmp_path):
    loader = Loader(tmp_path)
    loader.run("log.push(typeof import.meta, Object.keys(import.meta).length)")
    assert loader.log() == "object 0"


def test_attributes_are_not_supported_by_default():
    agent = js.get_engine().create_agent()
    module = agent.create_realm().compile_module("import 'a' with {type: 'json'}")
    module.load()
    assert module.load_error.name == "SyntaxError"


def test_the_same_module_for_two_requests(tmp_path):
    write(tmp_path, a_mjs="log.push('a'); export let x = 1", b_mjs="import './a.mjs'")
    loader = Loader(tmp_path)
    loader.run("import './a.mjs'; import './b.mjs'")
    assert loader.log() == "a"


def test_finish_only_counts_once(tmp_path):
    kept = []

    def load(referrer, specifier, attributes, host_value, finish):
        kept.append(finish)

    loader = Loader(tmp_path, load_imported_module=load)
    module = loader.main("import 'a'")
    module.load()
    other = loader.realm.compile_module("")
    kept[0](other)
    kept[0](errors.TypeError("late"))
    assert module.load_error is None
    loader.main("import 'b'").load()
    with pytest.raises(TypeError, match="a module or an exception"):
        kept[1]("not a module")
    module.link()


def test_limits_stop_evaluation():
    agent = js.get_engine().create_agent(limits=js.Limits(steps=1000))
    module = agent.create_realm().compile_module("for (;;) {}")
    module.load()
    module.link()
    with pytest.raises(js.Terminated):
        module.evaluate()
    assert module.status == "evaluated"


def require_from_synthetic(tmp_path, other):
    """``main`` imports a built-in whose evaluation loads, links and evaluates
    ``other.mjs``, as ``require()`` of an ES module does.
    """
    write(tmp_path, other_mjs=other)
    loader = Loader(tmp_path)
    seen = []

    def evaluate(module):
        required = loader.realm.compile_module(
            loader.file(str(tmp_path / "other.mjs")), url=str(tmp_path / "other.mjs")
        )
        required.load()
        required.link()
        required.evaluate()
        seen.append(required)

    loader.modules["node:require"] = loader.realm.create_synthetic_module([], evaluate)
    module = loader.main("import 'node:require'; log.push('main')")
    loader.modules[str(tmp_path / "other.mjs")] = None
    module.load()
    module.link()
    module.evaluate()
    return loader, module, seen[0]


def test_evaluating_a_module_from_a_synthetic_one(tmp_path):
    loader, module, required = require_from_synthetic(tmp_path, "log.push('other')")
    assert (module.error, required.error) == (None, None)
    assert loader.log() == "other main"


def test_requiring_a_module_that_is_being_evaluated(tmp_path):
    write(tmp_path, a_mjs="import './other.mjs'")
    loader = Loader(tmp_path)
    seen = []

    def evaluate(module):
        required = loader.realm.compile_module(
            "import './main.mjs'; log.push('other')",
            url=str(tmp_path / "other.mjs"),
        )
        required.load()
        required.link()
        required.evaluate()
        seen.append(required)

    loader.modules["node:require"] = loader.realm.create_synthetic_module([], evaluate)
    module = loader.main("import 'node:require'; log.push('main')")
    module.load()
    module.link()
    module.evaluate()
    (required,) = seen
    assert (required.status, module.status) == ("evaluated", "evaluated")
    assert "is being evaluated" in required.error.message
    assert module.error is None
    assert loader.log() == "main"


def test_errors_of_an_imported_file_keep_their_frames(tmp_path):
    write(tmp_path, a_mjs="1;\nexport x")
    loader = Loader(tmp_path)
    module = loader.main("import './a.mjs'")
    module.load()
    (frame,) = module.load_error.frames
    assert frame.url.endswith("a.mjs")
    assert frame.line == 2


def test_errors_of_a_synthetic_module_keep_their_frames():
    agent = js.get_engine().create_agent()
    realm = agent.create_realm()

    def evaluate(module):
        realm.evaluate_script("1;\nnull.x", url="cjs.js")

    builtin = realm.create_synthetic_module([], evaluate)
    builtin.load()
    builtin.link()
    builtin.evaluate()
    assert [(f.url, f.line) for f in builtin.error.frames] == [("cjs.js", 2)]


def test_evaluation_reports_progress():
    agent = js.get_engine().create_agent()
    module = agent.create_realm().compile_module(
        "for (let i = 0; i < 5000; i++) {}", url="slow.mjs"
    )
    module.load()
    module.link()
    events = []
    module.evaluate(progress=events.append)
    assert {(e.work, e.resource) for e in events} == {("script", "slow.mjs")}
