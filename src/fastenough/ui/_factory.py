"""The page factory both shells give their navigators."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

__all__ = ["MAX_TABS", "PageFactory"]

# The most tabs a browser window or terminal holds.
MAX_TABS = 32


class PageFactory:
    """A page factory with the font choice as an attribute.

    Engines get their fonts when they start, so there is one factory per
    choice, made by ``make(system, color_scheme)`` when a page first needs it.
    ``color_scheme`` is passed on to the factory that makes a page. ``shared``
    says that one of these may serve navigators on several threads (sandboxed
    pages: the pages run elsewhere), which an in-process one may not.
    """

    def __init__(
        self,
        make: Callable[[bool, str], Any],
        fonts: str,
        color_scheme: str,
        first: Any,
        *,
        shared: bool = False,
    ) -> None:
        self._make = make
        self._made = {fonts == "system": first}
        self._lock = threading.Lock()
        self.fonts = fonts
        self.color_scheme = color_scheme
        self.shared = shared

    def _current(self) -> Any:
        system = self.fonts == "system"
        with self._lock:
            factory = self._made.get(system)
            if factory is None:
                factory = self._made[system] = self._make(system, self.color_scheme)
        return factory

    def __call__(self, *args: Any) -> Any:
        factory = self._current()
        factory.color_scheme = self.color_scheme
        return factory(*args)

    def prepare(self) -> None:
        """Start the engine of the next page ahead of time, where one is used."""
        prepare = getattr(self._current(), "prepare", None)
        if prepare is not None:
            prepare()

    def close(self) -> None:
        with self._lock:
            made = list(self._made.values())
        for factory in made:
            close = getattr(factory, "close", None)
            if close is not None:
                close()
