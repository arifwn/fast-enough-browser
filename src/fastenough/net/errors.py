"""The errors :mod:`fastenough.net` raises (ADR 0035).

An HTTP error status is not one of them: a 404 is a response.
"""

from __future__ import annotations

__all__ = [
    "DecodeError",
    "FetchTimeoutError",
    "HTTPStatusError",
    "NetworkError",
    "RefusedError",
    "TLSError",
    "TooLargeError",
    "TooManyRedirectsError",
]


class NetworkError(Exception):
    """A fetch failed. ``url`` is the URL that was being fetched, if known."""

    def __init__(self, message: str, url: str | None = None) -> None:
        super().__init__(message)
        self.url = url


class FetchTimeoutError(NetworkError):
    """Connecting, waiting for data or the whole fetch took too long."""


class TooManyRedirectsError(NetworkError):
    """More than 20 redirects."""


class TooLargeError(NetworkError):
    """A body, or the headers, are over the limit."""


class TLSError(NetworkError):
    """The TLS handshake or the certificate check failed."""


class RefusedError(NetworkError):
    """A rule of the browser refused the request, which was not sent."""


class DecodeError(NetworkError):
    """The body could not be decoded (a bad or unsupported content coding)."""


class HTTPStatusError(NetworkError):
    """A subresource was answered with a status outside 200 to 299.

    Only :meth:`fastenough.net.Session.loader` raises it.
    """

    def __init__(self, message: str, url: str | None = None, status: int = 0) -> None:
        super().__init__(message, url)
        self.status = status
