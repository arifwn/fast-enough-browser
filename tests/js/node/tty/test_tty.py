"""Tests for ``require('tty')`` and ``process`` terminal streams."""

from __future__ import annotations

import fcntl
import io
import json
import os
import select
import signal
import struct
import subprocess
import sys
import termios
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

COLOR_CASES = json.loads(
    (Path(__file__).parent / "data" / "color_depth.json").read_text(encoding="utf-8")
)


def _run_pty_script(
    code: str,
    *,
    env_extra: dict[str, str] | None = None,
    winsize: tuple[int, int] | None = None,
) -> tuple[int, str, int]:
    """Run ``python -m fastenough.js -e code`` with stdin/stdout/stderr on a pty."""
    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    if env_extra:
        env.update(env_extra)
    master, slave = os.openpty()
    if winsize is not None:
        rows, cols = winsize
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    proc = subprocess.Popen(
        [sys.executable, "-m", "fastenough.js", "-e", code],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        start_new_session=True,
    )
    os.close(slave)
    chunks: list[bytes] = []
    try:
        while True:
            ready, _, _ = select.select([master], [], [], 10.0)
            if not ready:
                raise TimeoutError("tty pty subprocess timed out")
            try:
                data = os.read(master, 4096)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
        rc = proc.wait(timeout=10.0)
        lflag = termios.tcgetattr(master)[3]
    finally:
        os.close(master)
    return rc, b"".join(chunks).decode("utf-8", "replace"), lflag


def test_color_depth_table_matches_node():
    rt = Runtime(stdout=io.StringIO(), stderr=io.StringIO(), env={})
    got = json.loads(
        rt.run_script(
            f"""
            (() => {{
              const tty = require('tty');
              const gcd = tty.WriteStream.prototype.getColorDepth;
              const hc = tty.WriteStream.prototype.hasColors;
              const cases = {json.dumps(COLOR_CASES)};
              return JSON.stringify(cases.map((c) => ({{
                env: c.env,
                depth: gcd.call({{}}, c.env),
                has16: hc.call({{}}, 16, c.env),
                has256: hc.call({{}}, 256, c.env),
                has16m: hc.call({{}}, 16777216, c.env),
                hasDefault: hc.call({{}}, c.env),
              }})));
            }})()
            """,
            url="[eval]",
        )
    )
    assert got == COLOR_CASES


def test_has_colors_validation_and_force_color_warning():
    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(stdout=out, stderr=err, env={})
    res = json.loads(
        rt.run_script(
            """
            (() => {
              const tty = require('tty');
              const hc = tty.WriteStream.prototype.hasColors;
              const errs = [];
              for (const args of [[1], [0], [-1], ['16'], [16.5], [null]]) {
                try {
                  hc.apply({}, args);
                } catch (e) {
                  errs.push([e.code, e.name]);
                }
              }
              const warnings = [];
              process.on('warning', (w) => warnings.push(w.message));
              tty.WriteStream.prototype.getColorDepth.call({}, { FORCE_COLOR: '1', NO_COLOR: '1' });
              return JSON.stringify({ errs, warnings });
            })()
            """,
            url="[eval]",
        )
    )
    rt.run_loop()
    assert res["errs"] == [
        ["ERR_OUT_OF_RANGE", "RangeError"],
        ["ERR_OUT_OF_RANGE", "RangeError"],
        ["ERR_OUT_OF_RANGE", "RangeError"],
        ["ERR_INVALID_ARG_TYPE", "TypeError"],
        ["ERR_OUT_OF_RANGE", "RangeError"],
        ["ERR_INVALID_ARG_TYPE", "TypeError"],
    ]
    assert "NO_COLOR" in err.getvalue() or "NO_COLOR" in str(res["warnings"])


def test_cursor_functions_and_errors():
    rt = Runtime(stdout=io.StringIO(), stderr=io.StringIO(), env={})
    res = json.loads(
        rt.run_script(
            """
            (() => {
              const tty = require('tty');
              const proto = tty.WriteStream.prototype;
              const writes = [];
              const cbs = [];
              const fake = {
                write(data, cb) {
                  writes.push(data);
                  if (cb) process.nextTick(cb);
                  return true;
                },
              };
              proto.clearLine.call(fake, -1, () => cbs.push('cl-1'));
              proto.clearLine.call(fake, 0);
              proto.clearLine.call(fake, 1);
              proto.clearScreenDown.call(fake, () => cbs.push('csd'));
              proto.cursorTo.call(fake, 3, () => cbs.push('ct1'));
              proto.cursorTo.call(fake, 3, 5, () => cbs.push('ct2'));
              proto.cursorTo.call(fake, undefined, undefined, () => cbs.push('ctnoop'));
              proto.moveCursor.call(fake, 2, -3);
              proto.moveCursor.call(fake, -2, 3);
              proto.moveCursor.call(fake, 0, 0, () => cbs.push('mc0'));

              const errs = [];
              for (const fn of [
                () => proto.cursorTo.call(fake, undefined, 1),
                () => proto.cursorTo.call(fake, NaN, 1),
                () => proto.cursorTo.call(fake, 1, NaN),
                () => proto.clearLine.call(fake, 0, 123),
                () => proto.clearScreenDown.call(fake, 123),
                () => proto.moveCursor.call(fake, 1, 1, 123),
              ]) {
                try { fn(); } catch (e) { errs.push([e.code, e.name]); }
              }
              globalThis.__ttyCbs = cbs;
              return JSON.stringify({ writes, errs });
            })()
            """,
            url="[eval]",
        )
    )
    assert res["writes"] == [
        "\x1b[1K",
        "\x1b[2K",
        "\x1b[0K",
        "\x1b[0J",
        "\x1b[4G",
        "\x1b[6;4H",
        "\x1b[2C\x1b[3A",
        "\x1b[2D\x1b[3B",
    ]
    assert res["errs"] == [
        ["ERR_INVALID_CURSOR_POS", "TypeError"],
        ["ERR_INVALID_ARG_VALUE", "TypeError"],
        ["ERR_INVALID_ARG_VALUE", "TypeError"],
        ["ERR_INVALID_ARG_TYPE", "TypeError"],
        ["ERR_INVALID_ARG_TYPE", "TypeError"],
        ["ERR_INVALID_ARG_TYPE", "TypeError"],
    ]
    rt.run_loop()
    assert json.loads(
        rt.run_script("JSON.stringify(globalThis.__ttyCbs)", url="[eval]")
    ) == [
        "cl-1",
        "csd",
        "ct1",
        "ct2",
        "ctnoop",
        "mc0",
    ]


def test_isatty_files_pipes_and_bad_fds(tmp_path):
    file_path = tmp_path / "f.txt"
    file_path.write_text("x", encoding="utf-8")
    r_fd, w_fd = os.pipe()
    try:
        rt = Runtime(stdout=io.StringIO(), stderr=io.StringIO(), stdin=io.StringIO())
        res = json.loads(
            rt.run_script(
                f"""
                (() => {{
                  const tty = require('tty');
                  const fs = require('fs');
                  const ffd = fs.openSync({json.dumps(str(file_path))}, 'r');
                  const out = {{
                    file: tty.isatty(ffd),
                    pipeR: tty.isatty({r_fd}),
                    pipeW: tty.isatty({w_fd}),
                    stdio: [tty.isatty(0), tty.isatty(1), tty.isatty(2)],
                    bad: [
                      tty.isatty(-1), tty.isatty(99999), tty.isatty('1'),
                      tty.isatty(1.5), tty.isatty(NaN), tty.isatty(null),
                      tty.isatty(undefined), tty.isatty(true),
                    ],
                  }};
                  fs.closeSync(ffd);
                  out.closed = tty.isatty(ffd);
                  const errs = [];
                  for (const fn of [
                    () => new tty.WriteStream(-1),
                    () => new tty.WriteStream('x'),
                    () => new tty.WriteStream(ffd),
                    () => new tty.ReadStream(99999),
                  ]) {{
                    try {{ fn(); }} catch (e) {{ errs.push([e.code, e.name]); }}
                  }}
                  out.errs = errs;
                  out.procNotTty = [
                    process.stdout instanceof tty.WriteStream,
                    process.stderr instanceof tty.WriteStream,
                    process.stdout.isTTY,
                  ];
                  return JSON.stringify(out);
                }})()
                """,
                url="[eval]",
            )
        )
    finally:
        os.close(r_fd)
        os.close(w_fd)

    assert res == {
        "file": False,
        "pipeR": False,
        "pipeW": False,
        "stdio": [False, False, False],
        "bad": [False] * 8,
        "closed": False,
        "errs": [
            ["ERR_INVALID_FD", "RangeError"],
            ["ERR_INVALID_FD", "RangeError"],
            ["ERR_TTY_INIT_FAILED", "SystemError"],
            ["ERR_TTY_INIT_FAILED", "SystemError"],
        ],
        "procNotTty": [False, False, None],
    }


def test_pty_streams_window_size_and_raw_mode_restored():
    code = """
    const tty = require('tty');
    const out = {
      isatty: [tty.isatty(0), tty.isatty(1), tty.isatty(2)],
      stdoutInstance: process.stdout instanceof tty.WriteStream,
      stderrInstance: process.stderr instanceof tty.WriteStream,
      stdinInstance: process.stdin instanceof tty.ReadStream,
      isTTY: [process.stdout.isTTY, process.stderr.isTTY, process.stdin.isTTY],
      cols: process.stdout.columns,
      rows: process.stdout.rows,
      win: process.stdout.getWindowSize(),
      depth: process.stdout.getColorDepth({ TERM: 'xterm-256color' }),
      has256: process.stdout.hasColors(256, { TERM: 'xterm-256color' }),
      isRawBefore: process.stdin.isRaw,
    };
    const ret = process.stdin.setRawMode(true);
    out.rawReturnedSelf = ret === process.stdin;
    out.isRawAfter = process.stdin.isRaw;
    try {
      process.stdin.setRawMode('invalid');
    } catch (e) {
      out.badRawErr = e.code;
    }
    console.log(JSON.stringify(out));
    """
    rc, output, lflag = _run_pty_script(code, winsize=(33, 99))
    assert rc == 0
    data = json.loads(output.strip().splitlines()[-1])
    assert data == {
        "isatty": [True, True, True],
        "stdoutInstance": True,
        "stderrInstance": True,
        "stdinInstance": True,
        "isTTY": [True, True, True],
        "cols": 99,
        "rows": 33,
        "win": [99, 33],
        "depth": 8,
        "has256": True,
        "isRawBefore": False,
        "rawReturnedSelf": True,
        "isRawAfter": True,
        "badRawErr": "ERR_INVALID_ARG_VALUE",
    }
    # ICANON and ECHO must be restored on exit even though setRawMode(false) was not called.
    assert lflag & termios.ICANON
    assert lflag & termios.ECHO


def test_tty_not_loaded_until_needed():
    loaded: list[str] = []
    orig = Runtime._builtin_source

    def track(self: Runtime, name: str) -> str | None:
        loaded.append(name)
        return orig(self, name)

    Runtime._builtin_source = track  # type: ignore[method-assign]
    try:
        rt1 = Runtime(stdout=io.StringIO(), stderr=io.StringIO())
        rt1.run_script("console.log(1)", url="[eval]")
        assert "tty" not in loaded

        loaded.clear()
        rt2 = Runtime(stdout=io.StringIO(), stderr=io.StringIO())
        rt2.run_script("process.env.X = '1'; process.stdout.write('ok')", url="[eval]")
        assert "tty" not in loaded
    finally:
        Runtime._builtin_source = orig  # type: ignore[method-assign]


# What Node 26.15.0 writes for `console.error(3, "s"); console.log({a: 1})`
# to pipes: FORCE_COLOR colours a pipe too, unless NO_COLOR,
# NODE_DISABLE_COLORS or TERM=dumb is set.
_PLAIN = "3 s\n{ a: 1 }\n"
_COLOURED = "\x1b[33m3\x1b[39m s\n{ a: \x1b[33m1\x1b[39m }\n"


@pytest.mark.slow
@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, _PLAIN),
        ({"FORCE_COLOR": "0"}, _PLAIN),
        ({"FORCE_COLOR": "1"}, _COLOURED),
        ({"FORCE_COLOR": ""}, _COLOURED),
        ({"FORCE_COLOR": "3"}, _COLOURED),
        ({"FORCE_COLOR": "false"}, _PLAIN),
        ({"NO_COLOR": "1", "FORCE_COLOR": "1"}, _PLAIN),
        ({"TERM": "dumb", "FORCE_COLOR": "1"}, _PLAIN),
        ({"NODE_DISABLE_COLORS": "1", "FORCE_COLOR": "1"}, _PLAIN),
    ],
)
def test_console_colours_a_pipe_under_force_color(env, expected):
    base = {
        k: v
        for k, v in os.environ.items()
        if k not in ("FORCE_COLOR", "NO_COLOR", "NODE_DISABLE_COLORS")
    }
    base["TERM"] = "xterm-256color"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "fastenough.js",
            "-e",
            'console.error(3, "s"); console.log({a: 1})',
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={**base, **env},
        text=True,
        check=True,
    )
    assert result.stdout == expected


def test_raw_mode_keeps_output_processing_and_sigterm_gives_the_terminal_back():
    rc, out, lflag = _run_pty_script(
        "process.stdin.setRawMode(true); console.log('one'); console.log('two');"
        "setInterval(() => {}, 1000);"
        "require('child_process').execFileSync('kill', [String(process.pid)]);"
    )
    assert "one\r\ntwo\r\n" in out
    assert rc == -signal.SIGTERM
    assert lflag & termios.ICANON
    assert lflag & termios.ECHO
