"""The lexer and parser, producing ESTree-shaped nodes (ADR 0041, "Parsing")."""

from __future__ import annotations

from fastenough.js.python.parser import nodes
from fastenough.js.python.parser.errors import JSSyntaxError
from fastenough.js.python.parser.parser import (
    MAX_NESTING_DEPTH,
    parse_module,
    parse_script,
)

__all__ = [
    "MAX_NESTING_DEPTH",
    "JSSyntaxError",
    "nodes",
    "parse_module",
    "parse_script",
]
