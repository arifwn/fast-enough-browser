"""``error.stack`` and ``Error.captureStackTrace`` as Node 26.15.0 has them.

``data/error_stack.json`` is Node's output (``data/dump_error_stack.py``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import fastenough.js.api as js

TABLE = json.loads(
    (Path(__file__).parent / "data" / "error_stack.json").read_text(encoding="utf-8")
)


def run(code: str, url: str = "case.js") -> object:
    realm = js.get_engine().create_agent().create_realm()
    return realm.call(
        realm.evaluate_script("(x) => String(x)"),
        None,
        realm.evaluate_script(code, url=url),
    )


@pytest.mark.parametrize("name", sorted(TABLE))
def test_matches_node(name):
    assert run(TABLE[name]["code"]) == TABLE[name]["node"]


@pytest.mark.parametrize(
    ("code", "stack"),
    [
        # Method names V8 infers from an assignment are not inferred here.
        (
            (
                "function W() {}\nW.prototype.run = function () {\n"
                "  return new Error('m').stack }\nnew W().run()"
            ),
            "Error: m\n    at W.<anonymous> (case.js:3:10)\n    at case.js:4:9",
        ),
        # A class without a constructor of its own has no position.
        (
            (
                "function N() { this.s = new Error('n').stack }\n"
                "class B extends N {}\nnew B().s"
            ),
            (
                "Error: n\n    at new N (case.js:1:25)\n"
                "    at new B (<anonymous>)\n    at case.js:3:1"
            ),
        ),
        # Class fields and static blocks.
        (
            "class A { static x = new Error('s').stack }\nA.x",
            "Error: s\n    at <static_initializer> (case.js:1:22)\n    at case.js:1:1",
        ),
    ],
)
def test_frames_that_differ_or_are_special(code, stack):
    assert run(code) == stack


def test_the_url_of_a_script_without_one():
    realm = js.get_engine().create_agent().create_realm()
    assert realm.evaluate_script("new Error().stack") == (
        "Error\n    at <anonymous>:1:1"
    )


def test_an_error_thrown_by_a_host_function_has_a_stack():
    realm = js.get_engine().create_agent().create_realm()

    def fail():
        raise js.TypeError("no")

    realm.global_object.set("fail", realm.host_function(fail, "fail"))
    stack = realm.evaluate_script("try { fail() } catch (e) { e.stack }", url="h.js")
    assert stack == "TypeError: no\n    at h.js:1:7"


def test_a_deep_stack_keeps_the_limit():
    code = (
        "function f(n) { return n ? f(n - 1) : new Error().stack }\n"
        "f(2000).split('\\n').length"
    )
    assert run(code) == "11"


def test_a_stack_read_through_a_proxy_prototype_is_quiet():
    assert run("Object.create(new Proxy({}, {})).stack") == "undefined"
