"""The export names of a CommonJS module, found without running it.

Node gives a CommonJS module named exports, beside ``default``, when an ES
module imports it: the names ``cjs-module-lexer`` finds in its source. This is
that scan. ``scan`` never runs code and never fails; a shape it does not know
gives fewer names.

Wave 2 contract: the ES module loader calls ``scan``; the interop step fills
it in. Until then it finds nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["CjsExports", "scan"]


@dataclass(frozen=True)
class CjsExports:
    """What ``scan`` finds: the export names, and the requests of the modules
    whose exports are exported again (``module.exports = require('x')``).
    """

    names: tuple[str, ...] = field(default=())
    reexports: tuple[str, ...] = field(default=())


def scan(source: str) -> CjsExports:
    """The export names and reexports of a CommonJS module's source text."""
    return CjsExports()
