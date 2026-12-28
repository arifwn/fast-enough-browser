"""``util.format`` against Node 26.15.0 (``data/inspect.mjs``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

TABLE = json.loads(
    (Path(__file__).parent / "data" / "inspect.json").read_text(encoding="utf-8")
)["inspect"]


@pytest.mark.parametrize("name", [n for n in TABLE if n.startswith("format")])
def test_matches_node(shared_node, name):
    runtime = shared_node.runtime
    function = runtime.compile_function(
        TABLE[name]["code"], url="case.js", parameters=["util"]
    )
    util = runtime.require_builtin("util")
    assert runtime.realm.call(function, None, util) == TABLE[name]["node"]
