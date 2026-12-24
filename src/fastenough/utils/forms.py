"""The three form submission encodings (HTML §4.10.21).

``dom.forms`` builds the entry list; this module turns it into bytes. An entry
is ``(name, value)`` where ``value`` is a string or a :class:`FileEntry`.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass

from .encoding import encode

__all__ = [
    "FileEntry",
    "encode_multipart",
    "encode_text_plain",
    "encode_urlencoded",
]


@dataclass(frozen=True, slots=True)
class FileEntry:
    """A file in an entry list."""

    filename: str
    content_type: str
    data: bytes


Entry = tuple[str, "str | FileEntry"]

_NEWLINE = re.compile(r"\r\n|\r|\n")
_SAFE = frozenset(b"*-._0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _crlf(text: str) -> str:
    return _NEWLINE.sub("\r\n", text)


def _pairs(entries: Sequence[Entry]) -> list[tuple[str, str]]:
    """Name-value pairs: a file stands for its name, newlines become CRLF."""
    return [
        (
            _crlf(name),
            _crlf(value.filename if isinstance(value, FileEntry) else value),
        )
        for name, value in entries
    ]


def _percent(data: bytes) -> str:
    return "".join(
        chr(byte) if byte in _SAFE else "+" if byte == 0x20 else f"%{byte:02X}"
        for byte in data
    )


def encode_urlencoded(entries: Sequence[Entry], encoding: str = "UTF-8") -> str:
    """``application/x-www-form-urlencoded`` (URL Standard), as ASCII text."""
    return "&".join(
        f"{_percent(encode(name, encoding))}={_percent(encode(value, encoding))}"
        for name, value in _pairs(entries)
    )


def encode_text_plain(entries: Sequence[Entry], encoding: str = "UTF-8") -> bytes:
    """``text/plain``: one ``name=value`` line per entry."""
    text = "".join(f"{name}={value}\r\n" for name, value in _pairs(entries))
    return encode(text, encoding)


def _quote(data: bytes) -> bytes:
    return data.replace(b"\n", b"%0A").replace(b"\r", b"%0D").replace(b'"', b"%22")


def encode_multipart(
    entries: Sequence[Entry], encoding: str = "UTF-8", boundary: str | None = None
) -> tuple[bytes, str]:
    """``multipart/form-data``: the body and its ``Content-Type`` value."""
    if boundary is None:
        boundary = "----fastenough" + secrets.token_hex(16)
    out = []
    delimiter = b"--" + boundary.encode("ascii")
    for name, value in entries:
        disposition = b'Content-Disposition: form-data; name="'
        disposition += _quote(encode(_crlf(name), encoding)) + b'"'
        out += [delimiter, b"\r\n", disposition]
        if isinstance(value, FileEntry):
            content_type = value.content_type.replace("\r", "").replace("\n", "")
            out += [
                b'; filename="',
                _quote(encode(value.filename, encoding)),
                b'"\r\nContent-Type: ',
                encode(content_type, "UTF-8"),
                b"\r\n\r\n",
                value.data,
            ]
        else:
            out += [b"\r\n\r\n", encode(_crlf(value), encoding)]
        out.append(b"\r\n")
    out += [delimiter, b"--\r\n"]
    return b"".join(out), f"multipart/form-data; boundary={boundary}"
