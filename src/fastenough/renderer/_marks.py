"""Marks that the painter leaves in its command list for ``renderer.hit``.

Painting into a :class:`MarkList` instead of a plain list adds one
:class:`Mark` for each box, inline box fragment and text fragment drawn, in
paint order and between the same clips and transforms as what it marks.
"""

from __future__ import annotations

from typing import Any

from .boxes import _HIDDEN, _OverrideStyle
from .geometry import Rect

__all__: list[str] = []


class Mark:
    __slots__ = ("box", "fragment", "rect")

    def __init__(self, box: Any, rect: Rect, fragment: Any = None) -> None:
        self.box = box
        self.rect = rect
        self.fragment = fragment


class MarkList(list):
    __slots__ = ()


def mark(commands: list, box: Any, rect: Rect, fragment: Any = None) -> None:
    """Record a box or fragment that can be hit, if ``commands`` asks for marks.

    What ``visibility`` hides cannot; what ``opacity: 0`` hides can.
    """
    if commands.__class__ is MarkList:
        style = box.style if fragment is None else fragment.style
        if style["visibility"] == "visible" or (
            style.__class__ is _OverrideStyle and style._overrides is _HIDDEN
        ):
            commands.append(Mark(box, rect, fragment))
