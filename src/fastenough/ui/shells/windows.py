"""Windows desktop shell. Toolkit not chosen yet (see docs/adr/0009)."""

from __future__ import annotations

import sys

from . import not_implemented


def probe() -> str | None:
    if sys.platform not in ("win32", "cygwin"):
        return "only runs on Windows"
    return None


def run(url: str | None, **options: object) -> int:
    return not_implemented("windows")
