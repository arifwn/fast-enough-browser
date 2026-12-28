"""Loading and linking module graphs."""

from __future__ import annotations

import pytest

from fastenough.js.api.errors import Terminated
from fastenough.js.api.limits import Limits
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.modules import link, resolve_export


def names(namespace):
    return list(namespace.exports)


def test_import_forms_link(make_loader):
    loader = make_loader(
        {
            "main": """
                import d, {a, b as c, "s p" as e} from "./lib";
                import * as ns from "./lib";
                export {a, c, ns};
                export * as again from "./lib";
                export {default as x} from "./lib";
            """,
            "lib": "export default 1; export let a; const b = 2; export {b, a as 's p'}",
        }
    )
    module = loader.linked()
    assert module.status == "linked"
    assert names(loader.namespace(module)) == ["a", "again", "c", "ns", "x"]


def test_cycle(make_loader):
    loader = make_loader(
        {
            "main": "import {b} from './other'; export function a() {}",
            "other": "import {a} from './main'; export const b = 1; a();",
        }
    )
    module = loader.linked()
    other = module.loaded_modules[module.requested_modules[0]]
    assert (module.status, other.status) == ("linked", "linked")
    # The function of the other module is instantiated at link time.
    assert module.environment.bindings["a"].value is not None
    assert (
        other.environment.bindings["a"].value is module.environment.bindings["a"].value
    )
    assert other.environment.bindings["b"].value is None


@pytest.mark.parametrize(
    ("main", "sources", "message"),
    [
        (
            "import {zz} from './a'",
            {"a": "export let a"},
            "The requested module './a' does not provide an export named 'zz'",
        ),
        (
            "export {zz} from './a'",
            {"a": "export let a"},
            "The requested module './a' does not provide an export named 'zz'",
        ),
        (
            "import x from './a'",
            {"a": "export let a"},
            "The requested module './a' does not provide an export named 'default'",
        ),
        (
            "import {default as x} from './b'",
            {"b": "export * from './a'", "a": "export default 1"},
            "The requested module './b' does not provide an export named 'default'",
        ),
        (
            "import {a} from './b'",
            {
                "b": "export * from './a'; export * from './c'",
                "a": "export let a",
                "c": "export let a",
            },
            "The requested module './b' contains conflicting star exports for name 'a'",
        ),
        (
            "import {zz} from './b'",
            {
                "b": "export * from './c'; export * from './d'",
                "c": "export * from './a'",
                "d": "export * from './a'",
                "a": "export let a",
            },
            "The requested module './b' does not provide an export named 'zz'",
        ),
        (
            "import {zz} from './e'",
            {"e": "export * from './f'", "f": "export * from './e'"},
            "The requested module './e' does not provide an export named 'zz'",
        ),
        (
            "export {x} from './main'",
            {},
            "Detected cycle while resolving name 'x' in './main'",
        ),
    ],
)
def test_link_errors(make_loader, describe, main, sources, message):
    loader = make_loader({"main": main, **sources})
    module, results = loader.load_all()
    assert results == [None]
    with pytest.raises(JSThrow) as caught:
        loader.run(link, module)
    assert describe(caught.value) == f"SyntaxError: {message}"
    assert caught.value.frames[0].url == "main"
    assert module.status == "unlinked"
    assert module.environment is None


def test_same_binding_through_two_paths_is_not_ambiguous(make_loader):
    loader = make_loader(
        {
            "main": "import {a} from './b'",
            "b": "export * from './c'; export * from './d'",
            "c": "export * from './a'",
            "d": "import {a} from './a'; export {a}",
            "a": "export let a",
        }
    )
    assert loader.linked().status == "linked"


def test_ambiguous_names_are_left_out_of_a_namespace(make_loader):
    loader = make_loader(
        {
            "main": "export * from './a'; export * from './b'; export let c",
            "a": "export let x, c, y; export default 1",
            "b": "export let x",
        }
    )
    assert names(loader.namespace(loader.linked())) == ["c", "y"]


def test_star_export_cycle(make_loader):
    loader = make_loader(
        {
            "main": "export * from './a'; export let m",
            "a": "export * from './main'; export let a",
        }
    )
    module = loader.linked()
    assert names(loader.namespace(module)) == ["a", "m"]
    assert resolve_export(module, "nothing") is None


@pytest.mark.parametrize("deferred", [False, True])
def test_load_order_and_host_defined(make_loader, deferred):
    loader = make_loader(
        {
            "main": "import './a'; import './b'",
            "a": "import './c'",
            "b": "",
            "c": "",
        },
        deferred=deferred,
    )
    module, results = loader.load_all(host_defined="hint")
    if deferred:
        assert results == []
        assert module.status == "new"
        loader.flush()
    assert results == [None]
    loaded = [name for _, name, hint in loader.calls]
    assert loaded == (["a", "b", "c"] if deferred else ["a", "c", "b"])
    assert {hint for *_, hint in loader.calls} == {"hint"}
    loader.run(link, module)
    assert module.status == "linked"


def test_loads_finished_out_of_order(make_loader):
    loader = make_loader(
        {"main": "import './a'; import './b'", "a": "import './c'", "b": "", "c": ""},
        deferred=True,
    )
    _module, results = loader.load_all()
    loader.flush(lambda pending: pending.pop())
    assert results == [None]


@pytest.mark.parametrize("deferred", [False, True])
def test_load_failure(make_loader, deferred):
    loader = make_loader(
        {"main": "import './missing'; import './a'", "a": ""}, deferred=deferred
    )
    module, results = loader.load_all()
    loader.flush()
    assert len(results) == 1
    assert results[0].value == "no module missing"
    assert module.status == "new"


def test_module_requests_are_loaded_once(make_loader):
    loader = make_loader(
        {
            "main": "import './a'; import {} from './a'; export * from './a';"
            "import './b'",
            "a": "",
            "b": "import './a'",
        }
    )
    loader.linked()
    assert [name for _, name, _ in loader.calls] == ["a", "b", "a"]


def test_unsupported_attribute(make_loader, describe):
    loader = make_loader({"main": "import './a' with {kind: 'x'}", "a": ""})
    _module, results = loader.load_all()
    assert describe(results[0]) == (
        "SyntaxError: Import attribute with key 'kind' is not supported"
    )


def test_no_attributes_supported_by_default(make_loader, describe):
    loader = make_loader(
        {"main": "import './a' with {type: 'json'}", "a": "1"}, attributes=()
    )
    _, results = loader.load_all()
    assert describe(results[0]).startswith("SyntaxError: Import attribute")


def test_json_module(make_loader):
    loader = make_loader(
        {
            "main": "import v from './d' with {type: 'json'}; export {v}",
            "d": '{"a": [1]}',
        }
    )
    module = loader.linked()
    data = module.loaded_modules[module.requested_modules[0]]
    assert data.status == "linked"
    assert names(loader.namespace(data)) == ["default"]


def test_json_module_has_only_a_default(make_loader, describe):
    loader = make_loader(
        {"main": "import {a} from './d' with {type: 'json'}", "d": '{"a": 1}'}
    )
    module, _ = loader.load_all()
    with pytest.raises(JSThrow) as caught:
        loader.run(link, module)
    assert "does not provide an export named 'a'" in describe(caught.value)


def test_bad_json(make_loader, describe):
    loader = make_loader({"main": "import './d' with {type: 'json'}", "d": "{,}"})
    _, results = loader.load_all()
    assert describe(results[0]).startswith("SyntaxError: Unexpected token")


@pytest.mark.slow
def test_long_chain(make_loader):
    sources = {
        f"m{i}": f"import {{x}} from './m{i + 1}'; export {{x}}" for i in range(10_000)
    }
    sources["m10000"] = "export let x"
    loader = make_loader(sources)
    module = loader.linked("m0")
    assert module.status == "linked"


@pytest.mark.slow
def test_long_star_chain(make_loader):
    sources = {f"m{i}": f"export * from './m{i + 1}'" for i in range(3_000)}
    sources["m3000"] = "export let x"
    sources["main"] = "import {x} from './m0'"
    loader = make_loader(sources)
    assert names(loader.namespace(loader.linked().loaded_modules.popitem()[1])) == ["x"]


@pytest.mark.slow
def test_big_cycle(make_loader):
    sources = {
        f"m{i}": f"import {{x}} from './m{(i + 1) % 1000}'; export {{x}}; export let y{i}"
        for i in range(999)
    }
    sources["m999"] = "import './m0'; export let x"
    loader = make_loader(sources)
    module = loader.linked("m0")
    assert module.status == "linked"


def test_linking_is_stopped_by_the_step_budget(make_loader):
    sources = {f"m{i}": f"import './m{i + 1}'" for i in range(100)}
    sources["m100"] = ""
    loader = make_loader(sources)
    module, _ = loader.load_all("m0")
    loader.agent.limits = Limits(steps=50)
    with pytest.raises(Terminated):
        loader.run(link, module)
    assert module.status == "unlinked"
    loader.agent.limits = Limits()
    loader.run(link, module)
    assert module.status == "linked"


def test_link_before_loading(make_loader, describe):
    loader = make_loader({"main": ""})
    with pytest.raises(JSThrow):
        loader.run(link, loader.module("main"))


def test_unsupported_function_at_link_leaves_modules_unlinked(make_loader):
    # Async functions are wave 2's: until then instantiating one fails.
    loader = make_loader({"main": "import './a'", "a": "export async function f() {}"})
    module, _ = loader.load_all()
    with pytest.raises(NotImplementedError):
        loader.run(link, module)
    assert module.status == "unlinked"
