"""Inline SVG render tree and display-list painter (step 6e-2, ADR 0029)."""

from __future__ import annotations

from ._document import (
    DEFAULT_RASTER_CACHE_BYTES,
    SvgImage,
    is_svg_bytes,
    parse_svg_document,
    parse_svg_xml,
)
from ._geometry import (
    SVG_NAMESPACE,
    XLINK_NAMESPACE,
    parse_points,
    parse_preserve_aspect_ratio,
    parse_viewbox,
    svg_viewbox_ratio,
    viewbox_matrix,
)
from ._paint import paint_svg
from ._tree import (
    MAX_USE_ELEMENTS,
    SvgContext,
    SvgGroup,
    SvgRasterImage,
    SvgScene,
    SvgShape,
    SvgText,
    SvgTextSpan,
    SvgViewport,
    build_id_map,
    build_svg_tree,
    svg_accessible_name,
)

__all__ = [
    "DEFAULT_RASTER_CACHE_BYTES",
    "MAX_USE_ELEMENTS",
    "SVG_NAMESPACE",
    "XLINK_NAMESPACE",
    "SvgContext",
    "SvgGroup",
    "SvgImage",
    "SvgRasterImage",
    "SvgScene",
    "SvgShape",
    "SvgText",
    "SvgTextSpan",
    "SvgViewport",
    "build_id_map",
    "build_svg_tree",
    "is_svg_bytes",
    "paint_svg",
    "parse_points",
    "parse_preserve_aspect_ratio",
    "parse_svg_document",
    "parse_svg_xml",
    "parse_viewbox",
    "svg_accessible_name",
    "svg_viewbox_ratio",
    "viewbox_matrix",
]
