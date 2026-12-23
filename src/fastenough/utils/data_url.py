"""The Fetch Standard's ``data:`` URL processor, shared by every module.

It includes the MIME type parser and serializer of the MIME Sniffing Standard,
which the processor needs.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from urllib.parse import unquote_to_bytes

__all__ = ["DataURL", "parse_data_url"]

_HTTP_WHITESPACE = "\t\n\r "
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_QUOTED_STRING_TOKEN = re.compile(r"[\t\x20-\x7e\x80-\xff]*")
_BASE64_SUFFIX = re.compile(r"; *[Bb][Aa][Ss][Ee]64\Z")
_DEFAULT_TYPE = "text/plain;charset=US-ASCII"


@dataclass(frozen=True, slots=True)
class DataURL:
    """What a ``data:`` URL holds.

    ``mime_type`` is the serialized MIME type, ``text/plain;charset=US-ASCII``
    when the URL names none. ``declared`` is false for that default, and for a
    URL that gives parameters only.
    """

    mime_type: str
    body: bytes
    declared: bool


def _parse_mime_type(text: str) -> str | None:
    """Parse and serialize a MIME type, or ``None`` if it is not one."""
    text = text.strip(_HTTP_WHITESPACE)
    kind, slash, rest = text.partition("/")
    if not slash or not _TOKEN.fullmatch(kind):
        return None
    subtype, _, rest = rest.partition(";")
    subtype = subtype.rstrip(_HTTP_WHITESPACE)
    if not _TOKEN.fullmatch(subtype):
        return None
    parameters: dict[str, str] = {}
    position, end = 0, len(rest)
    while position < end:
        while position < end and rest[position] in _HTTP_WHITESPACE:
            position += 1
        start = position
        while position < end and rest[position] not in ";=":
            position += 1
        name = rest[start:position].translate(_ASCII_LOWER)
        if position >= end:
            break
        if rest[position] == ";":
            position += 1
            continue
        position += 1
        if position >= end:
            break
        if rest[position] == '"':
            position += 1
            chars: list[str] = []
            while position < end and rest[position] != '"':
                if rest[position] == "\\" and position + 1 < end:
                    position += 1
                chars.append(rest[position])
                position += 1
            value = "".join(chars)
            while position < end and rest[position] != ";":
                position += 1
            position += 1
        else:
            start = position
            while position < end and rest[position] != ";":
                position += 1
            value = rest[start:position].rstrip(_HTTP_WHITESPACE)
            position += 1
            if not value:
                continue
        if (
            _TOKEN.fullmatch(name)
            and _QUOTED_STRING_TOKEN.fullmatch(value)
            and name not in parameters
        ):
            parameters[name] = value
    out = [f"{kind}/{subtype}".translate(_ASCII_LOWER)]
    for name, value in parameters.items():
        if not _TOKEN.fullmatch(value):
            escaped = value.replace("\\", "\\\\").replace('"', '\\"')
            value = f'"{escaped}"'
        out.append(f"{name}={value}")
    return ";".join(out)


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


def parse_data_url(url: str) -> DataURL:
    """Decode a ``data:`` URL. Raises :class:`ValueError` for a malformed one.

    A fragment is not part of the payload, and the payload is percent-decoded
    before it is base64-decoded.
    """
    # What the URL parser removes before the processor sees the URL.
    url = url.strip("".join(map(chr, range(33))))
    url = url.translate(str.maketrans("", "", "\t\n\r"))
    if url[:5].lower() != "data:":
        raise ValueError("not a data: URL")
    meta, comma, payload = url[5:].partition("#")[0].partition(",")
    if not comma:
        raise ValueError("no comma")
    meta = meta.strip("\t\n\f\r ")
    # The URL parser percent-encodes these.
    meta = "".join(
        char
        if " " <= char <= "~"
        else "".join(f"%{byte:02X}" for byte in char.encode("utf-8", "replace"))
        for char in meta
    )
    body = unquote_to_bytes(payload.encode("utf-8", "replace"))
    match = _BASE64_SUFFIX.search(meta)
    if match is not None:
        body = _forgiving_base64(body)
        meta = meta[: match.start()]
    named = not meta.startswith(";")
    if not named:
        meta = f"text/plain{meta}"
    mime_type = _parse_mime_type(meta)
    if mime_type is None:
        return DataURL(_DEFAULT_TYPE, body, False)
    return DataURL(mime_type, body, named)
