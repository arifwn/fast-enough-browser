"""HTML serialization.

Implements the HTML fragment serialization algorithm from the HTML standard,
https://html.spec.whatwg.org/multipage/parsing.html#serialising-html-fragments.
The algorithm serializes the children of the node it is given, except for
``outer_html`` which also writes the element's own tags.

The current spec (as of 2026) escapes ``&``, U+00A0, ``<`` and ``>`` in text and
in attribute values (plus ``"`` in attribute values), and does not add a leading
newline for ``pre``, ``textarea`` or ``listing``.
"""

from __future__ import annotations

from .elements import RAW_TEXT_ELEMENTS, VOID_ELEMENTS
from .namespaces import HTML_NAMESPACE
from .nodes import Comment, Document, DocumentType, Element, TemplateElement, Text

# An element serializes as void when it is one of the void elements or one of
# basefont, bgsound, frame, keygen and param. VOID_ELEMENTS has all but frame.
SERIALIZES_AS_VOID = VOID_ELEMENTS | frozenset({"frame"})


def _is_html(element):
    """Whether ``element`` is an HTML element, the only kind with special rules."""
    return element.namespace_uri == HTML_NAMESPACE


def _scripting_enabled(node):
    """Whether the document ``node`` is in was parsed with scripting enabled."""
    while node.parent is not None:
        node = node.parent
    return isinstance(node, Document) and node._scripting


def serialize_children(node):
    """Serialize the children of ``node`` (an Element, Document or DocumentFragment)."""
    if isinstance(node, Element):
        if _is_html(node) and node.local_name in SERIALIZES_AS_VOID:
            return ""
        if isinstance(node, TemplateElement):
            # A template serializes its template contents, not its children.
            node = node.content
    return "".join(_serialize_child(child) for child in node.child_nodes)


def serialize_element(element):
    """Serialize ``element``, including its start and end tag."""
    if _is_html(element) and element.local_name in SERIALIZES_AS_VOID:
        return _start_tag(element)
    return f"{_start_tag(element)}{serialize_children(element)}</{element.local_name}>"


def _serialize_child(node):
    if isinstance(node, Element):
        return serialize_element(node)
    if isinstance(node, Text):
        parent = node.parent
        if (
            isinstance(parent, Element)
            and _is_html(parent)
            and (
                parent.local_name in RAW_TEXT_ELEMENTS
                or (parent.local_name == "noscript" and _scripting_enabled(parent))
            )
        ):
            return node.data
        return _escape(node.data)
    if isinstance(node, Comment):
        return f"<!--{node.data}-->"
    if isinstance(node, DocumentType):
        return f"<!DOCTYPE {node.name}>"
    return ""


def _start_tag(element):
    # Attribute names are qualified names, so xlink:href, xml:lang and
    # xmlns:xlink serialize as stored.
    parts = [f"<{element.local_name}"]
    for name, value in element.attributes.items():
        parts.append(f' {name}="{_escape(value, attribute=True)}"')
    parts.append(">")
    return "".join(parts)


def _escape(data, *, attribute=False):
    """Escape a string as the HTML fragment serialization algorithm describes."""
    data = data.replace("&", "&amp;")
    data = data.replace("\u00a0", "&nbsp;")
    data = data.replace("<", "&lt;")
    data = data.replace(">", "&gt;")
    if attribute:
        data = data.replace('"', "&quot;")
    return data
