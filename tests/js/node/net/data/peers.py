"""The plain Python peers the client programs talk to. The tests and
``make.py`` (which records Node's output) both run these.
"""

from __future__ import annotations

import contextlib
import os
import socket
import struct
import tempfile
import threading
import time
from collections.abc import Callable, Iterator


def _echo(conn: socket.socket, state: dict) -> None:
    while data := conn.recv(65536):
        conn.sendall(data)


def _slow(conn: socket.socket, state: dict) -> None:
    """Reads nothing for a while, then everything, and says how much."""
    time.sleep(0.5)
    total = 0
    while data := conn.recv(65536):
        total += len(data)
    conn.sendall(str(total).encode())


def _half(conn: socket.socket, state: dict) -> None:
    """Ends its side at once, then keeps what it receives."""
    conn.sendall(b"hello")
    conn.shutdown(socket.SHUT_WR)
    received = b""
    while data := conn.recv(65536):
        received += data
    state["received"] = received
    state["done"].set()


def _report(conn: socket.socket, state: dict) -> None:
    """What the half-closing peer received, once it has all of it."""
    state["done"].wait(10)
    conn.sendall(state.get("received", b""))
    state["done"].clear()


def _reset(conn: socket.socket, state: dict) -> None:
    conn.recv(1)
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))


def _silent(conn: socket.socket, state: dict) -> None:
    while conn.recv(65536):
        pass


def _split(conn: socket.socket, state: dict) -> None:
    """A character cut between two packets."""
    euro = "€".encode()
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    conn.sendall(b"a" + euro[:1])
    time.sleep(0.2)
    conn.sendall(euro[1:] + b"b")


def _serve(
    listener: socket.socket, handle: Callable[[socket.socket, dict], None], state: dict
) -> None:
    def run(conn: socket.socket) -> None:
        with conn:
            conn.settimeout(30)
            with contextlib.suppress(OSError):
                handle(conn, state)

    while True:
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        threading.Thread(target=run, args=(conn,), daemon=True).start()


@contextlib.contextmanager
def peers() -> Iterator[dict[str, str]]:
    """The environment variables that name the running peers."""
    listeners = []
    state: dict = {"done": threading.Event()}

    def start(family: int, address: object, handle: Callable) -> socket.socket:
        listener = socket.socket(family, socket.SOCK_STREAM)
        listener.bind(address)
        listener.listen(64)
        listeners.append(listener)
        threading.Thread(
            target=_serve, args=(listener, handle, state), daemon=True
        ).start()
        return listener

    with tempfile.TemporaryDirectory(prefix="net") as directory:
        env = {}
        for name, handle in (
            ("ECHO", _echo),
            ("SLOW", _slow),
            ("HALF", _half),
            ("REPORT", _report),
            ("RESET", _reset),
            ("SILENT", _silent),
            ("SPLIT", _split),
        ):
            listener = start(socket.AF_INET, ("127.0.0.1", 0), handle)
            env[name] = str(listener.getsockname()[1])
        path = os.path.join(directory, "echo.sock")
        start(socket.AF_UNIX, path, _echo)
        env["UNIX"] = path
        env["DIR"] = directory
        try:
            yield env
        finally:
            for listener in listeners:
                # Wakes the thread blocked in ``accept``.
                with contextlib.suppress(OSError):
                    listener.shutdown(socket.SHUT_RDWR)
                listener.close()
