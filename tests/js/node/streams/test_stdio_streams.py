"""Tests for ``process.stdin``/``stdout``/``stderr``, ``tty`` streams,
``Hash``/``Hmac`` streams, and lazy loading of ``stream`` on startup.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import select
import subprocess
import sys
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime


def test_stdin_pipe_to_stdout_subprocess() -> None:
    payload = "line1\nline2\n" + ("chunk-" * 15000)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "fastenough.js",
            "-e",
            "process.stdin.pipe(process.stdout);",
        ],
        input=payload,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert (proc.returncode, proc.stderr, proc.stdout) == (0, "", payload)


def test_stdin_file_to_stdout_subprocess(tmp_path: Path) -> None:
    infile = tmp_path / "input.txt"
    payload = "alpha\nbeta\ngamma\n"
    infile.write_text(payload, encoding="utf-8")
    with infile.open("r", encoding="utf-8") as fh:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "fastenough.js",
                "-e",
                (
                    "const chunks = [];"
                    "process.stdin.setEncoding('utf8');"
                    "process.stdin.on('data', c => chunks.push(c));"
                    "process.stdin.on('end', () => process.stdout.write(chunks.join('')));"
                ),
            ],
            stdin=fh,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    assert (proc.returncode, proc.stderr, proc.stdout) == (0, "", payload)


def test_unused_stdin_does_not_block() -> None:
    # Even with an open pipe that sends nothing and stays open until child exits,
    # a script that only inspects process.stdin.fd or ignores stdin exits at once.
    r_fd, w_fd = os.pipe()
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "fastenough.js",
                "-e",
                (
                    "const { Readable, Writable } = require('stream');"
                    "console.log(JSON.stringify(["
                    "process.stdin instanceof Readable,"
                    "process.stdout instanceof Writable,"
                    "process.stderr instanceof Writable,"
                    "process.stdin.fd"
                    "]));"
                ),
            ],
            stdin=r_fd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    finally:
        os.close(r_fd)
        os.close(w_fd)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert json.loads(proc.stdout) == [True, True, True, 0]


def test_stdout_sync_write_and_stream_not_loaded_for_console_log() -> None:
    loaded: list[str] = []
    orig = Runtime._builtin_source

    def track(self: Runtime, name: str) -> str | None:
        loaded.append(name)
        return orig(self, name)

    Runtime._builtin_source = track  # type: ignore[method-assign]
    try:
        out = io.StringIO()
        rt = Runtime(stdout=out, stderr=io.StringIO())
        rt.run_script("console.log(1)", url="[eval]")
        rt.run_loop()
        assert out.getvalue() == "1\n"
        assert "stream" not in loaded
        assert "internal/streams/writable" not in loaded
        assert "internal/streams/readable" not in loaded
    finally:
        Runtime._builtin_source = orig  # type: ignore[method-assign]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX pty")
def test_pty_tty_streams_are_stream_subclasses() -> None:
    code = """
    const tty = require('tty');
    const { Readable, Writable } = require('stream');
    console.log(JSON.stringify([
      process.stdout instanceof tty.WriteStream,
      process.stdout instanceof Writable,
      process.stderr instanceof tty.WriteStream,
      process.stderr instanceof Writable,
      process.stdin instanceof tty.ReadStream,
      process.stdin instanceof Readable,
    ]));
    """
    master, slave = os.openpty()
    proc = subprocess.Popen(
        [sys.executable, "-m", "fastenough.js", "-e", code],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        start_new_session=True,
    )
    os.close(slave)
    chunks: list[bytes] = []
    try:
        while True:
            ready, _, _ = select.select([master], [], [], 10.0)
            if not ready:
                raise TimeoutError("pty timed out")
            try:
                data = os.read(master, 4096)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
        rc = proc.wait(timeout=10.0)
    finally:
        os.close(master)
    assert rc == 0
    line = b"".join(chunks).decode("utf-8", "replace").strip().splitlines()[-1]
    assert json.loads(line) == [True, True, True, True, True, True]


def test_hash_and_hmac_transform_streams() -> None:
    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(stdout=out, stderr=err, env={})
    rt.run_script(
        """
        const crypto = require('crypto');
        const { Transform, Readable } = require('stream');
        const { pipeline } = require('stream/promises');
        (async () => {
          const h1 = crypto.createHash('sha256');
          h1.setEncoding('hex');
          let d1 = '';
          h1.on('data', c => { d1 += c; });
          h1.write('hel');
          h1.end('lo');
          await new Promise(r => h1.on('end', r));

          const hm = crypto.createHmac('sha256', 'secret');
          let d2 = '';
          hm.on('data', c => { d2 += c.toString('hex'); });
          await pipeline(Readable.from(['hel', 'lo']), hm);

          const hCopySrc = crypto.createHash('sha256');
          hCopySrc.update('hel');
          const hCopy = hCopySrc.copy();
          hCopy.end('lo');
          let d3 = '';
          hCopy.on('data', c => { d3 += c.toString('hex'); });
          await new Promise(r => hCopy.on('end', r));

          console.log(JSON.stringify({
            hashTransform: h1 instanceof Transform,
            hmacTransform: hm instanceof Transform,
            d1,
            d2,
            d3,
          }));
        })();
        """,
        url="[eval]",
    )
    assert rt.run_loop() == 0
    assert err.getvalue() == ""
    assert json.loads(out.getvalue()) == {
        "hashTransform": True,
        "hmacTransform": True,
        "d1": hashlib.sha256(b"hello").hexdigest(),
        "d2": hmac.new(b"secret", b"hello", "sha256").hexdigest(),
        "d3": hashlib.sha256(b"hello").hexdigest(),
    }
