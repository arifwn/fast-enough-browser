"""RFC 2397 ``data:`` URL parsing shared by ``page`` and SVG document isolation."""

from __future__ import annotations

import base64
from urllib.parse import unquote_to_bytes

from fastenough.utils.resource import mime_essence

from .images import ImageLoadError

__all__ = ["parse_data_url", "parse_data_url_with_header"]


def _forgiving_base64(data: bytes) -> bytes:
    """The Infra Standard's forgiving-base64 decode: padding is optional."""
    data = data.translate(None, b" \t\n\f\r")
    if len(data) % 4 == 0:
        if data.endswith(b"=="):
            data = data[:-2]
        elif data.endswith(b"="):
            data = data[:-1]
    if b"=" in data:
        raise ValueError("misplaced base64 padding")
    return base64.b64decode(data + b"=" * (-len(data) % 4), validate=True)


def parse_data_url_with_header(url: str) -> tuple[bytes, str | None, str | None]:
    """Return ``(raw_bytes, mime_essence, raw_content_type)`` for a ``data:`` URL.

    As in the Fetch Standard, a fragment is not part of the payload, and the
    payload is percent-decoded before it is base64-decoded.
    """
    meta, comma, payload = url[5:].partition("#")[0].partition(",")
    if not comma:
        raise ImageLoadError("malformed data: URL: no comma")
    parts = [p.strip() for p in meta.split(";") if p.strip()]
    is_base64 = False
    if parts and parts[-1].lower() == "base64":
        is_base64 = True
        parts.pop()
    raw_content_type = ";".join(parts) if parts and "/" in parts[0] else None
    mime_type = mime_essence(parts[0]) if parts and "/" in parts[0] else None
    try:
        raw = unquote_to_bytes(payload)
        if is_base64:
            raw = _forgiving_base64(raw)
    except ValueError as error:
        raise ImageLoadError(f"malformed data: URL: {error}") from error
    return raw, mime_type, raw_content_type


def parse_data_url(url: str) -> tuple[bytes, str | None]:
    """Return ``(raw_bytes, mime_essence)`` for a ``data:`` URL."""
    raw, mime_type, _ = parse_data_url_with_header(url)
    return raw, mime_type
