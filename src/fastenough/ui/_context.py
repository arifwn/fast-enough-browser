"""What the context menu of both shells offers, and what its items do (ADR 0048).

The page says what is at a point (``PageSession.context_at``), but it runs in the
engine, which is not trusted: every URL it gives is judged here, in the browser
process, by the rules of a navigation from the page that the browser opened
(``Navigator.refusal``), before anything is opened, saved or copied.

These run on the thread that has the navigator and its page.
"""

from __future__ import annotations

import mimetypes
from dataclasses import dataclass
from typing import Any
from urllib.parse import urldefrag, urlsplit

__all__ = ["Entry", "act", "entries"]

# The extensions browsers give a ``data:`` URL saved without a name.
_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/svg+xml": ".svg",
    "text/plain": ".txt",
    "text/html": ".html",
}


@dataclass(frozen=True)
class Entry:
    """An item: what :func:`act` or the shell does, its label and whether it can
    be chosen. ``action`` is empty for a separator."""

    action: str = ""
    label: str = ""
    enabled: bool = True


def entries(
    found: dict[str, Any],
    navigator: Any,
    opener: str | None,
    *,
    paste: bool | None = True,
) -> list[Entry]:
    """The menu for what ``context_at`` ``found`` on the page at ``opener``, in
    Chrome's order. ``paste`` says whether there is a clipboard to paste from;
    ``None`` leaves the item out."""
    groups: list[list[Entry]] = []
    link, image, field = found["link"], found["image"], found["field"]
    for which, target in (("link", link), ("image", image)):
        if target is None:
            continue
        url = _judged(target)
        opens = target["scheme"] != "javascript" and (
            navigator.refusal(url, opener=opener) is None
        )
        copies = _may_copy(navigator, url, opener)
        group = [
            Entry(f"open-{which}", f"Open {which} in new tab", opens),
            Entry(f"save-{which}", f"Save {which} as", opens),
            Entry(f"copy-{which}", f"Copy {which} address", copies),
        ]
        if which == "link" and target["text"]:
            group.append(Entry("copy-text", "Copy link text"))
        groups.append(group)
    if field is not None:
        group = [
            Entry("cut", "Cut", field["cut"]),
            Entry("copy", "Copy", field["copy"]),
        ]
        if paste is not None:
            group.append(Entry("paste", "Paste", field["paste"] and paste))
        group.append(Entry("select-all", "Select all", field["select_all"]))
        groups.append(group)
    elif found["on_selection"]:
        groups.append([Entry("copy", "Copy")])
    if not groups:
        history = navigator.history()
        at, count = history["index"], len(history["entries"])
        groups = [
            [
                Entry("back", "Back", at > 0),
                Entry("forward", "Forward", at + 1 < count),
                Entry("reload", "Reload", opener is not None),
            ],
            [Entry("save-page", "Save page as", opener is not None)],
            [Entry("select-all", "Select all")],
        ]
    menu: list[Entry] = []
    for group in groups:
        if menu:
            menu.append(Entry(enabled=False))
        menu += group
    return menu


def act(
    action: str,
    found: dict[str, Any],
    page: Any,
    navigator: Any,
    opener: str | None,
    downloads: Any,
) -> tuple[str, Any]:
    """Do the link or image item ``action``. What is left for the shell:
    ``("copy", text)``, ``("open", request)`` for a new tab (with ``opener``),
    or ``("say", message)``."""
    if action == "copy-text":
        return "copy", found["link"]["text"]
    verb, _, which = action.partition("-")
    target = found[which]
    url = target["url"]
    if url is None:  # too long to have been sent
        url = page.context_url(which)
    if url is None:
        return "say", "The page changed"
    if verb == "copy":
        if not _may_copy(navigator, url, opener):
            return "say", "Only a local file may open this"
        return "copy", url
    reason = navigator.refusal(url, opener=opener)
    if reason is not None:
        return "say", reason[:1].upper() + reason[1:]
    referrer = None if opener is None else urldefrag(opener).url
    if verb == "open":
        return "open", {
            "method": "GET",
            "url": url,
            "body": None,
            "content_type": None,
            "referrer": referrer,
            "target": "_blank",
        }
    name = target.get("download") or None
    if name is None and url[:5].lower() == "data:":
        kind = url[5:200].split(",", 1)[0].split(";", 1)[0].strip().lower()
        extension = _EXTENSIONS.get(kind) or mimetypes.guess_extension(kind) or ""
        name = "download" + extension
    try:
        downloads.start(url, referrer=referrer, filename=name)
    except RuntimeError as error:  # the downloads are closed
        return "say", str(error)
    return "say", "Downloading"


def _judged(target: dict[str, Any]) -> str:
    """What to judge a link or image by: its URL, or its scheme when the URL is
    too long to have been sent."""
    return target["url"] or f"{target['scheme']}:"


def _may_copy(navigator: Any, url: str, opener: str | None) -> bool:
    """Copying an address does nothing with it, but a web page may not have a
    local file's copied."""
    try:
        local = urlsplit(url).scheme.lower() == "file"
    except ValueError:
        return False
    return not local or navigator.refusal(url, opener=opener) is None
