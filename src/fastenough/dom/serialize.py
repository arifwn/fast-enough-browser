"""HTML serialization.

Implements the HTML fragment serialization algorithm from the HTML standard,
https://html.spec.whatwg.org/multipage/parsing.html#serialising-html-fragments.
The algorithm serializes the children of the node it is given, except for
``outer_html`` which also writes the element's own tags.

The current spec (as of 2026) escapes ``&``, U+00A0, ``<`` and ``>`` in text and
in attribute values (plus ``"`` in attribute values), and does not add a leading
newline for ``pre``, ``textarea`` or ``listing``.
"""

from .elements import RAW_TEXT_ELEMENTS, VOID_ELEMENTS
from .nodes import Comment, DocumentType, Element, TemplateElement, Text

# An element serializes as void when it is one of the void elements or one of
# basefont, bgsound, frame, keygen and param. VOID_ELEMENTS has all but frame.
SERIALIZES_AS_VOID = VOID_ELEMENTS | frozenset({"frame"})


def serialize_children(node):
    """Serialize the children of ``node`` (an Element, Document or DocumentFragment)."""
    if isinstance(node, Element):
        if node.local_name in SERIALIZES_AS_VOID:
            return ""
        if isinstance(node, TemplateElement):
            # A template serializes its template contents, not its children.
            node = node.content
    return "".join(_serialize_child(child) for child in node.child_nodes)


def serialize_element(element):
    """Serialize ``element``, including its start and end tag."""
    if element.local_name in SERIALIZES_AS_VOID:
        return _start_tag(element)
    return f"{_start_tag(element)}{serialize_children(element)}</{element.local_name}>"


def _serialize_child(node):
    if isinstance(node, Element):
        return serialize_element(node)
    if isinstance(node, Text):
        if isinstance(node.parent, Element) and node.parent.local_name in (
            RAW_TEXT_ELEMENTS
        ):
            return node.data
        return _escape(node.data)
    if isinstance(node, Comment):
        return f"<!--{node.data}-->"
    if isinstance(node, DocumentType):
        return f"<!DOCTYPE {node.name}>"
    return ""


def _start_tag(element):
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
