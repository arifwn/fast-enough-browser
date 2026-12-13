"""The user-agent rules that only documents in quirks mode have.

The selector rules are in ``data/default_css/quirks.css``. The margin
collapsing quirks of HTML section 15.3.9 depend on an element's siblings and
contents, which no selector says, so they are decided here.
"""

from __future__ import annotations

import functools
from importlib.resources import files
from typing import Any

from ._states import element_namespace
from .stylesheet import Origin, StyleSheet, parse_stylesheet

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
# HTML's "elements with default margins".
_DEFAULT_MARGINS = frozenset(
    (
        "blockquote",
        "dir",
        "dl",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "listing",
        "menu",
        "ol",
        "p",
        "plaintext",
        "pre",
        "ul",
        "xmp",
    )
)
_CONTAINERS = frozenset(("body", "td", "th"))
_ASCII_WHITESPACE = " \t\n\f\r"


@functools.cache
def quirks_stylesheet() -> StyleSheet:
    """The quirks-mode user-agent sheet, parsed once."""
    text = (
        files("fastenough") / "css" / "data" / "default_css" / "quirks.css"
    ).read_text(encoding="utf-8")
    return parse_stylesheet(text, origin=Origin.USER_AGENT)


@functools.cache
def margin_stylesheet() -> StyleSheet:
    """The declarations of the margin quirks: rule 0 zeroes the start margin,
    rule 1 the end margin, rule 2 both. The selectors are never matched."""
    return parse_stylesheet(
        ":not(*) { margin-block-start: 0 }"
        ":not(*) { margin-block-end: 0 }"
        ":not(*) { margin-block: 0 }",
        origin=Origin.USER_AGENT,
    )


def _substantial_edge(element: Any, last: bool, cache: dict) -> bool:
    """Whether no substantial sibling comes before ``element``, or after it
    with ``last``. A substantial node is an element or text that is not only
    whitespace."""
    sibling = element.next_element_sibling if last else element.previous_element_sibling
    if sibling is not None:
        return False
    parent = element.parent_element
    key = (id(parent), last)
    found = cache.get(key)
    if found is None:
        read = getattr(parent, "text_and_element_children", None)
        if read is None:
            return True
        edge = None
        nodes = reversed(list(read())) if last else read()
        for node in nodes:
            if not isinstance(node, str) or node.strip(_ASCII_WHITESPACE):
                edge = node
                break
        # Keeping the parent keeps its id from being reused.
        found = cache[key] = (parent, edge)
    return not isinstance(found[1], str)


def _is_blank(element: Any) -> bool:
    for _child in element.element_children():
        return False
    read = getattr(element, "text_and_element_children", None)
    if read is None:
        return not getattr(element, "text_content", "").strip(_ASCII_WHITESPACE)
    return all(
        isinstance(node, str) and not node.strip(_ASCII_WHITESPACE) for node in read()
    )


def margin_quirk(element: Any, cache: dict) -> int | None:
    """The rule of :func:`margin_stylesheet` that applies to ``element``.

    ``cache`` belongs to one resolver; a changed tree needs a new one.
    """
    name = element.local_name
    if name not in _DEFAULT_MARGINS:
        return None
    parent = element.parent_element
    if parent is None or parent.local_name not in _CONTAINERS:
        return None
    if (
        element_namespace(element) != _HTML_NAMESPACE
        or element_namespace(parent) != _HTML_NAMESPACE
    ):
        return None
    cell = parent.local_name != "body"
    start = end = False
    if _substantial_edge(element, False, cache):
        start = True
        end = _is_blank(element)
    if (
        cell
        and (name == "p" or _is_blank(element))
        and _substantial_edge(element, True, cache)
    ):
        start = start or _is_blank(element)
        end = end or name == "p"
    if start:
        return 2 if end else 0
    return 1 if end else None
