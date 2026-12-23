"""Fetching documents and subresources (``docs/modules/net.md``, ADR 0035).

The module runs in the browser process, never in a sandboxed engine process
(ADR 0021). It imports only the standard library and :mod:`fastenough.utils`.
"""

from __future__ import annotations

from .context import FetchContext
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
from .session import SchemeHandler, Session

__all__ = [
    "DEFAULT_MAX_BODY",
    "DecodeError",
    "FetchContext",
    "FetchTimeoutError",
    "HTTPStatusError",
    "Headers",
    "NetworkError",
    "RefusedError",
    "Request",
    "Response",
    "SchemeHandler",
    "Session",
    "TLSError",
    "Timeouts",
    "TooLargeError",
    "TooManyRedirectsError",
]
