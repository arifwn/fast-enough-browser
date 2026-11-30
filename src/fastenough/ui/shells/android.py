"""Android shell. Toolkit not chosen yet."""

import sys

from . import not_implemented


def available() -> bool:
    return sys.platform == "android"


def run(url: str | None) -> int:
    return not_implemented("android")
