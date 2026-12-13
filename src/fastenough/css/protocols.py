"""Structural protocols and type aliases for the ``fastenough.css`` API.

These protocols let ``fastenough.css`` work with any DOM or tree implementation
without importing ``fastenough.dom`` (ADR 0003, ADR 0015).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Protocol, TypeAlias

from fastenough.utils.resource import Resource

__all__ = [
    "DocumentProtocol",
    "SelectableElement",
    "SelectableRoot",
    "StylesheetLoader",
]

# A plain alias, not the 3.12 ``type`` statement, so Python 3.11 can import it.
StylesheetLoader: TypeAlias = Callable[
    [str], str | bytes | tuple[bytes, str | None] | Resource | None
]


class SelectableElement(Protocol):
    """Protocol for elements matched by CSS selectors and the cascade.

    Optional members (not required by the structural protocol, read with
    ``getattr`` when present):

    - ``namespace_uri: str | None`` — absent or ``None`` is treated as HTML.
    - ``pseudo_class_state(name: str) -> bool | None`` — state hook (ADR 0014).
    - ``text_content: str`` — used by ``:placeholder-shown`` and ``<style>`` fallback.
    - ``child_text_content: str`` — used by ``document_stylesheets`` for ``<style>``.
    - ``text_and_element_children() -> Iterable[str | SelectableElement]`` — the
      data of each child text node and each child element, in tree order. Used
      for ``dir="auto"``; without it text beside child elements is not seen.
    - ``get_attribute_ns(namespace_uri, local_name) -> str | None``,
      ``attributes`` and ``attribute_namespace_uri(qualified_name)`` — used by
      namespaced attribute selectors such as ``[xlink|href]`` and ``[*|href]``.
    """

    @property
    def local_name(self) -> str: ...

    @property
    def parent_element(self) -> SelectableElement | None: ...

    @property
    def previous_element_sibling(self) -> SelectableElement | None: ...

    @property
    def next_element_sibling(self) -> SelectableElement | None: ...

    def get_attribute(self, name: str) -> str | None: ...

    def element_children(self) -> Iterable[SelectableElement]: ...


class SelectableRoot(Protocol):
    """Protocol for a tree root passed to :meth:`Selector.select`."""

    def element_children(self) -> Iterable[SelectableElement]: ...


class DocumentProtocol(Protocol):
    """Protocol for a document passed to :func:`document_stylesheets` (ADR 0015).

    Optional attribute: ``character_set: str | None`` (defaults to ``"UTF-8"``
    when absent or ``None``).

    :class:`~fastenough.renderer.Page` also reads an optional ``mode: str``,
    ``"quirks"``, ``"limited-quirks"`` or ``"no-quirks"`` (the default when
    missing), and passes it to :class:`~fastenough.css.StyleResolver`.
    """

    def element_children(self) -> Iterable[SelectableElement]: ...
