"""``util.inspect`` against Node 26.15.0 (``data/inspect.mjs``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

TABLE = json.loads(
    (Path(__file__).parent / "data" / "inspect.json").read_text(encoding="utf-8")
)["inspect"]


def call(node, code):
    function = node.runtime.compile_function(code, url="case.js", parameters=["util"])
    util = node.runtime.require_builtin("util")
    return node.runtime.realm.call(function, None, util)


@pytest.mark.parametrize("name", [n for n in TABLE if not n.startswith("format")])
def test_matches_node(shared_node, name):
    assert call(shared_node, TABLE[name]["code"]) == TABLE[name]["node"]


@pytest.mark.parametrize(
    ("expression", "printed"),
    [
        # A proxy cannot be told from its target.
        ("new Proxy({a: 1}, {})", "{ a: 1 }"),
        # A map or set iterator's entries cannot be seen without using them.
        ("new Set([1, 2]).values()", "[Set Iterator] {  }"),
        # A regular expression is one colour.
        ("/a/, {colors: true}", "\x1b[31m/a/\x1b[39m"),
    ],
)
def test_differences_from_node(shared_node, expression, printed):
    assert call(shared_node, f"return util.inspect({expression})") == printed


def test_a_getter_that_throws(shared_node):
    code = (
        "const e = new Error('gx'); e.stack = 'Error: gx';\n"
        "return util.inspect({ get x() { throw e } }, { getters: true })"
    )
    assert call(shared_node, code) == (
        "{ x: [Getter: <Inspection threw ([Error: gx])>] }"
    )


@pytest.mark.slow
@pytest.mark.parametrize("wrap", ["[d]", "{ o: d }"])
def test_a_very_deep_value_is_cut_short(shared_node, wrap):
    code = (
        f"let d = []; for (let i = 0; i < 10000; i++) d = {wrap};\n"
        "const text = util.inspect(d, { depth: Infinity });\n"
        "return text.includes('Inspection interrupted prematurely') + ' ' + "
        "(text.length > 100000)"
    )
    assert call(shared_node, code) == "true true"


def test_a_long_list_of_siblings_does_not_recurse(shared_node):
    code = "return util.inspect(new Array(100000).fill(0)).split('\\n').length"
    assert call(shared_node, code) < 20
