"""``require()`` of ES modules. The programs and what Node prints for them are
in ``tests/data/js-node/interop/make_interop_cases.mjs``.
"""

from __future__ import annotations

import pytest


def test_like_node(run, requiring):
    result = run(requiring["files"], requiring["main"])
    assert result == (0, requiring["stdout"], "")


def chain(length):
    """``c0.cjs`` requires ``e0.mjs``, which imports ``c1.cjs``, and so on."""
    files = {
        "main.js": "try { console.log(require('./c0.cjs')); } catch (e) {\n"
        "  console.log(e.name, e.message);\n}",
        f"c{length}.cjs": "module.exports = 0;",
    }
    for i in range(length):
        files[f"c{i}.cjs"] = f"module.exports = require('./e{i}.mjs').v + 1;"
        files[f"e{i}.mjs"] = f"import v from './c{i + 1}.cjs'; export {{ v }};"
    return files


@pytest.mark.parametrize("length", [10, 16])
def test_a_chain_through_es_modules(run, length):
    assert run(chain(length)) == (0, f"{length}\n", "")


@pytest.mark.parametrize("length", [17, 100])
def test_a_chain_past_the_nesting_limit(run, length):
    expected = "RangeError Too many nested calls from host code\n"
    assert run(chain(length)) == (0, expected, "")


def test_an_error_of_a_required_module_shows_its_line(run):
    files = {"main.js": "require('./bad.mjs');", "bad.mjs": "\nthrow new Error('no');"}
    code, out, err = run(files)
    assert (code, out) == (1, "")
    assert "/bad.mjs:2\nthrow new Error('no');\n" in err


def test_a_syntax_error_of_a_required_module_shows_its_line(run):
    files = {"main.js": "require('./s.mjs');", "s.mjs": "\nexport const = 1;"}
    code, _, err = run(files)
    assert code == 1
    assert "/s.mjs:2\nexport const = 1;\n" in err
    assert "SyntaxError:" in err


def test_top_level_await_is_found_by_running_the_graph(run):
    # A known difference: Node finds it before anything runs and prints only
    # the code. Here what comes before the first await has run, and a later
    # rejection is not reported.
    files = {
        "main.js": "try { require('./t.mjs'); } catch (e) { console.log(e.code); }",
        "s.mjs": "console.log('dependency');",
        "t.mjs": "import './s.mjs'; console.log('before'); await null;\n"
        "throw new Error('later');",
    }
    expected = "dependency\nbefore\nERR_REQUIRE_ASYNC_MODULE\n"
    assert run(files) == (0, expected, "")


def test_create_require_loads_an_es_module(run):
    files = {
        "main.js": "const m = require('module').createRequire(__filename);\n"
        "console.log(m('./a.mjs').a);",
        "a.mjs": "export const a = 'A';",
    }
    assert run(files) == (0, "A\n", "")


def test_a_module_that_import_is_waiting_for(run):
    # Node has not finished loading it and says ERR_REQUIRE_ESM_RACE_CONDITION;
    # here loading is synchronous, so what is found is its top-level await.
    files = {
        "main.js": "import('./t.mjs').then((ns) => console.log(ns.a));\n"
        "try { require('./t.mjs'); } catch (e) { console.log(e.code); }",
        "t.mjs": "await new Promise((r) => setTimeout(r, 5)); export const a = 1;",
    }
    assert run(files) == (0, "ERR_REQUIRE_ASYNC_MODULE\n1\n", "")


def test_an_es_module_importing_the_commonjs_that_requires_it(run):
    # Node's message names the specifier and the importer.
    files = {
        "main.js": "try { require('./f.mjs'); } catch (e) { console.log(e.code); }",
        "f.mjs": "import './main.js';",
    }
    assert run(files) == (0, "ERR_REQUIRE_CYCLE_MODULE\n", "")
