"""``Module.is_graph_async``: top-level ``await`` in a linked graph."""

from __future__ import annotations

import pytest

from fastenough import js


class Graph:
    """Modules by name, ``sources`` given as text; ``./x`` imports ``x``."""

    def __init__(self, sources, *, others=None):
        hooks = js.HostHooks(
            load_imported_module=self.load,
            get_supported_import_attributes=lambda: ("type",),
        )
        self.agent = js.get_engine().create_agent(hooks=hooks)
        self.realm = self.agent.create_realm()
        self.sources = sources
        self.modules = dict(others(self.realm) if others else {})

    def module(self, name):
        found = self.modules.get(name)
        if found is None:
            found = self.modules[name] = self.realm.compile_module(
                self.sources[name], url=name
            )
        return found

    def load(self, referrer, specifier, attributes, host_value, finish):
        return self.module(specifier.removeprefix("./"))

    def linked(self, name):
        module = self.module(name)
        module.load()
        module.link()
        return module


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("", False),
        ("export const a = 1;", False),
        ("await 1;", True),
        ("export const a = await 1;", True),
        ("export default await 1;", True),
        ("for await (const x of []) {}", True),
        ("if (0) { await 1; }", True),
        ("async function f() { await 1; }", False),
        ("async function f() { for await (const x of []) {} }", False),
        ("const f = async () => await 1;", False),
        ("class A { async m() { await 1; } }", False),
        ("async function* g() { await 1; }", False),
    ],
)
def test_a_lone_module(source, expected):
    assert Graph({"a": source}).linked("a").is_graph_async() is expected


def test_await_three_imports_deep():
    graph = Graph(
        {
            "a": "import './b';",
            "b": "export * from './c';",
            "c": "export { d } from './d';",
            "d": "export const d = await 1;",
        }
    )
    assert graph.linked("a").is_graph_async()
    assert graph.module("d").is_graph_async()


def test_only_what_a_module_imports_counts():
    graph = Graph(
        {
            "a": "import './b'; import './c';",
            "b": "",
            "c": "await 1;",
            "d": "import('./c');",
        }
    )
    assert graph.linked("a").is_graph_async()
    assert not graph.module("b").is_graph_async()
    assert not graph.linked("d").is_graph_async()  # ``import()`` is no edge


@pytest.mark.parametrize("entry", ["a", "b", "c"])
def test_a_cycle_with_await_in_one_member(entry):
    graph = Graph(
        {"a": "import './b';", "b": "import './c';", "c": "import './a'; await 1;"}
    )
    assert graph.linked(entry).is_graph_async()


def test_a_cycle_without_await():
    graph = Graph({"a": "import './b';", "b": "import './a'; import './b';"})
    assert not graph.linked("a").is_graph_async()


@pytest.mark.parametrize(("last", "expected"), [("", False), ("await 1;", True)])
@pytest.mark.slow
def test_a_deep_chain(last, expected):
    length = 10_000
    sources = {str(i): f"import './{i + 1}';" for i in range(length)}
    sources[str(length)] = last
    assert Graph(sources).linked("0").is_graph_async() is expected


def test_synthetic_and_json_modules():
    def others(realm):
        return {
            "s": realm.create_synthetic_module(["x"], url="s"),
            "j": realm.create_json_module("1", url="j"),
        }

    graph = Graph(
        {"a": "import './s'; import j from './j' with { type: 'json' };"},
        others=others,
    )
    assert not graph.linked("a").is_graph_async()
    assert not graph.module("s").is_graph_async()
    assert not graph.module("j").is_graph_async()


def test_before_linking():
    graph = Graph({"a": "await 1;"})
    module = graph.module("a")
    for _ in ("new", "unlinked"):
        with pytest.raises(ValueError, match="not linked"):
            module.is_graph_async()
        module.load()
    module.link()
    assert module.is_graph_async()


def test_it_changes_nothing_and_answers_while_and_after_evaluating():
    graph = Graph({"a": "import './b';", "b": "await 1;"})
    module = graph.linked("a")
    assert module.is_graph_async()
    assert [module.status, graph.module("b").status] == ["linked", "linked"]
    module.evaluate()
    assert module.status == "evaluating-async"
    assert module.is_graph_async()
    graph.agent.perform_microtask_checkpoint()
    assert module.status == "evaluated"
    assert module.is_graph_async()
