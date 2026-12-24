"""Keep text from a page from steering the terminal it is printed on.

A page can hold any character, as ``&#27;`` or raw, and a terminal obeys the
control characters in what it is sent: they can write the clipboard, change the
title or move the cursor. Everything that writes text of a page where a terminal
may show it passes it through here, at the point where it is written.
"""

from __future__ import annotations

import re
from urllib.parse import quote

__all__ = ["safe_text", "safe_url"]

# The C0 and C1 controls, DEL, and the line and paragraph separators. The C1
# ones matter: U+009B alone is the start of a control sequence.
_CONTROLS = "\x00-\x1f\x7f-\x9f\u2028\u2029"
# Embeddings, overrides and isolates. Cells are already in visual order, and one
# of these would reorder the rest of the line, so that a link to one site can
# read as another. The marks (U+200E, U+200F, U+061C) reorder nothing.
_REORDERING = "\u202a-\u202e\u2066-\u2069"
_UNSAFE = re.compile(f"[{_CONTROLS}{_REORDERING}\ud800-\udfff]")
# Nothing shows these in a URL, so they are written out there.
_UNSAFE_IN_URL = re.compile(
    f"[{_CONTROLS}{_REORDERING}\ud800-\udfff\u200b-\u200f\u061c\ufeff]"
)


def _replacement(match: re.Match[str]) -> str:
    # Reordering characters have no width of their own; the others take a cell.
    return "" if "\u202a" <= match.group() <= "\u2069" else "\ufffd"


def safe_text(text: str) -> str:
    """``text`` with U+FFFD for controls and without reordering characters.

    The result is as many cells wide as ``text`` was laid out to be.
    """
    if text.isprintable():
        return text
    return _UNSAFE.sub(_replacement, text)


def safe_url(url: str) -> str:
    """``url`` with its control and invisible characters percent-encoded."""
    if url.isprintable():
        return url
    return _UNSAFE_IN_URL.sub(lambda match: quote(match.group(), errors="replace"), url)
