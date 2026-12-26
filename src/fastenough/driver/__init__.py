"""Between "here is a URL" and "here is a frame" (ADR 0043).

The two halves import different things and will live in different processes,
so this package loads neither until it is asked for: :mod:`.page` holds the
engine side (:class:`~fastenough.driver.page.PageSession`), :mod:`.navigator`
the browser side (:class:`~fastenough.driver.navigator.Navigator` and
:class:`~fastenough.driver.downloads.Downloads`), and
:mod:`.pages` the page factory that runs both in one process.
"""

from __future__ import annotations

import importlib

_EXPORTS = {
    "Downloads": "downloads",
    "download_state_file": "downloads",
    "InProcessPages": "pages",
    "Navigator": "navigator",
    "PageSession": "page",
}

__all__ = [
    "Downloads",
    "InProcessPages",
    "Navigator",
    "PageSession",
    "download_state_file",
]


def __getattr__(name: str) -> object:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(f".{module}", __name__), name)
