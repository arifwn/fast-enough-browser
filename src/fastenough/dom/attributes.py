"""Attribute helpers: the live ``ClassList`` view of an element's class attribute."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

from fastenough.css.selectors import split_ascii_whitespace

if TYPE_CHECKING:
    from .nodes import Element

# ASCII whitespace, as defined by the HTML standard.
_WHITESPACE = " \t\n\r\f"


class ClassList:
    """A live, set-like view of an element's ``class`` attribute.

    Reads always come from the attribute, so changing the attribute is reflected
    immediately. Every change writes the tokens back to the attribute as a
    space-separated string. Tokens are unique and kept in attribute order.
    """

    __slots__ = ("_owner",)

    def __init__(self, owner: Element) -> None:
        self._owner = owner

    def __repr__(self) -> str:
        return f"ClassList({self._tokens()!r})"

    def __len__(self) -> int:
        return len(self._tokens())

    def __iter__(self) -> Iterator[str]:
        return iter(self._tokens())

    def __contains__(self, token: object) -> bool:
        return token in self._tokens()

    def __eq__(self, other: object) -> bool:
        tokens = self._tokens()
        if isinstance(other, ClassList):
            return tokens == other._tokens()
        if isinstance(other, (list, tuple)):
            return tokens == list(other)
        if isinstance(other, (set, frozenset)):
            return set(tokens) == other
        return NotImplemented

    def add(self, *tokens: str) -> None:
        """Add each token that is not present yet, preserving existing order."""
        for token in tokens:
            _check_token(token)
        current = self._tokens()
        for token in tokens:
            if token not in current:
                current.append(token)
        self._write(current)

    def remove(self, *tokens: str) -> None:
        """Remove each token that is present. Unknown tokens are ignored."""
        for token in tokens:
            _check_token(token)
        removed = set(tokens)
        self._write([token for token in self._tokens() if token not in removed])

    def toggle(self, token: str, force: bool | None = None) -> bool:
        """Toggle ``token`` and return whether it is present afterwards.

        With ``force`` set, add the token when truthy and remove it otherwise.
        """
        _check_token(token)
        current = self._tokens()
        present = token in current
        if force is not None and bool(force) is present:
            return present
        if force is None:
            if present:
                current.remove(token)
            else:
                current.append(token)
            self._write(current)
            return not present
        if force:
            current.append(token)
        else:
            current.remove(token)
        self._write(current)
        return bool(force)

    def replace(self, token: str, new_token: str) -> bool:
        """Replace ``token`` with ``new_token``.

        Returns ``True`` when ``token`` was present, ``False`` otherwise.
        """
        _check_token(token)
        _check_token(new_token)
        current = self._tokens()
        if token not in current:
            return False
        replaced = [new_token if item == token else item for item in current]
        self._write(_unique(replaced))
        return True

    def _tokens(self):
        return _unique(split_ascii_whitespace(self._owner.get_attribute("class") or ""))

    def _write(self, tokens):
        # The DOM's "update steps": set even when unchanged, but never create
        # an empty class attribute.
        if tokens or self._owner.has_attribute("class"):
            self._owner.set_attribute("class", " ".join(tokens))


def _unique(tokens):
    """Drop duplicates while preserving order."""
    seen = set()
    unique = []
    for token in tokens:
        if token not in seen:
            seen.add(token)
            unique.append(token)
    return unique


def _check_token(token):
    if not isinstance(token, str):
        raise TypeError("class tokens must be strings")
    if not token:
        raise ValueError("class token must not be empty")
    if any(char in _WHITESPACE for char in token):
        raise ValueError("class token must not contain ASCII whitespace")
