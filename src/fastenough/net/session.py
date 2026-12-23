"""A session: scheme dispatch, limits, progress and the loader."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace

from fastenough.utils.progress import ProgressEvent, _current_fetch, _reporter, _Work
from fastenough.utils.resource import Resource

from ._url import normalize_url, scheme_of
from .context import FetchContext
from .errors import HTTPStatusError, NetworkError, RefusedError
from .request import DEFAULT_MAX_BODY, Request, Timeouts
from .response import Response
from .schemes.about import fetch_about, is_about_blank
from .schemes.data import fetch_data
from .schemes.file import fetch_file

__all__ = ["SchemeHandler", "Session"]

#: A scheme handler: it answers one request, with no redirects.
SchemeHandler = Callable[[Request, FetchContext], Response]

_SCHEME_NAME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*")
# What any document may load besides its own scheme and about:blank.
_WEB_SCHEMES = frozenset({"http", "https", "data"})


class Session:
    """Fetches URLs. Settings are fixed; only the scheme registry changes.

    ``fetch`` may run on several threads at once, if the registered handlers
    may. ``timeouts`` and ``max_body`` are the defaults for requests that do
    not set their own.
    """

    def __init__(
        self,
        *,
        timeouts: Timeouts | None = None,
        max_body: int = DEFAULT_MAX_BODY,
    ) -> None:
        self.timeouts = timeouts or Timeouts()
        self.max_body = max_body
        self._schemes: dict[str, SchemeHandler] = {
            "about": fetch_about,
            "data": fetch_data,
            "file": fetch_file,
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
        ``progress`` here is for calls without one.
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
            request = Request(url, headers={"Accept": "*/*"})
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
        try:
            url = normalize_url(url)
            if check is not None:
                check(url)
            scheme = scheme_of(url)
            handler = self._schemes.get(scheme)
            if handler is None:
                raise NetworkError(f"no handler for {scheme}: URLs")
            response = handler(replace(request, url=url), context)
            context.check_size(len(response.body))
            if work is not None and response.body:
                work.flush()
            return response
        except NetworkError as error:
            context.check_callback(error)
            if error.url is None:
                error.url = url
            raise
        except Exception as error:
            # A replaced handler may fail in any way, and net must say so.
            context.check_callback(error)
            raise NetworkError(f"{type(error).__name__}: {error}", url) from error
