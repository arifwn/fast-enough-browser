"""Public suffixes and sites (ADR 0039).

The list is data built by ``tools/update_public_suffixes.py`` and read the
first time it is needed. Host names are the ASCII, lowercase ones of
:func:`fastenough.net._url.parse_http_url`.
"""

from __future__ import annotations

import functools
import gzip
import ipaddress
from importlib.resources import files

from ._url import parse_http_url
from .errors import NetworkError

__all__ = ["is_ip_address", "public_suffix", "registrable_domain", "site_of"]

# No rule has this many labels, so longer suffixes need no look-up.
_MAX_LABELS = 8


@functools.cache
def _rules() -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """The exact rules, the parents of ``*.`` rules and the exceptions."""
    packed = (files("fastenough.net") / "data/public_suffix_list.dat.gz").read_bytes()
    exact, wildcard, exception = set(), set(), set()
    for line in gzip.decompress(packed).decode("ascii").splitlines():
        if line.startswith("//"):
            continue
        if line.startswith("!"):
            exception.add(line[1:])
        elif line.startswith("*."):
            wildcard.add(line[2:])
        else:
            exact.add(line)
    return frozenset(exact), frozenset(wildcard), frozenset(exception)


def is_ip_address(host: str) -> bool:
    """Whether ``host`` is an address, in any of the ways one is written."""
    if ":" in host:
        return True
    # A numeric last label makes an IPv4 address in the URL Standard.
    last = host.removesuffix(".").rpartition(".")[2]
    if last.isdigit() or (last.startswith("0x") and last[2:].isalnum()):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def public_suffix(host: str) -> str:
    """The public suffix of a host name. An unknown last label is one."""
    exact, wildcard, exception = _rules()
    dot = "." if host.endswith(".") else ""
    labels = host.removesuffix(".").split(".")
    for start in range(max(0, len(labels) - _MAX_LABELS), len(labels)):
        candidate = ".".join(labels[start:])
        if candidate in exception:
            return ".".join(labels[start + 1 :]) + dot
        if candidate in exact or ".".join(labels[start + 1 :]) in wildcard:
            return candidate + dot
    return labels[-1] + dot


def registrable_domain(host: str) -> str | None:
    """The public suffix and one label more, or ``None`` if ``host`` has none."""
    if not host or is_ip_address(host):
        return None
    suffix = public_suffix(host)
    if len(host) <= len(suffix):
        return None
    label = host[: -len(suffix) - 1].rpartition(".")[2]
    return f"{label}.{suffix}" if label else None


def site_of(url: str | None) -> str | None:
    """The schemeful site of an ``http:`` or ``https:`` URL, else ``None``."""
    if url is None:
        return None
    try:
        parsed = parse_http_url(url)
    except (NetworkError, ValueError):
        return None
    return f"{parsed.scheme}://{registrable_domain(parsed.host) or parsed.host}"
