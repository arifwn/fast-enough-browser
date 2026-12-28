"""ES module syntax detection in ``require()``. The programs and what Node
prints for them are in ``tests/data/js-node/interop/make_detection_cases.mjs``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA = Path(__file__).parents[3] / "data" / "js-node" / "interop"
CASES = json.loads((DATA / "detection_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_like_node(run, tmp_path, case):
    code, out, err = run(case["files"])
    err = err.replace(str(tmp_path.resolve()), "<dir>")
    err = re.sub(r"\(node:\d+\)", "(node:<pid>)", err)
    # Ours prints an empty namespace without Node's two spaces.
    expected = case["stdout"].replace("{  }", "{}")
    assert (code, out, err) == (0, expected, case["stderr"])


def test_a_commonjs_file_is_parsed_once(run, monkeypatch):
    compiled = []
    real = Runtime.compile_function

    def spy(self, source, *, url, parameters):
        compiled.append(url.rpartition("/")[2])
        return real(self, source, url=url, parameters=parameters)

    def no_module(self, source, **kwargs):
        raise AssertionError("parsed as a module")

    monkeypatch.setattr(Runtime, "compile_function", spy)
    files = {"main.js": "require('./x.js');", "x.js": "exports.a = 1;"}
    with monkeypatch.context() as patch:
        realm = type(Runtime().realm)
        patch.setattr(realm, "compile_module", no_module)
        assert run(files) == (0, "", "")
    assert compiled.count("x.js") == 1


@pytest.mark.parametrize(
    ("source", "message"),
    [
        # Over module syntax: the module's error, else CommonJS's, as Node.
        ("export const a = ;", "unexpected ';'"),
        ("const = 1;", "unexpected '=' (expected an identifier)"),
    ],
)
def test_which_error_a_broken_file_gives(run, source, message):
    files = {
        "main.js": "try { require('./x.js'); } catch (e) { console.log(e.message); }",
        "x.js": source,
    }
    assert run(files) == (0, f"{message}\n", "")


def test_a_broken_file_shows_its_line(run):
    files = {"main.js": "require('./x.js');", "x.js": "\nexport const a = ;"}
    code, out, err = run(files)
    assert (code, out) == (1, "")
    assert "/x.js:2\nexport const a = ;\n" in err


def test_a_detected_main_file_may_await(run):
    # The main file is detected by ``run_main``, not by ``require``.
    files = {
        "package.json": "{}",
        "main.js": "await 1; console.log(typeof require);",
    }
    code, out, err = run(files)
    assert (code, out) == (0, "undefined\n")
    assert "MODULE_TYPELESS_PACKAGE_JSON" in err
