"""WHATWG HTML tokenizer and (later) tree builder.

The tokenizer is not used by :func:`fastenough.dom.parse` yet; see ``tokenizer.py``
for its API.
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
