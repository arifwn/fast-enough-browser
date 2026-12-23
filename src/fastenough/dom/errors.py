"""The DOM's exceptions, as Python classes (``DOMException`` names)."""

from __future__ import annotations


class DOMException(Exception):
    """Base of the DOM exceptions; ``name`` is the DOM's error name."""

    name = "Error"


class InvalidStateError(DOMException):
    """The object is not in a state that allows the operation."""

    name = "InvalidStateError"


class NotSupportedError(DOMException):
    """The operation is not supported."""

    name = "NotSupportedError"


class IndexSizeError(DOMException, IndexError):
    """An offset is outside the data."""

    name = "IndexSizeError"


class AbortError(DOMException):
    """An operation was aborted.

    ``reason`` holds the abort reason when it was not itself an exception.
    """

    name = "AbortError"

    def __init__(
        self, message: str = "The operation was aborted", reason: object = None
    ) -> None:
        super().__init__(message)
        self.reason: object = reason
