"""Saving a page, as both shells do it (ADR 0049)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastenough.driver import Downloads
from fastenough.driver.save import save_complete, save_html

__all__ = ["CHOICES", "save_page", "saved_text"]

#: What "Save page as" offers: the choice and what it is called.
CHOICES = {"html": "HTML only", "complete": "Complete"}


def save_page(navigator: Any, downloads: Downloads, choice: str) -> None:
    """Save the page ``navigator`` shows, on the thread that drives it. A page
    that is not HTML has only its own file. Raises
    :class:`~fastenough.driver.save.SaveError` when it cannot be saved."""
    source = navigator.page_source()
    if choice == "complete" and source.is_html:
        save_complete(downloads, source, navigator.page.describe_for_saving())
    else:
        save_html(downloads, source)


def saved_text(download: dict[str, Any]) -> str:
    """Where a finished save went, for the status line."""
    path = Path(download["path"])
    text = f"Saved {path.name} to {path.parent}"
    missing = download["missing"]
    if missing:
        files = "file" if missing == 1 else "files"
        text += f" ({missing} {files} left on the web)"
    return text
