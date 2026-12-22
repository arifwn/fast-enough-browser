"""Pure Python TrueType (``glyf``) font parser and measurer (step 6g, ADR 0028)."""

from __future__ import annotations

from ._font import TrueTypeFont, VectorFont, parse_truetype
from ._glyf import MAX_COMPOSITE_COMPONENTS, MAX_COMPOSITE_DEPTH, MAX_GLYPH_POINTS
from ._measurer import MAX_FONT_SIZE, TrueTypeMeasurer
from ._tables import FontError

__all__ = [
    "MAX_COMPOSITE_COMPONENTS",
    "MAX_COMPOSITE_DEPTH",
    "MAX_FONT_SIZE",
    "MAX_GLYPH_POINTS",
    "FontError",
    "TrueTypeFont",
    "TrueTypeMeasurer",
    "VectorFont",
    "parse_truetype",
]
