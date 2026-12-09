"""URL resolution helpers shared across CSS and rendering."""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit

__all__ = ["document_base_url", "resolve_url"]


def resolve_url(base_url: str | None, href: str) -> str:
    """Resolve ``href`` against ``base_url`` when a base URL is present."""
    if base_url is not None:
        return urljoin(base_url, href)
    return href


def document_base_url(url: str | None, base_href: str | None) -> str | None:
    """Compute the frozen base URL from the first ``<base href>`` if allowed."""
    if base_href is None:
        return url
    candidate = resolve_url(url, base_href)
    if urlsplit(candidate).scheme.lower() in ("data", "javascript"):
        return url
    return candidate
