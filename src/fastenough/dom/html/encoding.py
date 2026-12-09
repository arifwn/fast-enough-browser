"""HTML encoding sniffing and prescan (HTML Standard §13.2.3)."""

from __future__ import annotations

from fastenough.utils.encoding import bom_sniff, get_encoding

PRESCAN_LIMIT = 1024

_ASCII_WHITESPACE = "\t\n\x0c\r "
_ASCII_LOWER_TRANS = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
)

_SPACE_OR_SLASH = frozenset((0x09, 0x0A, 0x0C, 0x0D, 0x20, 0x2F))
_SPACE_OR_GT = frozenset((0x09, 0x0A, 0x0C, 0x0D, 0x20, 0x3E))
_SPACES = frozenset((0x09, 0x0A, 0x0C, 0x0D, 0x20))
_SLASH_OR_GT = frozenset((0x2F, 0x3E))

_UNSET = object()


class _EndOfPrescan(Exception):
    """Raised when the prescan reaches the end of its byte budget."""


def extract_charset_from_meta(value: str) -> str | None:
    """Extract a character encoding from a ``<meta>`` ``content`` attribute.

    Implements the HTML Standard's "algorithm for extracting a character
    encoding from a meta element".
    """
    lower = value.translate(_ASCII_LOWER_TRANS)
    length = len(value)
    pos = 0
    while True:
        idx = lower.find("charset", pos)
        if idx == -1:
            return None
        pos = idx + 7
        while pos < length and value[pos] in _ASCII_WHITESPACE:
            pos += 1
        if pos >= length or value[pos] != "=":
            continue
        pos += 1
        while pos < length and value[pos] in _ASCII_WHITESPACE:
            pos += 1
        if pos >= length:
            return None
        quote = value[pos]
        if quote in ('"', "'"):
            end = value.find(quote, pos + 1)
            if end == -1:
                return None
            return get_encoding(value[pos + 1 : end])
        end = pos
        while (
            end < length and value[end] not in _ASCII_WHITESPACE and value[end] != ";"
        ):
            end += 1
        return get_encoding(value[pos:end])


def _get_attribute(buf: bytes, pos: int) -> tuple[str | None, str | None, int]:
    """Read one attribute from ``buf`` starting at ``pos`` (HTML §13.2.3.2)."""
    n = len(buf)
    while pos < n and buf[pos] in _SPACE_OR_SLASH:
        pos += 1
    if pos >= n:
        raise _EndOfPrescan
    if buf[pos] == 0x3E:  # '>'
        return None, None, pos

    name_chars: list[str] = []
    value_chars: list[str] = []
    while True:
        if pos >= n:
            raise _EndOfPrescan
        b = buf[pos]
        if b == 0x3D and name_chars:  # '='
            pos += 1
            break
        if b in _SPACES:
            while pos < n and buf[pos] in _SPACES:
                pos += 1
            if pos >= n:
                raise _EndOfPrescan
            if buf[pos] != 0x3D:
                return "".join(name_chars), "", pos
            pos += 1
            break
        if b in _SLASH_OR_GT:
            return "".join(name_chars), "", pos
        if 0x41 <= b <= 0x5A:
            name_chars.append(chr(b + 0x20))
        else:
            name_chars.append(chr(b))
        pos += 1

    # Value step
    while pos < n and buf[pos] in _SPACES:
        pos += 1
    if pos >= n:
        raise _EndOfPrescan
    b = buf[pos]
    if b in (0x22, 0x27):  # '"' or "'"
        quote = b
        while True:
            pos += 1
            if pos >= n:
                raise _EndOfPrescan
            c = buf[pos]
            if c == quote:
                pos += 1
                return "".join(name_chars), "".join(value_chars), pos
            if 0x41 <= c <= 0x5A:
                value_chars.append(chr(c + 0x20))
            else:
                value_chars.append(chr(c))
    if b == 0x3E:
        return "".join(name_chars), "", pos
    if 0x41 <= b <= 0x5A:
        value_chars.append(chr(b + 0x20))
    else:
        value_chars.append(chr(b))
    pos += 1

    while True:
        if pos >= n:
            raise _EndOfPrescan
        c = buf[pos]
        if c in _SPACE_OR_GT:
            return "".join(name_chars), "".join(value_chars), pos
        if 0x41 <= c <= 0x5A:
            value_chars.append(chr(c + 0x20))
        else:
            value_chars.append(chr(c))
        pos += 1


def _get_xml_encoding(buf: bytes) -> str | None:
    """Fallback XML declaration encoding sniff when prescan aborts."""
    if not buf.startswith(b"<?xml"):
        return None
    decl_end = buf.find(b">")
    if decl_end == -1:
        return None
    pos = buf.find(b"encoding", 0, decl_end)
    if pos == -1:
        return None
    pos += 8
    while pos < decl_end and buf[pos] <= 0x20:
        pos += 1
    if pos >= decl_end or buf[pos] != 0x3D:  # '='
        return None
    pos += 1
    while pos < decl_end and buf[pos] <= 0x20:
        pos += 1
    if pos >= decl_end:
        return None
    quote = buf[pos]
    if quote not in (0x22, 0x27):
        return None
    pos += 1
    end = buf.find(quote, pos)
    if end == -1:
        return None
    potential = buf[pos:end]
    if any(b <= 0x20 for b in potential):
        return None
    enc = get_encoding(potential.decode("latin-1"))
    if enc in ("UTF-16BE", "UTF-16LE"):
        return "UTF-8"
    return enc


def prescan_encoding(data: bytes | bytearray | memoryview) -> str | None:
    """Prescan up to the first 1024 bytes of ``data`` for a declared encoding."""
    buf = bytes(data[:PRESCAN_LIMIT])
    if buf.startswith(b"\x3c\x00\x3f\x00\x78\x00"):
        return "UTF-16LE"
    if buf.startswith(b"\x00\x3c\x00\x3f\x00\x78"):
        return "UTF-16BE"

    n = len(buf)
    pos = 0
    try:
        while pos < n:
            if buf[pos] == 0x3C:  # '<'
                if buf.startswith(b"<!--", pos):
                    end = buf.find(b"-->", pos + 2)
                    if end == -1:
                        raise _EndOfPrescan
                    pos = end + 2
                elif (
                    pos + 5 < n
                    and buf[pos + 1 : pos + 5].lower() == b"meta"
                    and buf[pos + 5] in _SPACE_OR_SLASH
                ):
                    pos += 5
                    seen_attrs: set[str] = set()
                    got_pragma = False
                    need_pragma: bool | None = None
                    charset: str | object | None = _UNSET
                    while True:
                        name, value, pos = _get_attribute(buf, pos)
                        if name is None:
                            break
                        if name in seen_attrs:
                            continue
                        seen_attrs.add(name)
                        if name == "http-equiv":
                            if value == "content-type":
                                got_pragma = True
                        elif name == "content":
                            extracted = extract_charset_from_meta(value)
                            if extracted is not None and charset is _UNSET:
                                charset = extracted
                                need_pragma = True
                        elif name == "charset":
                            charset = get_encoding(value)
                            need_pragma = False
                    if (
                        need_pragma is not None
                        and not (need_pragma and not got_pragma)
                        and charset is not _UNSET
                        and charset is not None
                    ):
                        if charset in ("UTF-16BE", "UTF-16LE"):
                            return "UTF-8"
                        if charset == "x-user-defined":
                            return "windows-1252"
                        return charset
                elif pos + 1 < n and (
                    (0x41 <= buf[pos + 1] <= 0x5A or 0x61 <= buf[pos + 1] <= 0x7A)
                    or (
                        buf[pos + 1] == 0x2F
                        and pos + 2 < n
                        and (
                            0x41 <= buf[pos + 2] <= 0x5A or 0x61 <= buf[pos + 2] <= 0x7A
                        )
                    )
                ):
                    pos += 3 if buf[pos + 1] == 0x2F else 2
                    while pos < n and buf[pos] not in _SPACE_OR_GT:
                        pos += 1
                    if pos >= n:
                        raise _EndOfPrescan
                    while True:
                        name, _, pos = _get_attribute(buf, pos)
                        if name is None:
                            break
                elif pos + 1 < n and buf[pos + 1] in (0x21, 0x2F, 0x3F):
                    gt = buf.find(0x3E, pos + 2)
                    if gt == -1:
                        raise _EndOfPrescan
                    pos = gt
            pos += 1
    except _EndOfPrescan:
        pass
    return _get_xml_encoding(buf)


def sniff_encoding(
    data: bytes | bytearray | memoryview,
    *,
    transport_encoding: str | None = None,
    default_encoding: str = "windows-1252",
) -> tuple[str, str]:
    """Determine ``(encoding, confidence)`` for ``data`` (HTML §13.2.3.2).

    ``confidence`` is ``"certain"`` or ``"tentative"``. The optional
    frameset-parent and frequency-based autodetection steps are out of scope.
    """
    default = get_encoding(default_encoding)
    if default is None:
        raise ValueError(f"unknown default encoding: {default_encoding!r}")

    bom = bom_sniff(data)
    if bom is not None:
        return bom, "certain"

    if transport_encoding is not None:
        transport = get_encoding(transport_encoding)
        if transport is not None:
            return transport, "certain"

    prescanned = prescan_encoding(data)
    if prescanned is not None:
        return prescanned, "tentative"

    return default, "tentative"
