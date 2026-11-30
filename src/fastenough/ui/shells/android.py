"""Android shell. Toolkit not chosen yet."""

import sys

from . import not_implemented


def probe() -> str | None:
    if sys.platform != "android":
        return "only runs on Android"
    return None


def run(url: str | None) -> int:
    return not_implemented("android")
