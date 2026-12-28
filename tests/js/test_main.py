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
    code = (
        "console.log('a', 1, -0, 1.5, 10n, null, undefined, true); console.log(1, 'b')"
    )
    assert run("-e", code) == (0, "a 1 -0 1.5 10n null undefined true\n1 b\n", "")


def test_console_error_writes_to_stderr():
    assert run("-e", "console.error('oops')") == (0, "", "oops\n")


@pytest.mark.parametrize(
    ("expression", "printed"),
    [
        ("1 + 2", "3"),
        ("'text'", "text"),
        (
            "[1, 'a', , [2, [3, [4]]]]",
            "[ 1, 'a', <1 empty item>, [ 2, [ 3, [Array] ] ] ]",
        ),
        (
            "({a: 1, 'b c': {d: {e: {}}}, f() {}})",
            "{ a: 1, 'b c': { d: { e: {} } }, f: [Function: f] }",
        ),
        ("[]", "[]"),
        ("({})", "{}"),
    ],
)
def test_p_prints_the_value(expression, printed):
    assert run("-p", expression) == (0, printed + "\n", "")


def test_file_and_stdin(tmp_path):
    path = tmp_path / "a.js"
    path.write_text("var x = 2; console.log(x * 3)", encoding="utf-8")
    assert run(str(path)) == (0, "6\n", "")
    assert run("-", stdin="console.log('in')") == (0, "in\n", "")


TRAILER = "\n\nNode.js v26.15.0\n"


def test_an_uncaught_error_shows_the_line_and_the_stack():
    code, out, err = run("-e", "function f() {\n  null.x\n}\nf()")
    assert (code, out) == (1, "")
    assert err == (
        "[eval]:2\n  null.x\n       ^\n\n"
        "TypeError: Cannot read properties of null (reading 'x')\n"
        "    at f ([eval]:2:8)\n    at [eval]:4:1" + TRAILER
    )


def test_an_uncaught_value():
    code, _, err = run("-e", "throw 'no'")
    assert code == 1
    assert err == (
        "\n[eval]:1\nthrow 'no'\n^\nno\n(Use `node --trace-uncaught ...` to show "
        "where the exception was thrown)" + TRAILER
    )


def test_a_syntax_error_shows_the_line():
    code, _, err = run("-e", "var a = 1;\nvar = 2")
    assert code == 1
    assert err.startswith("[eval]:2\nvar = 2\n    ^\n\nSyntaxError: ")
    assert err.endswith(TRAILER)


def test_a_missing_file():
    code, _, err = run("/nonexistent/x.js")
    assert code == 1
    assert err.startswith("Error: Cannot find module '/nonexistent/x.js'\n")
    assert "code: 'MODULE_NOT_FOUND'" in err


@pytest.mark.parametrize("args", [("--bad-flag",), ("--engine", "nope", "-e", "1")])
def test_usage_errors(args):
    assert run(*args)[0] == 9  # Node's status for a bad command line


def test_piped_stdin_without_dash_runs_as_script():
    assert run(stdin="console.log(1)") == (0, "1\n", "")


def test_help():
    code, out, _ = run("--help")
    assert code == 0
    assert "js.node" in out


def test_test262_goes_to_the_runner(tmp_path):
    code, out, err = run("--test262", str(tmp_path))
    assert (code, err) == (0, "")
    assert out.startswith("0 files")


def rejection(reason):
    return (
        "UnhandledPromiseRejection: This error originated either by throwing inside "
        "of an async function without a catch block, or by rejecting a promise which "
        f'was not handled with .catch(). The promise rejected with the reason "{reason}"'
        ". {\n  code: 'ERR_UNHANDLED_REJECTION'\n}" + TRAILER
    )


def test_microtasks_run_after_the_script():
    code = "Promise.resolve().then(() => console.log(2)); queueMicrotask(() => console.log(3));"
    assert run("-e", code + "console.log(1)") == (0, "1\n2\n3\n", "")


def test_p_prints_after_the_microtasks():
    code = "Promise.resolve().then(() => console.log('a')); 1"
    assert run("-p", code) == (0, "a\n1\n", "")


@pytest.mark.parametrize(
    ("expression", "printed"),
    [
        ("Promise.resolve().then(() => 5)", "Promise { 5 }"),
        ("new Promise(() => {})", "Promise { <pending> }"),
        ("[Promise.resolve('a')]", "[ Promise { 'a' } ]"),
    ],
)
def test_p_of_a_promise(expression, printed):
    assert run("-p", expression) == (0, printed + "\n", "")


@pytest.mark.parametrize(
    ("reason", "named"),
    [
        ("3", "3"),
        ("'str'", "str"),
        ("-0", "0"),
        ("5n", "5"),
        ("undefined", "undefined"),
        ("Symbol('s')", "Symbol(s)"),
        ("({a: 1})", "#<Object>"),
        ("[1, 2]", "[object Array]"),
        ("new (class Foo {})", "#<Foo>"),
        ("Object.create(null)", "[object Object]"),
        ("({ toString() { return 'T' } })", "[object Object]"),
        ("function f() {}", "function f() {}"),
    ],
)
def test_an_unhandled_rejection_of_a_value(reason, named):
    result = run("-e", f"Promise.reject({reason})")
    assert result == (1, "", rejection(named))


@pytest.mark.parametrize(
    ("error", "printed"),
    [
        ("new TypeError('t')", "TypeError: t\n    at [eval]:1:16"),
        ("new Error('')", "Error\n    at [eval]:1:16"),
        (
            "Object.assign(new Error('x'), {foo: 1, bar: 's'})",
            "Error: x\n    at [eval]:1:30 {\n  foo: 1,\n  bar: 's'\n}",
        ),
    ],
)
def test_an_unhandled_rejection_of_an_error(error, printed):
    status, out, err = run("-e", f"Promise.reject({error})")
    assert (status, out) == (1, "")
    assert err.startswith(f"[eval]:1\nPromise.reject({error})\n")
    assert err.endswith(printed + TRAILER)


def test_only_the_first_unhandled_rejection_is_reported():
    assert run("-e", "Promise.reject(1); Promise.reject(2)") == (
        1,
        "",
        rejection("1"),
    )


def test_a_rejection_handled_in_a_later_microtask_is_quiet():
    code = "var p = Promise.reject(1); queueMicrotask(() => p.catch(() => console.log('c')))"
    assert run("-e", code) == (0, "c\n", "")


def test_a_throwing_microtask_stops_the_queue():
    code = "queueMicrotask(() => { throw new Error('m') }); queueMicrotask(console.log)"
    status, out, err = run("-e", code)
    assert (status, out) == (1, "")
    assert "\nError: m\n    at [eval]:1:30\n" in err


def test_an_uncaught_script_error_runs_no_microtasks():
    code = "Promise.resolve().then(() => console.log('no')); null.x"
    status, out, err = run("-e", code)
    assert (status, out) == (1, "")
    assert "TypeError" in err


def test_queue_microtask_needs_a_function():
    status, out, err = run("-e", "queueMicrotask(3)")
    assert (status, out) == (1, "")
    assert err.startswith('TypeError [ERR_INVALID_ARG_TYPE]: The "callback" argument')


@pytest.mark.parametrize(
    "code",
    [
        (
            "var no; var p = new Promise((_, r) => { no = r; }); no(p);"
            " p.catch(() => {}); p"
        ),
        "var e = new Error(); e.message = e; e",
        "var e = new Error(); e.name = e; e",
    ],
)
def test_printing_a_value_that_holds_itself(code):
    status, out, err = run("-p", code)
    assert (status, err) == (0, "")
    assert out


def test_reporting_an_error_that_holds_itself():
    status, out, err = run(
        "-e", "var e = new Error(); e.message = e; Promise.reject(e)"
    )
    assert (status, out) == (1, "")
    assert "Traceback" not in err
