"""Tests for ``fastenough.js.node.repl`` and the REPL CLI."""

from __future__ import annotations

import io
import os
import select
import subprocess
import sys
import time

import pytest

from fastenough.js.node import Runtime
from fastenough.js.node.repl import (
    CTRL_C_EXIT_HINT,
    HELP_TEXT,
    ReplSession,
    is_incomplete_input,
    start_repl,
)
from fastenough.js.node.runtime import NODE_VERSION


def _make_session(*, colors: bool = False, cwd: str | None = None):
    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(stdout=out, stderr=err, cwd=cwd, env={"NODE_REPL_HISTORY": ""})
    return ReplSession(rt, colors=colors), out, err


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("1 +", True),
        ("(", True),
        ("[1,", True),
        ("{ a: 1", True),
        ("{\n  a: 1,\n  b: 2", True),
        ("function f() {", True),
        ("if (true) {", True),
        ("`hello", True),
        ("`hello ${1", True),
        ("/*", True),
        ("const x =", True),
        ("for (let i = 0; i < 3; i++)", True),
        ("await Promise.resolve(", True),
        ('"abc\\', True),
        ("1 + 2", False),
        ("1 + )", False),
        ("const 123 =", False),
        ("{ a: 1 }", False),
        ("{ a: 1, b: 2 }", False),
        ("", False),
        ("   \n  ", False),
        ('"abc', False),
    ],
)
def test_is_incomplete_input(source, expected):
    rt = Runtime(env={})
    assert is_incomplete_input(rt.realm, source) is expected


def test_eval_underscore_errors_and_lexical_persistence():
    session, out, _ = _make_session()
    assert session.feed_line("1 + 2") == "3"
    assert session.feed_line("_") == "3"
    assert session.feed_line("let a = 10") == "undefined"
    assert session.feed_line("a + 5") == "15"
    redecl = session.feed_line("let a = 20")
    assert redecl is not None
    assert redecl.startswith("Uncaught SyntaxError:")
    assert session.feed_line("a") == "10"

    err_out = session.feed_line("throw new Error('x')")
    assert err_out is not None
    assert err_out.startswith("Uncaught Error: x\n")
    assert session.feed_line("throw 'x'") == "Uncaught 'x'"
    # `_` was not overwritten by errors.
    assert session.feed_line("_") == "10"
    assert session.feed_line("_error") == "'x'"
    assert session.feed_line("_error.length") == "1"
    assert session.feed_line("_") == "1"

    # Assigning `_` / `_error` disables automatic updates.
    assert session.feed_line("_ = 99") == "99"
    assert "Expression assignment to _ now disabled." in out.getvalue()
    assert session.feed_line("1 + 1") == "2"
    assert session.feed_line("_") == "99"

    assert session.feed_line("_error = 5") == "5"
    assert "Expression assignment to _error now disabled." in out.getvalue()
    session.feed_line("throw new Error('z')")
    assert session.feed_line("_error") == "5"


def test_object_literals_continuation_and_builtin_globals():
    session, _, _ = _make_session()
    assert session.feed_line("{ a: 1 }") == "{ a: 1 }"
    assert session.feed_line("{ a: 1, b: 2 }") == "{ a: 1, b: 2 }"

    assert session.feed_line("1 +") is None
    assert session.prompt == "... "
    assert session.feed_line("2") == "3"
    assert session.prompt == "> "

    assert session.feed_line("Object.keys(globalThis).includes('path')") == "false"
    assert session.feed_line("path.join('a', 'b')") == "'a/b'"
    assert session.feed_line("assert.strictEqual(1, 1)") == "undefined"
    assert session.feed_line("typeof string_decoder.StringDecoder") == "'function'"


def test_top_level_await_and_loop():
    session, out, _ = _make_session()
    assert session.feed_line("await Promise.resolve(42)") == "42"
    assert session.feed_line("const t = await Promise.resolve(9)") == "undefined"
    assert session.feed_line("t + 1") == "10"
    assert (
        session.feed_line(
            "const { x, y } = await Promise.resolve({ x: 3, y: 4 }); x + y"
        )
        == "7"
    )
    assert (
        session.feed_line("await new Promise((r) => setTimeout(() => r(99), 0))")
        == "99"
    )
    rej = session.feed_line("await Promise.reject(new Error('async boom'))")
    assert rej is not None
    assert rej.startswith("Uncaught Error: async boom")

    # Microtasks and nextTicks run after each input.
    session.feed_line(
        "Promise.resolve().then(() => console.log('micro'));"
        "process.nextTick(() => console.log('tick'));"
    )
    assert out.getvalue().splitlines() == ["tick", "micro"]

    # Non-awaited rejection prints without crashing the session.
    unhandled = session.feed_line("Promise.reject(1)")
    assert unhandled == "Promise { <rejected> 1 }"
    assert session.feed_line("2 + 2") == "4"


def test_timers_fire_on_next_line_with_clock():
    session, out, _ = _make_session()
    now = [1000.0]
    session.runtime.loop.clock = lambda: now[0]
    session.feed_line("setTimeout(() => console.log('fired'), 50)")
    assert "fired" not in out.getvalue()
    now[0] = 1060.0
    session.feed_line("1")
    assert "fired\n" in out.getvalue()


def test_dot_commands_and_sigint(tmp_path):
    session, out, _ = _make_session(cwd=str(tmp_path))
    assert session.feed_line(".help") == HELP_TEXT
    assert session.feed_line(".nope") == "Invalid REPL keyword"

    # .break clears continuation buffer.
    assert session.feed_line("1 +") is None
    assert session.feed_line(".break") is None
    assert session.prompt == "> "

    # .editor mode.
    enter = session.feed_line(".editor")
    assert enter is not None
    assert "Entering editor mode" in enter
    assert session.feed_line("const ed = 10") is None
    assert session.feed_line("ed * 2") is None
    assert session.finish_editor() == "20"

    # .load and .save
    sample = tmp_path / "sample.js"
    sample.write_text("const loaded = 77;\nloaded + 1\n", encoding="utf-8")
    assert session.feed_line(".load sample.js") == "78"
    assert session.feed_line(".load missing.js") == "Failed to load: missing.js"
    assert session.feed_line(".load") == 'The "file" argument must be specified'

    assert session.feed_line(".save out.js") == "Session saved to: out.js"
    saved = (tmp_path / "out.js").read_text(encoding="utf-8")
    assert "ed * 2" in saved
    assert "loaded + 1" in saved
    assert session.feed_line(".save") == 'The "file" argument must be specified'

    # Ctrl+C handling.
    session.feed_line("1 +")
    exit_now, msg = session.handle_sigint()
    assert (exit_now, msg) == (False, "")
    assert session.buffer == []

    exit_now, msg = session.handle_sigint()
    assert (exit_now, msg) == (False, CTRL_C_EXIT_HINT)
    exit_now, msg = session.handle_sigint()
    assert (exit_now, msg) == (True, "")

    session.feed_line(".exit")
    assert session.finished is True
    assert out.getvalue()  # echoed loaded file lines


def test_in_process_start_repl_piped_streams():
    stdin = io.StringIO("1 + 2\n_\n.exit\n")
    stdout = io.StringIO()
    stderr = io.StringIO()
    rt = Runtime(
        stdin=stdin, stdout=stdout, stderr=stderr, env={"NODE_REPL_HISTORY": ""}
    )
    rc = start_repl(runtime=rt)
    assert rc == 0
    assert stderr.getvalue() == ""
    assert stdout.getvalue() == (
        f"Welcome to Node.js v{NODE_VERSION}.\n"
        'Type ".help" for more information.\n'
        "> 3\n> 3\n> "
    )


# The child takes the pseudo-terminal as its controlling terminal (so that
# Ctrl+C is SIGINT), then runs the command line as ``python -m`` does.
_TAKE_TERMINAL = (
    "import fcntl, runpy, sys, termios; "
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "sys.argv[0] = 'fastenough.js'; "
    "runpy.run_module('fastenough.js', run_name='__main__', alter_sys=True)"
)


def _run_pty(
    inputs: list[bytes],
    *,
    args: tuple[str, ...] = (),
    env_extra: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Drive ``python -m fastenough.js`` in a pseudo-terminal with read timeouts."""
    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    env.setdefault("NODE_REPL_HISTORY", "")
    if env_extra:
        env.update(env_extra)
    # os.openpty and Popen, not pty.fork: forking a threaded process (an
    # xdist worker) warns, and warnings are errors here.
    master, slave = os.openpty()
    proc = subprocess.Popen(
        [sys.executable, "-c", _TAKE_TERMINAL, *args],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        start_new_session=True,
    )
    os.close(slave)

    out = bytearray()

    def drain(timeout: float = 0.6) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                out.extend(chunk)
                end = time.monotonic() + 0.15

    def wait_for_prompt(timeout: float) -> None:
        # Under load the REPL may start or answer late: wait for a prompt
        # (or, inside .editor, which prints none, for the timeout).
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if out.endswith((b"> ", b"... ")):
                return
            drain(0.1)

    try:
        wait_for_prompt(15.0)
        for item in inputs:
            os.write(master, item)
            drain(0.3)
            wait_for_prompt(2.0)
        deadline = time.monotonic() + 5.0
        while True:
            if proc.poll() is not None:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("REPL subprocess timed out")
            drain(0.1)
        drain(0.2)
    except Exception:
        proc.kill()
        proc.wait()
        raise
    finally:
        os.close(master)
    rc = proc.returncode
    return rc, out.decode("utf-8", "replace")


@pytest.mark.slow
def test_pty_repl_session_banner_prompts_colors_and_history(tmp_path):
    hist = tmp_path / "repl_hist"
    rc, text = _run_pty(
        [
            b"1 + 2\n",
            b"1 +\n",
            b"2\n",
            b".help\n",
            b".exit\n",
        ],
        env_extra={"NODE_REPL_HISTORY": str(hist), "HOME": str(tmp_path)},
    )
    assert rc == 0
    assert f"Welcome to Node.js v{NODE_VERSION}." in text
    assert 'Type ".help" for more information.' in text
    assert "> " in text
    assert "... " in text
    # TTY output uses ANSI colors (\x1b[33m for numbers).
    assert "\x1b[33m3\x1b[39m" in text
    assert ".break    Sometimes you get stuck, this gets you out" in text
    assert hist.is_file()
    assert "1 + 2" in hist.read_text(encoding="utf-8")


@pytest.mark.slow
def test_pty_ctrl_c_twice_exits_and_editor_ctrl_d(tmp_path):
    rc1, text1 = _run_pty(
        [
            b"\x03",
            b"\x03",
        ],
        env_extra={"NO_COLOR": "1", "NODE_REPL_HISTORY": "", "HOME": str(tmp_path)},
    )
    assert rc1 == 0
    assert CTRL_C_EXIT_HINT in text1

    rc2, text2 = _run_pty(
        [
            b".editor\n",
            b"const v = 21\n",
            b"v * 2\n",
            b"\x04",
            b"\x04",
        ],
        env_extra={"NO_COLOR": "1", "NODE_REPL_HISTORY": "", "HOME": str(tmp_path)},
    )
    assert rc2 == 0
    assert "// Entering editor mode" in text2
    assert "42" in text2


@pytest.mark.slow
def test_cli_interactive_flag_and_piped_stdin():
    p1 = subprocess.run(
        [sys.executable, "-m", "fastenough.js", "-i"],
        input="1 + 2\n_\n.exit\n",
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert p1.returncode == 0
    assert "> 3\n> 3\n> " in p1.stdout

    p2 = subprocess.run(
        [sys.executable, "-m", "fastenough.js"],
        input="console.log(1)\n",
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert (p2.returncode, p2.stdout, p2.stderr) == (0, "1\n", "")


def _open_repl_pty(tmp_path) -> tuple[int, subprocess.Popen[bytes]]:
    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    env["NODE_REPL_HISTORY"] = ""
    env["NO_COLOR"] = "1"
    env["HOME"] = str(tmp_path)
    master, slave = os.openpty()
    proc = subprocess.Popen(
        [sys.executable, "-c", _TAKE_TERMINAL],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        start_new_session=True,
    )
    os.close(slave)
    return master, proc


def _drain_pty(master: int, out: bytearray, timeout: float) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ready, _, _ = select.select([master], [], [], 0.03)
        if ready:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            out.extend(chunk)


def _wait_prompt_pty(master: int, out: bytearray, timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if out.endswith(b"> "):
            return
        ready, _, _ = select.select([master], [], [], 0.05)
        if ready:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            out.extend(chunk)


@pytest.mark.slow
def test_pty_timer_and_interval_fire_while_waiting_at_prompt(tmp_path):
    master, proc = _open_repl_pty(tmp_path)
    out = bytearray()
    try:
        _wait_prompt_pty(master, out, 15.0)
        out.clear()

        # One-shot timer fires without any input after scheduling.
        os.write(master, b"setTimeout(() => console.log('hi'), 300)\n")
        _wait_prompt_pty(master, out, 5.0)
        out.clear()
        _drain_pty(master, out, 0.55)
        assert bytes(out) == b"hi\r\n"

        # 100 ms interval fires roughly 5 times in 550 ms while idle at prompt.
        os.write(
            master,
            b"let n = 0; const id = setInterval(() => console.log('tk', ++n), 100)\n",
        )
        _wait_prompt_pty(master, out, 5.0)
        out.clear()
        _drain_pty(master, out, 0.55)
        idle_text = out.decode("utf-8", "replace")
        ticks = [line for line in idle_text.splitlines() if line.startswith("tk ")]
        assert 4 <= len(ticks) <= 6, idle_text

        os.write(master, b"clearInterval(id)\n")
        _wait_prompt_pty(master, out, 5.0)

        # Throwing inside a timer prints the error and keeps the REPL alive.
        os.write(master, b"setTimeout(() => { throw new Error('boom'); }, 250)\n")
        _wait_prompt_pty(master, out, 5.0)
        out.clear()
        _drain_pty(master, out, 0.5)
        assert "Uncaught Error: boom" in out.decode("utf-8", "replace")

        os.write(master, b"2 + 2\n.exit\n")
        proc.wait(timeout=5.0)
        _drain_pty(master, out, 0.2)
        assert "4" in out.decode("utf-8", "replace")
        assert proc.returncode == 0
    except Exception:
        proc.kill()
        proc.wait()
        raise
    finally:
        os.close(master)


@pytest.mark.slow
def test_pty_timer_and_typed_line_at_same_moment(tmp_path):
    master, proc = _open_repl_pty(tmp_path)
    out = bytearray()
    try:
        _wait_prompt_pty(master, out, 15.0)
        out.clear()

        os.write(master, b"setTimeout(() => console.log('timer-hit'), 350)\n")
        _wait_prompt_pty(master, out, 5.0)
        out.clear()

        # Type partial input, let timer fire, then finish with backspace and Enter.
        os.write(master, b"1 + ")
        _drain_pty(master, out, 0.55)
        os.write(master, b"9\x7f2\n")
        _wait_prompt_pty(master, out, 5.0)
        text = out.decode("utf-8", "replace")
        assert "timer-hit" in text
        assert "3" in text

        # Timer and line in the same instant.
        out.clear()
        os.write(master, b"setTimeout(() => console.log('race'), 250)\n")
        _wait_prompt_pty(master, out, 5.0)
        out.clear()
        time.sleep(0.25)
        os.write(master, b"10 + 5\n")
        _wait_prompt_pty(master, out, 5.0)
        race_text = out.decode("utf-8", "replace")
        assert "race" in race_text
        assert "15" in race_text

        os.write(master, b".exit\n")
        proc.wait(timeout=5.0)
        assert proc.returncode == 0
    except Exception:
        proc.kill()
        proc.wait()
        raise
    finally:
        os.close(master)
