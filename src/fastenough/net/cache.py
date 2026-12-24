"""A private HTTP cache: RFC 9111, as Chrome 158 behaves (ADR 0039).

A :class:`CacheStore` only keeps responses; :class:`MemoryCache` is the
built-in one. What may be stored and reused is decided by the private
functions below, which :class:`~fastenough.net.Session` calls.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from ._dates import parse_date
from .headers import Headers

__all__ = ["CacheKey", "CacheStore", "MemoryCache", "StoredResponse"]

#: The partition (a top-level site, or ``""``) and the URL without fragment.
CacheKey = tuple[str, str]

DEFAULT_MAX_BYTES = 32 * 1024 * 1024
# What an entry, and a header field, cost besides their text and the body, as
# measured with tracemalloc.
_OVERHEAD = 1024
_FIELD_OVERHEAD = 320
# Responses cacheable without explicit freshness (RFC 9110), but not 206.
_CACHEABLE = frozenset({200, 203, 204, 300, 301, 308, 404, 405, 410, 414, 501})
_PERMANENT = frozenset({300, 301, 308, 410})
_MAX_SECONDS = 2**31
# Not Chrome's: a response that varies on more than this is not stored.
_MAX_VARY = 100
# What a 304 may not change: it describes the stored body, or the connection.
_KEPT_ON_304 = frozenset(
    {
        "connection",
        "content-encoding",
        "content-length",
        "content-location",
        "content-md5",
        "content-range",
        "content-type",
        "etag",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "set-cookie",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "www-authenticate",
        "x-frame-options",
        "x-xss-protection",
    }
)
_KEPT_PREFIXES = ("x-content-", "x-webkit-")
_DIRECTIVE = re.compile(r'(?:"(?:[^"\\]+|\\.)*"?|[^,"]+)+')


@dataclass(frozen=True, slots=True)
class StoredResponse:
    """A response as a cache keeps it.

    ``request_time`` and ``response_time`` are seconds since 1970. ``vary``
    holds the request header values the response depends on. ``body_read`` is
    false for a redirect whose body was never read.
    """

    status: int
    status_text: str
    headers: Headers
    body: bytes
    request_time: float
    response_time: float
    vary: tuple[tuple[str, str], ...] = ()
    body_read: bool = True

    @property
    def size(self) -> int:
        """About how many bytes of memory this takes."""
        fields = [*self.headers.multi_items(), *self.vary]
        text = sum(len(name) + len(value) for name, value in fields)
        return _OVERHEAD + len(self.body) + text + _FIELD_OVERHEAD * len(fields)


@runtime_checkable
class CacheStore(Protocol):
    """Where a session keeps responses (ADR 0019).

    The methods may be called from several threads at once. A store may drop
    or refuse any entry.
    """

    def get(self, key: CacheKey) -> StoredResponse | None: ...

    def put(self, key: CacheKey, entry: StoredResponse) -> None: ...

    def remove(self, key: CacheKey) -> None: ...

    def remove_url(self, url: str) -> None:
        """Remove what is stored for ``url`` in every partition."""
        ...

    def clear(self) -> None: ...


class MemoryCache:
    """The built-in :class:`CacheStore`: least recently used, within a budget.

    ``max_bytes`` counts bodies, headers, URLs and a fixed cost per entry. An
    entry over ``max_entry_bytes`` (an eighth of the budget) is not stored.
    """

    def __init__(
        self,
        max_bytes: int = DEFAULT_MAX_BYTES,
        *,
        max_entry_bytes: int | None = None,
    ) -> None:
        if max_bytes < 0:
            raise ValueError("max_bytes must not be negative")
        self.max_bytes = max_bytes
        self.max_entry_bytes = (
            max_bytes // 8 if max_entry_bytes is None else max_entry_bytes
        )
        self._lock = threading.Lock()
        self._entries: OrderedDict[CacheKey, tuple[StoredResponse, int]] = OrderedDict()
        self._urls: dict[str, set[str]] = {}
        self._size = 0

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def size(self) -> int:
        """The bytes counted against ``max_bytes``."""
        return self._size

    def get(self, key: CacheKey) -> StoredResponse | None:
        with self._lock:
            found = self._entries.get(key)
            if found is None:
                return None
            self._entries.move_to_end(key)
            return found[0]

    def put(self, key: CacheKey, entry: StoredResponse) -> None:
        size = entry.size + len(key[0]) + len(key[1])
        with self._lock:
            self._remove(key)
            if size > min(self.max_entry_bytes, self.max_bytes):
                return
            while self._size + size > self.max_bytes:
                self._remove(next(iter(self._entries)))
            self._entries[key] = entry, size
            self._urls.setdefault(key[1], set()).add(key[0])
            self._size += size

    def remove(self, key: CacheKey) -> None:
        with self._lock:
            self._remove(key)

    def remove_url(self, url: str) -> None:
        with self._lock:
            for partition in list(self._urls.get(url, ())):
                self._remove((partition, url))

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._urls.clear()
            self._size = 0

    def _remove(self, key: CacheKey) -> None:
        found = self._entries.pop(key, None)
        if found is None:
            return
        self._size -= found[1]
        partitions = self._urls[key[1]]
        partitions.discard(key[0])
        if not partitions:
            del self._urls[key[1]]


# The rules.


def _cache_control(headers: Headers) -> dict[str, str]:
    """The ``Cache-Control`` directives; the first of a name counts."""
    directives: dict[str, str] = {}
    for value in headers.get_all("cache-control"):
        for part in _DIRECTIVE.findall(value):
            name, _, argument = part.partition("=")
            directives.setdefault(name.strip(" \t").lower(), argument.strip(" \t"))
    return directives


def _seconds(text: str) -> int | None:
    """delta-seconds: ASCII digits, however many."""
    if not re.fullmatch("[0-9]+", text):
        return None
    digits = text.lstrip("0")
    return _MAX_SECONDS if len(digits) > 10 else min(int(digits or 0), _MAX_SECONDS)


def _date(headers: Headers, name: str) -> float | None:
    values = headers.get_all(name)
    return parse_date(values[0]) if values else None


def _lifetime(entry: StoredResponse) -> float:
    """For how many seconds from its date the response is fresh."""
    headers = entry.headers
    directives = _cache_control(headers)
    if "no-cache" in directives or "no-store" in directives:
        return 0.0
    if "no-cache" in ",".join(headers.get_all("pragma")).lower():
        return 0.0
    max_age = _seconds(directives.get("max-age", ""))
    if max_age is not None:
        return max_age
    date = _date(headers, "date")
    if date is None:
        date = entry.response_time
    if "expires" in headers:
        expires = _date(headers, "expires")
        return 0.0 if expires is None else max(0.0, expires - date)
    if entry.status in (200, 203) and "must-revalidate" not in directives:
        modified = _date(headers, "last-modified")
        if modified is not None and modified <= date:
            return (date - modified) / 10
    return float("inf") if entry.status in _PERMANENT else 0.0


def _age(entry: StoredResponse, now: float) -> float:
    """RFC 9111 §4.2.3."""
    date = _date(entry.headers, "date")
    if date is None:
        date = entry.response_time
    values = entry.headers.get_all("age")
    age = (_seconds(values[0]) or 0) if values else 0
    initial = max(
        0.0,
        entry.response_time - date,
        age + entry.response_time - entry.request_time,
    )
    return initial + max(0.0, now - entry.response_time)


def _is_fresh(entry: StoredResponse, now: float) -> bool:
    return _lifetime(entry) > _age(entry, now)


def _is_immutable(entry: StoredResponse) -> bool:
    return "immutable" in _cache_control(entry.headers)


def _request_allows(entry: StoredResponse, request: Headers, now: float) -> bool:
    """Whether the request's own directives let a fresh response be reused."""
    directives = _cache_control(request)
    if "no-cache" in directives:
        return False
    # Pragma counts only without Cache-Control (RFC 9111 §5.4).
    if not directives and "no-cache" in request.get("pragma", "").lower():
        return False
    max_age = _seconds(directives.get("max-age", ""))
    return max_age is None or (max_age > 0 and _age(entry, now) <= max_age)


def _validators(entry: StoredResponse) -> list[tuple[str, str]]:
    """The header fields that ask whether the stored response still holds."""
    fields = []
    for source, name in (
        ("etag", "If-None-Match"),
        ("last-modified", "If-Modified-Since"),
    ):
        values = entry.headers.get_all(source)
        if values and values[0]:
            fields.append((name, values[0]))
    return fields


def _vary_names(headers: Headers) -> list[str]:
    names = (
        name.strip(" \t").lower()
        for value in headers.get_all("vary")
        for name in value.split(",")
    )
    return list(dict.fromkeys(name for name in names if name))


def _vary_values(headers: Headers, request: Headers) -> tuple[tuple[str, str], ...]:
    return tuple((name, request.get(name, "")) for name in _vary_names(headers))


def _matches(entry: StoredResponse, request: Headers) -> bool:
    return all(request.get(name, "") == value for name, value in entry.vary)


def _storable(entry: StoredResponse) -> bool:
    """Whether the response to a ``GET`` may, and is worth, keeping."""
    status, headers = entry.status, entry.headers
    directives = _cache_control(headers)
    if "no-store" in directives or status < 200 or status in (206, 304):
        return False
    names = _vary_names(headers)
    if "*" in names or "authorization" in names or len(names) > _MAX_VARY:
        return False
    explicit = (
        _seconds(directives.get("max-age", "")) is not None
        or "expires" in headers
        or "public" in directives
    )
    if status not in _CACHEABLE and not explicit:
        return False
    # Neither fresh nor able to be revalidated, it would never be used.
    return bool(_validators(entry)) or _is_fresh(entry, entry.response_time)


def _without_cookies(headers: Headers) -> Headers:
    return Headers(
        (name, value)
        for name, value in headers.multi_items()
        if name.lower() not in ("set-cookie", "set-cookie2")
    )


def _refreshed(
    entry: StoredResponse,
    headers: Headers,
    request_time: float,
    response_time: float,
) -> StoredResponse:
    """``entry`` after a ``304`` with ``headers``."""
    new = [
        (name, value)
        for name, value in headers.multi_items()
        if name.lower() not in _KEPT_ON_304
        and not name.lower().startswith(_KEPT_PREFIXES)
    ]
    replaced = {name.lower() for name, _ in new}
    # The age of the old response says nothing about the new answer.
    replaced.add("age")
    old = [
        (name, value)
        for name, value in entry.headers.multi_items()
        if name.lower() not in replaced
    ]
    return replace(
        entry,
        headers=Headers(old + new),
        request_time=request_time,
        response_time=response_time,
    )
