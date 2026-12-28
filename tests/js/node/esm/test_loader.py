"""Importing files: the module map, evaluation and what reaches the program.

Expected lines are Node 26.15.0's for the same trees.
"""

import io
import subprocess
import sys

import pytest

from fastenough.js.node import ProcessExit, Runtime


@pytest.fixture
def tree(tmp_path):
    def make(files):
        root = tmp_path.resolve()
        for name, content in files.items():
            full = root / name
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")
        return str(root)

    return make


def run(root, main="main.mjs"):
    """The exit status, the output and the errors of ``main``."""
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(cwd=root, stdout=out, stderr=err)
    try:
        try:
            runtime.run_main(main)
        except Exception as error:
            if not hasattr(error, "frames"):
                raise
            runtime.loop.uncaught(error.value, error.frames)
        code = runtime.run_loop()
    except ProcessExit as exit_:
        code = exit_.code
    return code, out.getvalue(), err.getvalue()


def command(root, *arguments):
    done = subprocess.run(
        [sys.executable, "-m", "fastenough.js", *arguments],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    return done.returncode, done.stdout, done.stderr


def test_a_cycle(tree):
    root = tree(
        {
            "main.mjs": "import {a} from './two.mjs';\n"
            "export function f() { return 'f'; }\nconsole.log(a());",
            "two.mjs": "import {f} from './main.mjs';\n"
            "export function a() { return f() + 'a'; }",
        }
    )
    assert run(root) == (0, "fa\n", "")


@pytest.mark.slow
def test_a_graph_500_deep(tree):
    files = {
        f"m{i}.mjs": f"import {{v as n}} from './m{i + 1}.mjs';\n"
        "export const v = n + 1;"
        for i in range(500)
    }
    files["m500.mjs"] = "export const v = 0;"
    files["main.mjs"] = "import {v} from './m0.mjs'; console.log(v);"
    assert run(tree(files)) == (0, "500\n", "")


def test_a_module_that_throws_is_imported_twice(tree):
    root = tree(
        {
            "bad.mjs": "console.log('once'); throw new Error('no');",
            "main.mjs": "const get = () => import('./bad.mjs').catch((e) => e);\n"
            "const a = await get(); const b = await get();\n"
            "console.log(a === b, a.message);",
        }
    )
    assert run(root) == (0, "once\ntrue no\n", "")


def test_top_level_await_order(tree):
    root = tree(
        {
            "main.mjs": "import './a.mjs';\nimport './b.mjs';\nimport './c.mjs';\n"
            "console.log('main');\nprocess.nextTick(() => console.log('tick'));",
            "a.mjs": "console.log('a1');\n"
            "await new Promise((r) => setTimeout(r, 5));\nconsole.log('a2');",
            "b.mjs": "console.log('b1'); await null; console.log('b2');",
            "c.mjs": "console.log('c');",
        }
    )
    assert run(root) == (0, "a1\nb1\nc\nb2\na2\nmain\ntick\n", "")


def test_ticks_and_microtasks_of_an_entry_module(tree):
    sync = (
        "process.nextTick(() => console.log('tick'));\n"
        "Promise.resolve().then(() => console.log('micro'));\n"
    )
    root = tree({"main.mjs": sync, "tla.mjs": sync + "await 0; console.log('on')"})
    assert run(root)[1] == "tick\nmicro\n"
    assert run(root, "tla.mjs")[1] == "micro\non\ntick\n"


def test_import_meta(tree):
    root = tree(
        {
            "main.mjs": "import './d/m.mjs';\n"
            "console.log(Object.keys(import.meta).join());\n"
            "console.log(import.meta.main);",
            "d/m.mjs": "const {url, filename, dirname, main, resolve} = import.meta;\n"
            "console.log(url); console.log(filename); console.log(dirname, main);\n"
            "console.log(resolve('fs'), resolve('./no.mjs'));\n"
            "try { resolve('nopkg'); } catch (e) { console.log(e.code); }",
        }
    )
    expected = (
        f"file://{root}/d/m.mjs\n{root}/d/m.mjs\n{root}/d false\n"
        f"node:fs file://{root}/d/no.mjs\nERR_MODULE_NOT_FOUND\n"
        "dirname,filename,main,resolve,url\ntrue\n"
    )
    assert run(root) == (0, expected, "")


def test_builtins_json_and_commonjs(tree):
    root = tree(
        {
            "main.mjs": "import fs, {readFileSync} from 'fs';\n"
            "import * as path from 'node:path';\n"
            "import data from './d.json' with {type: 'json'};\n"
            "import cjs, {'module.exports' as again} from './c.cjs';\n"
            "console.log(fs.readFileSync === readFileSync, path.default.sep, path.sep);\n"
            "console.log(data.k, cjs.x, cjs === again);",
            "d.json": '{"k": 1}',
            "c.cjs": "exports.x = 'cjs';",
        }
    )
    assert run(root) == (0, "true / /\n1 cjs true\n", "")


@pytest.mark.xfail(strict=False, reason="cjs_lexer is interop's")
def test_commonjs_named_exports(tree):
    root = tree(
        {
            "main.mjs": "import {a, b} from './c.cjs';\nconsole.log(a, b);",
            "c.cjs": "exports.a = 1; exports.b = 2;",
        }
    )
    assert run(root) == (0, "1 2\n", "")


def test_a_commonjs_file_is_in_the_require_cache(tree):
    root = tree(
        {
            "main.mjs": "import {createRequire} from 'node:module';\n"
            "import './c.cjs';\nconst require = createRequire(import.meta.url);\n"
            "require('./c.cjs'); console.log(Object.keys(require.cache).length);",
            "c.cjs": "console.log('ran');",
        }
    )
    assert run(root) == (0, "ran\n1\n", "")


def test_dynamic_import_from_commonjs_and_eval(tree):
    root = tree(
        {
            "main.js": "import('./sub/e.mjs').then((m) => console.log(m.default));\n"
            "require('./sub/c.js');",
            "sub/c.js": "import('./e.mjs').then((m) => console.log('sub', m.default));",
            "sub/e.mjs": "export default 'e';",
        }
    )
    assert run(root, "main.js") == (0, "e\nsub e\n", "")
    code = "import('./sub/e.mjs').then((m) => console.log(m.default))"
    assert command(root, "-e", code) == (0, "e\n", "")


def test_hashbang_and_extensionless_under_type_module(tree):
    root = tree(
        {
            "main": "#!/usr/bin/env node\nconsole.log(typeof require);",
            "package.json": '{"type": "module"}',
        }
    )
    assert run(root, "main") == (0, "undefined\n", "")


def test_a_syntax_error_names_the_line(tree):
    root = tree({"main.mjs": "import './s.mjs';", "s.mjs": "\nexport const x = ;\n"})
    code, out, err = run(root)
    assert (code, out) == (1, "")
    assert err.startswith(f"file://{root}/s.mjs:2\nexport const x = ;\n")
    assert "SyntaxError:" in err


def test_a_missing_export_is_a_syntax_error(tree):
    root = tree(
        {"main.mjs": "import {nope} from './a.mjs';", "a.mjs": "export const a = 1;"}
    )
    code, _, err = run(root)
    assert code == 1
    assert f"file://{root}/main.mjs:1\n" in err
    assert "does not provide an export named 'nope'" in err


def test_a_missing_import(tree):
    root = tree({"main.mjs": "import './nope.mjs';"})
    code, _, err = run(root)
    assert code == 1
    assert f"Cannot find module '{root}/nope.mjs' imported from {root}/main.mjs" in err
    assert "code: 'ERR_MODULE_NOT_FOUND'" in err


@pytest.mark.parametrize("wait", ["", "await 0; "])
def test_an_uncaught_error_of_the_entry_module(tree, wait):
    root = tree(
        {
            "main.mjs": "process.on('uncaughtException', (e, o) => console.log(e, o));\n"
            "process.on('unhandledRejection', () => console.log('no'));\n"
            f"{wait}throw 'x';"
        }
    )
    origin = "unhandledRejection" if wait else "uncaughtException"
    assert run(root) == (0, f"x {origin}\n", "")


@pytest.mark.parametrize(
    "source",
    ["await new Promise(() => {});", "import './w.mjs';"],
)
def test_an_unsettled_await_is_status_13(tree, source):
    root = tree({"main.mjs": source, "w.mjs": "await new Promise(() => {});"})
    code, out, err = run(root)
    assert (code, out) == (13, "")
    assert err.startswith("Warning: Detected unsettled top-level await at file://")


def test_exit_listeners_see_13_and_process_exit_wins(tree):
    listen = "process.on('exit', (c) => console.log('exit', c));\n"
    root = tree(
        {
            "main.mjs": listen + "await new Promise(() => {});",
            "exit.mjs": listen + "await new Promise(() => process.exit(0));",
        }
    )
    assert run(root)[:2] == (13, "exit 13\n")
    assert run(root, "exit.mjs") == (0, "exit 0\n", "")


def test_the_command_line(tree):
    root = tree(
        {
            "main.mjs": "import {a} from './a.mjs';\n"
            "console.log(a, process.argv.slice(1).join(' '));",
            "a.mjs": "export const a = 'A';",
        }
    )
    assert command(root, "main.mjs", "x") == (0, f"A {root}/main.mjs x\n", "")


@pytest.mark.parametrize(
    ("main", "source"),
    [
        ("main.js", "import('./s.mjs');"),
        ("main.mjs", "import('./s.mjs');"),
        ("main.mjs", "await import('./s.mjs');"),
    ],
)
def test_a_syntax_error_through_import_names_its_file(tree, main, source):
    root = tree({main: source, "s.mjs": "\nexport const x = ;\n"})
    code, _, err = run(root, main)
    assert code == 1
    assert err.startswith(f"file://{root}/s.mjs:2\nexport const x = ;\n")


def test_bad_json_names_the_file(tree):
    root = tree(
        {"main.mjs": "import d from './b.json' with {type: 'json'};", "b.json": "{"}
    )
    code, _, err = run(root)
    assert code == 1
    assert f"SyntaxError: {root}/b.json: " in err
