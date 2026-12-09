"""Text-mode shell for consoles, drawn with VT escape sequences. Stdlib only.

It does not use ``curses``, which CPython on Windows lacks. See docs/adr/0010.
"""

from __future__ import annotations

import sys

from . import not_implemented


def probe() -> str | None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return "standard input and output must be a terminal"
    return None


def run(url: str | None) -> int:
    return not_implemented("terminal")
