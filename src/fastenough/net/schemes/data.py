"""``data:`` URLs, by the Fetch Standard's processor."""

from __future__ import annotations

from fastenough.utils.data_url import parse_data_url

from ..context import FetchContext
from ..errors import NetworkError
from ..request import Request
from ..response import Response

__all__ = ["fetch_data"]


def fetch_data(request: Request, context: FetchContext) -> Response:
    try:
        data = parse_data_url(request.url)
    except ValueError as error:
        raise NetworkError(f"malformed data: URL: {error}") from error
    context.check_size(len(data.body))
    context.received(len(data.body))
    headers = [
        ("Content-Type", data.mime_type),
        ("Content-Length", str(len(data.body))),
    ]
    body = b"" if request.method == "HEAD" else data.body
    return Response(request.url, headers=headers, body=body)
