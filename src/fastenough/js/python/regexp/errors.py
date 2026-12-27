"""The exception of the regular expression engine."""

from __future__ import annotations

__all__ = ["RegExpSyntaxError"]


class RegExpSyntaxError(Exception):
    """An invalid pattern or flags string.

    ``offset`` is the code-unit offset in the pattern at which it was found
    (0 for a bad flags string).
    """

    def __init__(self, message: str, offset: int = 0) -> None:
        super().__init__(message, offset)
        self.message = message
        self.offset = offset

    def __str__(self) -> str:
        return f"{self.message} at offset {self.offset}"
