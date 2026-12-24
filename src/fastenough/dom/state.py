"""The interaction state only a front end knows: focus and the target.

Each document records its focused element and its ``:target`` element, and the
elements' ``pseudo_class_state`` hook (ADR 0014), which they gain with the first
record, answers from it. A
record is read during selector matching, so after changing it a new
``select``/``matches`` call, or a new ``StyleResolver``, sees it.
"""

from __future__ import annotations

from .nodes import Document, Element, _install_state_hook

__all__ = [
    "focused_element",
    "set_focused_element",
    "set_target_element",
    "target_element",
]


def set_focused_element(
    document: Document, element: Element | None, *, visible: bool = True
) -> None:
    """Record ``element`` as focused; ``visible`` is ``:focus-visible``."""
    document._focus = element
    document._focus_visible = visible and element is not None
    _install_state_hook()


def focused_element(document: Document) -> Element | None:
    """The recorded focused element, or ``None``."""
    return document._focus


def set_target_element(document: Document, element: Element | None) -> None:
    """Record ``element`` as the document's ``:target``."""
    document._target = element
    _install_state_hook()


def target_element(document: Document) -> Element | None:
    """The recorded target element, or ``None``."""
    return document._target
