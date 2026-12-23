"""Fetching documents and subresources (``docs/modules/net.md``, ADR 0035).

The module runs in the browser process, never in a sandboxed engine process
(ADR 0021). It imports only the standard library and :mod:`fastenough.utils`.
"""

from __future__ import annotations

from .errors import (
    DecodeError,
    FetchTimeoutError,
    HTTPStatusError,
    NetworkError,
    RefusedError,
    TLSError,
    TooLargeError,
    TooManyRedirectsError,
)
from .headers import Headers
from .request import DEFAULT_MAX_BODY, Request, Timeouts
from .response import Response

__all__ = [
    "DEFAULT_MAX_BODY",
    "DecodeError",
    "FetchTimeoutError",
    "HTTPStatusError",
    "Headers",
    "NetworkError",
    "RefusedError",
    "Request",
    "Response",
    "TLSError",
    "Timeouts",
    "TooLargeError",
    "TooManyRedirectsError",
]
