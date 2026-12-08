"""HTML parsing and the DOM tree. Pure Python, standard library only."""

from fastenough.css.selectors import SelectorError

from .attributes import ClassList
from .html.treebuilder import parse, parse_bytes, parse_fragment
from .namespaces import (
    HTML_NAMESPACE,
    MATHML_NAMESPACE,
    SVG_NAMESPACE,
    XLINK_NAMESPACE,
    XML_NAMESPACE,
    XMLNS_NAMESPACE,
)
from .nodes import (
    CharacterData,
    Comment,
    Document,
    DocumentFragment,
    DocumentType,
    Element,
    HierarchyRequestError,
    Node,
    ParentNode,
    TemplateElement,
    Text,
)

__all__ = [
    "HTML_NAMESPACE",
    "MATHML_NAMESPACE",
    "SVG_NAMESPACE",
    "XLINK_NAMESPACE",
    "XMLNS_NAMESPACE",
    "XML_NAMESPACE",
    "CharacterData",
    "ClassList",
    "Comment",
    "Document",
    "DocumentFragment",
    "DocumentType",
    "Element",
    "HierarchyRequestError",
    "Node",
    "ParentNode",
    "SelectorError",
    "TemplateElement",
    "Text",
    "parse",
    "parse_bytes",
    "parse_fragment",
]
