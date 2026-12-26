"""One ``http:`` or ``https:`` request and its response, over ``http.client``.

The socket is ours, so that every wait is bounded. ``http.client`` reads the
status line and headers with ``readline``, which a server sending a byte a
second would keep busy for ever; here each read of the socket checks the idle
and overall limits and reports progress. The body is read here too, so that
chunk sizes, lengths and truncation are checked strictly.
"""

from __future__ import annotations

import _thread
import http.client
import io
import os
import re
import select
import socket
import ssl
import time
from collections.abc import Iterator
from dataclasses import replace

from .._url import HTTPURL, parse_http_url
from ..context import FetchContext
from ..errors import (
    DecodeError,
    FetchTimeoutError,
    NetworkError,
    RefusedError,
    TLSError,
    TooLargeError,
)
from ..headers import Headers
from ..request import Request
from ..response import Response
from ._decode import Decoder, decoders_for

__all__ = ["REDIRECT_STATUSES", "HTTPScheme"]

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

# The "bad ports" of the Fetch Standard: services a page must not talk to.
# fmt: off
_BAD_PORTS = frozenset((
    0, 1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37, 42, 43, 53, 69, 77, 79,
    87, 95, 101, 102, 103, 104, 109, 110, 111, 113, 115, 117, 119, 123, 135, 137,
    139, 143, 161, 179, 389, 427, 465, 512, 513, 514, 515, 526, 530, 531, 532, 540,
    548, 554, 556, 563, 587, 601, 636, 989, 990, 993, 995, 1719, 1720, 1723, 2049,
    3659, 4045, 4190, 5060, 5061, 6000, 6566, 6665, 6666, 6667, 6668, 6669, 6679,
    6697, 10080,
))
# fmt: on

_SLICE = 0.1  # seconds a socket wait lasts before the progress callback is asked
_PIECE = 1 << 16
_MAX_CHUNK_LINE = 4096
_MAX_TRAILERS = 1 << 16
_CHUNK_SIZE = re.compile(rb"[0-9A-Fa-f]{1,16}")
_FOLD = re.compile(r"\r?\n[ \t]*")


class _Stream(io.RawIOBase):
    """The socket, as ``http.client`` wants it, with every wait bounded."""

    def __init__(self, sock: socket.socket, context: FetchContext) -> None:
        super().__init__()
        self._sock = sock
        self._context = context

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        idle = self._context.timeouts.idle
        quiet_until = time.monotonic() + idle
        while True:
            left = min(self._context.remaining(), quiet_until - time.monotonic())
            if left <= 0:
                raise FetchTimeoutError(f"no data for {idle:g} s")
            self._sock.settimeout(min(left, _SLICE))
            try:
                return self._sock.recv_into(buffer)
            except TimeoutError:
                self._context.tick()

    # The parts of a socket that HTTPConnection and HTTPResponse use.

    def sendall(self, data) -> None:
        self._sock.settimeout(
            min(self._context.timeouts.idle, self._context.remaining())
        )
        self._sock.sendall(data)

    def makefile(self, mode: str) -> io.BufferedReader:
        return io.BufferedReader(_Reader(self))


class _Reader(io.RawIOBase):
    """A file of a :class:`_Stream`; closing it leaves the socket open."""

    def __init__(self, stream: _Stream) -> None:
        super().__init__()
        self._stream = stream

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        return self._stream.readinto(buffer)


def _resolve(url: HTTPURL, context: FetchContext) -> list:
    """``getaddrinfo``, which blocks and cannot be interrupted: a name is
    looked up on a thread that is left behind if the fetch is stopped."""
    if not context.reports:  # nothing could stop it
        return socket.getaddrinfo(url.host, url.port, type=socket.SOCK_STREAM)
    try:  # an IP address needs no lookup
        return socket.getaddrinfo(
            url.host, url.port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST
        )
    except socket.gaierror:
        pass
    found: list = []
    # Held until the answer is there. (_thread, not threading: starting a
    # Thread waits for it to run, which every fetch would pay.)
    done = _thread.allocate_lock()
    done.acquire()

    def look_up() -> None:
        try:
            found.append(
                socket.getaddrinfo(url.host, url.port, type=socket.SOCK_STREAM)
            )
        except BaseException as error:  # noqa: BLE001 - raised by the caller
            found.append(error)
        done.release()

    _thread.start_new_thread(look_up, ())
    while not done.acquire(timeout=min(_SLICE, context.remaining())):
        context.tick()
    if isinstance(found[0], BaseException):
        raise found[0]
    return found[0]


def _wait(
    sock: socket.socket, write: bool, context: FetchContext, deadline: float
) -> None:
    """Wait until ``sock`` can be written (or read), a slice at a time so
    that the progress callback can stop the wait."""
    poller = None
    if hasattr(select, "poll"):  # not on Windows; no limit on descriptors
        poller = select.poll()
        poller.register(sock, select.POLLOUT if write else select.POLLIN)
    while True:
        left = min(context.remaining(), deadline - time.monotonic())
        if left <= 0:
            raise TimeoutError("connecting timed out")
        step = min(left, _SLICE)
        if poller is not None:
            if poller.poll(step * 1000):
                return
        else:
            # Windows reports a failed connect as an exceptional condition.
            read, out = ([], [sock]) if write else ([sock], [])
            if any(select.select(read, out, [sock], step)):
                return
        context.tick()


def _connect(
    url: HTTPURL, context: FetchContext, tls: ssl.SSLContext | None
) -> socket.socket:
    addresses = _resolve(url, context)
    failure: OSError | None = None
    for family, kind, protocol, _, address in addresses:
        context.tick()
        sock = socket.socket(family, kind, protocol)
        try:
            # One limit for the connection and the handshake of an address.
            deadline = time.monotonic() + min(
                context.timeouts.connect, context.remaining()
            )
            sock.setblocking(False)
            try:
                sock.connect(address)
            except BlockingIOError:
                _wait(sock, True, context, deadline)
                code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if code:
                    raise OSError(code, os.strerror(code)) from None
            if tls is not None:
                sock = tls.wrap_socket(
                    sock, server_hostname=url.host, do_handshake_on_connect=False
                )
                while True:
                    try:
                        sock.do_handshake()
                        break
                    except ssl.SSLWantReadError:
                        _wait(sock, False, context, deadline)
                    except ssl.SSLWantWriteError:
                        _wait(sock, True, context, deadline)
            return sock
        except ssl.SSLError:
            sock.close()
            raise
        except OSError as error:
            sock.close()
            context.check_callback(error)
            # The first address is the preferred one, so its failure says most.
            failure = failure or error
        except BaseException:
            sock.close()
            raise
    assert failure is not None
    raise failure


def _content_length(headers: Headers, context: FetchContext) -> int | None:
    values = {
        part.strip(" \t")
        for value in headers.get_all("content-length")
        for part in value.split(",")
    }
    if len(values) > 1:
        raise NetworkError("conflicting Content-Length headers")
    value = values.pop() if values else ""
    if not re.fullmatch("[0-9]+", value):
        return None
    if len(value) > 18:
        raise TooLargeError("the Content-Length is absurd")
    length = int(value)
    context.check_size(length)
    return length


def _chunked(headers: Headers) -> bool:
    codings = [
        coding.strip(" \t").lower()
        for value in headers.get_all("transfer-encoding")
        for coding in value.split(",")
    ]
    codings = [coding for coding in codings if coding not in ("", "identity")]
    if codings not in ([], ["chunked"]):
        raise DecodeError(f"unsupported transfer coding {', '.join(codings)[:80]!r}")
    return bool(codings)


def _cut_short() -> NetworkError:
    return NetworkError("the connection closed before the end of the body")


def _exactly(fp: io.BufferedReader, size: int) -> Iterator[bytes]:
    while size:
        data = fp.read1(min(size, _PIECE))
        if not data:
            raise _cut_short()
        size -= len(data)
        yield data


def _chunks(fp: io.BufferedReader, context: FetchContext) -> Iterator[bytes]:
    total = 0
    while True:
        line = fp.readline(_MAX_CHUNK_LINE + 1)
        if not line.endswith(b"\n"):
            if len(line) > _MAX_CHUNK_LINE:
                raise NetworkError("a chunk size line is too long")
            raise _cut_short()
        text = line.partition(b";")[0].strip(b" \t\r\n")
        if not _CHUNK_SIZE.fullmatch(text):
            raise NetworkError(f"invalid chunk size {text[:40]!r}")
        size = int(text, 16)
        if not size:
            break
        total += size
        context.check_size(total)
        yield from _exactly(fp, size)
        if fp.readline(3) not in (b"\r\n", b"\n"):
            raise NetworkError("a chunk does not end with a line break")
    # Trailers are read and dropped.
    left = _MAX_TRAILERS
    while (line := fp.readline(left + 1)) not in (b"\r\n", b"\n", b""):
        left -= len(line)
        if left < 0:
            raise TooLargeError("the trailers are too long")


def _until_closed(fp: io.BufferedReader) -> Iterator[bytes]:
    while data := fp.read1(_PIECE):
        yield data


def _decode(data: bytes, decoders: list[Decoder]) -> Iterator[bytes]:
    """``data`` through every coding, a piece at a time."""
    if not decoders:
        yield data
        return
    for piece in decoders[0].feed(data):
        yield from _decode(piece, decoders[1:])


def _body_pieces(
    fp: io.BufferedReader, headers: Headers, context: FetchContext, decode: bool
) -> Iterator[bytes]:
    """The body, decoded (unless ``decode`` is false), a piece at a time."""
    encodings = headers.get_all("content-encoding") if decode else []
    decoders = decoders_for(encodings, context)
    if _chunked(headers):
        pieces = _chunks(fp, context)
    else:
        length = _content_length(headers, context)
        if length is None:
            pieces = _until_closed(fp)
        else:
            context.expect(length)
            pieces = _exactly(fp, length)
    wire = size = 0
    for piece in pieces:
        wire += len(piece)
        context.check_size(wire)
        context.remaining()
        context.received(len(piece))
        for data in _decode(piece, decoders):
            size += len(data)
            context.check_size(size)
            yield data
    if wire:
        for decoder in decoders:
            decoder.finish()


class _Body:
    """The unread body of a response, which holds its connection open."""

    def __init__(
        self,
        sock: socket.socket,
        response: http.client.HTTPResponse,
        headers: Headers,
        context: FetchContext,
    ) -> None:
        self._sock = sock
        self._response = response
        self._headers = headers
        self._context = context

    def pieces(self, decode: bool = True) -> Iterator[bytes]:
        """The body, once. Raises :class:`~fastenough.net.NetworkError`."""
        try:
            yield from _body_pieces(
                self._response.fp, self._headers, self._context, decode
            )
        except NetworkError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as error:
            self._context.check_callback(error)
            raise _translate(error) from error

    def close(self) -> None:
        self._response.close()
        self._sock.close()


class HTTPScheme:
    """The handler for ``http:`` and ``https:``. It does not follow redirects."""

    def __init__(
        self,
        user_agent: str,
        accept: str,
        accept_language: str,
        ssl_context: ssl.SSLContext | None,
    ) -> None:
        self._defaults = {
            "User-Agent": user_agent,
            "Accept": accept,
            "Accept-Language": accept_language,
            "Accept-Encoding": "gzip, deflate",
        }
        self._ssl_context = ssl_context

    @property
    def default_headers(self) -> dict[str, str]:
        """What is sent unless the request says otherwise."""
        return dict(self._defaults)

    def _tls(self) -> ssl.SSLContext:
        if self._ssl_context is None:
            self._ssl_context = ssl.create_default_context()
        return self._ssl_context

    def __call__(self, request: Request, context: FetchContext) -> Response:
        response, body = self.open(request, context)
        if body is None:
            return response
        try:
            data = b"".join(body.pieces())
        finally:
            body.close()
        return replace(response, body=data)

    def open(
        self, request: Request, context: FetchContext
    ) -> tuple[Response, _Body | None]:
        """The response head and, if it has one to read, its body."""
        try:
            return self._exchange(request, context)
        except NetworkError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as error:
            context.check_callback(error)
            raise _translate(error) from error

    def _exchange(
        self, request: Request, context: FetchContext
    ) -> tuple[Response, _Body | None]:
        url = parse_http_url(request.url)
        if url.port in _BAD_PORTS:
            raise RefusedError(f"port {url.port} is blocked")
        fields = {name.lower(): (name, value) for name, value in self._defaults.items()}
        given = request.headers.multi_items()
        for name, _ in given:
            fields.pop(name.lower(), None)
        head = [("Host", url.host_header), *fields.values(), *given]
        head.append(("Connection", "close"))
        body = request.body
        if body is not None or request.method in ("POST", "PUT"):
            head.append(("Content-Length", str(len(body or b""))))

        tls = self._tls() if url.scheme == "https" else None
        sock = _connect(url, context, tls)
        response = None
        keep = False
        try:
            connection = http.client.HTTPConnection(url.host, url.port)
            connection.sock = _Stream(sock, context)  # type: ignore[assignment]
            connection.putrequest(
                request.method, url.target, skip_host=True, skip_accept_encoding=True
            )
            for name, value in head:
                connection.putheader(name, value)
            connection.endheaders(body)
            response = connection.getresponse()
            head, headers = self._head(request, context, response)
            # The body of a redirect that is followed is never read.
            redirect = (
                head.status in REDIRECT_STATUSES
                and "location" in headers
                and request.redirect != "manual"
            )
            if redirect or request.method == "HEAD" or head.status in (204, 304):
                return head, None
            keep = True
            return head, _Body(sock, response, headers, context)
        finally:
            if not keep:
                if response is not None:
                    response.close()
                sock.close()

    def _head(
        self,
        request: Request,
        context: FetchContext,
        response: http.client.HTTPResponse,
    ) -> tuple[Response, Headers]:
        status = response.status
        if status == 101:
            raise NetworkError("the server switched protocols, which was not asked")
        if any(
            type(defect).__name__ == "MissingHeaderBodySeparatorDefect"
            for defect in response.msg.defects
        ):
            raise NetworkError("malformed response headers")
        headers = Headers(
            (name, _FOLD.sub(" ", str(value)).strip(" \t"))
            for name, value in response.msg.items()
        )
        context.headers_received(status, headers)
        head = Response(
            request.url, status=status, status_text=response.reason, headers=headers
        )
        return head, headers


def _translate(error: Exception) -> NetworkError:
    """The :class:`NetworkError` for an exception of the socket or the parser."""
    if isinstance(error, ssl.SSLError):
        return TLSError(f"TLS failed: {error}")
    if isinstance(error, TimeoutError):
        return FetchTimeoutError("connecting or sending timed out")
    if isinstance(error, http.client.LineTooLong) or (
        isinstance(error, http.client.HTTPException) and "more than" in str(error)
    ):
        return TooLargeError(f"the response headers are too large: {error}")
    return NetworkError(f"{type(error).__name__}: {str(error)[:200]}")
