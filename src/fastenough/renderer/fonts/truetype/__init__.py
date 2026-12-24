"""Pure Python OpenType (``glyf`` and CFF) font parser and measurer (ADR 0028, 0037)."""

from __future__ import annotations

from ._cff import MAX_CFF_POINTS, MAX_CHARSTRING_OPERATORS
from ._font import TrueTypeFont, VectorFont, parse_truetype
from ._glyf import MAX_COMPOSITE_COMPONENTS, MAX_COMPOSITE_DEPTH, MAX_GLYPH_POINTS
from ._measurer import MAX_FONT_SIZE, TrueTypeMeasurer
from ._tables import FontError

__all__ = [
    "MAX_CFF_POINTS",
    "MAX_CHARSTRING_OPERATORS",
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
