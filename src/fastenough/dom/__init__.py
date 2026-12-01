"""HTML parsing and the DOM tree. Pure Python, standard library only."""

from fastenough.css.selectors import SelectorError

from .attributes import ClassList
from .html.treebuilder import parse, parse_fragment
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
    "parse_fragment",
]
