"""The regular expression engine (ADR 0041, "Regular expressions")."""

from __future__ import annotations

from fastenough.js.python.regexp.errors import RegExpSyntaxError
from fastenough.js.python.regexp.parser import MAX_NESTING_DEPTH, parse, parse_flags

__all__ = ["MAX_NESTING_DEPTH", "RegExpSyntaxError", "validate_pattern"]


def validate_pattern(source: str, flags: str) -> None:
    """Raise ``RegExpSyntaxError`` if ``new RegExp(source, flags)`` would fail.

    ``source`` is an engine string (UTF-16 code units).
    """
    parse(source, parse_flags(flags))
