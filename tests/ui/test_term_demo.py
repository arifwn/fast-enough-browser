"""The demo in a pseudo-terminal: keys and a resize in, frames out."""

import codecs
import os
import re
import signal
import subprocess
import sys
import time

import pytest

from fastenough.renderer.fonts.metrics import char_cell_width

pytestmark = pytest.mark.skipif(os.name != "posix", reason="needs a pseudo-terminal")

_SEQUENCE = re.compile(r"\x1b\[([0-9;?<>=$]*)([@-~])|\x1b_[^\x1b]*\x1b\\|\r|\n")


class Terminal:
    """Just enough of a terminal to see the frames: moves, clears and text."""

    def __init__(self, pty):
        self.pty = pty
        self.done = 0
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.cells = {}
        self.row = self.column = 0
        self.cursor_shown = True

    def update(self):
        self.pty.read()
        text = self.decoder.decode(self.pty.data[self.done :])
        self.done = len(self.pty.data)
        position = 0
        for match in _SEQUENCE.finditer(text):
            self._print(text[position : match.start()])
            position = match.end()
            self._sequence(match.group(1), match.group(2))
        self._print(text[position:])

    def _print(self, text):
        for char in text:
            self.cells[self.row, self.column] = char
            width = char_cell_width(char)
            if width == 2:
                self.cells[self.row, self.column + 1] = ""
            self.column += width

    def _sequence(self, parameters, final):
        numbers = [int(n) for n in re.findall(r"\d+", parameters or "")]
        if final == "H":
            self.row, self.column = ([n - 1 for n in numbers] + [0, 0])[:2]
        elif final == "G":
            self.column = numbers[0] - 1
        elif final == "J":
            self.cells.clear()
        elif final == "K":
            self.cells = {k: v for k, v in self.cells.items() if k[0] != self.row}
        elif parameters == "?25":
            self.cursor_shown = final == "h"

    def line(self, row, columns=60):
        return "".join(self.cells.get((row, c), " ") for c in range(columns))

    def wait(self, check, timeout=10.0):
        deadline = time.monotonic() + timeout
        while True:
            self.update()
            if check(self):
                return
            if time.monotonic() > deadline:
                screen = "\n".join(self.line(row) for row in range(14))
                raise AssertionError(f"not on the screen:\n{screen}")

    def wait_for(self, row, text):
        self.wait(lambda terminal: text in terminal.line(row))


@pytest.fixture
def demo(pty_factory):
    pty = pty_factory(10, 60)
    before = pty.attributes()
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("NO_COLOR", "TMUX", "COLORTERM", "WT_SESSION")
    }
    env["TERM"] = "xterm-256color"
    process = subprocess.Popen(
        [sys.executable, "-m", "fastenough.ui.term.demo"],
        stdin=pty.slave,
        stdout=pty.slave,
        stderr=subprocess.PIPE,
        env=env,
        process_group=0,
    )
    try:
        pty.read_until(b"\x1b[c", timeout=30)
        pty.send(b"\x1b[?62c")
        yield pty, Terminal(pty), process, before
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stderr.close()


def finish(pty, process, before):
    assert process.wait(timeout=10) == 0
    pty.read()
    assert process.stderr.read() == b""
    tail = pty.data[pty.data.rfind(b"\x1b[?2004l") - 100 :]
    for sequence in (b"?1049l", b"?25h", b"?7h", b"?1006l"):
        assert b"\x1b[" + sequence in tail
    assert pty.attributes() == before


@pytest.mark.slow
def test_demo(demo):
    pty, terminal, process, before = demo
    terminal.wait_for(0, "URL: https://example.org/")
    terminal.wait_for(1, "Section 1")
    terminal.wait_for(9, "Loading 1 https://example.org/")
    terminal.wait_for(9, "Loading 3")  # the timer
    assert b"38;5;" in pty.data

    pty.send(b"j")
    terminal.wait_for(2, "line 1.1: the quick brown fox, \u6f22\u5b57")
    pty.send(b"\x1b[<65;5;5M")  # the wheel
    terminal.wait_for(1, "line 1.3")

    pty.resize(14, 50)
    process.send_signal(signal.SIGWINCH)
    terminal.wait_for(13, "Loading")
    terminal.wait(lambda t: "line 2.3" in t.line(12))

    pty.send(b"s")
    terminal.wait_for(3, "red")
    pty.send(b"\x1b[B\x1b[B\r")
    terminal.wait_for(13, "chose yellow")

    pty.send(b"?")
    terminal.wait_for(0, "Help")
    terminal.wait_for(1, "Ctrl+L")
    pty.send(b"\x1b")  # Escape alone, told apart by the timeout
    terminal.wait_for(0, "URL:")

    pty.send(b"g")
    terminal.wait(lambda t: t.cursor_shown)
    pty.send(b"\x15\x1b[200~example.com/\npath\x1b[201~")
    terminal.wait_for(0, "URL: example.com/path")
    pty.send(b"\r")
    terminal.wait_for(13, "submitted")
    terminal.wait(lambda t: not t.cursor_shown)

    pty.send(b"q")
    finish(pty, process, before)


def test_demo_ends_on_sigterm(demo):
    pty, terminal, process, before = demo
    terminal.wait_for(0, "URL:")
    process.send_signal(signal.SIGTERM)
    finish(pty, process, before)


def test_demo_needs_a_terminal():
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.ui.term.demo"],
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=30,
    )
    assert result.returncode == 1
    assert b"needs a terminal" in result.stderr
