"""Evaluating module graphs."""

from __future__ import annotations

import pytest

from fastenough.js.api.errors import Terminated
from fastenough.js.api.limits import Limits
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.promises import FULFILLED, PENDING, REJECTED


def run(make_loader, sources, **options):
    loader = make_loader(sources, **options)
    module = loader.linked()
    promise = loader.evaluate(module)
    return loader, module, promise


def test_tree_order(make_loader):
    loader, module, promise = run(
        make_loader,
        {
            "main": "import './a'; import './b'; log.push('main')",
            "a": "import './c'; log.push('a')",
            "b": "import './c'; log.push('b')",
            "c": "log.push('c')",
        },
    )
    assert loader.log() == "c a b main"
    assert promise.state == FULFILLED
    assert module.status == "evaluated"


def test_cycle_order_and_root(make_loader):
    loader, module, _ = run(
        make_loader,
        {
            "main": "import './a'; log.push('main')",
            "a": "import './b'; log.push('a')",
            "b": "import './main'; log.push('b')",
        },
    )
    assert loader.log() == "b a main"
    a = module.loaded_modules[module.requested_modules[0]]
    b = a.loaded_modules[a.requested_modules[0]]
    assert a.cycle_root is module
    assert b.cycle_root is module
    assert loader.evaluate(b) is module.top_level_capability.promise
    assert loader.log() == "b a main"


def test_live_bindings_in_a_cycle(make_loader):
    loader, _, _ = run(
        make_loader,
        {
            "main": """
                import {other, seen} from './b';
                export let count = 0;
                export function bump() { count++; }
                log.push(seen, other(), count);
                bump();
                log.push(other(), count);
            """,
            "b": """
                import {count, bump} from './main';
                import * as main from './main';
                let t;
                try { count; } catch (e) { t = e.constructor.name; }
                export const seen = t + ' ' + typeof bump;
                export function other() { return count + main.count; }
            """,
        },
    )
    assert loader.log() == "ReferenceError function 0 0 2 1"


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        ("a = 1", "TypeError"),
        ("a++", "TypeError"),
        ("a += 1", "TypeError"),
        ("[a] = [1]", "TypeError"),
        ("ns.a = 1", "TypeError"),
        ("delete ns.a", "TypeError"),
        ("ns.zz = 1", "TypeError"),
        ("fn = 1", "TypeError"),
    ],
)
def test_imports_cannot_be_assigned(make_loader, statement, error):
    loader, _, _ = run(
        make_loader,
        {
            "main": f"""
                import {{a, fn}} from './lib';
                import * as ns from './lib';
                try {{ {statement}; }} catch (e) {{ log.push(e.constructor.name); }}
                log.push(a);
            """,
            "lib": "export let a = 5; export function fn() {}",
        },
    )
    assert loader.log() == f"{error} 5"


def test_module_code(make_loader):
    loader, _, _ = run(
        make_loader,
        {
            "main": """
                var v = 1;
                log.push(typeof this, typeof globalThis.v, (function () {
                    return typeof this; })());
                log.push(eval('v'), Function('return typeof this')());
            """
        },
    )
    assert loader.log() == "undefined undefined undefined 1 object"


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("export default function () {}", "default"),
        ("export default function f() {}", "f"),
        ("export default class {}", "default"),
        ("export default class C {}", "C"),
        ("export default (function () {})", "default"),
        ("export default (class {})", "default"),
        ("export default (() => 1)", "default"),
        ("export default class { static name = 'own' }", "own"),
    ],
)
def test_default_names(make_loader, source, name):
    loader, _, _ = run(
        make_loader, {"main": "import d from './a'; log.push(d.name)", "a": source}
    )
    assert loader.log() == name


def test_hoisting(make_loader):
    loader, _, _ = run(
        make_loader,
        {
            "main": """
                import d, {v} from './a';
                log.push(d, v);
            """,
            "a": "log.push(f(), typeof w); export default 1 + 1;"
            "export var v = 3; var w; export function f() { return 'f'; }",
        },
    )
    assert loader.log() == "f undefined 2 3"


def test_default_expression_is_not_live(make_loader):
    loader, _, _ = run(
        make_loader,
        {
            "main": "import d, {set} from './a'; set(); log.push(d)",
            "a": "let x = 1; export default x; export function set() { x = 2; }",
        },
    )
    assert loader.log() == "1"


def test_json_module(make_loader):
    loader, _, _ = run(
        make_loader,
        {
            "main": "import v from './d' with {type: 'json'};"
            "import * as ns from './d' with {type: 'json'};"
            "log.push(JSON.stringify(v), ns.default === v,"
            "String(Object.keys(ns)), Object.prototype.toString.call(ns))",
            "d": '{"a": [1, null, "x"]}',
        },
    )
    assert loader.log() == '{"a":[1,null,"x"]} true default [object Module]'


def test_error_rejects_every_importer(make_loader, describe):
    loader = make_loader(
        {
            "main": "import './a'; log.push('main')",
            "other": "import './a'; log.push('other')",
            "a": "import './b'; log.push('a')",
            "b": "log.push('b'); null.x",
        }
    )
    main = loader.linked()
    other = loader.linked("other")
    first = loader.evaluate(main)
    assert first.state == REJECTED
    assert loader.evaluate(main) is first
    second = loader.evaluate(other)
    assert second.state == REJECTED
    assert second.result is first.result
    assert loader.log() == "b"
    assert main.status == other.status == "evaluated"
    frame = main.evaluation_error.frames[0]
    assert (frame.url, frame.line) == ("b", 1)


def test_error_in_a_cycle(make_loader):
    loader = make_loader(
        {
            "main": "import './a'; export let x",
            "a": "import './main'; throw 'boom'",
        }
    )
    main = loader.linked()
    a = main.loaded_modules[main.requested_modules[0]]
    assert loader.evaluate(main).result == "boom"
    assert loader.evaluate(a).result == "boom"


def test_top_level_await_is_wave_2(make_loader):
    loader = make_loader({"main": "import './a'", "a": "await 1"})
    module = loader.linked()
    with pytest.raises(NotImplementedError):
        loader.evaluate(module)
    assert loader.evaluate(module).state == REJECTED


@pytest.mark.parametrize("source", ["await 1", "for await (const x of []) {}"])
def test_has_tla(make_loader, source):
    loader = make_loader({"main": source})
    assert loader.module("main").has_tla


def test_await_in_a_function_is_not_top_level(make_loader):
    loader = make_loader({"main": "export default () => { async () => await 1 }"})
    assert not loader.module("main").has_tla


@pytest.mark.parametrize("stop", ["steps", "interrupt"])
def test_limits_stop_evaluation(make_loader, stop):
    loader = make_loader({"main": "for (;;) {}", "a": "log.push('ran')"})
    module = loader.linked()
    if stop == "steps":
        loader.agent.limits = Limits(steps=10_000)
    else:
        loader.agent.trace = lambda stack: len(stack) > 3 and loader.agent.interrupt()
    with pytest.raises(Terminated):
        loader.evaluate(module)
    loader.agent.trace = None
    loader.agent.limits = Limits()
    assert module.status == "evaluated"
    assert loader.evaluate(module).state == REJECTED


def test_evaluate_before_link(make_loader):
    loader = make_loader({"main": ""})
    with pytest.raises(JSThrow):
        loader.evaluate(loader.module("main"))


def test_evaluating_a_dependency_first(make_loader):
    loader = make_loader(
        {"main": "import './a'; log.push('main')", "a": "log.push('a')"}
    )
    module = loader.linked()
    a = module.loaded_modules[module.requested_modules[0]]
    assert loader.evaluate(a).state == FULFILLED
    assert loader.evaluate(module).state != PENDING
    assert loader.log() == "a main"


@pytest.mark.slow
def test_deep_graph(make_loader):
    sources = {f"m{i}": f"import './m{i + 1}'" for i in range(10_000)}
    sources["m10000"] = "log.push('leaf')"
    sources["main"] = "import './m0'; log.push('main')"
    loader, _, promise = run(make_loader, sources)
    assert promise.state == FULFILLED
    assert loader.log() == "leaf main"
