"""Text on its way to or from a clipboard, the same in every shell."""

from __future__ import annotations

import unicodedata

__all__ = ["clean_text", "one_line"]


def clean_text(text: str) -> str:
    """``text`` to be copied or pasted: line ends as ``"\\n"``, and no control
    characters but those and tabs."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        ch
        for ch in text
        if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cs")
    )


def one_line(text: str) -> str:
    """Pasted lines for a one-line field, as browsers join them."""
    return text.rstrip("\n").replace("\n", " ").replace("\t", " ")
