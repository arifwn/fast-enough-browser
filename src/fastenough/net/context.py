"""What a scheme handler is given besides the request."""

from __future__ import annotations

import time
from collections.abc import Callable

from fastenough.utils.progress import _Work

from .errors import FetchTimeoutError, TooLargeError
from .headers import Headers
from .request import Timeouts

__all__ = ["FetchContext"]


class FetchContext:
    """The limits and the progress of one fetch.

    A handler calls :meth:`received` for the bytes it reads and :meth:`tick`
    while it waits; both may raise ``ProgressCancelled``.
    """

    __slots__ = ("_deadline", "_on_headers", "_work", "max_body", "timeouts")

    def __init__(
        self, timeouts: Timeouts, max_body: int, work: _Work | None = None
    ) -> None:
        self.timeouts = timeouts
        self.max_body = max_body
        self._deadline = time.monotonic() + timeouts.total
        self._work = work
        self._on_headers: Callable[[int, Headers], None] | None = None
        if work is not None:
            work.every(1)

    def remaining(self) -> float:
        """The seconds left for the whole fetch.

        Raises :class:`~fastenough.net.FetchTimeoutError` when there are none.
        """
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise FetchTimeoutError(f"the fetch took over {self.timeouts.total:g} s")
        return left

    def check_size(self, size: int) -> None:
        """Raise :class:`~fastenough.net.TooLargeError` if a body is too big."""
        if size > self.max_body:
            raise TooLargeError(f"the body is over the limit of {self.max_body} bytes")

    def headers_received(self, status: int, headers: Headers) -> None:
        """Say what the response's headers are, before its body is read.

        Cookies are then kept even if the body fails. A handler that does not
        call it has them taken from the response it returns.
        """
        if self._on_headers is not None:
            self._on_headers(status, headers)

    def expect(self, total: int) -> None:
        """Say how many bytes will be received."""
        if self._work is not None:
            self._work.step(total=total)

    def received(self, count: int) -> None:
        """Count bytes received."""
        if self._work is not None:
            self._work.advance(count)

    def tick(self) -> None:
        """Say "still waiting"."""
        if self._work is not None:
            self._work.step()

    def check_callback(self, error: BaseException) -> None:
        """Raise ``error`` again if the progress callback raised it."""
        if self._work is not None:
            self._work._reporter.check(error)
