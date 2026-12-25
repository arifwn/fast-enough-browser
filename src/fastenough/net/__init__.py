"""Fetching documents and subresources (``docs/modules/net.md``, ADR 0035).

The module runs in the browser process, never in a sandboxed engine process
(ADR 0021). It imports only the standard library and :mod:`fastenough.utils`.
"""

from __future__ import annotations

from .cache import CacheKey, CacheStore, MemoryCache, StoredResponse
from .context import FetchContext
from .cookies import Cookie, CookieContext, CookieJar, CookieStore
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
from .session import (
    DEFAULT_ACCEPT,
    DEFAULT_USER_AGENT,
    MAX_REDIRECTS,
    SchemeHandler,
    Session,
)
from .stream import ResponseStream

__all__ = [
    "DEFAULT_ACCEPT",
    "DEFAULT_MAX_BODY",
    "DEFAULT_USER_AGENT",
    "MAX_REDIRECTS",
    "CacheKey",
    "CacheStore",
    "Cookie",
    "CookieContext",
    "CookieJar",
    "CookieStore",
    "DecodeError",
    "FetchContext",
    "FetchTimeoutError",
    "HTTPStatusError",
    "Headers",
    "MemoryCache",
    "NetworkError",
    "RefusedError",
    "Request",
    "Response",
    "ResponseStream",
    "SchemeHandler",
    "Session",
    "StoredResponse",
    "TLSError",
    "Timeouts",
    "TooLargeError",
    "TooManyRedirectsError",
]
