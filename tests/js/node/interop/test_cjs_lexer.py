"""``scan`` finds the names Node finds (``tests/data/js-node/interop``)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from fastenough.js.node.cjs_lexer import CjsExports, scan

DATA = Path(__file__).parents[3] / "data" / "js-node" / "interop"
TABLE = json.loads((DATA / "lexer_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "case",
    [pytest.param(case, id=case["name"]) for case in TABLE["cases"] + TABLE["quirks"]],
)
def test_names_are_nodes(case):
    found = scan(case["source"])
    # ``default`` and ``module.exports`` are keys Node adds to every namespace.
    names = set(found.names)
    if case in TABLE["cases"]:
        names -= {"default", "module.exports"}
    assert names == set(case["names"])
    assert set(found.reexports) == set(case["reexports"])


def test_names_come_once_in_source_order():
    found = scan("exports.b = 1; exports.a = 2; exports.b = 3;")
    assert found == CjsExports(("b", "a"), ())


@pytest.mark.parametrize(
    "source",
    ["", "#!", "#!x", "/", "exports.", "exports[", "module.exports = {", "`${", "'"],
)
def test_truncated_source_never_fails(source):
    assert scan(source) == CjsExports()


def test_the_source_node_crashes_on():
    # Node 26.15.0 segfaults importing a file with this in it.
    assert scan("exports.a = require('b') / 2;").names == ("a",)


@pytest.mark.slow
@pytest.mark.parametrize(
    "source",
    [
        "exports.a=1;" * 400_000,
        "a/b;" * 1_250_000,
        "require" * 700_000,
        "a" * 5_000_000 + '=require("x")',
        " " * 5_000_000 + 'require("x")',
        "module.exports={" + "/*" * 2_500_000,
        "/[" * 2_000_000,
    ],
    ids=["assign", "slashes", "words", "identifier", "spaces", "comment", "regexp"],
)
def test_five_megabytes(source):
    started = time.perf_counter()
    scan(source)
    # Far under a second on real code; a quadratic scan would take hours.
    assert time.perf_counter() - started < 10
