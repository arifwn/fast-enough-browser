"""``net.Socket`` against plain Python peers, compared with Node 26.15.0's
output for the same programs (``data/client.json``, made by ``data/make.py``).
"""

from __future__ import annotations

import io
import json
import runpy
import socket
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime

DATA = Path(__file__).parent / "data"
EXPECTED = json.loads((DATA / "client.json").read_text(encoding="utf-8"))
peers = runpy.run_path(str(DATA / "peers.py"))["peers"]

# Each program loads the streams first, about a second.
pytestmark = pytest.mark.slow


@pytest.mark.parametrize("name", EXPECTED)
def test_client(name: str) -> None:
    source = (DATA / "client" / f"{name}.js").read_text(encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    with peers() as env:
        runtime = Runtime(stdout=out, stderr=err, env=env)
        runtime.run_script(source, url="[eval]")
        status = runtime.run_loop()
    assert (status, err.getvalue()) == (0, "")
    assert out.getvalue() == EXPECTED[name]


# Node gives the same, but a descriptor cannot be handed to it this simply.
def test_socket_over_a_descriptor() -> None:
    ours, theirs = socket.socketpair()
    with theirs:
        fd = ours.detach()
        out, err = io.StringIO(), io.StringIO()
        runtime = Runtime(stdout=out, stderr=err, env={})
        runtime.run_script(
            f"""
            const net = require('net');
            const socket = new net.Socket({{ fd: {fd} }});
            socket.setEncoding('utf8');
            socket.on('data', (text) => socket.end(`got ${{text}}`));
            socket.on('close', () => console.log('closed'));
            """,
            url="[eval]",
        )
        theirs.sendall(b"over a pair")
        theirs.settimeout(10)
        theirs.shutdown(socket.SHUT_WR)
        assert runtime.run_loop() == 0
        assert theirs.recv(100) == b"got over a pair"
    assert (out.getvalue(), err.getvalue()) == ("closed\n", "")


def test_descriptor_that_is_no_socket(tmp_path: Path) -> None:
    out, err = io.StringIO(), io.StringIO()
    with (tmp_path / "file").open("w") as file:
        runtime = Runtime(stdout=out, stderr=err, env={})
        runtime.run_script(
            f"""
            const net = require('net');
            try {{ new net.Socket({{ fd: {file.fileno()} }}); }}
            catch (error) {{ console.log(error.code, error.syscall); }}
            """,
            url="[eval]",
        )
        assert runtime.run_loop() == 0
    assert (out.getvalue(), err.getvalue()) == ("ENOTSOCK open\n", "")
