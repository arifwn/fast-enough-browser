"""Cookies: RFC 6265bis, as Chrome 158 behaves where they differ (ADR 0039).

A :class:`~fastenough.net.Session` asks its :class:`CookieStore` for the
``Cookie`` header of every request it sends, and hands it every ``Set-Cookie``
of every response. :class:`CookieJar` is the built-in one.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from ._dates import parse_date
from ._psl import is_ip_address, public_suffix, registrable_domain, site_of
from ._url import HTTPURL, parse_http_url

__all__ = ["Cookie", "CookieContext", "CookieJar", "CookieStore"]

# Chrome's limits.
_MAX_NAME_VALUE = 4096
_MAX_ATTRIBUTE = 1024
_MAX_AGE = 400 * 86_400
_SITE_LIMIT, _SITE_KEPT = 180, 150
_SITE_RECENT = 50  # the most recently used of a site are never evicted
_LIMIT, _KEPT = 3_300, 3_000
# How long a cookie that named no SameSite goes with a cross-site POST.
_LAX_POST = 120.0
# Not Chrome's: what a host and a path may add to the memory of a cookie.
_MAX_HOST = 255

# Controls but not the tab, in a whole Set-Cookie line.
_CONTROLS = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
_NUMBER = re.compile(r"-?[0-9]+")
_PREFIXES = ("__secure-", "__host-http-", "__http-", "__host-")


@dataclass(frozen=True, slots=True)
class Cookie:
    """One cookie.

    ``domain`` has no leading dot; with ``host_only`` it goes to that host
    alone, else to its subdomains too. ``same_site`` is ``"strict"``,
    ``"lax"``, ``"none"`` or ``None`` for a cookie that named none.
    ``expires`` is in seconds since 1970, ``None`` for a session cookie.
    ``partition_key`` is the top-level site of a ``Partitioned`` cookie.
    """

    name: str
    value: str
    domain: str
    path: str = "/"
    host_only: bool = True
    secure: bool = False
    http_only: bool = False
    same_site: str | None = None
    expires: float | None = None
    created: float = 0.0
    last_access: float = 0.0
    partition_key: str | None = None


@dataclass(frozen=True, slots=True)
class CookieContext:
    """What a request is, for the rules that protect one site from another.

    ``top_level_site`` is the site of the page in the address bar, ``None``
    for one that has no site. ``same_site`` says that the request comes from
    the site it goes to, ``navigation`` that it is a top-level navigation and
    ``safe_method`` that it is a ``GET``, ``HEAD``, ``OPTIONS`` or ``TRACE``.
    With ``block_unpartitioned`` (a blocked third party) only ``Partitioned``
    cookies are sent and stored. The default is an address typed by the user.
    """

    top_level_site: str | None = None
    same_site: bool = True
    navigation: bool = True
    safe_method: bool = True
    block_unpartitioned: bool = False


@runtime_checkable
class CookieStore(Protocol):
    """What a session needs of a cookie jar (ADR 0019).

    Both methods may be called from several threads at once.
    """

    def cookie_header(self, url: str, context: CookieContext) -> str | None:
        """The value of the ``Cookie`` header for ``url``, or ``None``."""
        ...

    def set_cookies(
        self,
        url: str,
        headers: Sequence[str],
        context: CookieContext,
        *,
        server_time: float | None = None,
    ) -> None:
        """Take the ``Set-Cookie`` values of a response from ``url``.

        ``server_time`` is the response's ``Date``, in seconds since 1970.
        """
        ...


@dataclass(slots=True)
class _Entry:
    cookie: Cookie
    order: int  # of creation, to break ties
    used: int  # of the last use, for eviction
    # Kept here: a new ``Cookie`` for every request would cost too much.
    accessed: float

    def snapshot(self) -> Cookie:
        return replace(self.cookie, last_access=self.accessed)


_Key = tuple[str | None, str, bool, str, str]


def _key(cookie: Cookie) -> _Key:
    return (
        cookie.partition_key,
        cookie.domain,
        cookie.host_only,
        cookie.path,
        cookie.name,
    )


def _bucket(host: str) -> str:
    return registrable_domain(host) or host


def _domain_match(host: str, domain: str) -> bool:
    return host == domain or (host.endswith("." + domain) and not is_ip_address(host))


def _path_match(path: str, cookie_path: str) -> bool:
    return path == cookie_path or (
        path.startswith(cookie_path)
        and (cookie_path.endswith("/") or path[len(cookie_path)] == "/")
    )


def _default_path(path: str) -> str:
    return path[: path.rfind("/")] or "/"


def _parse(line: str) -> tuple[str, str, dict[str, object]] | None:
    """The name, value and attributes of one ``Set-Cookie``, or ``None``.

    The last valid attribute of a name counts.
    """
    if _CONTROLS.search(line):
        return None
    pair, *rest = line.split(";")
    name, equals, value = pair.partition("=")
    if not equals:
        name, value = "", name
    name, value = name.strip(" \t"), value.strip(" \t")
    # Header bytes are read as Latin-1: a character is a byte.
    if not (name or value) or len(name) + len(value) > _MAX_NAME_VALUE:
        return None
    attributes: dict[str, object] = {}
    for part in rest:
        key, _, text = part.partition("=")
        key, text = key.strip(" \t").lower(), text.strip(" \t")
        if len(text) > _MAX_ATTRIBUTE:
            continue
        if key == "max-age":
            if _NUMBER.fullmatch(text):
                # Anything over the cap is the cap, however long.
                long = len(text.lstrip("-0")) > 10
                seconds = 10**10 if long else int(text.lstrip("-") or 0)
                attributes[key] = -seconds if text.startswith("-") else seconds
        elif key == "expires":
            moment = parse_date(text)
            if moment is not None:
                attributes[key] = moment
        elif key == "domain":
            attributes[key] = text.removeprefix(".").lower()
        elif key in ("path", "samesite", "secure", "httponly", "partitioned"):
            attributes[key] = text
    return name, value, attributes


class CookieJar:
    """The built-in :class:`CookieStore`, in memory and thread-safe.

    It holds at most 3,300 cookies, 180 of one site. :meth:`cookies`,
    :meth:`add`, :meth:`remove` and :meth:`clear` are for a user interface,
    :meth:`document_cookie` for ``document.cookie``. ``clock`` gives the
    seconds since 1970.
    """

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        # By registrable domain, or host where there is none.
        self._sites: dict[str, dict[_Key, _Entry]] = {}
        self._count = 0
        self._tick = 0

    def __len__(self) -> int:
        """The number of cookies, expired ones that are not yet removed too."""
        return self._count

    # What a session calls.

    def cookie_header(self, url: str, context: CookieContext) -> str | None:
        with self._lock:
            found = self._select(parse_http_url(url), context)
        pairs = (
            f"{cookie.name}={cookie.value}" if cookie.name else cookie.value
            for cookie in found
        )
        return "; ".join(pairs) or None

    def document_cookie(self, url: str, context: CookieContext | None = None) -> str:
        """What a script of the document at ``url`` may read: no ``HttpOnly``.

        Without a ``context`` the document is taken to be the top-level one.
        """
        parsed = parse_http_url(url)
        with self._lock:
            found = self._select(
                parsed,
                context or CookieContext(top_level_site=site_of(url)),
                script=True,
            )
        return "; ".join(
            f"{cookie.name}={cookie.value}" if cookie.name else cookie.value
            for cookie in found
        )

    def set_cookies(
        self,
        url: str,
        headers: Sequence[str],
        context: CookieContext,
        *,
        server_time: float | None = None,
    ) -> None:
        parsed = parse_http_url(url)
        with self._lock:
            for line in headers:
                self._receive(parsed, line, context, server_time)

    # What a user interface calls.

    def cookies(self, domain: str | None = None) -> list[Cookie]:
        """Every unexpired cookie, or those of ``domain`` and its subdomains."""
        with self._lock:
            now = self._clock()
            for site in list(self._sites):
                self._expire(site, now)
            entries = [
                entry
                for site in self._sites.values()
                for entry in site.values()
                if domain is None or _domain_match(entry.cookie.domain, domain)
            ]
        entries.sort(key=_header_order)
        return [entry.snapshot() for entry in entries]

    def add(self, cookie: Cookie) -> None:
        """Store ``cookie``, replacing the one with its name, domain and path.

        One that has expired removes it instead. Raises ``ValueError`` for a
        cookie that could not have been set.
        """
        _validate(cookie)
        with self._lock:
            now = self._clock()
            if cookie.expires is not None and cookie.expires <= now:
                self._delete(_key(cookie))
                return
            self._store(replace(cookie, created=cookie.created or now), now)

    def remove(self, cookie: Cookie) -> bool:
        """Remove the cookie with ``cookie``'s name, domain, path and partition."""
        with self._lock:
            return self._delete(_key(cookie))

    def clear(self, domain: str | None = None) -> None:
        """Remove every cookie, or those of ``domain`` and its subdomains."""
        with self._lock:
            if domain is None:
                self._sites.clear()
                self._count = 0
                return
            for site in list(self._sites.values()):
                for key in list(site):
                    if _domain_match(key[1], domain):
                        self._delete(key)

    # Everything below holds the lock.

    def _select(
        self, url: HTTPURL, context: CookieContext, *, script: bool = False
    ) -> list[Cookie]:
        now = self._clock()
        site = _bucket(url.host)
        self._expire(site, now)
        found = []
        for entry in self._sites.get(site, {}).values():
            cookie = entry.cookie
            if (
                (
                    url.host == cookie.domain
                    if cookie.host_only
                    else _domain_match(url.host, cookie.domain)
                )
                and _path_match(url.path, cookie.path)
                and (url.scheme == "https" or not cookie.secure)
                and not (script and cookie.http_only)
                and _partition_allows(cookie, context)
                and _same_site_allows(cookie, context, now)
            ):
                found.append(entry)
        found.sort(key=_header_order)
        for entry in found:
            self._tick += 1
            entry.used = self._tick
            entry.accessed = now
        return [entry.cookie for entry in found]

    def _receive(
        self,
        url: HTTPURL,
        line: str,
        context: CookieContext,
        server_time: float | None,
    ) -> None:
        parsed = _parse(line)
        if parsed is None:
            return
        name, value, attributes = parsed
        secure_origin = url.scheme == "https"
        host = url.host
        domain = str(attributes.get("domain", ""))
        if domain:
            if not domain.isascii():
                return
            # An address or a public suffix may only name itself.
            if is_ip_address(host) or public_suffix(domain) == domain:
                if domain != host:
                    return
                domain = ""
            elif not _domain_match(host, domain):
                return
        path = str(attributes.get("path", ""))
        given_path = path.startswith("/")
        if not given_path:
            path = _default_path(url.path)
        if len(host) > _MAX_HOST or len(path) > _MAX_ATTRIBUTE:
            return
        secure = "secure" in attributes
        http_only = "httponly" in attributes
        same_site = str(attributes.get("samesite", "")).lower()
        if same_site not in ("strict", "lax", "none"):
            same_site = ""
        if secure and not secure_origin:
            return
        if same_site == "none" and not secure:
            return
        if same_site != "none" and not (context.same_site or context.navigation):
            return
        partition = None
        if "partitioned" in attributes:
            partition = context.top_level_site
            if not secure or partition is None:
                return
        elif context.block_unpartitioned:
            return

        lowered = name.lower() if name else value.lstrip(" \t").lower()
        prefix = next((p for p in _PREFIXES if lowered.startswith(p)), None)
        if prefix is not None:
            # A nameless cookie would be read as the prefixed name.
            if not name or not secure:
                return
            if "http-" in prefix and not http_only:
                return
            if "host-" in prefix and (domain or not (given_path and path == "/")):
                return

        now = self._clock()
        if (
            not secure
            and not secure_origin
            and self._shadows(name, domain or host, path)
        ):
            return
        expires = None
        if "max-age" in attributes:
            seconds = int(attributes["max-age"])  # type: ignore[call-overload]
            expires = now + min(seconds, _MAX_AGE) if seconds > 0 else 0.0
        elif "expires" in attributes:
            expires = float(attributes["expires"])  # type: ignore[arg-type]
            if server_time is not None:
                # The server's clock may be wrong.
                expires += now - server_time
            expires = min(expires, now + _MAX_AGE)

        cookie = Cookie(
            name,
            value,
            domain or host,
            path,
            host_only=not domain,
            secure=secure,
            http_only=http_only,
            same_site=same_site or None,
            expires=expires,
            created=now,
            last_access=now,
            partition_key=partition,
        )
        if expires is not None and expires <= now:
            self._delete(_key(cookie))
        else:
            self._store(cookie, now)

    def _shadows(self, name: str, domain: str, path: str) -> bool:
        """Whether an insecure origin would hide a ``Secure`` cookie."""
        return any(
            entry.cookie.secure
            and entry.cookie.name == name
            and (
                _domain_match(domain, entry.cookie.domain)
                or _domain_match(entry.cookie.domain, domain)
            )
            and _path_match(path, entry.cookie.path)
            for entry in self._sites.get(_bucket(domain), {}).values()
        )

    def _store(self, cookie: Cookie, now: float) -> None:
        site_name = _bucket(cookie.domain)
        site = self._sites.setdefault(site_name, {})
        key = _key(cookie)
        old = site.get(key)
        self._tick += 1
        order = self._tick
        if old is None:
            self._count += 1
        elif old.cookie.value == cookie.value:
            cookie = replace(cookie, created=old.cookie.created)
            order = old.order
        site[key] = _Entry(cookie, order, self._tick, cookie.last_access or now)
        if len(site) > _SITE_LIMIT:
            self._expire(site_name, now)
            if len(site) > _SITE_LIMIT:
                by_use = sorted(site.values(), key=lambda entry: entry.used)
                self._evict(by_use[:-_SITE_RECENT], len(site) - _SITE_KEPT)
        if self._count > _LIMIT:
            for name in list(self._sites):
                self._expire(name, now)
            if self._count > _LIMIT:
                by_use = sorted(
                    (e for s in self._sites.values() for e in s.values()),
                    key=lambda entry: entry.used,
                )
                self._evict(by_use, self._count - _KEPT)

    def _evict(self, by_use: list[_Entry], excess: int) -> None:
        """Remove ``excess`` of ``by_use``, those without ``Secure`` first."""
        by_use.sort(key=lambda entry: entry.cookie.secure)  # stable
        for entry in by_use[:excess]:
            self._delete(_key(entry.cookie))

    def _expire(self, site_name: str, now: float) -> None:
        for entry in list(self._sites.get(site_name, {}).values()):
            expires = entry.cookie.expires
            if expires is not None and expires <= now:
                self._delete(_key(entry.cookie))

    def _delete(self, key: _Key) -> bool:
        name = _bucket(key[1])
        site = self._sites.get(name)
        if site is None or site.pop(key, None) is None:
            return False
        self._count -= 1
        if not site:
            del self._sites[name]
        return True


def _header_order(entry: _Entry) -> tuple[int, float, int]:
    """Longer paths first, then older cookies."""
    return -len(entry.cookie.path), entry.cookie.created, entry.order


def _partition_allows(cookie: Cookie, context: CookieContext) -> bool:
    if cookie.partition_key is None:
        return not context.block_unpartitioned
    return cookie.partition_key == context.top_level_site


def _same_site_allows(cookie: Cookie, context: CookieContext, now: float) -> bool:
    if context.same_site or cookie.same_site == "none":
        return True
    if cookie.same_site == "strict" or not context.navigation:
        return False
    if context.safe_method:
        return True
    return cookie.same_site is None and now - cookie.created <= _LAX_POST


def _validate(cookie: Cookie) -> None:
    pair = cookie.name + cookie.value
    if (
        not pair
        or len(pair) > _MAX_NAME_VALUE
        or any(";" in text or _CONTROLS.search(text) for text in (pair, cookie.path))
        or "=" in cookie.name
    ):
        raise ValueError("not a cookie name and value")
    try:
        pair.encode("latin-1")
    except UnicodeError:
        raise ValueError("a header holds Latin-1 only") from None
    domain = cookie.domain
    if (
        not domain
        or domain != domain.lower()
        or not domain.isascii()
        or domain.startswith(".")
        or len(domain) > _MAX_HOST
    ):
        raise ValueError(f"not a cookie domain: {domain[:80]!r}")
    if not cookie.host_only and public_suffix(domain) == domain:
        raise ValueError(f"{domain!r} is a public suffix")
    if not cookie.path.startswith("/") or len(cookie.path) > _MAX_ATTRIBUTE:
        raise ValueError(f"not a cookie path: {cookie.path[:80]!r}")
    if cookie.same_site not in (None, "strict", "lax", "none"):
        raise ValueError(f"not a SameSite value: {cookie.same_site!r}")
