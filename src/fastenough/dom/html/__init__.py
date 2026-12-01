"""WHATWG HTML tokenizer and tree builder.

``treebuilder.py`` drives the tree building stage with :class:`Tokenizer`;
``tokenizer.py`` documents its API.
"""

from .tokenizer import (
    Character,
    Comment,
    Doctype,
    EndTag,
    StartTag,
    State,
    Tokenizer,
)

__all__ = [
    "Character",
    "Comment",
    "Doctype",
    "EndTag",
    "StartTag",
    "State",
    "Tokenizer",
]
