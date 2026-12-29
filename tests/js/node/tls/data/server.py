"""TLS servers on Python's ``ssl`` for the client cases: one port for each
way of behaving. Prints the ports as JSON and serves until its standard
input closes. Run by the tests and by ``generate.sh``.
"""

from __future__ import annotations

import json
import socket
import ssl
import sys
import threading
from pathlib import Path

DATA = Path(__file__).resolve().parent


def context(name: str, **options) -> ssl.SSLContext:
    made = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    made.load_cert_chain(DATA / f"{name}-cert.testpem", DATA / f"{name}-key.testpem")
    if options.get("alpn"):
        made.set_alpn_protocols(options["alpn"])
    if options.get("max_version"):
        made.maximum_version = options["max_version"]
    if options.get("request"):
        made.load_verify_locations(DATA / "ca-cert.testpem")
        made.verify_mode = ssl.CERT_REQUIRED
    return made


def echo(tls: ssl.SSLSocket) -> None:
    while data := tls.recv(65536):
        tls.sendall(data)
    tls.unwrap()


def half(tls: ssl.SSLSocket) -> None:
    """Answer only after the client has ended its side."""
    total = 0
    while data := tls.recv(65536):
        total += len(data)
    tls.sendall(b"got %d" % total)
    tls.unwrap()


def peer(tls: ssl.SSLSocket) -> None:
    certificate = tls.getpeercert()
    names = dict(item[0] for item in certificate["subject"])
    tls.sendall(names["commonName"].encode())
    tls.unwrap()


def bye(tls: ssl.SSLSocket) -> None:
    tls.sendall(b"bye")
    tls.unwrap()


def serve(listener: socket.socket, made: ssl.SSLContext | None, act) -> None:
    def one(connection: socket.socket) -> None:
        try:
            connection.settimeout(60)
            if made is None:
                act(connection)
            else:
                with made.wrap_socket(connection, server_side=True) as tls:
                    act(tls)
        except (OSError, ssl.SSLError):
            pass
        finally:
            connection.close()

    while True:
        connection, _ = listener.accept()
        threading.Thread(target=one, args=(connection,), daemon=True).start()


def not_tls(connection: socket.socket) -> None:
    connection.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")


def silent(connection: socket.socket) -> None:
    """Take the ``ClientHello`` and go."""
    connection.recv(65536)


def main() -> None:
    kinds = {
        "ok": (context("server"), echo),
        "selfsigned": (context("selfsigned"), echo),
        "expired": (context("expired"), echo),
        "othername": (context("othername"), echo),
        "chain": (context("chain"), echo),
        "ec": (context("ec"), echo),
        "alpn": (context("server", alpn=["h2", "http/1.1"]), echo),
        "old": (context("server", max_version=ssl.TLSVersion.TLSv1_2), echo),
        "half": (context("server"), half),
        "peer": (context("server", request=True), peer),
        "bye": (context("server"), bye),
        "plain": (None, not_tls),
        "silent": (None, silent),
    }
    ports = {}
    for name, (made, act) in kinds.items():
        listener = socket.create_server(("127.0.0.1", 0), backlog=64)
        ports[name] = listener.getsockname()[1]
        threading.Thread(target=serve, args=(listener, made, act), daemon=True).start()
    print(json.dumps(ports), flush=True)
    sys.stdin.read()


if __name__ == "__main__":
    main()
