"""HTML parsing and the DOM tree. Pure Python, standard library only."""

from fastenough.css.selectors import SelectorError

from .loader import DOMLoader
from .nodes import (
    CharacterData,
    Comment,
    Document,
    DocumentType,
    Element,
    Node,
    ParentNode,
    Text,
)
from .parser import parse

__all__ = [
    "CharacterData",
    "Comment",
    "DOMLoader",
    "Document",
    "DocumentType",
    "Element",
    "Node",
    "ParentNode",
    "SelectorError",
    "Text",
    "parse",
]
