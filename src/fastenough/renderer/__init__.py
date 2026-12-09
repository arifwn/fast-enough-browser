"""Layout, painting and output backends (``fastenough.renderer``).

Turns a parsed document and its computed styles into output: a grid of
styled character cells for text-mode browsing (lynx style), and in future
roadmap steps an RGBA pixel buffer, a PNG file, or drawing calls on a
``Surface`` supplied by a ``ui`` shell. Standard library only (ADR 0002);
imports only ``fastenough.css``, ``fastenough.dom`` and ``fastenough.utils``
(ADR 0003). The design is in ``docs/modules/renderer.md`` and ADRs 0006,
0012, 0016 and 0017.

Public API (step 1a)::

    page = renderer.Page(document, viewport_width=1024, url=None, measurer=None, resolver=None)
    root = page.layout(width=None, measurer=None, force_wrap=False)
    grid = renderer.TextBackend(columns=80, ascii=False, overflow="grow").render(page)
    grid.to_string(references=False)
    grid.to_ansi(depth="truecolor")
"""

from __future__ import annotations

from .backends.text import Cell, TextBackend, TextGrid
from .boxes import (
    BlockBox,
    Box,
    InlineBox,
    InlineFragment,
    LineBox,
    LineBreakBox,
    MarkerBox,
    TextBox,
)
from .fonts.metrics import CellMeasurer, TextMeasurer, TextMetrics
from .geometry import Edges, Point, Rect, Size
from .page import Page

__all__ = [
    "BlockBox",
    "Box",
    "Cell",
    "CellMeasurer",
    "Edges",
    "InlineBox",
    "InlineFragment",
    "LineBox",
    "LineBreakBox",
    "MarkerBox",
    "Page",
    "Point",
    "Rect",
    "Size",
    "TextBackend",
    "TextBox",
    "TextGrid",
    "TextMeasurer",
    "TextMetrics",
]
