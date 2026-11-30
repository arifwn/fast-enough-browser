"""WHATWG HTML tokenizer.

``parser.py`` drives the tree builder with :class:`Tokenizer`; ``tokenizer.py``
documents its API.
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
