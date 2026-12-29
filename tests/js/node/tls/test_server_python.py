"""Our server with a client on Python's ``ssl``."""

from __future__ import annotations

import io
import select
import socket
import ssl
import threading
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA = Path(__file__).parent / "data"

pytestmark = pytest.mark.slow

PROGRAM = """
'use strict';
const tls = require('tls');
const fs = require('fs');
const pem = (name) => fs.readFileSync(`${process.argv[2]}/${name}.testpem`);
const server = tls.createServer({
  cert: pem('server-cert'), key: pem('server-key'), ca: pem('ca-cert'),
  requestCert: true, rejectUnauthorized: false, ALPNProtocols: ['echo'],
}, (socket) => {
  socket.write(`${socket.authorized} ${socket.servername} ` +
               `${socket.getPeerCertificate().subject?.CN}\\n`);
  socket.pipe(socket);
});
server.on('tlsClientError', (error) => console.log(error.code));
server.listen(0, '127.0.0.1', () => console.log(server.address().port));
"""


def context(certificate: str | None = None) -> ssl.SSLContext:
    made = ssl.create_default_context(cafile=str(DATA / "ca-cert.testpem"))
    made.set_alpn_protocols(["echo"])
    if certificate:
        made.load_cert_chain(
            DATA / f"{certificate}-cert.testpem", DATA / f"{certificate}-key.testpem"
        )
    return made


def read_until(tls: ssl.SSLSocket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = tls.recv(65536)
        assert chunk, data
        data += chunk
    return data


def exchange(tls: ssl.SSLSocket, payload: bytes) -> bytes:
    """Send ``payload`` while reading what comes back, on one thread: two
    threads on one ``SSLSocket`` fail or crash in CPython 3.15 itself.
    """
    tls.setblocking(False)
    unsent = memoryview(payload)
    data = b""
    while len(data) < len(payload):
        wants_write = False
        if unsent:
            try:
                unsent = unsent[tls.send(unsent[:16384]) :]
                wants_write = bool(unsent)
            except ssl.SSLWantWriteError:
                wants_write = True
            except ssl.SSLWantReadError:
                pass
        try:
            chunk = tls.recv(65536)
            assert chunk, len(data)
            data += chunk
        except ssl.SSLWantReadError:
            ready = select.select([tls], [tls] if wants_write else [], [], 60)
            assert ready[0] or ready[1], "nothing moved for 60 s"
    tls.settimeout(60)
    return data


@pytest.fixture
def server(tmp_path):
    """The program serving on another thread; its port and output."""
    path = tmp_path / "main.js"
    path.write_text(PROGRAM, encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    ready = threading.Event()
    stop = threading.Event()

    def serve():
        runtime = Runtime(
            argv=[str(path), str(DATA)], cwd=str(tmp_path), stdout=out, stderr=err
        )
        runtime.run_main(str(path))

        # Keep looking whether the test is done.
        def check():
            if out.getvalue():
                ready.set()
            if stop.is_set():
                raise KeyboardInterrupt

        timer = runtime.realm.host_function(check, "check", 0)
        every = runtime.realm.evaluate_script("(f) => { setInterval(f, 20); }")
        runtime.realm.call(every, None, timer)
        try:
            runtime.run_loop()
        except KeyboardInterrupt:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert ready.wait(60), err.getvalue()
    yield int(out.getvalue().split()[0]), out
    stop.set()
    thread.join(60)


def connect(port: int, made: ssl.SSLContext, **options) -> ssl.SSLSocket:
    raw = socket.create_connection(("127.0.0.1", port), timeout=60)
    return made.wrap_socket(raw, server_hostname="localhost", **options)


def test_echo_close_and_certificates(server):
    port, _ = server
    for certificate, first in (
        (None, b"false localhost undefined\n"),
        ("client", b"true localhost Test Client\n"),
    ):
        with connect(port, context(certificate)) as tls:
            assert tls.selected_alpn_protocol() == "echo"
            assert read_until(tls, len(first)) == first
            payload = bytes(range(256)) * 4096
            assert exchange(tls, payload) == payload
            # Its `close_notify` is answered with ours.
            tls.unwrap().close()


def test_session_is_resumed(server):
    port, _ = server
    made = context()
    session = None
    for resumed in (False, True):
        with connect(port, made, session=session) as tls:
            read_until(tls, 1)
            assert tls.session_reused is resumed
            session = tls.session


def test_what_is_not_tls(server):
    port, out = server
    with socket.create_connection(("127.0.0.1", port), timeout=60) as raw:
        raw.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        while raw.recv(65536):
            pass
    with connect(port, context()) as tls:
        read_until(tls, 1)  # still serving
    assert out.getvalue().split()[1].startswith("ERR_SSL_")


SERVER_ONLY = """
const server = tls.createServer({ cert: pem('server-cert'), key: pem('server-key'), %s },
                                %s);
const events = [];
server.on('tlsClientError', (error) => { events.push(error.code); });
server.listen(0, '127.0.0.1', () => {
  const port = server.address().port;
  %s
});
"""


def test_server_behaviour(program):
    status, out, err = program(
        SERVER_ONLY
        % (
            "",
            "(socket) => socket.pipe(socket)",
            """
  // Twenty connections at once, each with its own echo.
  let open = 20;
  const got = [];
  for (let i = 0; i < 20; i++) {
    const client = tls.connect({ port, host: '127.0.0.1', ca }, () => client.end(`n${i}`));
    let data = '';
    client.on('data', (chunk) => { data += chunk; });
    client.on('close', () => {
      got.push(data === `n${i}`);
      if (--open === 0) { console.log(got.every(Boolean), got.length); server.close(); }
    });
  }
""",
        )
    )
    assert status == 0, err
    assert out.split() == ["true", "20"]


def test_addcontext_and_snicallback_types(program):
    status, out, err = program("""
for (const make of [
  () => tls.createServer({ handshakeTimeout: 'x' }),
  () => tls.createServer({ SNICallback: 5 }),
  () => tls.createServer({ ALPNCallback: () => 1, ALPNProtocols: ['a'] }),
  () => tls.createServer({ ticketKeys: Buffer.alloc(48) }),
  () => tls.createServer().addContext(),
  () => tls.createServer({ cert: pem('server-cert'), key: pem('client-key') }),
]) {
  try {
    make();
    console.log('made');
  } catch (error) {
    console.log(error.code);
  }
}
""")
    assert status == 0, err
    assert out.split() == [
        "ERR_INVALID_ARG_TYPE",
        "ERR_INVALID_ARG_TYPE",
        "ERR_TLS_ALPN_CALLBACK_WITH_PROTOCOLS",
        "ERR_NOT_SUPPORTED_YET",
        "ERR_TLS_REQUIRED_SERVER_NAME",
        "ERR_OSSL_X509_KEY_VALUES_MISMATCH",
    ]
