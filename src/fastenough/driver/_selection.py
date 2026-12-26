"""The selection of one page session (ADR 0047): an anchor and a focus, and how
pointer input moves them."""

from __future__ import annotations

from typing import Any

from fastenough import dom
from fastenough.renderer import TextMap

__all__ = ["Selection"]

CHARACTER, WORD, PARAGRAPH = 1, 2, 3


class Selection:
    """``anchor`` and ``focus`` are positions, ``(text node, offset)``, or
    ``None``. ``unit`` is what dragging and Shift+click add: characters, words
    or paragraphs, around ``base``, the unit the selection began with."""

    __slots__ = ("anchor", "base", "focus", "unit")

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.anchor: Any = None
        self.focus: Any = None
        self.base: Any = None
        self.unit = CHARACTER

    def __bool__(self) -> bool:
        """Whether something is selected."""
        a, b = self.anchor, self.focus
        if a is None or b is None or (a[0] is b[0] and a[1] == b[1]):
            return False
        return _attached(a[0]) and _attached(b[0])

    def state(self) -> tuple[Any, ...]:
        """What to compare to see whether it changed."""
        return tuple(
            None if p is None else (id(p[0]), p[1]) for p in (self.anchor, self.focus)
        )

    def ordered(self, text: TextMap) -> tuple[Any, Any] | None:
        """``(start, end)`` in document order, if anything is selected."""
        if not self:
            return None
        a, b = text.key(self.anchor), text.key(self.focus)
        if a is None or b is None or a == b:
            return None
        return (self.anchor, self.focus) if a < b else (self.focus, self.anchor)

    def _unit_at(self, text: TextMap, hit: tuple[int, Any, int]) -> tuple[Any, Any]:
        number, boundary, character = hit
        if self.unit == WORD:
            return text.word(number, character)
        if self.unit == PARAGRAPH:
            return text.paragraph(number)
        return boundary, boundary

    def begin(self, text: TextMap, hit: tuple[int, Any, int], unit: int) -> None:
        self.unit = unit
        self.base = self._unit_at(text, hit)
        self.anchor, self.focus = self.base

    def extend(self, text: TextMap, hit: tuple[int, Any, int]) -> None:
        """Move the focus to ``hit``; the unit begun with stays selected."""
        if self.base is None:
            self.begin(text, hit, CHARACTER)
            return
        start, end = self._unit_at(text, hit)
        first, last = self.base
        at, origin = text.key(start), text.key(first)
        if at is None or origin is None:  # the text it began on is gone
            self.begin(text, hit, self.unit)
        elif at < origin:
            self.anchor, self.focus = last, start
        else:
            final, stop = text.key(end), text.key(last)
            self.anchor = first
            self.focus = end if stop is None or final is None or final > stop else last

    def select(self, start: Any, end: Any) -> None:
        self.unit = CHARACTER
        self.base = (start, start)
        self.anchor, self.focus = start, end


def _attached(node: Any) -> bool:
    """Whether ``node`` is still in a document."""
    while node.parent is not None:
        node = node.parent
    return isinstance(node, dom.Document)
