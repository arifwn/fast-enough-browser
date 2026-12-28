"""CommonJS in ``js.node``. The programs of
``tests/data/js-node/modules/cjs_cases.json`` print what Node 26.15.0 prints
(``make_cjs_expected.js`` there remakes it); the rest is checked by hand.
"""

import json
from pathlib import Path

import pytest

import fastenough.js.api as js

DATA = Path(__file__).parents[3] / "data" / "js-node" / "modules"
CASES = json.loads((DATA / "cjs_cases.json").read_text(encoding="utf-8"))
EXPECTED = json.loads((DATA / "cjs_expected.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", sorted(CASES))
def test_prints_what_node_prints(case, program):
    assert program(CASES[case]["tree"]).main(CASES[case]["main"]) == EXPECTED[case]


def test_argv_is_the_main_file(program):
    app = program({"main/index.js": ""})
    app.runtime.argv = ["main", "x"]
    app.main("main")
    assert app.runtime.argv == [f"{app.root}/main/index.js", "x"]


def test_a_missing_main_file(program):
    app = program({})
    with pytest.raises(js.ThrownError) as thrown:
        app.main("x.js")
    error = thrown.value.value
    assert thrown.value.message == f"Cannot find module '{app.root}/x.js'"
    assert error.get("code") == "MODULE_NOT_FOUND"
    assert error.get("requireStack").get("length") == 0
    assert app.runtime.argv == [f"{app.root}/x.js"]


@pytest.mark.parametrize(
    ("tree", "frame"),
    [
        ({"main.js": "require('./a');", "a.js": "\n\nnull.x;"}, ("a.js", 3)),
        ({"main.js": "\nthrow new Error('m');"}, ("main.js", 2)),
        (
            {"main.js": "require('./a')();", "a.js": "module.exports = () => q;"},
            ("a.js", 1),
        ),
        ({"main.js": "require('./a');", "a.js": "1;\nlet let;"}, ("a.js", 2)),
        ({"main.js": "var = 1;"}, ("main.js", 1)),
    ],
)
def test_frames_name_the_file_and_line(program, tree, frame):
    app = program(tree)
    with pytest.raises(js.ThrownError) as thrown:
        app.main()
    first = thrown.value.frames[0]
    assert (first.url, first.line) == (f"{app.root}/{frame[0]}", frame[1])


@pytest.mark.parametrize(
    ("request_", "file"),
    [
        ("./a.mjs", "a.mjs"),
        ("./esm/a", "esm/a.js"),
        ("./a.node", "a.node"),
    ],
)
def test_es_modules_and_addons_are_refused(program, request_, file):
    app = program(
        {
            "a.mjs": "",
            "a.node": "",
            "esm/a.js": "",
            "esm/package.json": '{"type":"module"}',
        }
    )
    with pytest.raises(js.ThrownError) as thrown:
        app.evaluate(f"require('{request_}')")
    assert thrown.value.value.get("code") == "ERR_NOT_SUPPORTED_YET"
    assert f"{app.root}/{file}" in thrown.value.message


@pytest.mark.parametrize("name", ["main.mjs", "esm/main.js"])
def test_an_es_module_main_file_is_refused(program, name):
    app = program({name: "export {}", "esm/package.json": '{"type":"module"}'})
    with pytest.raises(js.ThrownError, match="not supported yet"):
        app.main(name)


def test_a_builtin_that_is_not_written(program):
    with pytest.raises(js.ThrownError) as thrown:
        program({}).evaluate("require('zlib')")
    assert thrown.value.message == "node:zlib is not supported yet by fastenough.js"
    assert thrown.value.value.get("code") == "ERR_NOT_SUPPORTED_YET"


@pytest.mark.parametrize(
    "request_", ["node:internal/errors", "node:internal/modules/cjs/loader"]
)
def test_internal_builtins_are_out_of_reach(program, request_):
    with pytest.raises(js.ThrownError) as thrown:
        program({}).evaluate(f"require('{request_}')")
    assert thrown.value.value.get("code") == "ERR_UNKNOWN_BUILTIN_MODULE"


def test_an_internal_name_without_node_is_a_package_name(program):
    with pytest.raises(js.ThrownError, match="Cannot find module"):
        program({}).evaluate("require('internal/errors')")


def test_builtins_that_changed_globals_do_not_break(program):
    app = program({"a.js": "module.exports = 1;", "b.json": "[2]"})
    assert (
        app.evaluate(
            "require('module');"
            " Array.prototype.push = Array.prototype.join = String.prototype.slice ="
            " Object.keys = JSON.parse = Reflect.apply = null;"
            " '' + require('./a') + require('./b.json')[0]"
        )
        == "12"
    )


def test_eval_globals(program):
    app = program({"x.js": "module.exports = 7;"})
    value = app.evaluate(
        "[require('./x'), __filename, __dirname, module.id, exports === module.exports,"
        " typeof require.main, this === globalThis].join()"
    )
    assert value == "7,[eval],.,[eval],true,undefined,true"


def test_eval_globals_can_be_redeclared(program):
    app = program({})
    assert app.evaluate("const require = 1; let module = 2; require + module") == 3.0
    assert app.evaluate("exports = 4; exports") == 4.0


def test_the_loader_is_not_loaded_by_eval_alone(program):
    app = program({})
    app.evaluate("1 + 1")
    assert "modules" not in app.runtime._bindings


@pytest.mark.slow
def test_a_very_long_chain_is_a_range_error(program):
    count = 20_000
    tree = {f"n{i}.js": f"require('./n{i + 1}');" for i in range(count)}
    tree[f"n{count}.js"] = ""
    app = program(tree)
    with pytest.raises(js.ThrownError) as thrown:
        app.evaluate("require('./n0')")
    assert thrown.value.name == "RangeError"
    assert app.evaluate("Object.keys(require.cache).length") == 0.0
