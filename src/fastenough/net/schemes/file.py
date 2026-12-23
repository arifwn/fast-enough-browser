"""``file:`` URLs.

The path is the percent-decoded path of the URL, as bytes on POSIX. The host
must be empty or ``localhost``. On Windows ``file:///C:/x`` and the old
``file:///C|/x`` name ``C:\\x``. UNC hosts are refused (not tested on Windows).

Symlinks are followed, as browsers do. Only regular files are read:
directories are refused, and so are pipes and devices, which could block or
never end. The type comes from the extension with :mod:`mimetypes`; the
system's type files are not read, so the answer does not depend on the machine.
"""

from __future__ import annotations

import mimetypes
import os
import re
import stat
from urllib.parse import unquote_to_bytes

from ..context import FetchContext
from ..errors import NetworkError, RefusedError
from ..request import Request
from ..response import Response

__all__ = ["fetch_file"]

_TYPES = mimetypes.MimeTypes()
_CHUNK = 1 << 16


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


def fetch_file(request: Request, context: FetchContext) -> Response:
    if request.method not in ("GET", "HEAD"):
        raise NetworkError(f"file: does not take {request.method}")
    path = _path(request.url)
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
            context.check_size(info.st_size)
            context.expect(info.st_size)
            chunks: list[bytes] = []
            size = 0
            # Some files (in /proc) say they are empty and are not.
            while chunk := os.read(fd, _CHUNK):
                size += len(chunk)
                context.check_size(size)
                context.remaining()
                context.received(len(chunk))
                chunks.append(chunk)
        finally:
            os.close(fd)
    except (OSError, ValueError) as error:
        context.check_callback(error)
        raise NetworkError(f"cannot read {path!r}: {error}") from error
    body = b"".join(chunks)
    headers = [("Content-Length", str(len(body)))]
    if content_type := _content_type(path):
        headers.append(("Content-Type", content_type))
    return Response(
        request.url,
        headers=headers,
        body=b"" if request.method == "HEAD" else body,
    )
