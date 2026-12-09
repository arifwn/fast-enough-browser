"""Layout, painting and output backends (``fastenough.renderer``).

Turns a parsed document and its computed styles into output: a grid of
styled character cells for text-mode browsing (lynx style), an RGBA pixel
buffer, a PNG file, or (in future steps) drawing calls on a ``Surface``
supplied by a ``ui`` shell. Standard library only (ADR 0002); imports only
``fastenough.css``, ``fastenough.dom`` and ``fastenough.utils`` (ADR 0003).
The design is in ``docs/modules/renderer.md`` and ADRs 0006, 0012, 0016
and 0017.

Public API (steps 1a-1b)::

    page = renderer.Page(document, viewport_width=1024, url=None, measurer=None, resolver=None)
    root = page.layout(width=None, measurer=None, force_wrap=False)
    dl = page.display_list(width=None, measurer=None, force_wrap=False)
    buf = renderer.RasterBackend(1024, 768)
    page.paint(buf, scroll_x=0, scroll_y=0)
    renderer.write_png(buf, "out.png")
    grid = renderer.TextBackend(columns=80, ascii=False, overflow="grow").render(page)
"""

from __future__ import annotations

from .backends.raster import RasterBackend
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
from .display_list import (
    DisplayList,
    DrawBorder,
    DrawLine,
    DrawText,
    FillCanvas,
    FillRect,
    FontSpec,
    PopClip,
    PushClip,
)
from .fonts.bitmap import BitmapFontMeasurer
from .fonts.metrics import CellMeasurer, TextMeasurer, TextMetrics
from .geometry import Edges, Point, Rect, Size
from .images.png import encode_png, write_png
from .page import Page

__all__ = [
    "BitmapFontMeasurer",
    "BlockBox",
    "Box",
    "Cell",
    "CellMeasurer",
    "DisplayList",
    "DrawBorder",
    "DrawLine",
    "DrawText",
    "Edges",
    "FillCanvas",
    "FillRect",
    "FontSpec",
    "InlineBox",
    "InlineFragment",
    "LineBox",
    "LineBreakBox",
    "MarkerBox",
    "Page",
    "Point",
    "PopClip",
    "PushClip",
    "RasterBackend",
    "Rect",
    "Size",
    "TextBackend",
    "TextBox",
    "TextGrid",
    "TextMeasurer",
    "TextMetrics",
    "encode_png",
    "write_png",
]
