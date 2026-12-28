"""``console`` against Node 26.15.0 (``data/inspect.mjs``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

TABLE = json.loads(
    (Path(__file__).parent / "data" / "inspect.json").read_text(encoding="utf-8")
)["console"]


@pytest.mark.parametrize("name", TABLE)
def test_matches_node(node, name):
    runtime = node()
    runtime.run(TABLE[name]["code"])
    assert runtime.out.getvalue() == TABLE[name]["stdout"]
    assert runtime.err.getvalue() == TABLE[name]["stderr"]


def test_a_console_of_ones_own_streams(node):
    runtime = node()
    runtime.run(
        "const { Console } = require('console');\n"
        "const out = [];\n"
        "const c = new Console({ write: (s) => out.push('O ' + s) },\n"
        "                      { write: (s) => out.push('E ' + s) });\n"
        "c.log('a', 1); c.error('e'); c.group(); c.warn({ a: 1 });\n"
        "console.log(JSON.stringify(out));"
    )
    assert json.loads(runtime.out.getvalue()) == [
        "O a 1\n",
        "E e\n",
        "E   { a: 1 }\n",
    ]


def test_a_console_needs_a_writable_stream(node):
    runtime = node()
    runtime.run("try { new console.Console({}) } catch (e) { console.log(e.code) }")
    assert runtime.out.getvalue() == "ERR_CONSOLE_WRITABLE_STREAM\n"


def test_a_lone_surrogate_is_written_as_the_replacement_character(node):
    runtime = node()
    runtime.run("console.log('a\\ud800b \\ud83d\\ude00')")
    assert runtime.out.getvalue() == "a�b 😀\n"


def test_the_program_cannot_break_console_by_changing_globals(node):
    runtime = node()
    runtime.run("console.log({})")  # a built-in takes intrinsics when it loads
    runtime.run(
        "Array.prototype.join = () => 'no'; Object.keys = () => [];\n"
        "String.prototype.slice = null; console.log({ a: [1] })"
    )
    assert runtime.out.getvalue() == "{}\n{ a: [ 1 ] }\n"
