"""The server the client programs talk to: a plain socket server on a thread.

What it answers is chosen by the request's path, so that a program can ask for
any odd response. `start()` gives the port and a function that stops it.
"""

from __future__ import annotations

import socket
import threading


def _read_request(connection, buffered):
    """The head and body of the next request, and what follows it."""
    data = buffered
    while b"\r\n\r\n" not in data:
        more = connection.recv(65536)
        if not more:
            return None
        data += more
    head, _, rest = data.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    headers = [line.split(b": ", 1) for line in lines[1:]]
    fields = {name.lower(): value for name, value in headers}
    body = b""
    if fields.get(b"expect") == b"100-continue" and b"/expect" in lines[0]:
        connection.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
    if fields.get(b"transfer-encoding") == b"chunked":
        while not rest.endswith(b"0\r\n\r\n") and b"\r\n0\r\n" not in rest:
            more = connection.recv(65536)
            if not more:
                return None
            rest += more
        end = rest.index(b"\r\n\r\n", rest.rfind(b"0\r\n")) + 4
        body, rest = rest[:end], rest[end:]
    else:
        length = int(fields.get(b"content-length", b"0"))
        while len(rest) < length:
            more = connection.recv(65536)
            if not more:
                return None
            rest += more
        body, rest = rest[:length], rest[length:]
    return lines, body, rest


def _reply(body, extra=b"", status=b"200 OK"):
    return b"HTTP/1.1 %s\r\n%sContent-Length: %d\r\n\r\n%s" % (
        status,
        extra,
        len(body),
        body,
    )


def _serve(connection, number):
    try:
        _answer(connection, number)
    except OSError:
        pass  # the client went away, as some programs make it do


def _answer(connection, number):
    buffered = b""
    served = 0
    with connection:
        connection.settimeout(20)
        while True:
            request = _read_request(connection, buffered)
            if request is None:
                return
            lines, body, buffered = request
            served += 1
            method, path = lines[0].split(b" ")[:2]
            name = path.split(b"?")[0]
            if name == b"/echo":
                # The request as it came, but for the port.
                shown = [ln for ln in lines if not ln.startswith(b"Host:")]
                text = b"\n".join(shown) + b"\n\n" + body
                connection.sendall(_reply(text))
            elif name == b"/count":
                connection.sendall(_reply(b"%d.%d" % (number, served)))
            elif name == b"/chunked":
                connection.sendall(
                    b"HTTP/1.1 200 Fine\r\nTransfer-Encoding: chunked\r\n"
                    b"Trailer: X-Sum\r\n\r\n5;a=b\r\nhello\r\n6\r\n world\r\n"
                    b"0\r\nX-Sum: 11\r\n\r\n"
                )
            elif name == b"/eof":
                connection.sendall(b"HTTP/1.0 200 OK\r\n\r\nuntil the end")
                return
            elif name == b"/close":
                connection.sendall(_reply(b"bye", b"Connection: close\r\n"))
                return
            elif name == b"/hint":
                extra = b"Connection: keep-alive\r\nKeep-Alive: timeout=1\r\n"
                connection.sendall(_reply(b"%d.%d" % (number, served), extra))
            elif name == b"/once":
                # Says it keeps the connection, then closes it.
                connection.sendall(_reply(b"%d.%d" % (number, served)))
                return
            elif name == b"/reset-reused":
                if served > 1:
                    return
                connection.sendall(_reply(b"first"))
            elif name == b"/hangup":
                return
            elif name == b"/short":
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc")
                return
            elif name == b"/bad":
                connection.sendall(b"HTTP/1.1 2x0 no\r\n\r\n")
                return
            elif name == b"/extra":
                connection.sendall(_reply(b"ok") + b"HTTP/1.1 200 OK\r\n\r\n")
            elif name == b"/slow":
                connection.recv(1)
                return
            elif name == b"/early":
                connection.sendall(
                    b"HTTP/1.1 102 Processing\r\n\r\n"
                    b"HTTP/1.1 103 Early Hints\r\nLink: </a>\r\n\r\n" + _reply(b"late")
                )
            elif name == b"/expect":
                connection.sendall(_reply(body))
            elif name == b"/nocontent":
                connection.sendall(b"HTTP/1.1 204 No Content\r\n\r\n")
            elif name == b"/notmodified":
                connection.sendall(
                    b"HTTP/1.1 304 Not Modified\r\nContent-Length: 9\r\n\r\n"
                )
            elif name == b"/upgrade":
                connection.sendall(
                    b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
                    b"Upgrade: shout\r\n\r\nhead"
                )
                while data := connection.recv(100):
                    connection.sendall(data.upper())
                return
            elif method == b"CONNECT":
                connection.sendall(b"HTTP/1.1 200 Tunnel\r\n\r\n")
                while data := connection.recv(100):
                    connection.sendall(data[::-1])
                return
            elif name == b"/headers":
                connection.sendall(
                    _reply(
                        b"",
                        b"Set-Cookie: a=1\r\nSet-Cookie: b=2\r\nX-A: 1\r\n"
                        b"x-a: 2\r\nContent-Type: t\r\nContent-Type: u\r\n",
                    )
                )
            elif method == b"HEAD":
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n")
            else:
                connection.sendall(_reply(b"not found", status=b"404 Not Found"))


def start():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(64)
    listener.settimeout(0.2)
    stopped = threading.Event()

    def accept():
        number = 0
        while not stopped.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            number += 1
            threading.Thread(
                target=_serve, args=(connection, number), daemon=True
            ).start()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()

    def stop():
        stopped.set()
        thread.join()
        listener.close()

    return listener.getsockname()[1], stop
