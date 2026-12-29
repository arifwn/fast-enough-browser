"""``process.stdin`` and ``tty.ReadStream``, against Node (data/stdin.mjs)."""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX pipes and terminals")

_DATA = Path(__file__).parent / "data"
_CASES = json.loads((_DATA / "stdin_cases.json").read_text(encoding="utf-8"))
_NODE = json.loads((_DATA / "stdin.json").read_text(encoding="utf-8"))
_JS = [sys.executable, "-m", "fastenough.js"]


@pytest.mark.slow
@pytest.mark.parametrize("name", list(_CASES))
def test_matches_node(name, tmp_path):
    code, feed = _CASES[name]["code"], _CASES[name]["feed"]
    stdin: object = subprocess.PIPE
    if "file" in feed:
        (tmp_path / "input").write_text(feed["file"], encoding="utf-8")
        stdin = (tmp_path / "input").open("rb")
    elif feed.get("devnull"):
        stdin = subprocess.DEVNULL
    child = subprocess.Popen(
        [*_JS, "-e", code], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    out = bytearray()
    try:
        if child.stdin is not None:
            # A chunk is written once the program has had time to start, and
            # to read the one before: a slow start only joins nothing, since
            # each wait ends when something new was printed.
            chunks = feed.get("chunks", ())
            for index, chunk in enumerate(chunks):
                time.sleep(0.2)
                child.stdin.write(chunk.encode())
                child.stdin.flush()
                # After the last one the end of input may follow at once.
                if index + 1 < len(chunks) or feed.get("keepOpen"):
                    _read_more(child, out)
            if not feed.get("keepOpen"):
                child.stdin.close()
        status = child.wait(timeout=60)
        out += child.stdout.read()
        err = child.stderr.read()
    finally:
        child.kill()
        child.wait()
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None:
                stream.close()
        if "file" in feed:
            stdin.close()
    assert (out.decode(), status, err) == (
        _NODE[name]["stdout"],
        _NODE[name]["status"],
        b"",
    )


def _read_more(child: subprocess.Popen, out: bytearray) -> None:
    """Wait for output the chunk just written led to."""
    deadline = time.monotonic() + 30
    before = out.count(b"\n")
    while time.monotonic() < deadline:
        if select.select([child.stdout], [], [], 0.05)[0]:
            chunk = os.read(child.stdout.fileno(), 4096)
            if not chunk:
                return
            out.extend(chunk)
        # Past the line a timer prints before any data: that chunk's own.
        lines = out.split(b"\n")[:-1]
        if out.count(b"\n") > before and lines[-1] != b"tick before data":
            return


def test_stdin_left_blocking():
    """A pipe on standard input is as it was when the program has ended, and
    one the program does not read is never touched.
    """
    for code in (
        "console.log(1)",
        "process.stdin.on('data', () => {}); process.stdin.unref();",
        "process.stdin.on('data', () => process.stdin.destroy());",
        "process.stdin.on('data', () => process.exit());",
    ):
        read, write = os.pipe()
        try:
            os.write(write, b"x")
            subprocess.run(
                [*_JS, "-e", code],
                stdin=read,
                capture_output=True,
                check=True,
                timeout=60,
            )
            assert os.get_blocking(read), code
        finally:
            os.close(read)
            os.close(write)


# Takes the terminal on its standard input, then runs the command line.
_TAKE_TERMINAL = (
    "import fcntl, sys, termios; fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "from fastenough.js.__main__ import main; sys.exit(main())"
)

_RAW = """
const tty = require('tty');
const { stdin } = process;
console.log(stdin instanceof tty.ReadStream, stdin.isTTY, stdin.isRaw);
stdin.setRawMode(true);
console.log('raw', stdin.isRaw);
const seen = [];
stdin.setEncoding('utf8');
let ticked = false;
setTimeout(() => { ticked = true; console.log('ready'); }, 10);
stdin.on('data', (d) => {
  seen.push(d);
  if (seen.join('').includes('q')) {
    stdin.setRawMode(false);
    console.log('got', JSON.stringify(seen.join('')), ticked, stdin.isRaw);
    stdin.pause();
  }
});
"""


class _Terminal:
    def __init__(self, code: str) -> None:
        import termios

        self.master, self.slave = os.openpty()
        self.before = termios.tcgetattr(self.slave)
        self.out = bytearray()
        self.child = subprocess.Popen(
            [sys.executable, "-c", _TAKE_TERMINAL, "-e", code],
            stdin=self.slave,
            stdout=self.slave,
            stderr=self.slave,
            start_new_session=True,
            env={**os.environ, "NODE_DISABLE_COLORS": "1", "FORCE_COLOR": "0"},
        )

    def wait_for(self, text: bytes) -> None:
        deadline = time.monotonic() + 30
        while text not in self.out:
            assert time.monotonic() < deadline, bytes(self.out)
            if select.select([self.master], [], [], 0.05)[0]:
                self.out.extend(os.read(self.master, 4096))

    def close(self) -> None:
        self.child.kill()
        self.child.wait()
        os.close(self.master)
        os.close(self.slave)


@pytest.fixture
def terminal():
    made: list[_Terminal] = []

    def make(code: str) -> _Terminal:
        made.append(_Terminal(code))
        return made[-1]

    yield make
    for item in made:
        item.close()


@pytest.mark.slow
def test_raw_mode_on_a_terminal(terminal):
    import termios

    term = terminal(_RAW)
    term.wait_for(b"ready")
    assert termios.tcgetattr(term.slave) != term.before
    os.write(term.master, b"a\x03q")  # raw: Ctrl+C is a character, no newline
    term.wait_for(b"got")
    term.wait_for(b"false\r\n" if b"\r\n" in term.out else b"false\n")
    assert term.child.wait(timeout=30) == 0
    assert termios.tcgetattr(term.slave) == term.before
    assert os.get_blocking(term.slave)
    text = term.out.replace(b"\r", b"")
    assert b"true true false\nraw true\n" in text
    assert b'got "a\\u0003q" true false\n' in text


@pytest.mark.slow
def test_the_terminal_is_given_back_when_the_program_ends_raw(terminal):
    import termios

    term = terminal("process.stdin.setRawMode(true); console.log('end');")
    term.wait_for(b"end")
    assert term.child.wait(timeout=30) == 0
    assert termios.tcgetattr(term.slave) == term.before


@pytest.mark.slow
def test_a_line_and_end_of_file_from_a_terminal(terminal):
    term = terminal(
        "process.stdin.on('data', (d) => console.log('data', d.length));"
        "process.stdin.on('end', () => console.log('end'));"
        "setTimeout(() => console.log('ready'), 10);"
    )
    term.wait_for(b"ready")
    os.write(term.master, b"hello\n")
    term.wait_for(b"data 6")
    os.write(term.master, b"\x04")  # Ctrl+D
    term.wait_for(b"end")
    assert term.child.wait(timeout=30) == 0
