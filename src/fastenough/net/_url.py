"""Cleaning a URL up before it is used.

:mod:`fastenough.utils.url` resolves references; what is here is the part of
the URL Standard a client needs so that the URLs of real pages (spaces,
non-ASCII text, upper-case hosts) become something that can be sent.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import unquote

from .errors import NetworkError, RefusedError

__all__ = ["HTTPURL", "normalize_url", "parse_http_url", "scheme_of"]

_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*):")
_C0_OR_SPACE = "".join(map(chr, range(33)))
_TAB_OR_NEWLINE = str.maketrans("", "", "\t\n\r")
_DEFAULT_PORTS = {"http": 80, "https": 443}
# Characters a host name may not hold (URL Standard, "forbidden domain code point").
_FORBIDDEN_HOST = re.compile(r"[\x00-\x20\x7f#/:<>?@\[\\\]^|%]")


def _encode_table(extra: str) -> dict[int, str]:
    unsafe = {*range(0x21), *range(0x7F, 0x80), *map(ord, extra)}
    return {code: f"%{code:02X}" for code in unsafe}


_PATH_ENCODE = _encode_table('"#<>?`{}')
_QUERY_ENCODE = _encode_table("\"#<>'")
_FRAGMENT_ENCODE = _encode_table('"<>`')


def _percent_encode(text: str, table: dict[int, str]) -> str:
    """``text`` with the characters of ``table`` and all non-ASCII encoded."""
    text = text.translate(table)
    if text.isascii():
        return text
    return "".join(
        char
        if char.isascii()
        else "".join(f"%{byte:02X}" for byte in char.encode("utf-8", "replace"))
        for char in text
    )


@dataclass(frozen=True, slots=True)
class HTTPURL:
    """A parsed, normalized ``http:`` or ``https:`` URL."""

    scheme: str
    host: str  # lowercase ASCII; an IPv6 address without brackets
    port: int
    path: str  # percent-encoded, starts with "/"
    query: str | None
    fragment: str | None

    @property
    def host_header(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        if self.port == _DEFAULT_PORTS[self.scheme]:
            return host
        return f"{host}:{self.port}"

    @property
    def target(self) -> str:
        """The request target of the request line."""
        return self.path if self.query is None else f"{self.path}?{self.query}"

    @property
    def origin(self) -> tuple[str, str, int]:
        return self.scheme, self.host, self.port

    def __str__(self) -> str:
        text = f"{self.scheme}://{self.host_header}{self.target}"
        return text if self.fragment is None else f"{text}#{self.fragment}"


def _clean(url: str) -> str:
    return url.strip(_C0_OR_SPACE).translate(_TAB_OR_NEWLINE)


def scheme_of(url: str) -> str:
    """The lowercase scheme of an absolute URL."""
    match = _SCHEME.match(_clean(url))
    if match is None:
        raise NetworkError(f"not an absolute URL: {url[:200]!r}", url)
    return match[1].lower()


def _remove_dot_segments(path: str) -> str:
    segments = path.split("/")[1:]
    out: list[str] = []
    for position, segment in enumerate(segments):
        lower = segment.lower().replace("%2e", ".")
        if lower in (".", ".."):
            if lower == ".." and out:
                out.pop()
            if position == len(segments) - 1:
                out.append("")
        else:
            out.append(segment)
    return "/" + "/".join(out)


def _parse_host(host: str, url: str) -> str:
    if host.startswith("["):
        if not host.endswith("]") or "%" in host:
            raise NetworkError(f"invalid host in {url[:200]!r}", url)
        try:
            return str(ipaddress.IPv6Address(host[1:-1]))
        except ValueError:
            raise NetworkError(f"invalid IPv6 address in {url[:200]!r}", url) from None
    host = unquote(host)
    try:
        if not host.isascii():
            host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise NetworkError(f"invalid host name in {url[:200]!r}", url) from None
    if not host or _FORBIDDEN_HOST.search(host):
        raise NetworkError(f"invalid host in {url[:200]!r}", url)
    return host.lower()


def parse_http_url(url: str) -> HTTPURL:
    """Parse an ``http:`` or ``https:`` URL as a browser would.

    Raises :class:`NetworkError` for one that cannot be used, and
    :class:`RefusedError` for one with a user name or password.
    """
    cleaned = _clean(url)
    scheme = scheme_of(cleaned)
    if scheme not in _DEFAULT_PORTS:
        raise NetworkError(f"not an http or https URL: {url[:200]!r}", url)
    rest = cleaned[len(scheme) + 1 :]
    rest, hash_sign, fragment = rest.partition("#")
    rest, question, query = rest.partition("?")
    # A backslash is a slash in these schemes, before the query.
    rest = rest.replace("\\", "/").lstrip("/")
    authority, _, path = rest.partition("/")
    if "@" in authority:
        raise RefusedError("a URL with a user name or password is refused", url)
    colon = authority.rfind(":")
    port = _DEFAULT_PORTS[scheme]
    if colon > authority.rfind("]"):
        authority, digits = authority[:colon], authority[colon + 1 :]
        if digits:
            if not re.fullmatch("[0-9]{1,5}", digits) or int(digits) > 65535:
                raise NetworkError(f"invalid port in {url[:200]!r}", url)
            port = int(digits)
    return HTTPURL(
        scheme,
        _parse_host(authority, url),
        port,
        _remove_dot_segments("/" + _percent_encode(path, _PATH_ENCODE)),
        _percent_encode(query, _QUERY_ENCODE) if question else None,
        _percent_encode(fragment, _FRAGMENT_ENCODE) if hash_sign else None,
    )


def normalize_url(url: str) -> str:
    """``url`` cleaned up: what is dispatched, checked and reported.

    Leading and trailing controls and spaces and all tabs and newlines go,
    and the scheme is lowercased. ``http:`` and ``https:`` URLs are also
    normalized (:func:`parse_http_url`).
    """
    cleaned = _clean(url)
    scheme = scheme_of(cleaned)
    if scheme in _DEFAULT_PORTS:
        return str(parse_http_url(cleaned))
    return scheme + cleaned[len(scheme) :]
