"""The parser's syntax error and the line table behind positions."""

from __future__ import annotations

import re
from bisect import bisect_right

__all__ = ["JSSyntaxError", "SourceLines"]

_LINE_BREAK = re.compile("\r\n|[\r\n\u2028\u2029]")


class JSSyntaxError(Exception):
    """An ECMAScript syntax error found while lexing or parsing.

    ``offset`` is a code-unit offset into the source, ``line`` counts from 1
    and ``column`` from 0 in code units, as in ESTree's ``loc``.
    """

    def __init__(self, message: str, offset: int, line: int, column: int) -> None:
        super().__init__(message, offset, line, column)
        self.message = message
        self.offset = offset
        self.line = line
        self.column = column

    def __str__(self) -> str:
        return f"{self.message} (line {self.line}, column {self.column})"


class SourceLines:
    """Turn offsets into lines and columns (ECMA-262 ``sec-line-terminators``)."""

    __slots__ = ("_starts",)

    def __init__(self, source: str) -> None:
        self._starts = [0]
        self._starts.extend(m.end() for m in _LINE_BREAK.finditer(source))

    def position(self, offset: int) -> tuple[int, int]:
        """Return ``(line, column)`` of ``offset``."""
        line = bisect_right(self._starts, offset)
        return line, offset - self._starts[line - 1]
