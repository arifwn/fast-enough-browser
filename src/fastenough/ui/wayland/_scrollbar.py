"""The window's scroll bars: thin thumbs in strips of their own at the right
and bottom of the page, which is laid out beside them (ADR 0050).

Lengths are pixels of the window's surface (logical ones) unless said
otherwise; scroll positions and content sizes are the page's CSS pixels.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["BAR_WIDTH", "STRIP", "Bar", "bars"]

#: How wide a thumb is drawn, and the strip it takes from the page.
BAR_WIDTH = 6
STRIP = 12
_MIN_THUMB = 24
_GAP = (STRIP - BAR_WIDTH) // 2


@dataclass(frozen=True, slots=True)
class Bar:
    """One bar of a view ``view`` long (and ``across`` wide) on a page
    ``content`` long, scrolled to ``scroll``. The view is measured in window
    pixels, ``zoom`` of which make a CSS pixel of the page.
    """

    vertical: bool
    view: float
    across: float
    content: float
    scroll: float
    zoom: float

    @property
    def shown(self) -> float:
        """How much of the page the view shows, in CSS pixels."""
        return self.view / self.zoom

    @property
    def length(self) -> float:
        """The thumb's."""
        wanted = self.view * self.shown / self.content
        return min(self.view, max(_MIN_THUMB, wanted))

    @property
    def start(self) -> float:
        """Where the thumb begins."""
        rest = self.content - self.shown
        part = min(1.0, max(0.0, self.scroll / rest)) if rest > 0 else 0.0
        return (self.view - self.length) * part

    def thumb(self) -> tuple[float, float, float, float]:
        """``(x, y, width, height)`` in the view."""
        at = self.across - BAR_WIDTH - _GAP
        if self.vertical:
            return at, self.start, BAR_WIDTH, self.length
        return self.start, at, self.length, BAR_WIDTH

    def hit(self, x: float, y: float) -> bool:
        along, over = (y, x) if self.vertical else (x, y)
        return 0 <= along < self.view and self.across - STRIP <= over < self.across

    def scroll_at(self, start: float) -> float:
        """The scroll position that puts the thumb's beginning at ``start``."""
        room = self.view - self.length
        part = min(1.0, max(0.0, start / room)) if room > 0 else 0.0
        return max(0.0, self.content - self.shown) * part


def bars(
    width: float,
    height: float,
    zoom: float,
    content: tuple[float, float],
    scroll: tuple[float, float],
    strips: tuple[bool, bool],
) -> list[Bar]:
    """The bars of a ``width`` x ``height`` view, ``strips`` saying whether the
    vertical and the horizontal one have their strip."""
    vertical, horizontal = strips
    found = []
    if vertical:
        view = height - (STRIP if horizontal else 0)
        found.append(Bar(True, view, width, content[1], scroll[1], zoom))
    if horizontal:
        view = width - (STRIP if vertical else 0)
        found.append(Bar(False, view, height, content[0], scroll[0], zoom))
    return found
