"""Saving the page shown (ADR 0049), the browser process's half.

The navigator keeps the response of the page it shows, so a page is saved as
it came, without asking for it again. Files are written by
:class:`~fastenough.driver.downloads.Downloads`, under its rules.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

from fastenough.utils.resource import mime_essence

from .downloads import SaveTarget, clean_filename

__all__ = ["PageSource", "SaveError", "page_filename", "save_html"]

_HTML_TYPES = (None, "text/html", "application/xhtml+xml")
_EXTENSIONS = {
    "text/plain": ".txt",
    "text/css": ".css",
    "text/javascript": ".js",
    "application/javascript": ".js",
    "application/json": ".json",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
}


class SaveError(Exception):
    """The page cannot be saved; the message says why, for the user."""


@dataclass(frozen=True)
class PageSource:
    """What was received for the page shown."""

    url: str
    content_type: str | None
    title: str
    body: bytes
    #: Why a URL may not be fetched, or ``None``.
    check: Callable[[str], str | None] | None
    #: ``loader(progress)`` fetches a subresource as the page may.
    loader: Callable[[Callable[..., object] | None], Callable[[str], Any]]

    @property
    def is_html(self) -> bool:
        return mime_essence(self.content_type) in _HTML_TYPES


def page_filename(url: str, content_type: str | None, title: str) -> str:
    """The name Chrome gives a saved page: for HTML the title, else the last
    part of the URL, else the host; for other types the URL's name."""
    essence = mime_essence(content_type)
    parts = urlsplit(url)
    last = "" if parts.scheme == "data" else parts.path.rsplit("/", 1)[-1]
    last = unquote(last, errors="replace")
    host = parts.hostname or ""
    if essence in _HTML_TYPES:
        stem = " ".join(title.split()) or last.rpartition(".")[0] or last or host
        return clean_filename(stem or "saved", ".html")
    name, dot, ext = last.rpartition(".")
    if not dot or not name:
        return clean_filename(last or host or "saved", _EXTENSIONS.get(essence, ""))
    return clean_filename(name, dot + ext)


def save_html(downloads: Any, source: PageSource) -> int:
    """Save the page as it came; the download's id."""

    def write(target: SaveTarget) -> None:
        target.write(source.body)

    name = page_filename(source.url, source.content_type, source.title)
    return downloads.save(source.url, name, write)
