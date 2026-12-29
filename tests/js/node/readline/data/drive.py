"""Run one terminal case on a pseudo-terminal: ``python drive.py COMMAND...``
is used by the tests and by ``generate.sh``, so that both give keys the same
way.
"""

from __future__ import annotations

import fcntl
import json
import os
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
from pathlib import Path

HERE = Path(__file__).parent

_TAKE_TERMINAL = (
    "import fcntl, os, sys, termios\n"
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
    "os.execvp(sys.argv[1], sys.argv[1:])\n"
)


def run_case(command: list[str], case: dict) -> dict:
    """What the program logged, what it wrote to the terminal, how it ended
    and whether the terminal is as it was.
    """
    master, slave = os.openpty()
    size = struct.pack("HHHH", 24, case.get("columns", 80), 0, 0)
    fcntl.ioctl(slave, termios.TIOCSWINSZ, size)
    before = termios.tcgetattr(slave)
    with tempfile.TemporaryDirectory() as directory:
        log = Path(directory) / "log"
        log.touch()
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", directory),
            "TERM": "xterm-256color",
            "LOG": str(log),
        }
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                _TAKE_TERMINAL,
                *command,
                str(HERE / "terminal.js"),
                case["mode"],
            ],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=env,
            start_new_session=True,
        )
        output = bytearray()

        def drain(quiet: float, limit: float = 20.0) -> None:
            start = last = time.monotonic()
            seen = len(output)
            while time.monotonic() - last < quiet and time.monotonic() - start < limit:
                if select.select([master], [], [], 0.02)[0]:
                    try:
                        output.extend(os.read(master, 4096))
                    except OSError:
                        return
                if len(output) != seen:
                    seen = len(output)
                    last = time.monotonic()

        def wait_for_start() -> None:
            end = time.monotonic() + 20
            while time.monotonic() < end and not output:
                drain(0.05, 0.1)

        try:
            wait_for_start()
            drain(0.3)
            for keys in case["keys"]:
                before_key = len(output)
                os.write(master, keys.encode())
                # A lone Escape waits for its timeout.
                if keys == "\x1b":
                    drain(0.9)
                    continue
                end = time.monotonic() + 3
                while len(output) == before_key and time.monotonic() < end:
                    drain(0.02, 0.05)
                    if process.poll() is not None:
                        break
                drain(0.25)
            try:
                status = process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                status = None
            drain(0.1, 1)
            restored = termios.tcgetattr(slave) == before
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.close(master)
            os.close(slave)
        lines = log.read_text("utf-8").splitlines()
    return {
        "log": [json.loads(line) for line in lines],
        "screen": output.decode("utf-8", "replace"),
        "status": status,
        "restored": restored,
    }


def main() -> None:
    cases = json.loads((HERE / "terminal_cases.json").read_text("utf-8"))
    command = sys.argv[1:]
    results = {name: run_case(command, case) for name, case in cases.items()}
    print(json.dumps(results, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
