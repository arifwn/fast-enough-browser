"""macOS desktop shell: AppKit through PyObjC (``pip install fastenough[macos]``)."""

from __future__ import annotations

import sys

from . import not_implemented


def probe() -> str | None:
    if sys.platform != "darwin":
        return "only runs on macOS"
    try:
        import AppKit  # noqa: F401
    except ImportError:
        return "PyObjC is not installed (pip install fastenough[macos])"
    return None


def run(url: str | None, **options: object) -> int:
    return not_implemented("macos")
