"""A session: scheme dispatch, limits, progress and the loader."""

from __future__ import annotations

import re
import ssl
from collections.abc import Callable
from dataclasses import replace

from fastenough import __version__
from fastenough.utils.progress import ProgressEvent, _current_fetch, _reporter, _Work
from fastenough.utils.resource import Resource
from fastenough.utils.url import resolve_url

from ._dates import parse_date
from ._psl import site_of
from ._url import normalize_url, parse_http_url, scheme_of
from .context import FetchContext
from .cookies import CookieContext, CookieJar, CookieStore
from .errors import (
    HTTPStatusError,
    NetworkError,
    RefusedError,
    TooManyRedirectsError,
)
from .request import DEFAULT_MAX_BODY, Request, Timeouts
from .response import Response
from .schemes.about import fetch_about, is_about_blank
from .schemes.data import fetch_data
from .schemes.file import fetch_file
from .schemes.http import REDIRECT_STATUSES, HTTPScheme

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
# Fields that describe a body, dropped with it.
_BODY_HEADERS = frozenset(
    {"content-encoding", "content-language", "content-location", "content-type"}
)
# Fields that must not follow a redirect to another origin.
_CREDENTIAL_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})

#: A scheme handler: it answers one request, with no redirects.
SchemeHandler = Callable[[Request, FetchContext], Response]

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
    ``third_party_cookies`` is true (ADR 0039).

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
    ) -> None:
        self.timeouts = timeouts or Timeouts()
        self.max_body = max_body
        # An empty jar is false, so only identity tells what was passed.
        self.cookies = CookieJar() if isinstance(cookies, _Default) else cookies
        self.third_party_cookies = third_party_cookies
        web = HTTPScheme(user_agent, DEFAULT_ACCEPT, accept_language, ssl_context)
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
        context = FetchContext(
            request.timeouts or self.timeouts,
            self.max_body if request.max_body is None else request.max_body,
            work,
        )
        url = request.url
        urls: list[str] = []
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
                    response = self._exchange(handler, request, context)
                else:
                    response = handler(request, context)
                context.check_size(len(response.body))
                following = None
                if scheme in _HTTP_SCHEMES:
                    following = _redirect(request, response, len(urls) - 1)
                if following is None:
                    break
                request = following
                url = request.url
            if work is not None and response.body:
                work.flush()
            return replace(response, url=url, url_list=tuple(urls))
        except NetworkError as error:
            context.check_callback(error)
            if error.url is None:
                error.url = url
            raise
        except Exception as error:
            # A replaced handler may fail in any way, and net must say so.
            context.check_callback(error)
            raise NetworkError(f"{type(error).__name__}: {error}", url) from error

    def _exchange(
        self, handler: SchemeHandler, request: Request, context: FetchContext
    ) -> Response:
        """One hop over HTTP, with the cookies of the jar.

        ``request`` itself is not changed: the ``Cookie`` header of this hop
        must not go to the next one.
        """
        jar = self.cookies
        if jar is None:
            return handler(request, context)
        cookie_context = self._cookie_context(request)
        sent = request
        if "cookie" not in request.headers:
            value = jar.cookie_header(request.url, cookie_context)
            if value is not None:
                fields = [*request.headers.multi_items(), ("Cookie", value)]
                sent = replace(request, headers=fields)
        response = handler(sent, context)
        received = response.headers.get_all("set-cookie")
        if received:
            date = response.headers.get("date")
            jar.set_cookies(
                request.url,
                received,
                cookie_context,
                server_time=None if date is None else parse_date(date),
            )
        return response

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
    headers = [
        (name, value)
        for name, value in request.headers.multi_items()
        if name.lower() not in dropped
    ]
    return replace(request, url=target, method=method, body=body, headers=headers)
