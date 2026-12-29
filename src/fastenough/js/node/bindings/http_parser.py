"""``internalBinding('http_parser')``: an incremental HTTP/1.x parser with the
behaviour of llhttp as Node runs it (strict: no lenient flags).

The parser (:class:`Parser`) knows nothing of JS. :meth:`Parser.execute` takes
the bytes as they arrive and returns a list of events, in order:

* ``("headers", method, url, status, reason, major, minor, raw, keep_alive,
  upgrade)``: a message's head (``method`` is ``None`` for a response; ``raw``
  is ``[name, value, name, value, ...]``);
* ``("body", start, end)``: a piece of the body, as a slice of the bytes given
  to this call;
* ``("trailers", raw)``;
* ``("complete",)``;
* ``("upgrade", start)``: the message asked for another protocol (or is a
  ``CONNECT``), so parsing stops at ``start``; :meth:`Parser.resume` goes on
  with HTTP when nobody takes the upgrade;
* ``("error", code, reason, position)``: llhttp's code and reason, and the
  offset of the failing byte in this call's bytes. The parser is dead after it.

Lines are collected whole and then checked, so a byte cut anywhere gives the
same events; what can be judged earlier (a wrong method, a control character)
is judged as it arrives. Every byte is looked at a bounded number of times.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["METHODS", "Parser", "create"]

#: ``http.METHODS``.
METHODS = (  # noqa: SIM905
    "ACL BIND CHECKOUT CONNECT COPY DELETE GET HEAD LINK LOCK M-SEARCH MERGE "
    "MKACTIVITY MKCALENDAR MKCOL MOVE NOTIFY OPTIONS PATCH POST PROPFIND "
    "PROPPATCH PURGE PUT QUERY REBIND REPORT SEARCH SOURCE SUBSCRIBE TRACE "
    "UNBIND UNLINK UNLOCK UNSUBSCRIBE"
).split()
_RTSP_METHODS = (  # noqa: SIM905
    "DESCRIBE ANNOUNCE SETUP PLAY PAUSE TEARDOWN GET_PARAMETER SET_PARAMETER "
    "REDIRECT RECORD FLUSH"
).split()
_ALL_METHODS = frozenset(METHODS) | frozenset(_RTSP_METHODS) | {"PRI"}
_METHOD_PREFIXES = frozenset(
    method[:length] for method in _ALL_METHODS for length in range(1, len(method) + 1)
)

_MAX_CHUNK_EXTENSIONS = 16 * 1024
_MAX_UINT64 = 2**64 - 1

_TOKEN = re.compile(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
# What a header value, a URL and a request line may not contain.
_BAD_VALUE = re.compile(rb"[\x00-\x08\x0a-\x1f\x7f]")
_CONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n|\Z)")
_URL_BAD = re.compile(rb"[^\x21-\x7e]")
_AUTHORITY_BAD = re.compile(rb"[^!$%&'()*+,\-.0-9:;=?@A-Z\[\]_a-z~/]")
_SCHEME = re.compile(rb"[A-Za-z]*")
_HEX = re.compile(rb"[0-9A-Fa-f]*")
_EXT_NAME = re.compile(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]*")
_QUOTED = re.compile(rb'"(?:[\t !#-\[\]-~\x80-\xff]|\\[\t -~\x80-\xff])*"')

# States.
_START, _HEADER, _LENGTH, _UNTIL_EOF = 0, 1, 2, 3
_CHUNK_SIZE, _CHUNK_DATA, _CHUNK_END, _TRAILER = 4, 5, 6, 7
_CLOSED, _UPGRADED, _DEAD = 8, 9, 10


class _Error(Exception):
    def __init__(self, code: str, reason: str, at: int = 0) -> None:
        super().__init__(reason)
        self.code = "HPE_" + code
        self.reason = reason
        #: Offset in the line being parsed.
        self.at = at


class Parser:
    """One side of one connection: requests when ``response`` is false."""

    def __init__(
        self,
        response: bool,
        max_header_size: int = 16 * 1024,
        max_headers: int = 0,
    ) -> None:
        self.response = response
        #: Headers a message may have; 0 is no limit.
        self.max_headers = max_headers
        self.max_header_size = max_header_size or 16 * 1024
        #: ``"HEAD"`` or ``"CONNECT"`` when the response answers such a request.
        self.request_method = ""
        self._state = _START
        #: The start of a line whose end has not come.
        self._partial = bytearray()
        self._error: _Error | None = None
        self._reset()

    def _reset(self) -> None:
        self._method: str | None = None
        self._url = ""
        self._status = 0
        self._reason = ""
        self._major = 1
        self._minor = 1
        self._raw: list[str] = []
        self._counted = 0
        self._length: int | None = None
        self._encoding: list[str] = []  # the Transfer-Encoding values
        self._chunked = False
        self._connection: set[str] = set()
        self._has_upgrade = False
        self._upgrade = False
        self._remaining = 0
        self._extensions = 0
        self._keep_alive = True

    # Running ------------------------------------------------------------

    def execute(self, data: bytes) -> list[tuple[Any, ...]]:
        events: list[tuple[Any, ...]] = []
        if self._error is not None:
            events.append(("error", self._error.code, self._error.reason, 0))
            return events
        position = 0
        size = len(data)
        line_start = 0
        try:
            while position < size:
                state = self._state
                if state == _LENGTH or state == _CHUNK_DATA:
                    end = min(size, position + self._remaining)
                    events.append(("body", position, end))
                    self._remaining -= end - position
                    position = end
                    if not self._remaining:
                        if state == _LENGTH:
                            self._complete(events)
                            if self._state == _UPGRADED:
                                events.append(("upgrade", position))
                                break
                        else:
                            self._state = _CHUNK_END
                    continue
                if state == _UNTIL_EOF:
                    events.append(("body", position, size))
                    break
                if state == _UPGRADED:
                    events.append(("upgrade", position))
                    break
                if state == _CLOSED:
                    rest = data[position:].lstrip(b"\r\n")
                    if rest:
                        line_start = size - len(rest)
                        raise _Error(
                            "CLOSED_CONNECTION", "Data after `Connection: close`", 1
                        )
                    break
                # A line.
                partial = self._partial
                if state == _START and not partial:
                    # Empty lines before a message, also cut or without a LF.
                    while position < size and data[position] in b"\r\n":
                        position += 1
                    if position == size:
                        break
                line_start = position - len(partial)
                newline = data.find(b"\n", position)
                if newline < 0:
                    new = data[position:]
                    partial += new
                    self._check_partial(partial, len(partial) - len(new))
                    break
                position = newline + 1
                if partial:
                    partial += data[line_start + len(partial) : position]
                    line = bytes(partial)
                    partial.clear()
                else:
                    line = data[line_start:position]
                self._line(line, events)
                if self._state == _UPGRADED:
                    events.append(("upgrade", position))
                    break
        except _Error as error:
            self._state = _DEAD
            self._error = error
            at = max(0, min(size, line_start + error.at))
            events.append(("error", error.code, error.reason, at))
        return events

    def finish(self) -> list[tuple[Any, ...]]:
        """The connection ended."""
        events: list[tuple[Any, ...]] = []
        state = self._state
        if state == _UNTIL_EOF:
            self._complete(events)
        elif state in (_START, _CLOSED, _UPGRADED):
            if self._partial.lstrip(b"\r\n"):
                events.append(self._eof_error())
        elif state != _DEAD:
            events.append(self._eof_error())
        return events

    def _eof_error(self) -> tuple[Any, ...]:
        self._error = _Error("INVALID_EOF_STATE", "Invalid EOF state")
        self._state = _DEAD
        return ("error", self._error.code, self._error.reason, 0)

    def resume(self) -> None:
        """Go on with HTTP after an upgrade that nobody took."""
        if self._state == _UPGRADED:
            self._state = _START if self._keep_alive else _CLOSED
            self._reset()

    def idle(self) -> bool:
        """Whether no message has begun."""
        return self._state in (_START, _CLOSED) and not self._partial

    # Lines --------------------------------------------------------------

    def _line(self, line: bytes, events: list[tuple[Any, ...]]) -> None:
        state = self._state
        if state == _START:
            if self.response:
                self._status_line(line)
            else:
                self._request_line(line)
        elif state == _HEADER:
            if line == b"\r\n":
                self._headers_done(len(line), events)
            else:
                self._field(line)
        elif state == _CHUNK_SIZE:
            self._chunk_size(line)
        elif state == _CHUNK_END:
            if line != b"\r\n":
                self._bad_chunk_end(line)
            self._state = _CHUNK_SIZE
        else:  # _TRAILER
            if line == b"\r\n":
                if self._raw:
                    events.append(("trailers", self._raw))
                self._complete(events)
            else:
                self._field(line)

    def _check_partial(self, partial: bytearray, checked: int) -> None:
        """Fail early on what cannot become right; ``checked`` bytes of
        ``partial`` were looked at before.
        """
        state = self._state
        start = max(0, checked - 1)
        if state == _START:
            if self.response:
                head = partial[:8].lstrip(b"\r\n")[:5]
                if head and not any(
                    word.startswith(head[: len(word)])
                    for word in (b"HTTP/", b"RTSP/", b"ICE/")
                ):
                    self._status_line(bytes(partial).lstrip(b"\r\n"))
            elif checked < 24:
                head = partial[:32].lstrip(b"\r\n")
                word = head.split(b" ", 1)[0].rstrip(b"\r")
                if word and word.decode("latin-1") not in _METHOD_PREFIXES:
                    self._method_of(bytes(head))
        if state == _CHUNK_SIZE:
            if not _HEX.match(partial).end():
                self._chunk_size(bytes(partial))
            carriage = partial.find(b"\r", start)
            if carriage >= 0 and carriage != len(partial) - 1:
                self._chunk_size(bytes(partial))
            if len(partial) > _MAX_CHUNK_EXTENSIONS + 64:
                self._chunk_size(bytes(partial) + b"\r\n")
        elif state == _CHUNK_END:
            if not b"\r\n".startswith(partial):
                self._bad_chunk_end(bytes(partial))
        else:
            bad = _CONTROL.search(partial, start)
            # A response's reason phrase may hold anything.
            if bad is not None and not (self.response and state == _START):
                self._reject_partial(bytes(partial), bad.start())
            self._check_partial_size(partial)

    def _check_partial_size(self, partial: bytearray) -> None:
        size = len(partial)
        limit = self.max_header_size
        if size + self._counted < limit:
            return
        # What llhttp counts of an unfinished line is not all of it. A line of
        # nothing but spaces is bounded too.
        if size <= limit + 1024:
            if self._state == _START:
                return
            name, colon, value = bytes(partial).partition(b":")
            counted = len(name.rstrip(b"\r"))
            if colon:
                counted += len(value.lstrip(b" \t").rstrip(b"\r"))
            if counted + self._counted < limit:
                return
        self._overflow(size)

    def _reject_partial(self, line: bytes, at: int) -> None:
        """Raise the error of a line that has a control character at ``at``."""
        self._line(line[: at + 1] + b"\r\n", [])
        raise _Error("INVALID_HEADER_TOKEN", "Invalid header value char", at)

    def _overflow(self, at: int) -> None:
        raise _Error("HEADER_OVERFLOW", "Header overflow", at)

    def _count(self, size: int, at: int) -> None:
        self._counted += size
        if self._counted >= self.max_header_size:
            self._overflow(at)

    def _method_of(self, line: bytes) -> str:
        length = 0
        while (
            length < len(line)
            and line[: length + 1].decode("latin-1") in _METHOD_PREFIXES
        ):
            length += 1
        word = line[:length].decode("latin-1")
        if word not in _ALL_METHODS:
            raise _Error("INVALID_METHOD", "Invalid method encountered", length)
        if line[length : length + 1] != b" ":
            raise _Error("INVALID_METHOD", "Expected space after method", length)
        return word

    def _request_line(self, line: bytes) -> None:
        self._reset()
        method = self._method_of(line)
        self._method = method
        start = len(method)
        while line[start : start + 1] == b" ":
            start += 1
        body = line.rstrip(b"\r\n")
        end = body.find(b" ", start)
        if end < 0:
            end = len(body)
        url = body[start:end]
        self._check_url(line, url, start, method == "CONNECT")
        self._count(len(url), end)
        self._url = url.decode("latin-1")
        if end == len(body):  # HTTP/0.9
            self._end_of_line(
                line, end, "CR_EXPECTED", "request line", "INVALID_URL", "Expected CRLF"
            )
            self._major, self._minor = 0, 9
        else:
            version = end + 1
            while line[version : version + 1] == b" ":
                version += 1
            if line[version : version + 1] in (b"\t", b"\x0c"):
                raise _Error("INVALID_URL", "Invalid characters in url", version + 1)
            after = self._version(line, version)
            if self._protocol == b"HTTP" and method in _RTSP_METHODS:
                raise _Error(
                    "INVALID_CONSTANT",
                    "Invalid method for HTTP/x.x request",
                    version + 4,
                )
            self._end_of_line(
                line,
                after,
                "INVALID_VERSION",
                "version",
                "STRICT",
                "Expected CRLF after version",
            )
        self._state = _HEADER

    def _end_of_line(
        self,
        line: bytes,
        at: int,
        lf_code: str,
        what: str,
        cr_code: str,
        cr_reason: str,
    ) -> None:
        if line[at:] == b"\r\n":
            return
        first = line[at : at + 1]
        if first == b"\n":
            reason = (
                "Missing expected CR after " + what
                if lf_code == "CR_EXPECTED"
                else "Expected CRLF after " + what
            )
            raise _Error(lf_code, reason, at + 1)
        if first == b"\r":
            raise _Error(cr_code, cr_reason, at + 1)
        raise _Error("INVALID_VERSION", "Expected CRLF after version", at)

    def _check_url(self, line: bytes, url: bytes, offset: int, connect: bool) -> None:
        """llhttp's checks of a request target."""

        def fail(reason: str, at: int) -> None:
            byte = line[at : at + 1]
            if byte in (b"\t", b"\x0c"):
                raise _Error("INVALID_URL", "Invalid characters in url", at + 1)
            if byte == b"\n":
                raise _Error(
                    "CR_EXPECTED", "Missing expected CR after request line", at + 1
                )
            if byte == b"\r":
                raise _Error("INVALID_URL", "Expected CRLF", at + 1)
            raise _Error("INVALID_URL", reason, at)

        authority = 0
        if not connect:
            if url[:1] in (b"/", b"*"):
                self._check_path(url, 0, offset, fail)
                return
            scheme = _SCHEME.match(url).end()
            # llhttp's states up to the authority: after a letter run, ":" and
            # two slashes. White space ends the URL too early, except where
            # the second slash is wanted.
            at = scheme
            found = 0
            while (
                scheme and found < 3 and url[at : at + 1] == b"://"[found : found + 1]
            ):
                at += 1
                found += 1
            if found < 3:
                following = line[offset + at : offset + at + 1]
                if following in (b" ", b"\r", b"\n", b"\t", b"\x0c") and found < 2:
                    raise _Error(
                        "INVALID_URL", "Invalid characters in url", offset + at + 1
                    )
                reason = "char in url schema" if scheme else "start char in url"
                raise _Error("INVALID_URL", "Unexpected " + reason, offset + at)
            authority = at
        elif not url:
            fail("Unexpected start char in url", offset)
        end = len(url)
        for mark in (b"/", b"?"):
            found = url.find(mark, authority, end)
            if found >= 0:
                end = found
        bad = _AUTHORITY_BAD.search(url, authority, end)
        if bad is not None:
            fail("Unexpected char in url server", offset + bad.start())
        self._check_path(url, end, offset, fail)

    def _check_path(self, url: bytes, start: int, offset: int, fail: Any) -> None:
        bad = _URL_BAD.search(url, start)
        if bad is None:
            return
        at = bad.start()
        query = url.find(b"?", start, at)
        fragment = url.find(b"#", start, at)
        if fragment >= 0:
            part = "fragment start"
        elif query >= 0:
            part = "query"
        else:
            part = "path"
        fail("Invalid char in url " + part, offset + at)

    def _version(self, line: bytes, at: int) -> int:
        """``PROTO/major.minor`` at ``at``; the offset after it."""
        for protocol in (b"HTTP", b"RTSP", b"ICE"):
            word = protocol + b"/"
            if line.startswith(word, at):
                break
        else:
            length = 0
            while line[at + length : at + length + 1] == b"HTTP/"[length : length + 1]:
                length += 1
            if not length and not self.response:
                length = 1
            raise _Error(
                "INVALID_CONSTANT", "Expected HTTP/, RTSP/ or ICE/", at + length
            )
        self._protocol = protocol
        at += len(word)
        major = line[at : at + 1]
        if not major.isdigit():
            raise _Error("INVALID_VERSION", "Invalid major version", at)
        if line[at + 1 : at + 2] != b".":
            raise _Error("INVALID_VERSION", "Expected dot", at + 1)
        minor = line[at + 2 : at + 3]
        if not minor.isdigit():
            raise _Error("INVALID_VERSION", "Invalid minor version", at + 2)
        self._major, self._minor = int(major), int(minor)
        if (self._major, self._minor) not in ((0, 9), (1, 0), (1, 1), (2, 0)):
            raise _Error("INVALID_VERSION", "Invalid HTTP version", at + 3)
        return at + 3

    def _status_line(self, line: bytes) -> None:
        self._reset()
        at = self._version(line, 0)
        if line[at : at + 1] != b" ":
            raise _Error("INVALID_VERSION", "Expected space after version", at)
        at += 1
        for index in range(3):
            if not line[at + index : at + index + 1].isdigit():
                raise _Error("INVALID_STATUS", "Invalid status code", at + index)
        self._status = int(line[at : at + 3])
        at += 3
        following = line[at : at + 1]
        if following == b"\n":
            raise _Error("INVALID_STATUS", "Invalid response status", at + 1)
        if following == b"\r" and line[at:] != b"\r\n":
            raise _Error("STRICT", "Expected LF after CR", at + 1)
        if following.isdigit():
            raise _Error("INVALID_STATUS", "Invalid response status", at)
        if following == b" ":
            at += 1
        elif following != b"\r":
            raise _Error("INVALID_STATUS", "Invalid response status", at)
        end = len(line) - 1
        carriage = line.find(b"\r", at)
        if carriage >= 0:
            if carriage != end - 1:
                raise _Error("STRICT", "Expected LF after CR", carriage + 1)
        else:
            raise _Error(
                "CR_EXPECTED", "Missing expected CR after response line", end + 1
            )
        reason = line[at:carriage]
        self._count(len(reason), carriage)
        self._reason = reason.decode("latin-1")
        self._state = _HEADER

    def _field(self, line: bytes) -> None:
        """A header or trailer line."""
        if line[:1] in (b" ", b"\t"):
            if self._raw and not self._raw[-1]:
                raise _Error("INVALID_HEADER_TOKEN", "Invalid header value char", 1)
            if self._raw:
                raise _Error(
                    "INVALID_HEADER_TOKEN", "Unexpected whitespace after header value"
                )
            if self._state == _TRAILER:
                raise _Error("INVALID_HEADER_TOKEN", "Invalid header token")
            raise _Error("UNEXPECTED_SPACE", "Unexpected space after start line", 1)
        match = _TOKEN.match(line)
        colon = match.end() if match else 0
        if match is None or line[colon : colon + 1] != b":":
            if match is None and line[:1] in (b"\r", b"\n"):
                raise _Error("INVALID_HEADER_TOKEN", "Invalid header field char", 1)
            raise _Error("INVALID_HEADER_TOKEN", "Invalid header token", colon)
        name = line[:colon].decode("latin-1")
        if self.max_headers and len(self._raw) >= 2 * self.max_headers:
            self._overflow(colon + 1)
        self._count(colon, colon)
        start = colon + 1
        size = len(line)
        while start < size and line[start] in b" \t":
            start += 1
        lower = name.lower()
        if lower == "content-length":
            self._check_framing_name(lower, colon)
            if self._state == _HEADER:
                self._check_length(line, start)
        bad = _BAD_VALUE.search(line, start)
        end = size - 2
        if bad is None or bad.start() != end or line[end:] != b"\r\n":
            at = size - 1 if bad is None else bad.start()
            byte = line[at : at + 1]
            if at == start and byte in (b"\n", b"\r"):
                if byte == b"\r":
                    raise _Error("STRICT", "Expected LF after CR", at + 1)
                raise _Error(
                    "INVALID_HEADER_TOKEN", "Invalid header value char", at + 1
                )
            if byte == b"\r":
                raise _Error(
                    "LF_EXPECTED", "Missing expected LF after header value", at + 1
                )
            if byte == b"\n":
                raise _Error(
                    "CR_EXPECTED", "Missing expected CR after header value", at
                )
            raise _Error("INVALID_HEADER_TOKEN", "Invalid header value char", at)
        if self._state == _HEADER:
            self._check_framing_name(lower, colon)
        value = line[start:end]
        self._count(len(value), end + 1)
        text = value.rstrip(b" \t").decode("latin-1")
        self._raw.append(name)
        self._raw.append(text)
        if self._state == _HEADER:
            self._framing(lower, text, start)
        elif lower in ("connection", "proxy-connection") and "close" in (
            part.strip(" \t").lower() for part in text.split(",")
        ):
            self._keep_alive = False  # also as a trailer
        elif lower == "transfer-encoding" and not self.response:
            raise _Error(
                "INVALID_TRANSFER_ENCODING",
                "Invalid `Transfer-Encoding` header value",
                start + 1,
            )

    def _check_framing_name(self, lower: str, colon: int) -> None:
        if lower == "content-length":
            if self._encoding:
                raise _Error(
                    "INVALID_CONTENT_LENGTH",
                    "Content-Length can't be present with Transfer-Encoding",
                    colon + 1,
                )
        elif lower == "transfer-encoding" and self._length is not None:
            raise _Error(
                "INVALID_TRANSFER_ENCODING",
                "Transfer-Encoding can't be present with Content-Length",
                colon + 1,
            )

    def _check_length(self, line: bytes, start: int) -> None:
        """Digits and then white space only, judged before the rest."""
        at = start
        while line[at : at + 1].isdigit():
            at += 1
        if at == start:
            return
        while line[at : at + 1] in (b" ", b"\t"):
            at += 1
        if line[at : at + 1] not in (b"\r", b"\n"):
            raise _Error(
                "INVALID_CONTENT_LENGTH", "Invalid character in Content-Length", at
            )

    def _framing(self, lower: str, text: str, start: int) -> None:
        if lower == "content-length":
            if self._length is not None:
                raise _Error(
                    "UNEXPECTED_CONTENT_LENGTH", "Duplicate Content-Length", start
                )
            if not text:
                raise _Error(
                    "INVALID_CONTENT_LENGTH", "Empty Content-Length", start + 2
                )
            if not text.isdigit() or not text.isascii():
                raise _Error(
                    "INVALID_CONTENT_LENGTH",
                    "Invalid character in Content-Length",
                    start,
                )
            if len(text) > 20 or int(text) > _MAX_UINT64:
                raise _Error(
                    "INVALID_CONTENT_LENGTH",
                    "Content-Length overflow",
                    start + min(len(text), 20),
                )
            self._length = int(text)
        elif lower == "transfer-encoding":
            if not text:
                raise _Error(
                    "INVALID_TRANSFER_ENCODING", "Empty Transfer-Encoding", start + 2
                )
            # In a response each such header starts over.
            seen = self._chunked = self._chunked and not self.response
            passed = 0  # the length of the parts before this one
            for part in text.split(","):
                if seen:
                    if not self.response:
                        raise _Error(
                            "INVALID_TRANSFER_ENCODING",
                            "Invalid `Transfer-Encoding` header value",
                            start + passed + 1 - bool(passed),
                        )
                    self._chunked = False
                    break
                passed += len(part) + 1
                if part.strip(" \t").lower() == "chunked":
                    seen = self._chunked = True
            self._encoding.append(text)
        elif lower in ("connection", "proxy-connection"):
            self._connection.update(
                part.strip(" \t").lower() for part in text.split(",")
            )
        elif lower == "upgrade":
            self._has_upgrade = True

    def _headers_done(self, size: int, events: list[tuple[Any, ...]]) -> None:
        response = self.response
        connect = (
            self.request_method == "CONNECT" if response else self._method == "CONNECT"
        )
        upgrading = self._has_upgrade and "upgrade" in self._connection
        self._upgrade = connect or (upgrading and (not response or self._status == 101))
        bodyless = response and (
            self.request_method == "HEAD"
            or 100 <= self._status < 200
            or self._status in (204, 304)
        )
        if (self._major, self._minor) >= (1, 1) and self._major == 1:
            keep = "close" not in self._connection
        else:
            keep = "keep-alive" in self._connection
        until_eof = (
            response
            and not bodyless
            and not self._upgrade
            and not self._chunked
            and (self._length is None or bool(self._encoding))
        )
        self._keep_alive = keep and not until_eof
        if self._method == "PRI":
            raise _Error("PAUSED_H2_UPGRADE", "Pause on PRI/Upgrade", size)
        events.append(
            (
                "headers",
                self._method,
                self._url,
                self._status,
                self._reason,
                self._major,
                self._minor,
                self._raw,
                self._keep_alive,
                self._upgrade,
            )
        )
        self._raw = []
        self._counted = 0
        if bodyless or (
            # What follows a CONNECT is the tunnel, whatever the headers say.
            self._upgrade and (response or connect or self._unknown_encoding())
        ):
            self._complete(events)
        elif self._chunked:
            self._state = _CHUNK_SIZE
        elif self._encoding:
            if not response:
                raise _Error(
                    "INVALID_TRANSFER_ENCODING",
                    "Request has invalid `Transfer-Encoding`",
                    size,
                )
            self._state = _UNTIL_EOF
        elif self._length is not None:
            if self._length:
                self._remaining = self._length
                self._state = _LENGTH
            else:
                self._complete(events)
        elif response:
            self._state = _UNTIL_EOF
        else:
            self._complete(events)

    def _unknown_encoding(self) -> bool:
        return bool(self._encoding) and not self._chunked

    def _complete(self, events: list[tuple[Any, ...]]) -> None:
        events.append(("complete",))
        upgrade, keep = self._upgrade, self._keep_alive
        informational = self.response and 100 <= self._status < 200
        self._raw = []
        self._counted = 0
        if not informational:
            self.request_method = ""
        if upgrade:
            self._state = _UPGRADED
        else:
            self._state = _START if keep else _CLOSED

    # Chunks ---------------------------------------------------------------

    def _chunk_size(self, line: bytes) -> None:
        digits = _HEX.match(line).end()
        if not digits:
            raise _Error("INVALID_CHUNK_SIZE", "Invalid character in chunk size")
        number = int(line[: min(digits, 40)], 16)
        if number > _MAX_UINT64 or digits > 40:
            significant = len(line[:digits].lstrip(b"0"))
            raise _Error(
                "INVALID_CHUNK_SIZE",
                "Chunk size overflow",
                digits - significant + min(significant, 17),
            )
        at = digits
        if line[at : at + 1] not in (b";", b"\r", b"\n"):
            at += line[at : at + 1] in (b" ", b"\t")
            raise _Error("INVALID_CHUNK_SIZE", "Invalid character in chunk size", at)
        while line[at : at + 1] == b";":
            at = self._extension(line, at + 1)
        if line[at:] != b"\r\n":
            if line[at : at + 1] == b"\n":
                raise _Error(
                    "CR_EXPECTED", "Missing expected CR after chunk size", at + 1
                )
            raise _Error("STRICT", "Expected LF after chunk size", at + 1)
        self._extensions += max(0, at - digits)
        if self._extensions > _MAX_CHUNK_EXTENSIONS:
            raise _Error(
                "CHUNK_EXTENSIONS_OVERFLOW",
                "Chunk extensions overflow",
                len(line) - 1,
            )
        if number:
            self._remaining = number
            self._state = _CHUNK_DATA
        else:
            self._extensions = 0
            self._counted = 0
            self._state = _TRAILER

    def _extension(self, line: bytes, at: int) -> int:
        name_end = _EXT_NAME.match(line, at).end()
        following = line[name_end : name_end + 1]
        if following not in (b"=", b";", b"\r", b"\n"):
            raise _Error(
                "STRICT", "Invalid character in chunk extensions name", name_end + 1
            )
        if name_end == at:
            raise _Error("STRICT", "Invalid character in chunk extensions", at + 1)
        if following != b"=":
            return name_end
        value = name_end + 1
        quoted = _QUOTED.match(line, value)
        end = quoted.end() if quoted else _EXT_NAME.match(line, value).end()
        if line[end : end + 1] not in (b";", b"\r", b"\n"):
            raise _Error(
                "STRICT", "Invalid character in chunk extensions value", end + 1
            )
        return end

    def _bad_chunk_end(self, line: bytes) -> None:
        if line.startswith(b"\n"):
            raise _Error("CR_EXPECTED", "Missing expected CR after chunk data", 1)
        at = 1 if line.startswith(b"\r") else 0
        raise _Error("STRICT", "Expected LF after chunk data", at)


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    pack: Any = realm.evaluate_script("(...items) => items")
    make: Any = realm.evaluate_script(
        "(execute, finish, expect, resume, idle) => "
        "({ execute, finish, expect, resume, idle })"
    )

    def to_js(events: list[tuple[Any, ...]]) -> Any:
        result = []
        for event in events:
            kind = event[0]
            items: list[Any] = [kind]
            if kind == "headers":
                _, method, url, status, reason, major, minor, raw, keep, upgrade = event
                items += [
                    js.Undefined if method is None else method,
                    url,
                    float(status),
                    reason,
                    float(major),
                    float(minor),
                    realm.call(pack, None, *raw),
                    keep,
                    upgrade,
                ]
            elif kind == "trailers":
                items.append(realm.call(pack, None, *event[1]))
            else:
                items += [
                    float(item) if isinstance(item, int) else item for item in event[1:]
                ]
            result.append(realm.call(pack, None, *items))
        return realm.call(pack, None, *result)

    def new(response: Any, max_header_size: Any, max_headers: Any) -> Any:
        parser = Parser(bool(response), int(max_header_size), int(max_headers))

        def execute(data: Any) -> Any:
            return to_js(parser.execute(bytes(realm.buffer_view(data))))

        def finish() -> Any:
            return to_js(parser.finish())

        def expect(method: Any) -> None:
            parser.request_method = str(method)

        def resume() -> None:
            parser.resume()

        def idle() -> bool:
            return parser.idle()

        functions = [
            realm.host_function(function, function.__name__, 0)
            for function in (execute, finish, expect, resume, idle)
        ]
        return realm.call(make, None, *functions)

    binding: Any = realm.evaluate_script("({})")
    binding.set("create", realm.host_function(new, "create", 3))
    binding.set("methods", realm.call(pack, None, *METHODS))
    return binding
