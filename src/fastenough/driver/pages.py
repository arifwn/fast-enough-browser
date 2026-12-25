"""The page factory that runs pages in this process."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from .page import PageSession

__all__ = ["InProcessPages"]


class InProcessPages:
    """Make :class:`~fastenough.driver.page.PageSession` objects here.

    ``options`` are passed to every page (``fonts``, ``width``, ``height``,
    ``color_scheme``).
    A page made this way is not protected: the front ends use
    :class:`~fastenough.sandbox.SandboxPages` instead, unless ``--no-sandbox``.
    """

    __slots__ = ("_options", "color_scheme")

    def __init__(self, *, color_scheme: str = "light", **options: Any) -> None:
        self._options = options
        # The preference of the pages made from now on; may be changed.
        self.color_scheme = color_scheme

    def __call__(
        self,
        url: str,
        status: int,
        headers: Sequence[tuple[str, str]],
        body: Iterable[bytes],
        loader: Callable[[str], Any],
    ) -> PageSession:
        return PageSession(
            url,
            status,
            headers,
            body,
            loader=loader,
            color_scheme=self.color_scheme,
            **self._options,
        )
