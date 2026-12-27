"""Saving the page shown (ADR 0049), the browser process's half.

The navigator keeps the response of the page it shows, so a page is saved as
it came, without asking for it again. Files are written by
:class:`~fastenough.driver.downloads.Downloads`, under its rules.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from fastenough.utils.progress import ProgressCancelled
from fastenough.utils.resource import mime_essence

from .downloads import SaveTarget, clean_filename

__all__ = [
    "MAX_SAVED_BYTES",
    "PageSource",
    "SaveError",
    "page_filename",
    "save_complete",
    "save_html",
]

#: Past this many bytes of files, the rest stay links.
MAX_SAVED_BYTES = 256 * 1024 * 1024
_MAX_FILES = 2_000
_MAX_NAME = 100  # bytes of a file name in the folder
_SCHEMES = ("http", "https", "file")
_URL_SAFE = ":/?#[]@!$&*+,;=%"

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
# The endings a file in the folder may keep for its type: opened from disk,
# the ending is all that says what it is.
_ENDINGS = {
    "text/css": (".css",),
    "text/javascript": (".js", ".mjs"),
    "application/javascript": (".js", ".mjs"),
    "application/x-javascript": (".js", ".mjs"),
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
    "image/gif": (".gif",),
    "image/webp": (".webp",),
    "image/svg+xml": (".svg",),
    "image/bmp": (".bmp",),
    "image/x-icon": (".ico",),
    "image/vnd.microsoft.icon": (".ico",),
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
    #: What the page has been given already, as its loader returned it.
    fetched: Mapping[str, Any] = field(default_factory=dict)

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


def save_complete(
    downloads: Any,
    source: PageSource,
    page: Mapping[str, Any],
    *,
    max_bytes: int = MAX_SAVED_BYTES,
) -> int:
    """Save the page with its files: ``NAME.html`` and ``NAME_files/``; the
    download's id. ``page`` is what
    :meth:`~fastenough.driver.page.PageSession.describe_for_saving` of the
    same document gave.

    ``page`` comes from the engine, so its URLs are fetched only as the page
    itself may load them, and every name is made here.
    """

    def write(target: SaveTarget) -> None:
        _Writer(source, page, target, max_bytes).write()

    name = page_filename(source.url, "text/html", source.title)
    return downloads.save(source.url, name, write, folder=True)


def _file_name(url: str, content_type: str | None, sheet: bool) -> str:
    """As Chrome names it, from the URL's last part, with an ending that fits
    the type."""
    parts = urlsplit(url)
    last = unquote(parts.path.rsplit("/", 1)[-1], errors="replace")
    stem, dot, ext = last.rpartition(".")
    if not stem:
        stem, ext = last if not dot else "_" + ext, ""
    else:
        ext = dot + ext
    stem = stem or "saved_resource"
    essence = "text/css" if sheet else mime_essence(content_type)
    wanted = _ENDINGS.get(essence)
    if wanted and ext.lower() not in wanted:
        stem, ext = stem + ext, wanted[0]
    return clean_filename(stem, ext, _MAX_NAME)


class _Writer:
    def __init__(
        self,
        source: PageSource,
        page: Mapping[str, Any],
        target: SaveTarget,
        max_bytes: int,
    ) -> None:
        self.source = source
        self.files = page["files"]
        self.resources = page["resources"]
        self.target = target
        self.room = max_bytes
        self.load = source.loader(lambda event: target.check())
        #: The name of each resource, ``None`` for one left as a link.
        self.names: list[str | None] = [None] * len(self.resources)
        self.taken: set[str] = set()

    def reserve(self, name: str) -> str:
        """``name``, or the next that no other file of the folder has, however
        a file system compares names."""
        stem, dot, ext = name.rpartition(".")
        if not stem:
            stem, dot, ext = name, "", ""
        found, number = name, 0
        while found.casefold() in self.taken:
            number += 1
            found = f"{stem}({number}){dot}{ext}"
        self.taken.add(found.casefold())
        return found

    def fetch(self, url: str) -> tuple[bytes, str | None]:
        """What ``url`` holds, fetched only if the page may."""
        if urlsplit(url).scheme.lower() not in _SCHEMES:
            raise SaveError("not a file to fetch")
        check = self.source.check
        if check is not None and check(url) is not None:
            raise SaveError("refused")
        value = self.source.fetched.get(url)
        if value is None:
            value = self.load(url)
        data = getattr(value, "data", value)
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        if not isinstance(data, (bytes, bytearray)):
            raise SaveError("nothing came")
        return bytes(data), getattr(value, "content_type", None)

    def write(self) -> None:
        sheets = []
        for number, resource in enumerate(self.resources):
            self.target.check()
            url = resource["url"]
            if len(self.taken) >= _MAX_FILES:
                break
            if resource["kind"] == "sheet":
                if resource["file"] is not None:
                    self.names[number] = self.reserve(_file_name(url, None, True))
                    sheets.append((number, self.files[resource["file"]]))
                continue
            try:
                data, content_type = self.fetch(url)
            except ProgressCancelled:
                raise
            except Exception:  # noqa: BLE001, S112 - it stays a link
                continue
            if len(data) > self.room:
                continue
            self.room -= len(data)
            name = self.reserve(_file_name(url, content_type, False))
            self.target.add(name, data)
            self.names[number] = name
        # Sheets name each other, so all have names before any is written.
        for number, file in sheets:
            self.target.add(self.names[number], self.render(file, ""))
        assert self.target.folder is not None
        folder = f"./{quote(self.target.folder.name, safe='', errors='replace')}/"
        self.target.write(self.render(self.files[0], folder))
        self.target.missing = self.names.count(None)

    def render(self, file: Mapping[str, Any], folder: str) -> bytes:
        """``file``'s text with its references put in."""
        text = file["text"]
        pieces = []
        done = 0
        for offset, number, html, fragment in file["refs"]:
            pieces.append(text[done:offset])
            done = offset
            name = self.names[number]
            if name is None:
                reference = quote(
                    self.resources[number]["url"], safe=_URL_SAFE, errors="replace"
                )
            else:
                reference = folder + quote(name, safe="", errors="replace")
            if fragment:
                reference += "#" + quote(fragment, safe=_URL_SAFE, errors="replace")
            pieces.append(reference.replace("&", "&amp;") if html else reference)
        pieces.append(text[done:])
        return "".join(pieces).encode("utf-8", "replace")
