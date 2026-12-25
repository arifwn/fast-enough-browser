"""Android shell. Toolkit not chosen yet."""

from __future__ import annotations

import sys

from . import not_implemented


def probe() -> str | None:
    if sys.platform != "android":
        return "only runs on Android"
    return None


def run(url: str | None, **options: object) -> int:
    return not_implemented("android")
