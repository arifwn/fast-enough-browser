"""Symbols and the well-known symbols (``sec-well-known-symbols``).

The well-known symbols are shared by every realm and agent, so they are
module globals.
"""

from __future__ import annotations

from fastenough.js.api import values as api
from fastenough.js.api.strings import from_code_units

__all__ = ["Symbol"]


class Symbol(api.Symbol):
    """An engine symbol. It crosses ``js.api`` as itself: it has no methods."""

    __slots__ = ("description_units",)

    def __init__(self, description: str | None = None) -> None:
        #: The description as an engine string, or ``None``.
        self.description_units = description

    @property
    def description(self) -> str | None:
        """The description as an ordinary ``str``."""
        units = self.description_units
        return None if units is None else from_code_units(units)

    def descriptive_string(self) -> str:
        """``SymbolDescriptiveString`` (``sec-symboldescriptivestring``)."""
        return f"Symbol({self.description_units or ''})"

    def __repr__(self) -> str:
        return f"Symbol({self.description!r})"


ASYNC_ITERATOR = Symbol("Symbol.asyncIterator")
HAS_INSTANCE = Symbol("Symbol.hasInstance")
IS_CONCAT_SPREADABLE = Symbol("Symbol.isConcatSpreadable")
ITERATOR = Symbol("Symbol.iterator")
MATCH = Symbol("Symbol.match")
MATCH_ALL = Symbol("Symbol.matchAll")
REPLACE = Symbol("Symbol.replace")
SEARCH = Symbol("Symbol.search")
SPECIES = Symbol("Symbol.species")
SPLIT = Symbol("Symbol.split")
TO_PRIMITIVE = Symbol("Symbol.toPrimitive")
TO_STRING_TAG = Symbol("Symbol.toStringTag")
UNSCOPABLES = Symbol("Symbol.unscopables")
