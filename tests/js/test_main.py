"""``python -m fastenough.js``."""

import subprocess
import sys

import pytest


def run(*args, stdin=None):
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", *args],
        capture_output=True,
        text=True,
        input=stdin,
        check=False,
        timeout=60,
    )
    return result.returncode, result.stdout, result.stderr


def test_e_and_console():
    code = "console.log('a', 1, -0, 1.5, 10n, null, undefined, true); print(1, 'b')"
    assert run("-e", code) == (0, "a 1 -0 1.5 10n null undefined true\n1\nb\n", "")


def test_console_error_writes_to_stderr():
    assert run("-e", "console.error('oops')") == (0, "", "oops\n")


@pytest.mark.parametrize(
    ("expression", "printed"),
    [
        ("1 + 2", "3"),
        ("'text'", "text"),
        ("[1, 'a', , [2, [3, [4]]]]", "[ 1, 'a', <1 empty item>, [ 2, [Array] ] ]"),
        (
            "({a: 1, 'b c': {d: {e: {}}}, f() {}})",
            "{ a: 1, 'b c': { d: [Object] }, f: [Function: f] }",
        ),
        ("[]", "[]"),
        ("({})", "{}"),
    ],
)
def test_p_prints_the_value(expression, printed):
    assert run("-p", expression) == (0, printed + "\n", "")


def test_file_and_stdin(tmp_path):
    path = tmp_path / "a.js"
    path.write_text("var x = 2; print(x * 3)", encoding="utf-8")
    assert run(str(path)) == (0, "6\n", "")
    assert run("-", stdin="print('in')") == (0, "in\n", "")


def test_an_uncaught_error_shows_the_frames():
    code, out, err = run("-e", "function f() {\n  null.x\n}\nf()")
    assert (code, out) == (1, "")
    assert err == (
        "Uncaught TypeError: Cannot read properties of null (reading 'x')\n"
        "    at f ([eval]:2:3)\n"
        "    at [eval]:4:1\n"
    )


def test_an_uncaught_value():
    code, _, err = run("-e", "throw 'no'")
    assert code == 1
    assert err.startswith("Uncaught 'no'\n")


def test_a_syntax_error_shows_the_line():
    code, _, err = run("-e", "var a = 1;\nvar = 2")
    assert code == 1
    assert err.startswith("[eval]:2\nvar = 2\n    ^\nUncaught SyntaxError: ")


def test_a_missing_file():
    code, _, err = run("/nonexistent/x.js")
    assert code == 1
    assert err.startswith("cannot read the script: ")


@pytest.mark.parametrize("args", [(), ("--engine", "nope", "-e", "1")])
def test_usage_errors(args):
    assert run(*args)[0] == 2


def test_help_names_the_stand_ins():
    code, out, _ = run("--help")
    assert code == 0
    assert "js.node" in out


def test_test262_goes_to_the_runner(tmp_path):
    code, out, err = run("--test262", str(tmp_path))
    assert (code, err) == (0, "")
    assert out.startswith("0 files")
