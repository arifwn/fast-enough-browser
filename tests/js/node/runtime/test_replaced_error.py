"""A binding builds its errors with the realm's own ``Error``, not the global a
program may have replaced (Node 26.15.0 prints the same)."""

from __future__ import annotations

import subprocess
import sys

import pytest

CASES = [
    (
        (
            'const fs = require("fs"); globalThis.Error = 5;'
            ' fs.readFile("/nope", (e) => console.log(e.code, e.syscall))'
        ),
        "ENOENT open\n",
    ),
    (
        (
            'const fs = require("fs"); globalThis.Error = 5;'
            ' try { fs.readFileSync("/nope") } catch (e) { console.log(e.code) }'
        ),
        "ENOENT\n",
    ),
    (
        (
            'const cp = require("child_process"); globalThis.Error = 5;'
            ' try { cp.execFileSync("/nope/x") } catch (e) { console.log(e.code) }'
        ),
        "ENOENT\n",
    ),
]


@pytest.mark.parametrize(("code", "expected"), CASES)
def test_binding_errors_ignore_the_global(code, expected):
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", "-e", code],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (result.stdout, result.stderr) == (expected, "")
