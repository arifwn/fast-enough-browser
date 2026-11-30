"""macOS desktop shell. Toolkit not chosen yet."""

import sys

from . import not_implemented


def available() -> bool:
    return sys.platform == "darwin"


def run(url: str | None) -> int:
    return not_implemented("macos")
