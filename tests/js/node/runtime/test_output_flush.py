"""Output to a pipe shows while the program waits, as Node writes at once
(the loop flushes before it blocks)."""

from __future__ import annotations

import os
import selectors
import subprocess
import sys

import pytest


def test_piped_output_shows_while_waiting():
    # Only stdout: writing to stderr flushes stdout anyway.
    code = (
        "console.log('first'); setTimeout(() => console.log('second'), 300);"
        " setTimeout(() => {}, 5000)"
    )
    with subprocess.Popen(
        [sys.executable, "-m", "fastenough.js", "-e", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            lines = []
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while len(lines) < 2:
                    ready = selector.select(timeout=4)
                    assert ready, f"nothing within 4 s of the 5 s wait: {lines}"
                    lines.append(process.stdout.readline())
            assert lines == [b"first\n", b"second\n"]
            assert process.poll() is None  # still waiting on its timer
        finally:
            process.kill()


ORDER = [
    (
        "console.log('a'); require('fs').writeSync(1, 'b\\n'); console.log('c')",
        "a\nb\nc\n",
    ),
    (
        (
            "console.log('a'); require('child_process').execSync('echo b',"
            " { stdio: 'inherit' }); console.log('c')"
        ),
        "a\nb\nc\n",
    ),
    ("console.log('o'); console.error('e'); console.log('o2')", "o\ne\no2\n"),
]


@pytest.mark.parametrize(("code", "expected"), ORDER)
def test_order_with_other_writers(code, expected):
    """As Node: each write reaches the fd at once, before what the program
    or a child writes there itself (Node 26.15.0 prints the same)."""
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", "-e", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=60,
        check=False,
    )
    assert result.stdout.decode() == expected


def test_busy_program_shows_output_before_a_kill():
    code = "console.log('a'); while (true) {}"
    with subprocess.Popen(
        [sys.executable, "-m", "fastenough.js", "-e", code], stdout=subprocess.PIPE
    ) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                assert selector.select(timeout=10)
                assert process.stdout.readline() == b"a\n"
        finally:
            process.kill()


@pytest.mark.parametrize(
    ("code", "status", "text"),
    [
        ("setInterval(() => console.log(1), 20)", 1, "Error: write EPIPE"),
        (
            "setInterval(() => process.stdout.write('x\\n'), 20)",
            1,
            "Error: write EPIPE",
        ),
        (
            (
                "process.stdout.on('error', (e) => { console.error('handled', e.code);"
                " process.exit(0) }); setInterval(() => console.log(1), 20)"
            ),
            0,
            "handled EPIPE",
        ),
    ],
)
def test_closed_pipe_is_epipe(code, status, text):
    """A reader that went away (`| head -1`): Node's `write EPIPE` on the
    stream, which ends the program unless it is handled."""
    read, write = os.pipe()
    with subprocess.Popen(
        [sys.executable, "-m", "fastenough.js", "-e", code],
        stdout=write,
        stderr=subprocess.PIPE,
    ) as process:
        os.close(write)
        with os.fdopen(read, "rb") as reader:
            assert reader.readline() != b""
        try:
            _, err = process.communicate(timeout=30)
        finally:
            process.kill()
    assert process.returncode == status
    assert text in err.decode()
