"""Output to a pipe shows while the program waits, as Node writes at once
(the loop flushes before it blocks)."""

from __future__ import annotations

import selectors
import subprocess
import sys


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
