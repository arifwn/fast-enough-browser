"""HTML parsing and the DOM tree. Pure Python, standard library only."""

from fastenough.css.selectors import SelectorError

from .attributes import ClassList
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
    Text,
)
from .parser import parse, parse_fragment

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
    "Text",
    "parse",
    "parse_fragment",
]
