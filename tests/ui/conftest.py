"""A real pseudo-terminal for the terminal layer's tests, and the ``net``
servers for the headless commands."""

import importlib.util
import os
import select
import struct
import threading
import time
from pathlib import Path

import pytest


class Pty:
    """Both ends of a pseudo-terminal; tests read and write the master."""

    def __init__(self, rows=10, columns=40):
        self.master, self.slave = os.openpty()
        self.data = b""
        self.resize(rows, columns)

    def resize(self, rows, columns, xpixels=0, ypixels=0):
        import fcntl
        import termios

        fcntl.ioctl(
            self.master,
            termios.TIOCSWINSZ,
            struct.pack("HHHH", rows, columns, xpixels, ypixels),
        )

    def attributes(self):
        import termios

        return termios.tcgetattr(self.slave)

    def read(self, timeout=0.05):
        """What was written to the terminal since the last read."""
        chunks = []
        while select.select([self.master], [], [], timeout)[0]:
            chunks.append(os.read(self.master, 65536))
            timeout = 0.02
        data = b"".join(chunks)
        self.data += data
        return data

    def read_until(self, needle, timeout=10.0, start=0):
        """Read until ``needle`` appears after offset ``start``; return the end."""
        deadline = time.monotonic() + timeout
        while True:
            found = self.data.find(needle, start)
            if found >= 0:
                return found + len(needle)
            if time.monotonic() > deadline:
                raise AssertionError(f"{needle!r} not written: {self.data[start:]!r}")
            self.read()

    def send(self, data):
        os.write(self.master, data)

    def close(self):
        os.close(self.master)
        os.close(self.slave)


@pytest.fixture(autouse=True)
def _state_home(tmp_path, monkeypatch):
    """A shell under test keeps its download list here, never in the real
    home (shells on a pseudo-terminal inherit the environment)."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


@pytest.fixture
def pty_factory():
    pytest.importorskip("termios")
    made = []

    def make(rows=10, columns=40):
        made.append(Pty(rows, columns))
        return made[-1]

    yield make
    for pty in made:
        pty.close()


@pytest.fixture
def pty(pty_factory):
    return pty_factory()


_SOURCE = Path(__file__).parents[1] / "net" / "conftest.py"
_spec = importlib.util.spec_from_file_location("ui_net_servers", _SOURCE)
assert _spec is not None
assert _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

server = _module.server


@pytest.fixture
def held(server):
    """``held(path, body, content_type)`` is served only after ``set()`` of
    the event it returns."""
    made = []

    def make(path, body, content_type):
        released = threading.Event()

        def route(handler):
            released.wait(30)
            handler.send_response_only(200)
            handler.send_header("Content-Type", content_type)
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        server.routes[path] = route
        made.append(released)
        return released

    yield make
    for released in made:
        released.set()
