"""Windows desktop shell. Toolkit not chosen yet."""

import sys

from . import not_implemented


def available() -> bool:
    return sys.platform in ("win32", "cygwin")


def run(url: str | None) -> int:
    return not_implemented("windows")
