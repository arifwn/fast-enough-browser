"""Word boundaries for double clicks and Ctrl+arrows.

A small version of UAX 29 that matches what Chrome 158 on Linux selects:
letters, digits, ``_`` and combining marks make a word, an apostrophe joins two
letters, a full stop or comma joins two digits, white space makes a run of its
own, and any other character stands alone. Chrome finds Chinese and Japanese
words with a dictionary; here each Han character is a word, and a run of
Hiragana or Katakana is one.
"""

from __future__ import annotations

import unicodedata

__all__ = ["next_boundary", "previous_boundary", "word_at"]

_SPACES = " \t\f\v\r\xa0\u3000"
_APOSTROPHES = "'\u2019"


def _kind(char: str) -> int:
    """0 for a character alone, 1 space, 2 word, 3 Hiragana, 4 Katakana."""
    if char in _SPACES:
        return 1
    code = ord(char)
    if 0x3041 <= code <= 0x309F:
        return 3
    if 0x30A0 <= code <= 0x30FF:
        return 4
    if 0x3400 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF or code >= 0x20000:
        return 0
    if char == "_" or char.isalnum() or unicodedata.category(char)[0] == "M":
        return 2
    return 0


def _joins(text: str, i: int) -> bool:
    """Whether ``text[i]`` joins the word before it to the one after."""
    if not 0 < i < len(text) - 1:
        return False
    char, before, after = text[i], text[i - 1], text[i + 1]
    if char in _APOSTROPHES:
        return before.isalpha() and after.isalpha()
    return char in ".," and before.isdigit() and after.isdigit()


def _same(text: str, i: int) -> bool:
    """Whether ``text[i - 1]`` and ``text[i]`` belong to one word."""
    a, b = _kind(text[i - 1]), _kind(text[i])
    if a == b and a:
        return True
    return (b == 0 and a == 2 and _joins(text, i)) or (
        a == 0 and b == 2 and _joins(text, i - 1)
    )


def word_at(text: str, index: int) -> tuple[int, int]:
    """The ``(start, end)`` of the word holding ``text[index]``."""
    if not text:
        return 0, 0
    index = max(0, min(index, len(text) - 1))
    start, end = index, index + 1
    while start > 0 and _same(text, start):
        start -= 1
    while end < len(text) and _same(text, end):
        end += 1
    return start, end


def next_boundary(text: str, index: int) -> int:
    """Where Ctrl+Right goes from ``index``: the end of the next word."""
    while index < len(text) and (text[index] in _SPACES or text[index] == "\n"):
        index += 1
    return word_at(text, index)[1] if index < len(text) else len(text)


def previous_boundary(text: str, index: int) -> int:
    """Where Ctrl+Left goes from ``index``: the start of the word before."""
    while index > 0 and (text[index - 1] in _SPACES or text[index - 1] == "\n"):
        index -= 1
    return word_at(text, index - 1)[0] if index > 0 else 0
