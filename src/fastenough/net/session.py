"""A session: scheme dispatch, limits, progress and the loader."""

from __future__ import annotations

import re
import ssl
import time
from collections.abc import Callable
from dataclasses import replace
from urllib.parse import urlsplit

from fastenough import __version__
from fastenough.utils.progress import ProgressEvent, _current_fetch, _reporter, _Work
from fastenough.utils.resource import Resource
from fastenough.utils.url import resolve_url

from ._dates import parse_date
from ._psl import site_of
from ._url import normalize_url, parse_http_url, scheme_of
from .cache import (
    CacheStore,
    MemoryCache,
    StoredResponse,
    _cache_control,
    _is_fresh,
    _is_immutable,
    _matches,
    _refreshed,
    _request_allows,
    _storable,
    _validators,
    _vary_values,
    _without_cookies,
)
from .context import FetchContext
from .cookies import CookieContext, CookieJar, CookieStore
from .errors import (
    HTTPStatusError,
    NetworkError,
    RefusedError,
    TooManyRedirectsError,
)
from .headers import Headers
from .request import DEFAULT_MAX_BODY, Request, Timeouts
from .response import Response
from .schemes.about import fetch_about, is_about_blank
from .schemes.data import fetch_data
from .schemes.file import FileBody, fetch_file, open_file
from .schemes.http import REDIRECT_STATUSES, HTTPScheme, _Body
from .stream import ResponseStream

__all__ = [
    "DEFAULT_ACCEPT",
    "DEFAULT_USER_AGENT",
    "MAX_REDIRECTS",
    "SchemeHandler",
    "Session",
]

DEFAULT_USER_AGENT = f"fastenough/{__version__}"
#: What a navigation accepts. A loader asks for ``*/*``.
DEFAULT_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
MAX_REDIRECTS = 20

_HTTP_SCHEMES = frozenset({"http", "https"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
# A request with one of these is neither answered from the cache nor stored.
_UNCACHED_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "range",
    }
)
# Fields that describe a body, dropped with it.
_BODY_HEADERS = frozenset(
    {"content-encoding", "content-language", "content-location", "content-type"}
)
# Fields that must not follow a redirect to another origin.
_CREDENTIAL_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})

#: A scheme handler: it answers one request, with no redirects.
SchemeHandler = Callable[[Request, FetchContext], Response]
# Keeps a body that has been read, or forgets the entry when given ``None``.
_Store = Callable[[bytes | None], None]

_SCHEME_NAME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*")
# What any document may load besides its own scheme and about:blank.
_WEB_SCHEMES = frozenset({"http", "https", "data"})


class _Default:
    """Stands for "make a new one", as ``None`` means "do without"."""

    def __repr__(self) -> str:
        return "<new>"


_DEFAULT = _Default()


class Session:
    """Fetches URLs. Settings are fixed; only the scheme registry changes.

    ``cookies`` is the :class:`~fastenough.net.CookieStore`: a new
    :class:`~fastenough.net.CookieJar` if left out, and ``None`` to send and
    store no cookies. Third-party cookies are neither sent nor stored unless
    ``third_party_cookies`` is true (ADR 0039). ``cache`` is the
    :class:`~fastenough.net.CacheStore`: a new
    :class:`~fastenough.net.MemoryCache` if left out, ``None`` to store
    nothing.

    ``fetch`` may run on several threads at once, if the registered handlers
    may. ``timeouts`` and ``max_body`` are the defaults for requests that do
    not set their own.
    """

    def __init__(
        self,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        accept_language: str = "en-US,en;q=0.9",
        ssl_context: ssl.SSLContext | None = None,
        timeouts: Timeouts | None = None,
        max_body: int = DEFAULT_MAX_BODY,
        cookies: CookieStore | _Default | None = _DEFAULT,
        third_party_cookies: bool = False,
        cache: CacheStore | _Default | None = _DEFAULT,
    ) -> None:
        self.timeouts = timeouts or Timeouts()
        self.max_body = max_body
        # An empty jar is false, so only identity tells what was passed.
        self.cookies = CookieJar() if isinstance(cookies, _Default) else cookies
        self.third_party_cookies = third_party_cookies
        self.cache = MemoryCache() if isinstance(cache, _Default) else cache
        web = HTTPScheme(user_agent, DEFAULT_ACCEPT, accept_language, ssl_context)
        self._default_headers = web.default_headers
        self._schemes: dict[str, SchemeHandler] = {
            "about": fetch_about,
            "data": fetch_data,
            "file": fetch_file,
            "http": web,
            "https": web,
        }

    def register_scheme(self, scheme: str, handler: SchemeHandler) -> None:
        """Answer ``scheme:`` URLs with ``handler``, replacing any other."""
        if not _SCHEME_NAME.fullmatch(scheme):
            raise ValueError(f"not a scheme: {scheme!r}")
        self._schemes[scheme.lower()] = handler

    def fetch(
        self,
        request: Request | str,
        *,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> Response:
        """Fetch a URL or a :class:`~fastenough.net.Request`.

        Raises :class:`~fastenough.net.NetworkError`. An HTTP error status is
        a response. ``progress`` is told about one ``fetch``, whose steps count
        bytes (:mod:`fastenough.utils.progress`), and stops it by raising
        ``ProgressCancelled``.
        """
        if isinstance(request, str):
            request = Request(request)
        reporter = _reporter(progress)
        if reporter is None:
            return self._fetch(request, None)
        with reporter.start("fetch", request.url) as work:
            return self._fetch(request, work)

    def open(
        self,
        request: Request | str,
        *,
        offset: int = 0,
        validator: str | None = None,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> ResponseStream:
        """Fetch a URL as far as the response's headers.

        The :class:`~fastenough.net.ResponseStream` then reads the body into
        memory (:meth:`~fastenough.net.ResponseStream.read`) or writes it to a
        file (:meth:`~fastenough.net.ResponseStream.save`), and must be closed.

        With ``offset`` the body is asked from that byte on, if the resource
        still has the ``validator`` (a
        :attr:`~fastenough.net.ResponseStream.validator` of an earlier try).
        The stream's ``offset`` is then ``offset`` for a ``206`` and 0 for a
        ``200``, which starts over; any other status is an
        :class:`~fastenough.net.HTTPStatusError`.
        """
        if isinstance(request, str):
            request = Request(request)
        if offset < 0:
            raise ValueError("offset must not be negative")
        if offset:
            if not validator:
                raise ValueError("a resumed fetch needs a validator")
            headers = [
                (name, value)
                for name, value in request.headers.multi_items()
                if name.lower() not in ("range", "if-range", "accept-encoding")
            ]
            headers += [
                ("Range", f"bytes={offset}-"),
                ("If-Range", validator),
                # Ranges count the bytes as sent, so they must not be coded.
                ("Accept-Encoding", "identity"),
            ]
            request = replace(request, headers=headers)
        reporter = _reporter(progress)
        stream: ResponseStream | None = None
        try:
            if reporter is None:
                stream = self._open(request, None)
            else:
                # The end of the work reports too, and the callback may stop
                # there, after the stream is open.
                with reporter.start("fetch", request.url) as work:
                    stream = self._open(request, work)
            if offset:
                stream._resume(offset)
        except BaseException:
            if stream is not None:
                stream.close()
            raise
        return stream

    def loader(
        self,
        document_url: str | None,
        *,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> Callable[[str], Resource]:
        """A loader for the subresources of the document at ``document_url``.

        Pass it to :class:`fastenough.renderer.Page` or
        :func:`fastenough.css.document_stylesheets`. ``document_url`` is the
        URL the document was loaded from, after redirects. The loader takes an
        absolute URL and returns a :class:`~fastenough.utils.resource.Resource`.
        It raises :class:`~fastenough.net.NetworkError`, also for a status
        outside 200 to 299, and :class:`~fastenough.net.RefusedError` for what
        the document may not load: a ``file:`` URL unless the document is one.

        When the caller reports a ``fetch`` around the call, as ``Page`` and
        ``css`` do with their own ``progress``, the bytes are added to it.
        ``progress`` here is for calls without one. Then only
        ``ProgressCancelled`` stops the engine: it cannot tell any other
        exception of this callback from a failed load, so give it the
        callback instead where possible.
        """
        document_scheme = None if document_url is None else scheme_of(document_url)

        def check(url: str) -> None:
            scheme = scheme_of(url)
            if not (
                scheme in _WEB_SCHEMES
                or scheme == document_scheme
                or is_about_blank(url)
            ):
                raise RefusedError(f"a {document_scheme}: page may not load {scheme}:")

        def load(url: str) -> Resource:
            request = Request(
                url,
                headers={"Accept": "*/*"},
                navigation=False,
                document_url=document_url,
            )
            work = _current_fetch(url)
            reporter = None if work is not None else _reporter(progress)
            if reporter is None:
                response = self._fetch(request, work, check)
            else:
                with reporter.start("fetch", url) as own:
                    response = self._fetch(request, own, check)
            if not response.ok:
                raise HTTPStatusError(
                    f"HTTP status {response.status}", response.url, response.status
                )
            return Resource(response.body, response.content_type)

        return load

    def _fetch(
        self,
        request: Request,
        work: _Work | None,
        check: Callable[[str], None] | None = None,
    ) -> Response:
        with self._open(request, work, check) as stream:
            return stream._read(work)

    def _open(
        self,
        request: Request,
        work: _Work | None,
        check: Callable[[str], None] | None = None,
    ) -> ResponseStream:
        context = FetchContext(
            request.timeouts or self.timeouts,
            self.max_body if request.max_body is None else request.max_body,
            work,
        )
        url = request.url
        urls: list[str] = []
        body: _Body | FileBody | None = None
        try:
            url = normalize_url(url)
            if check is not None:
                check(url)
            request = replace(request, url=url)
            while True:
                urls.append(url)
                scheme = scheme_of(url)
                handler = self._schemes.get(scheme)
                if handler is None:
                    raise NetworkError(f"no handler for {scheme}: URLs")
                if scheme in _HTTP_SCHEMES:
                    response, body, store = self._exchange(handler, request, context)
                elif handler is fetch_file:  # not one a program registered
                    response, body = open_file(request, context)
                    store = None
                else:
                    response, store = handler(request, context), None
                context.check_size(len(response.body))
                following = None
                if scheme in _HTTP_SCHEMES:
                    following = _redirect(request, response, len(urls) - 1)
                if following is None:
                    break
                if body is not None:  # not followed by the handler's own rule
                    body.close()
                    body = None
                request = following
                url = request.url
            if work is not None and response.from_cache:
                work.cached = True
            response = replace(response, url=url, url_list=tuple(urls))
            return ResponseStream(response, context, body, store)
        except NetworkError as error:
            if body is not None:
                body.close()
            context.check_callback(error)
            if error.url is None:
                error.url = url
            raise
        except Exception as error:
            if body is not None:
                body.close()
            # A replaced handler may fail in any way, and net must say so.
            context.check_callback(error)
            raise NetworkError(f"{type(error).__name__}: {error}", url) from error
        except BaseException:
            if body is not None:
                body.close()
            raise

    def _exchange(
        self, handler: SchemeHandler, request: Request, context: FetchContext
    ) -> tuple[Response, _Body | None, _Store | None]:
        """One hop over HTTP, with the cookies and the cache.

        ``request`` itself is not changed: what is added for this hop, the
        ``Cookie`` header and the conditions, must not go to the next one.

        Returns the response, its unread body if the handler leaves that to
        the caller, and what to do with the body once it is read (given
        ``None`` when it is not kept).
        """
        jar, cache = self.cookies, self.cache
        cookie_context = self._cookie_context(request)
        sent = request
        if jar is not None and "cookie" not in request.headers:
            value = jar.cookie_header(request.url, cookie_context)
            if value is not None:
                sent = _with_headers(request, [("Cookie", value)])

        url = request.url.partition("#")[0]

        def arrived(status: int, headers: Headers) -> None:
            # Before the body is read, so that a body that fails loses nothing.
            received = headers.get_all("set-cookie")
            if jar is not None and received:
                date = headers.get("date")
                jar.set_cookies(
                    request.url,
                    received,
                    cookie_context,
                    server_time=None if date is None else parse_date(date),
                )
            unsafe = request.method not in _SAFE_METHODS
            if cache is not None and unsafe and status < 400:
                _invalidate(cache, url, headers)

        def network(outgoing: Request) -> tuple[Response, _Body | None]:
            told = False

            def once(status: int, headers: Headers) -> None:
                nonlocal told
                told = True
                arrived(status, headers)

            context._on_headers = once
            body = None
            try:
                opener = getattr(handler, "open", None)
                if opener is None:
                    response = handler(outgoing, context)
                else:
                    response, body = opener(outgoing, context)
            finally:
                context._on_headers = None
            if not told:  # a replaced handler need not say
                arrived(response.status, response.headers)
            return response, body

        if cache is None or request.method not in _SAFE_METHODS:
            return (*network(sent), None)
        control = _cache_control(request.headers)
        if (
            request.method != "GET"
            or request.body is not None
            or request.cache == "no-store"
            or "no-store" in control
            or not _UNCACHED_HEADERS.isdisjoint(request.headers)
        ):
            return (*network(sent), None)

        key = (cookie_context.top_level_site or "", url)
        # What the server saw, or would see: ``Vary`` speaks of these.
        fields = Headers(
            (name, value)
            for name, value in self._default_headers.items()
            if name not in sent.headers
        )
        effective = Headers([*fields.multi_items(), *sent.headers.multi_items()])
        entry = None if request.cache == "reload" else cache.get(key)
        if entry is not None and not (
            _matches(entry, effective)
            and (entry.body_read or request.redirect != "manual")
        ):
            entry = None
        if entry is not None:
            now = time.time()
            if (
                _is_fresh(entry, now)
                and _request_allows(entry, request.headers, now)
                and (request.cache != "no-cache" or _is_immutable(entry))
            ):
                return _from_cache(request.url, entry), None, None
            conditions = _validators(entry)
            if conditions:
                sent = _with_headers(sent, conditions)
            else:
                entry = None

        request_time = time.time()
        response, body = network(sent)
        response_time = time.time()
        if entry is not None and response.status == 304:
            if body is not None:
                body.close()
            entry = _refreshed(
                entry,
                _without_cookies(response.headers),
                request_time,
                response_time,
            )
            entry = replace(entry, vary=_vary_values(entry.headers, effective))
            if _storable(entry):
                cache.put(key, entry)
            else:
                cache.remove(key)
            return _from_cache(request.url, entry), None, None
        headers = _without_cookies(response.headers)

        def store(data: bytes | None) -> None:
            if data is None:
                cache.remove(key)
                return
            stored = StoredResponse(
                response.status,
                response.status_text,
                headers,
                data,
                request_time,
                response_time,
                vary=_vary_values(headers, effective),
                body_read=not (
                    response.status in REDIRECT_STATUSES
                    and "location" in headers
                    and request.redirect != "manual"
                ),
            )
            # A body over the request's limit fails the fetch, so it is not kept.
            if len(data) <= context.max_body and _storable(stored):
                cache.put(key, stored)
            else:
                cache.remove(key)

        if body is None:
            store(response.body)
            return response, None, None
        return response, body, store

    def _cookie_context(self, request: Request) -> CookieContext:
        target = site_of(request.url)
        if request.navigation:
            top = target
            same = (
                request.document_url is None or site_of(request.document_url) == target
            )
        else:
            top = site_of(request.document_url)
            same = top is not None and top == target
        return CookieContext(
            top_level_site=top,
            same_site=same,
            navigation=request.navigation,
            safe_method=request.method in _SAFE_METHODS,
            block_unpartitioned=(
                not (request.navigation or same or self.third_party_cookies)
            ),
        )


def _with_headers(request: Request, fields: list[tuple[str, str]]) -> Request:
    return replace(request, headers=[*request.headers.multi_items(), *fields])


def _from_cache(url: str, entry: StoredResponse) -> Response:
    return Response(
        url,
        status=entry.status,
        status_text=entry.status_text,
        headers=entry.headers,
        body=entry.body,
        from_cache=True,
    )


def _invalidate(cache: CacheStore, url: str, headers: Headers) -> None:
    """Forget what a successful unsafe request may have changed (RFC 9111 §4.4)."""
    cache.remove_url(url)
    origin = parse_http_url(url).origin
    for name in ("location", "content-location"):
        for value in headers.get_all(name):
            try:
                other = normalize_url(resolve_url(url, value)).partition("#")[0]
                if parse_http_url(other).origin == origin:
                    cache.remove_url(other)
            except (NetworkError, ValueError):
                pass


def _redirect(request: Request, response: Response, redirects: int) -> Request | None:
    """The request that follows a redirect response, or ``None`` if it is not one.

    ``redirects`` counts the ones already followed. This is "HTTP-redirect
    fetch" of the Fetch Standard.
    """
    status = response.status
    if status not in REDIRECT_STATUSES or request.redirect == "manual":
        return None
    locations = set(response.headers.get_all("location"))
    if not locations:
        return None
    if request.redirect == "error":
        raise NetworkError(f"a redirect (status {status}) where none is allowed")
    if len(locations) > 1:
        raise NetworkError("conflicting Location headers")
    if redirects >= MAX_REDIRECTS:
        raise TooManyRedirectsError(f"over {MAX_REDIRECTS} redirects")
    location = locations.pop()
    try:
        # Header bytes are read as Latin-1, and servers send UTF-8 too.
        location = location.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    before, separator, after = location.partition("?")
    try:
        target = resolve_url(request.url, before.replace("\\", "/") + separator + after)
    except ValueError as error:
        raise NetworkError(f"invalid Location: {error}") from error
    if scheme_of(target) not in _HTTP_SCHEMES:
        raise RefusedError(f"a redirect to {scheme_of(target)}: is refused")
    target = normalize_url(target)
    if "#" not in target and "#" in request.url:
        target += "#" + request.url.partition("#")[2]

    method, body = request.method, request.body
    dropped: frozenset[str] = frozenset()
    if (status in (301, 302) and method == "POST") or (
        status == 303 and method not in ("GET", "HEAD")
    ):
        method, body = "GET", None
        dropped = _BODY_HEADERS
    old, new = parse_http_url(request.url), parse_http_url(target)
    if old.origin != new.origin:
        dropped |= _CREDENTIAL_HEADERS
    headers = []
    for name, value in request.headers.multi_items():
        field = name.lower()
        if field in dropped:
            continue
        if field == "origin":
            # A request that becomes a GET has none. One that another origin
            # sends on elsewhere no longer says where it started.
            if method != request.method:
                continue
            if old.origin != new.origin and _origin_of(value) != old.origin:
                value = "null"
        elif field == "referer" and _origin_of(value) != new.origin:
            # The default referrer policy, strict-origin-when-cross-origin.
            source = urlsplit(value)
            if source.scheme == "https" and scheme_of(target) == "http":
                continue
            value = f"{source.scheme}://{source.netloc.rpartition('@')[2]}/"
        headers.append((name, value))
    return replace(request, url=target, method=method, body=body, headers=headers)


def _origin_of(value: str) -> object:
    """The origin of a ``Referer`` or ``Origin`` value, or ``None``."""
    try:
        return parse_http_url(value).origin
    except (NetworkError, ValueError):
        return None
