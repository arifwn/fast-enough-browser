"""``process``, in a runtime with its own env, cwd and streams."""

from __future__ import annotations

import os
import signal
import subprocess
import sys

import pytest

from fastenough.js.node.runtime import ProcessExit


def test_argv_env_and_version(node):
    env = {"A": "1"}
    program = node(env=env, argv=["script.js", "x"])
    program.run(
        "console.log(process.argv.slice(1), process.argv[0] === process.execPath);"
        "console.log(process.env.A, 'B' in process.env, Object.keys(process.env));"
        "process.env.B = 5; delete process.env.A;"
        "console.log(process.env.B === '5', process.env.A);"
        "console.log(process.version, process.versions.node, process.release.name)"
    )
    assert program.out.getvalue() == (
        "[ 'script.js', 'x' ] true\n"
        "1 false [ 'A' ]\n"
        "true undefined\n"
        "v26.15.0 26.15.0 node\n"
    )
    assert program.runtime.env == {"B": "5"}


def test_cwd_and_chdir(node, tmp_path):
    (tmp_path / "sub").mkdir()
    program = node(cwd=str(tmp_path))
    program.run(
        "console.log(process.cwd()); process.chdir('sub'); console.log(process.cwd());"
        "try { process.chdir('nowhere') } catch (e) {"
        " console.log(e.code, e.message) }"
    )
    sub = os.path.join(str(tmp_path), "sub")
    assert program.out.getvalue().splitlines() == [
        str(tmp_path),
        sub,
        f"ENOENT ENOENT: no such file or directory, chdir '{sub}' -> 'nowhere'",
    ]
    assert os.getcwd() != sub


def test_streams(node):
    program = node()
    program.run(
        "process.stdout.write('a'); process.stderr.write('b', () =>"
        " process.stdout.write('after'));"
        "process.stdout.write(new Uint8Array([0xc3, 0xa9]));"
        "console.log(process.stdout.fd, process.stderr.isTTY, process.stdin.fd)"
    )
    assert program.out.getvalue() == "a\u00e91 undefined 0\nafter"
    assert program.err.getvalue() == "b"


def test_console_uses_a_replaced_write(node):
    program = node()
    program.run(
        "const seen = []; const write = process.stdout.write;"
        "process.stdout.write = (text) => seen.push(text); console.log('caught');"
        "process.stdout.write = write; process.stderr.write(seen[0])"
    )
    assert (program.out.getvalue(), program.err.getvalue()) == ("", "caught\n")


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("process.exit()", 0),
        ("process.exit(5)", 5),
        ("process.exit('12')", 12),
        ("process.exitCode = 3; process.exit()", 3),
        ("setTimeout(() => process.exit(2)); setTimeout(() => {}, 5000)", 2),
    ],
)
def test_exit(node, code, status):
    program = node()
    with pytest.raises(ProcessExit) as error:
        program.run(f"process.on('exit', (c) => console.log('exit', c)); {code}")
    assert error.value.code == status
    assert program.out.getvalue() == f"exit {status}\n"


def test_exit_code_without_exit(node):
    program = node()
    program.runtime.run_script("process.exitCode = 4", url="[eval]")
    assert program.runtime.run_loop() == 4


def test_argument_checks(node):
    program = node()
    program.run(
        "for (const bad of [() => process.nextTick(1), () => setTimeout('x'),"
        " () => setImmediate(), () => queueMicrotask(),"
        " () => process.exit(1.5)]) {"
        " try { bad() } catch (e) { console.log(e.code) } }"
    )
    assert program.out.getvalue() == (
        "ERR_INVALID_ARG_TYPE\n" * 4 + "ERR_OUT_OF_RANGE\n"
    )


def test_hrtime_uptime_memory(node):
    program = node()
    program.run(
        "const a = process.hrtime(); const d = process.hrtime(a);"
        "console.log(a.length, d[0] === 0, typeof process.hrtime.bigint(),"
        " process.uptime() >= 0, process.memoryUsage().rss >= 0, process.pid > 0)"
    )
    assert program.out.getvalue() == "2 true bigint true true true\n"


def test_warnings(node):
    program = node()
    program.run(
        "process.on('warning', (w) => console.log(w.name, w.message, w.code));"
        "process.emitWarning('one'); process.emitWarning('two', 'Custom', 'C1');"
        "process.emitWarning('three', { detail: 'more' });"
        "require('sys')"
    )
    assert program.out.getvalue() == (
        "Warning one undefined\nCustom two C1\nWarning three undefined\n"
        "DeprecationWarning sys is deprecated. Use `node:util` instead. DEP0025\n"
    )
    pid = os.getpid()
    assert program.err.getvalue() == (
        f"(node:{pid}) Warning: one\n"
        "(Use `node --trace-warnings ...` to show where the warning was created)\n"
        f"(node:{pid}) [C1] Custom: two\n"
        f"(node:{pid}) Warning: three\nmore\n"
        f"(node:{pid}) [DEP0025] DeprecationWarning: sys is deprecated. "
        "Use `node:util` instead.\n"
    )


def run(*args, cwd=None):
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", *args],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=cwd,
        check=False,
    )
    return result.returncode, result.stdout, result.stderr


def test_an_error_from_a_file(tmp_path):
    script = tmp_path / "boom.js"
    script.write_text("function f() {\n  throw new Error('x')\n}\nf()\n")
    code, out, err = run("boom.js", cwd=tmp_path)
    assert (code, out) == (1, "")
    # The loader's own frames follow, as Node's do (with other lines).
    assert err.startswith(
        f"{script}:2\n  throw new Error('x')\n  ^\n\nError: x\n"
        f"    at f ({script}:2:9)\n    at Object.<anonymous> ({script}:4:1)\n"
        "    at Module._compile (node:internal/modules/cjs/loader:"
    )
    assert err.endswith("\n\nNode.js v26.15.0\n")


def test_a_syntax_error_in_a_file(tmp_path):
    script = tmp_path / "bad.js"
    script.write_text("let a = 1;\nlet b = ;\n")
    code, out, err = run("bad.js", cwd=tmp_path)
    assert (code, out) == (1, "")
    assert err.startswith(f"{script}:2\nlet b = ;\n        ^\n\nSyntaxError: ")


def test_an_uncaught_exception_listener_that_throws():
    code, _, err = run(
        "-e",
        "process.on('uncaughtException', () => { throw new Error('again') }); null.x",
    )
    assert code == 7
    assert "Error: again\n" in err


def test_exit_status_of_the_command():
    assert run("-e", "process.exit(3)")[0] == 3
    assert run("-e", "process.exitCode = 4; console.log(1)") == (4, "1\n", "")
    assert run("-e", "process.stdout.write('x'); process.exit()") == (0, "x", "")


def test_print_waits_for_ticks():
    code, out, _ = run("-p", "process.nextTick(() => console.log('t')); 1")
    assert (code, out) == (0, "t\n1\n")


def test_after_exit_microtasks_run_and_ticks_do_not():
    code, out, _ = run(
        "-e",
        "process.on('exit', () => { process.nextTick(() => console.log('tick'));"
        " Promise.resolve().then(() => console.log('promise')) })",
    )
    assert (code, out) == (0, "promise\n")


def test_an_exit_listener_that_throws():
    listener = "process.on('exit', () => { throw new Error('e2') });"
    code, _, err = run("-e", listener)
    assert code == 1
    assert "Error: e2\n" in err
    code, _, err = run("-e", listener + " null.x")
    assert code == 1
    assert "TypeError: " in err
    assert "Error: e2" not in err


def test_an_unhandled_rejection_listener_that_throws():
    code, out, err = run(
        "-e",
        "process.on('unhandledRejection', () => { throw new Error('ur') });"
        " process.on('uncaughtException', (e) => console.log(e.message));"
        " Promise.reject(1)",
    )
    assert (code, out, err) == (0, "ur\n", "")


@pytest.mark.parametrize(
    ("flag", "code"),
    [
        ("-p", "globalThis.Error = 5; Promise.reject(1)"),
        # -e loads the rejection's module only after the globals changed.
        ("-e", "globalThis.Error = 5; Promise.reject(1)"),
        ("-e", "globalThis.Error = 5; globalThis.String = 0; Promise.reject(Symbol())"),
        ("-p", "Promise.reject({ get [Symbol.toStringTag]() { throw 1 } })"),
        (
            "-p",
            "({ [Symbol.for('nodejs.util.inspect.custom')]() { throw new Error('i') } })",
        ),
    ],
)
def test_no_traceback(flag, code):
    status, _, err = run(flag, code)
    assert status == 1
    assert "Traceback" not in err
    assert err.endswith("Node.js v26.15.0\n")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_ctrl_c_ends_quietly():
    code = "console.log('ready'); setInterval(() => {}, 100)"
    with subprocess.Popen(
        [sys.executable, "-u", "-m", "fastenough.js", "-e", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdout.readline() == "ready\n"
            process.send_signal(signal.SIGINT)
            _, err = process.communicate(timeout=30)
        finally:
            process.kill()
    assert (process.returncode, err) == (130, "")
