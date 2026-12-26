"""A response whose body has not been taken yet (ADR 0044)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol, Self

from fastenough.utils.progress import ProgressEvent, _reporter, _Work
from fastenough.utils.resource import mime_essence

from .context import FetchContext
from .errors import HTTPStatusError, NetworkError
from .response import Response
from .schemes.file import FileBody

if TYPE_CHECKING:
    from .schemes.http import _Body

__all__ = ["ResponseStream"]

# A file of one of these types that was sent "gzip-encoded" is the gzip file
# itself: servers set both headers for a file they merely read from disk.
_GZIP_TYPES = frozenset({"application/gzip", "application/x-gzip"})
_PIECE = 1 << 16
_CONTENT_RANGE = re.compile(r"bytes ([0-9]{1,18})-([0-9]{1,18})/([0-9]{1,18}|\*)")


class _Sink(Protocol):
    def write(self, data: bytes, /) -> object: ...


class ResponseStream:
    """The answer to :meth:`Session.open`: the head, and a body to take once.

    ``response`` has the status, headers and final URL and an empty body.
    Take the body with :meth:`read` or :meth:`save`, on any one thread, then
    :meth:`close` (a ``with`` block does).
    """

    def __init__(
        self,
        response: Response,
        context: FetchContext,
        body: _Body | FileBody | None,
        store: Callable[[bytes | None], None] | None,
    ) -> None:
        # A body that came whole (the cache, data:) is kept apart.
        self.response = replace(response, body=b"")
        self._data = response.body
        self._context = context
        self._body = body
        self._store = store
        self._taken = False
        #: The position in the resource at which the body starts: 0 unless a
        #: resumed fetch was answered with a ``206``.
        self.offset = 0
        #: The size of the whole resource as sent, if the server said.
        self.total = self._length()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Drop the connection. A body not taken is not read."""
        self._taken = True
        body, self._body = self._body, None
        if body is not None:
            body.close()

    def _length(self) -> int | None:
        if self._body is None:
            return len(self._data) or None
        headers = self.response.headers
        if "transfer-encoding" in headers:
            return None
        values = {
            part.strip(" \t")
            for value in headers.get_all("content-length")
            for part in value.split(",")
        }
        value = values.pop() if len(values) == 1 else ""
        return int(value) if re.fullmatch("[0-9]{1,18}", value) else None

    @property
    def decodes(self) -> bool:
        """Whether :meth:`save` undoes a ``Content-Encoding``."""
        if self._body is None:
            return False
        codings = [
            coding.strip(" \t").lower()
            for value in self.response.headers.get_all("content-encoding")
            for coding in value.split(",")
        ]
        codings = [c for c in codings if c not in ("", "identity", "none")]
        if (
            codings in (["gzip"], ["x-gzip"])
            and mime_essence(self.response.content_type) in _GZIP_TYPES
        ):
            return False
        return bool(codings)

    @property
    def validator(self) -> str | None:
        """What a later try gives to :meth:`Session.open` with an ``offset``,
        or ``None`` if the fetch cannot be resumed."""
        headers = self.response.headers
        if (
            self.decodes  # offsets count the bytes as sent
            or self.response.status not in (200, 206)
            or headers.get("accept-ranges", "").strip().lower() == "none"
        ):
            return None
        etag = headers.get("etag")
        if etag and not etag.startswith("W/"):  # If-Range takes no weak one
            return etag
        return headers.get("last-modified")

    def _resume(self, offset: int) -> None:
        status = self.response.status
        if status == 200:
            return
        url = self.response.url
        if status != 206:
            raise HTTPStatusError(f"HTTP status {status}", url, status)
        found = _CONTENT_RANGE.fullmatch(
            self.response.headers.get("content-range", "").strip()
        )
        if not found or int(found[1]) != offset or self.decodes:
            raise NetworkError("the server sent another range than was asked", url)
        total = None if found[3] == "*" else int(found[3])
        if total is not None and int(found[2]) != total - 1:
            raise NetworkError("the server sent another range than was asked", url)
        self.offset = offset
        self.total = total

    def _take(self) -> None:
        if self._taken:
            raise RuntimeError("the body has been taken or the stream closed")
        self._taken = True

    @contextmanager
    def _errors(self) -> Iterator[None]:
        url = self.response.url
        try:
            yield
        except NetworkError as error:
            self._context.check_callback(error)
            if error.url is None:
                error.url = url
            raise

    def read(
        self, *, progress: Callable[[ProgressEvent], object] | None = None
    ) -> Response:
        """The whole response, body included, as :meth:`Session.fetch` gives it:
        under its size and time limits, and kept by the cache."""
        reporter = _reporter(progress)
        if reporter is None:
            return self._read(None)
        with reporter.start("fetch", self.response.url) as work:
            work.cached = self.response.from_cache
            return self._read(work)

    def _read(self, work: _Work | None) -> Response:
        self._take()
        self._context.report_to(work)
        data = self._data
        body = self._body
        try:
            with self._errors():
                if body is not None:
                    data = b"".join(body.pieces())
        finally:
            self.close()
        if work is not None and data:
            work.flush()
        if self._store is not None:
            self._store(data)
        headers = self.response.headers
        if isinstance(body, FileBody):  # the file may not be the size it said
            headers = [
                (name, str(len(data)) if name.lower() == "content-length" else value)
                for name, value in headers.multi_items()
            ]
        return replace(self.response, headers=headers, body=data)

    def save(
        self,
        sink: _Sink,
        *,
        limit: int | None = None,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> int:
        """Write the body to ``sink`` a piece at a time, and return how many
        bytes were written.

        There is no overall time limit, only the idle one for each wait, and
        no size limit unless ``limit`` gives one (for the bytes as sent and as
        decoded). Nothing is stored in the cache. ``sink.write`` must take all
        it is given; what it raises is passed on unchanged. ``progress`` hears
        of one ``fetch`` whose ``done`` counts bytes as sent from the start of
        the resource, :attr:`offset` included.
        """
        self._take()
        self._context.unbounded(limit)
        reporter = _reporter(progress)
        if reporter is None:
            return self._save(sink, None)
        with reporter.start("fetch", self.response.url) as work:
            work.cached = self.response.from_cache
            return self._save(sink, work)

    def _save(self, sink: _Sink, work: _Work | None) -> int:
        context = self._context
        context.report_to(work)
        written = 0
        try:
            with self._errors():
                if self._store is not None:
                    self._store(None)
                if work is not None:
                    if self.total is not None:
                        work.step(total=self.total)
                    work.advance(self.offset)
                if self._body is None:
                    context.check_size(len(self._data))
                    pieces = (
                        self._data[at : at + _PIECE]
                        for at in range(0, len(self._data), _PIECE)
                    )
                    for piece in pieces:
                        context.received(len(piece))
                        sink.write(piece)
                        written += len(piece)
                else:
                    for piece in self._body.pieces(decode=self.decodes):
                        sink.write(piece)
                        written += len(piece)
        finally:
            self.close()
        if work is not None and written:
            work.flush()
        return written
