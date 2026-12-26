"""``file:`` URLs.

The path is the percent-decoded path of the URL, as bytes on POSIX. The host
must be empty or ``localhost``. On Windows ``file:///C:/x`` and the old
``file:///C|/x`` name ``C:\\x``. UNC hosts are refused (not tested on Windows).

Symlinks are followed, as browsers do. Only regular files are read:
directories are refused, and so are pipes and devices, which could block or
never end. The type comes from the extension with :mod:`mimetypes`; the
system's type files are not read, so the answer does not depend on the machine.

:func:`open_file` leaves the body in the open file, so that a file of any size
can be copied (ADR 0044). Its ``ETag`` is made of the inode, the size and the
modification time, and a ``Range`` request whose ``If-Range`` is that value is
answered from that byte on.
"""

from __future__ import annotations

import mimetypes
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import replace
from urllib.parse import unquote_to_bytes

from ..context import FetchContext
from ..errors import NetworkError, RefusedError
from ..request import Request
from ..response import Response

__all__ = ["FileBody", "fetch_file", "open_file"]

_TYPES = mimetypes.MimeTypes()
_CHUNK = 1 << 16
_RANGE = re.compile(r"bytes=([0-9]{1,18})-")


def _path(url: str) -> str:
    rest = url[len("file:") :].partition("#")[0].partition("?")[0]
    if rest.startswith("//"):
        host, slash, rest = rest[2:].partition("/")
        if host.lower() not in ("", "localhost"):
            raise RefusedError(f"file: on the host {host!r} is refused")
        rest = slash + rest
    if not rest.startswith("/"):
        raise NetworkError(f"not an absolute file: URL: {url[:200]!r}")
    if "%2f" in rest.lower():
        raise NetworkError("a file: URL may not hold an encoded slash")
    raw = unquote_to_bytes(rest.encode("utf-8", "surrogateescape"))
    if b"\0" in raw:
        raise NetworkError("a file: URL may not hold a NUL")
    path = os.fsdecode(raw)
    if os.name == "nt" and re.match(r"/[A-Za-z][:|]", path):
        path = f"{path[1]}:{path[3:]}"
    return path


def _content_type(path: str) -> str | None:
    kind, encoding = _TYPES.guess_type(os.path.basename(path))
    # "a.svg.gz" is gzip data, not SVG.
    return "application/gzip" if encoding == "gzip" else None if encoding else kind


def _chunks(fd: int, path: str, context: FetchContext) -> Iterator[bytes]:
    """The rest of the file, under the context's limits, reporting each piece."""
    size = 0
    while True:
        try:
            chunk = os.read(fd, _CHUNK)
        except OSError as error:  # what a progress callback raises is not this
            raise NetworkError(f"cannot read {path!r}: {error}") from error
        if not chunk:
            return
        size += len(chunk)
        context.check_size(size)
        context.remaining()
        context.received(len(chunk))
        yield chunk


class FileBody:
    """The unread body of a ``file:`` response, which holds the file open."""

    def __init__(
        self, fd: int, path: str, size: int, offset: int, context: FetchContext
    ) -> None:
        self._fd: int | None = fd
        self._path = path
        self._size = size
        self._offset = offset
        self._context = context

    def pieces(self, decode: bool = True) -> Iterator[bytes]:
        """The body, once; a file has no coding to undo. Raises
        :class:`~fastenough.net.NetworkError`."""
        assert self._fd is not None
        # Checked here, not at the opening: saving has no size limit.
        self._context.check_size(self._size - self._offset)
        self._context.expect(self._size)
        yield from _chunks(self._fd, self._path, self._context)

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)


def open_file(
    request: Request, context: FetchContext
) -> tuple[Response, FileBody | None]:
    """The response head and, if it has one to read, its body.

    A file that says it is empty is read at once, as some (in ``/proc``) are
    not; the response then holds the body.
    """
    if request.method not in ("GET", "HEAD"):
        raise NetworkError(f"file: does not take {request.method}")
    path = _path(request.url)
    headers: list[tuple[str, str]] = []
    if content_type := _content_type(path):
        headers.append(("Content-Type", content_type))
    status, status_text = 200, "OK"
    data = b""
    offset = 0
    keep = False
    try:
        # Without O_NONBLOCK opening a pipe with no writer would never return.
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode):
                raise NetworkError(f"{path!r} is a directory")
            if not stat.S_ISREG(info.st_mode):
                raise NetworkError(f"{path!r} is not a regular file")
            size = length = info.st_size
            if size == 0:
                data = b"".join(_chunks(fd, path, context))
                length = len(data)
                if request.method == "HEAD":
                    data = b""
            else:
                etag = f'"{info.st_ino:x}-{size:x}-{info.st_mtime_ns:x}"'
                headers.append(("ETag", etag))
                wanted = _RANGE.fullmatch(request.headers.get("range", ""))
                if wanted and request.headers.get("if-range") == etag:
                    offset = int(wanted[1])
                    if offset < size:
                        status, status_text = 206, "Partial Content"
                        length = size - offset
                        headers.append(
                            ("Content-Range", f"bytes {offset}-{size - 1}/{size}")
                        )
                        os.lseek(fd, offset, os.SEEK_SET)
                    else:
                        status, status_text = 416, "Range Not Satisfiable"
                        headers.append(("Content-Range", f"bytes */{size}"))
                        length = 0
                keep = request.method == "GET" and status != 416
        finally:
            if not keep:
                os.close(fd)
    except (OSError, ValueError) as error:
        context.check_callback(error)
        raise NetworkError(f"cannot read {path!r}: {error}") from error
    headers.insert(0, ("Content-Length", str(length)))
    response = Response(
        request.url,
        status=status,
        status_text=status_text,
        headers=headers,
        body=data,
    )
    body = FileBody(fd, path, size, offset, context) if keep else None
    return response, body


def fetch_file(request: Request, context: FetchContext) -> Response:
    response, body = open_file(request, context)
    if body is None:
        return response
    try:
        data = b"".join(body.pieces())
    finally:
        body.close()
    return replace(response, body=data)
