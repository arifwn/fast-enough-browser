"""Text-mode shell for consoles (curses or plain ANSI). Stdlib only."""

import sys

from . import not_implemented


def available() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def run(url: str | None) -> int:
    return not_implemented("terminal")
