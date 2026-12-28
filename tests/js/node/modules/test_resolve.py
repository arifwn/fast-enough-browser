"""``js.node.resolve`` against Node's ``require.resolve`` (the expected
results are Node 26.15.0's, from ``tests/data/js-node/modules/``).
"""

import json
import os
import re
from pathlib import Path

import pytest

import fastenough.js.api as js
from fastenough.js.node import Runtime
from fastenough.js.node.resolve import (
    BUILTIN_MODULES,
    PREFIX_ONLY_MODULES,
    Resolution,
    ResolveError,
    Resolver,
)

DATA = Path(__file__).parents[3] / "data" / "js-node" / "modules"
CASES = json.loads((DATA / "resolve_cases.json").read_text(encoding="utf-8"))
EXPECTED = json.loads((DATA / "resolve_expected.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", sorted(CASES))
def test_resolves_as_node(case, make_tree):
    root = make_tree(CASES[case]["tree"])
    resolver = Resolver()
    wrong = []
    for expected in EXPECTED[case]:
        start = os.path.join(root, expected["from"])
        try:
            found = resolver.resolve_require(
                expected["request"],
                os.path.dirname(start),
                parent_filename=start,
            )
            got = {"result": found.path.replace(root, "<root>")}
        except ResolveError as error:
            got = {
                "code": error.code,
                "name": error.kind,
                "message": error.message.replace(root, "<root>"),
                "stack": error.require_stack,
                **{k: v.replace(root, "<root>") for k, v in error.props.items()},
            }
        want = {k: v for k, v in expected.items() if k not in ("from", "request")}
        if got != want:
            wrong.append((expected["from"], expected["request"], got, want))
    assert not wrong


@pytest.mark.parametrize(
    ("name", "tree", "expected"),
    [
        ("a.js", {}, "commonjs"),
        ("a.cjs", {}, "commonjs"),
        ("a.mjs", {}, "module"),
        ("a.json", {}, "json"),
        ("a.node", {}, "addon"),
        ("a.js", {"package.json": '{"type":"module"}'}, "module"),
        ("a.cjs", {"package.json": '{"type":"module"}'}, "commonjs"),
        ("d/a.js", {"package.json": '{"type":"module"}'}, "module"),
        (
            "d/a.js",
            {"package.json": '{"type":"module"}', "d/package.json": "{}"},
            "commonjs",
        ),
        ("node_modules/a.js", {"package.json": '{"type":"module"}'}, "commonjs"),
    ],
)
def test_format(make_tree, name, tree, expected):
    root = make_tree({name: "", **tree})
    found = Resolver().resolve_require(f"./{name}", root)
    assert found.format == expected


def test_a_builtin_named_by_imports(make_tree):
    # Node fails here with ERR_INVALID_URL_SCHEME; we load the built-in.
    root = make_tree({"package.json": '{"imports":{"#fs":"fs"}}'})
    assert Resolver().resolve_require("#fs", root) == Resolution("builtin", "fs")


def test_require_resolve_paths(make_tree):
    root = make_tree(
        {"other/node_modules/a/index.js": "", "other/b.js": "", "c.js": ""}
    )
    resolver = Resolver()
    paths = [os.path.join(root, "other")]
    assert resolver.resolve_require("a", root, paths=paths).path.endswith("index.js")
    assert resolver.resolve_require("./b", root, paths=paths).path.endswith("b.js")
    with pytest.raises(ResolveError):
        resolver.resolve_require("./c", root, paths=paths)


def test_package_json_is_read_once(make_tree):
    root = make_tree({"a/package.json": '{"main":"x.js"}', "a/x.js": ""})
    resolver = Resolver()
    first = resolver.resolve_require("./a", root)
    (Path(root) / "a" / "package.json").write_text("{}")
    assert resolver.resolve_require("./a", root) == first


def test_deeply_nested_exports(make_tree):
    depth = 400
    target = "[" * depth + '"./x.js"' + "]" * depth
    root = make_tree(
        {
            "node_modules/d/package.json": f'{{"exports":{target}}}',
            "node_modules/d/x.js": "",
        }
    )
    assert Resolver().resolve_require("d", root).path.endswith("x.js")


def test_odd_requests_do_not_crash(make_tree):
    root = make_tree({"a.js": ""})
    resolver = Resolver()
    for request in ["a\0b", "./a\0b", "x" * 5000, "./" + "x/" * 2000]:
        with pytest.raises(ResolveError, match=re.escape("Cannot find module")):
            resolver.resolve_require(request, root)


def test_builtin_lists_match_the_bootstrap():
    runtime = Runtime()
    internal = runtime.realm.evaluate_script("(a) => JSON.stringify(a)")
    for name, ours in (
        ("builtinModules", BUILTIN_MODULES),
        ("prefixOnly", PREFIX_ONLY_MODULES),
    ):
        text = runtime.realm.call(internal, None, runtime._internal.get(name))
        assert set(json.loads(text)) == ours
    assert isinstance(runtime._internal, js.Object)
