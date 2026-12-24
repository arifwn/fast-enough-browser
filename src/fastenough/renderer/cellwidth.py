"""How many terminal cells a character or a string takes.

Loads no part of the engine (ADR 0043).
"""

from __future__ import annotations

import unicodedata

__all__ = ["char_cell_width", "text_cell_width"]

_ZERO_WIDTH_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
_WIDE_EAST_ASIAN = frozenset({"W", "F"})


def char_cell_width(ch: str) -> int:
    """Return the character-cell column width of a single code point (0, 1, or 2)."""
    if ord(ch) < 0x7F and ch >= " ":
        return 1
    if unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES:
        return 0
    if unicodedata.east_asian_width(ch) in _WIDE_EAST_ASIAN:
        return 2
    return 1


def text_cell_width(text: str) -> int:
    """Return the total character-cell column width of ``text``."""
    if text.isascii():
        return len(text)
    total = 0
    for ch in text:
        if ord(ch) < 0x7F and ch >= " ":
            total += 1
        elif unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES:
            continue
        elif unicodedata.east_asian_width(ch) in _WIDE_EAST_ASIAN:
            total += 2
        else:
            total += 1
    return total
