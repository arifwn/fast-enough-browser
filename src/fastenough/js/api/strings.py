"""Engine strings: JavaScript strings as Python ``str`` of UTF-16 code units.

Inside the reference engine, the parser and the regular expression engine, a
JS string is a ``str`` whose every character is at most U+FFFF: a character
beyond the Basic Multilingual Plane is stored as its surrogate pair, so
``len``, indexing and slicing count UTF-16 code units, as JS does (ADR 0041,
"Values inside the engine"). At ``js.api`` strings cross as ordinary ``str``:
a valid surrogate pair becomes the one code point it stands for, and a lone
surrogate stays a surrogate code point (ADR 0040, "Values").
"""

from __future__ import annotations

import re

__all__ = ["from_code_units", "to_code_units"]

_ASTRAL = re.compile("[\U00010000-\U0010ffff]")
_PAIR = re.compile("[\ud800-\udbff][\udc00-\udfff]")
# ``sub`` keeps every replacement and the text between them until it is done,
# so a long string is converted in pieces.
_CHUNK = 1 << 16


def _split(match: re.Match[str]) -> str:
    offset = ord(match.group()) - 0x10000
    return chr(0xD800 + (offset >> 10)) + chr(0xDC00 + (offset & 0x3FF))


def _join(match: re.Match[str]) -> str:
    high, low = match.group()
    return chr(0x10000 + ((ord(high) - 0xD800) << 10) + (ord(low) - 0xDC00))


def to_code_units(text: str) -> str:
    """Return ``text`` as an engine string (astral characters as pairs)."""
    if text.isascii():
        return text
    if len(text) <= _CHUNK:
        return _ASTRAL.sub(_split, text)
    starts = range(0, len(text), _CHUNK)
    return "".join([_ASTRAL.sub(_split, text[i : i + _CHUNK]) for i in starts])


def from_code_units(units: str) -> str:
    """Return an engine string as an ordinary ``str`` (pairs joined).

    Lone surrogates are kept as surrogate code points.
    """
    if units.isascii():
        return units
    return _PAIR.sub(_join, units)
