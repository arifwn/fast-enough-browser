"""The regular expression engine (ADR 0041, "Regular expressions")."""

from __future__ import annotations

from fastenough.js.python.regexp.errors import RegExpSyntaxError
from fastenough.js.python.regexp.parser import MAX_NESTING_DEPTH, parse, parse_flags
from fastenough.js.python.regexp.pattern import Match, Pattern, compile_pattern

__all__ = [
    "MAX_NESTING_DEPTH",
    "Match",
    "Pattern",
    "RegExpSyntaxError",
    "compile_pattern",
    "validate_pattern",
]


def validate_pattern(source: str, flags: str) -> None:
    """Raise ``RegExpSyntaxError`` if ``new RegExp(source, flags)`` would fail.

    ``source`` is an engine string (UTF-16 code units).
    """
    parse(source, parse_flags(flags))
