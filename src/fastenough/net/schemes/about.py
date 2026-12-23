"""``about:blank``. Other ``about:`` pages are registered by the application."""

from __future__ import annotations

from ..context import FetchContext
from ..errors import NetworkError
from ..request import Request
from ..response import Response

__all__ = ["fetch_about", "is_about_blank"]


def is_about_blank(url: str) -> bool:
    """Whether a normalized URL is ``about:blank``, query and fragment aside."""
    return url.partition("#")[0].partition("?")[0] == "about:blank"


def fetch_about(request: Request, context: FetchContext) -> Response:
    if not is_about_blank(request.url):
        raise NetworkError(f"unknown about: URL: {request.url[:200]!r}")
    headers = [("Content-Type", "text/html;charset=utf-8"), ("Content-Length", "0")]
    return Response(request.url, headers=headers)
