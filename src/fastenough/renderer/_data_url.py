"""``data:`` URLs for ``page`` and SVG document isolation.

The processor is :mod:`fastenough.utils.data_url`; this keeps the shapes and
the errors the renderer works with.
"""

from __future__ import annotations

from fastenough.utils.data_url import parse_data_url as _parse
from fastenough.utils.resource import mime_essence

from .images import ImageLoadError

__all__ = ["parse_data_url", "parse_data_url_with_header"]


def parse_data_url_with_header(url: str) -> tuple[bytes, str | None, str | None]:
    """Return ``(raw_bytes, mime_essence, content_type)`` for a ``data:`` URL.

    The last two are ``None`` when the URL names no type, so that the reader
    of the bytes is not told a default.
    """
    try:
        data = _parse(url)
    except ValueError as error:
        raise ImageLoadError(f"malformed data: URL: {error}") from error
    if not data.declared:
        return data.body, None, None
    return data.body, mime_essence(data.mime_type), data.mime_type


def parse_data_url(url: str) -> tuple[bytes, str | None]:
    """Return ``(raw_bytes, mime_essence)`` for a ``data:`` URL."""
    raw, mime_type, _ = parse_data_url_with_header(url)
    return raw, mime_type
