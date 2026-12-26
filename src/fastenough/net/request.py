"""What to fetch (ADR 0035)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .headers import Headers, _is_token

__all__ = ["DEFAULT_MAX_BODY", "Request", "Timeouts"]

#: The default limit on a body, both as sent and as decoded, in bytes.
DEFAULT_MAX_BODY = 64 * 1024 * 1024

# Methods the Fetch Standard normalizes to uppercase.
_METHODS = frozenset({"DELETE", "GET", "HEAD", "OPTIONS", "POST", "PUT"})
# Fields that frame the message, which only net may write.
_FRAMING = frozenset({"connection", "content-length", "host", "transfer-encoding"})
_REDIRECT_MODES = ("follow", "error", "manual")
_CACHE_MODES = ("default", "no-store", "reload", "no-cache")


@dataclass(frozen=True, slots=True)
class Timeouts:
    """The time limits of a fetch, in seconds.

    ``connect`` bounds each attempt to connect to an address (TLS handshake
    included), ``idle`` the wait for the next bytes, and ``total`` the whole
    fetch, redirects included. Looking up a host name is bounded by ``total``
    alone, and only when a progress callback is given.
    """

    connect: float = 30.0
    idle: float = 60.0
    total: float = 300.0

    def __post_init__(self) -> None:
        for name in ("connect", "idle", "total"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value > 0):
                raise ValueError(f"{name} must be a positive number, not {value!r}")


@dataclass(frozen=True, slots=True)
class Request:
    """A request for a URL.

    ``redirect`` is ``"follow"``, ``"error"`` (a redirect is a
    :class:`~fastenough.net.NetworkError`) or ``"manual"`` (the redirect
    response is returned). ``timeouts`` and ``max_body`` of ``None`` take the
    session's. ``headers`` may not name ``Host``, ``Content-Length``,
    ``Transfer-Encoding`` or ``Connection``.

    ``navigation`` says that this is a top-level navigation, not a subresource,
    and ``document_url`` names the document that makes it: the one navigated
    from, or the top-level one of a subresource. Cookies depend on both (ADR
    0039). The default is an address typed by the user.

    ``cache`` is ``"default"``, ``"no-store"`` (neither read nor written),
    ``"reload"`` (from the network, then stored) or ``"no-cache"``
    (revalidated first, unless fresh and ``immutable``).
    """

    url: str
    method: str = "GET"
    headers: Headers = field(default_factory=Headers)
    body: bytes | None = None
    redirect: str = "follow"
    timeouts: Timeouts | None = None
    max_body: int | None = None
    navigation: bool = True
    document_url: str | None = None
    cache: str = "default"

    def __post_init__(self) -> None:
        if not isinstance(self.url, str):
            raise TypeError(f"url must be str, not {type(self.url).__name__}")
        if not _is_token(self.method):
            raise ValueError(f"not a method: {self.method!r}")
        if self.method.upper() in _METHODS:
            object.__setattr__(self, "method", self.method.upper())
        headers = Headers(self.headers)
        for name, value in headers.multi_items():
            if not _is_token(name):
                raise ValueError(f"not a header name: {name!r}")
            if name.lower() in _FRAMING:
                raise ValueError(f"net writes the {name} header itself")
            if any(char in value for char in "\r\n\0"):
                raise ValueError(f"the value of {name} has a line break or NUL")
        object.__setattr__(self, "headers", headers)
        if self.body is not None:
            object.__setattr__(self, "body", bytes(self.body))
        if self.redirect not in _REDIRECT_MODES:
            raise ValueError(f"redirect must be one of {_REDIRECT_MODES}")
        if self.cache not in _CACHE_MODES:
            raise ValueError(f"cache must be one of {_CACHE_MODES}")
        if self.max_body is not None and self.max_body < 0:
            raise ValueError("max_body must not be negative")
