"""Syntax detection and ``--input-type``, as Node 26.15.0 does them."""

import io
import subprocess
import sys

import pytest

from fastenough.js.node import ProcessExit, Runtime

ESM = "import fs from 'fs'; console.log(typeof fs, typeof require);"


def command(root, *arguments, stdin=""):
    done = subprocess.run(
        [sys.executable, "-m", "fastenough.js", *arguments],
        cwd=root,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    return done.returncode, done.stdout, done.stderr


def write(root, files):
    for name, content in files.items():
        full = root / name
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")


def run(root, main):
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(cwd=str(root), stdout=out, stderr=err)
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


@pytest.mark.parametrize(
    "source",
    [
        ESM,
        "console.log('object', typeof require); export default 1;",
        "await 1; console.log('object', typeof require);",
        "console.log('object', typeof require); import.meta.url;",
        "#!/usr/bin/env node\nimport 'fs'; console.log('object', typeof require);",
    ],
)
def test_a_typeless_main_file_with_module_syntax(tmp_path, source):
    write(tmp_path, {"main.js": source})
    assert run(tmp_path, "main.js") == (0, "object undefined\n", "")


@pytest.mark.parametrize(
    ("files", "main", "warned"),
    [
        ({"package.json": "{}", "main.js": ESM}, "main.js", True),
        ({"main.js": ESM}, "main.js", False),
        (
            {"package.json": "{}", "node_modules/p/main.js": ESM},
            "node_modules/p/main.js",
            False,
        ),
    ],
)
def test_the_typeless_package_warning(tmp_path, files, main, warned):
    write(tmp_path, files)
    code, out, err = run(tmp_path, main)
    assert (code, out) == (0, "object undefined\n")
    assert ("[MODULE_TYPELESS_PACKAGE_JSON] Warning" in err) == warned


def test_type_commonjs_is_not_detected(tmp_path):
    write(tmp_path, {"package.json": '{"type":"commonjs"}', "main.js": ESM})
    code, _, err = run(tmp_path, "main.js")
    assert code == 1
    assert "SyntaxError" in err


def test_imported_typeless_files(tmp_path):
    write(
        tmp_path,
        {
            "main.mjs": "import a from './esm.js'; import b from './cjs.js';\n"
            "console.log(a, b);",
            "esm.js": "export default 'esm';",
            "cjs.js": "module.exports = 'cjs'; // import.meta export",
        },
    )
    assert run(tmp_path, "main.mjs") == (0, "esm cjs\n", "")


def test_an_imported_commonjs_file_is_compiled_once(tmp_path, monkeypatch):
    write(tmp_path, {"main.mjs": "import './c.js';", "c.js": "#!x\nconsole.log(1)"})
    compiled = []
    original = Runtime.compile_function

    def count(self, source, *, url, parameters):
        compiled.append(url)
        return original(self, source, url=url, parameters=parameters)

    monkeypatch.setattr(Runtime, "compile_function", count)
    assert run(tmp_path, "main.mjs") == (0, "1\n", "")
    assert compiled.count(f"{tmp_path.resolve()}/c.js") == 1


@pytest.mark.parametrize(
    "source", ["const x = ;", "export const a = 1; const x = ;", "return 1; x("]
)
def test_what_is_neither_stays_an_error(tmp_path, source):
    write(tmp_path, {"main.js": source})
    code, out, err = run(tmp_path, "main.js")
    assert (code, out) == (1, "")
    assert "SyntaxError" in err


def test_eval_and_input_type(tmp_path):
    write(tmp_path, {"n.mjs": "export default 2;"})
    url = f"file://{tmp_path.resolve()}/[eval1]"
    code = "import n from './n.mjs'; console.log(n, import.meta.url)"
    assert command(tmp_path, "-e", code) == (0, f"2 {url}\n", "")
    assert command(tmp_path, "-e", "await 1; console.log(3)") == (0, "3\n", "")
    assert (
        command(tmp_path, "--input-type=module", "-e", "console.log(typeof this)")[1]
        == "undefined\n"
    )
    piped = command(tmp_path, "-", stdin="await 0; console.log('in')")
    assert piped == (0, "in\n", "")
    status, out, err = command(tmp_path, "--input-type=commonjs", "-e", code)
    assert (status, out) == (1, "")
    assert "SyntaxError" in err


def test_a_running_syntax_error_is_not_run_again(tmp_path):
    status, out, err = command(tmp_path, "-e", "console.log(1); JSON.parse('x')")
    assert (status, out) == (1, "1\n")
    assert "SyntaxError" in err


@pytest.mark.parametrize(
    "arguments", [("-p", "await 1"), ("--input-type", "module", "-p", "1")]
)
def test_print_refuses_modules(tmp_path, arguments):
    status, out, err = command(tmp_path, *arguments)
    assert (status, out) == (1, "")
    assert "ERR_EVAL_ESM_CANNOT_PRINT" in err


def test_a_bad_input_type(tmp_path):
    assert command(tmp_path, "--input-type=x", "-e", "1")[0] == 9


@pytest.mark.parametrize(
    ("arguments", "stdin"),
    [
        (("--input-type=module", "-e", "{}"), ""),
        (("-e", "import 'fs'; {}"), ""),
        (("--input-type=module", "-"), "{}"),
        (("-",), "import 'fs'; {}"),
    ],
)
def test_module_code_has_no_require(tmp_path, arguments, stdin):
    code = "console.log(typeof require, typeof __filename, typeof exports)"
    arguments = [a.replace("{}", code) for a in arguments]
    done = command(tmp_path, *arguments, stdin=stdin.replace("{}", code))
    assert done == (0, "undefined undefined undefined\n", "")
