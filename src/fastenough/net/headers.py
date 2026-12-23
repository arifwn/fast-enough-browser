"""Header fields: case-insensitive, repeatable and ordered."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping

__all__ = ["Headers"]

_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")


def _is_token(name: str) -> bool:
    return _TOKEN.fullmatch(name) is not None


class Headers(Mapping[str, str]):
    """The header fields of a request or a response, immutable.

    As a mapping the keys are the lowercase names, in the order they first
    appeared, and a value is all the fields of that name joined with ``", "``.
    ``Set-Cookie`` must not be joined, so read it with :meth:`get_all`.
    :meth:`multi_items` gives every field as it was written.
    """

    __slots__ = ("_index", "_items")

    def __init__(
        self, headers: Mapping[str, str] | Iterable[tuple[str, str]] | None = None
    ) -> None:
        if headers is None:
            pairs: list[tuple[str, str]] = []
        elif isinstance(headers, Headers):
            pairs = headers.multi_items()
        elif isinstance(headers, Mapping):
            pairs = list(headers.items())
        else:
            pairs = [(name, value) for name, value in headers]
        index: dict[str, list[str]] = {}
        for name, value in pairs:
            if not isinstance(name, str) or not isinstance(value, str):
                raise TypeError("header names and values must be str")
            index.setdefault(name.lower(), []).append(value)
        self._items = tuple(pairs)
        self._index = index

    def __getitem__(self, name: str) -> str:
        if not isinstance(name, str):
            raise KeyError(name)
        return ", ".join(self._index[name.lower()])

    def __iter__(self) -> Iterator[str]:
        return iter(self._index)

    def __len__(self) -> int:
        return len(self._index)

    def get_all(self, name: str) -> list[str]:
        """Every value of the fields named ``name``, in order."""
        return list(self._index.get(name.lower(), ()))

    def multi_items(self) -> list[tuple[str, str]]:
        """Every ``(name, value)`` field, in order, names as written."""
        return list(self._items)

    def __repr__(self) -> str:
        return f"Headers({list(self._items)!r})"
