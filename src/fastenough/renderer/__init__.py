"""Layout, painting and output backends (``fastenough.renderer``).

Turns a parsed document and its computed styles into output: a grid of
styled character cells for text-mode browsing (lynx style), an RGBA pixel
buffer, a PNG file, or (in future steps) drawing calls on a ``Surface``
supplied by a ``ui`` shell. Standard library only (ADR 0002); imports only
``fastenough.css``, ``fastenough.dom`` and ``fastenough.utils`` (ADR 0003).
The design is in ``docs/modules/renderer.md`` and ADRs 0006, 0012, 0016
and 0017.

Public API (steps 1a-1c)::

    page = renderer.Page(document, viewport_width=1024, viewport_height=720, url=None, measurer=None, resolver=None)
    root = page.layout(width=None, measurer=None, force_wrap=False)
    dl = page.display_list(width=None, measurer=None, force_wrap=False)
    buf = renderer.RasterBackend(1024, 768)
    page.paint(buf, scroll_x=0, scroll_y=0)
    renderer.write_png(buf, "out.png")
    grid = renderer.TextBackend(columns=80, ascii=False, overflow="grow").render(page)
"""

from __future__ import annotations

from fastenough.utils.resource import Resource

from ._sources import image_urls
from .backends.raster import RasterBackend
from .backends.text import Cell, ImagePlacement, TextBackend, TextGrid, reverse_cells
from .boxes import (
    BlockBox,
    Box,
    InlineBox,
    InlineBoxFragment,
    InlineFragment,
    LineBox,
    LineBreakBox,
    MarkerBox,
    ReplacedBox,
    TextBox,
)
from .display_list import (
    DisplayList,
    DrawBorder,
    DrawGradient,
    DrawImage,
    DrawLine,
    DrawPath,
    DrawShadow,
    DrawText,
    DrawTextClip,
    DrawTiledImage,
    FillCanvas,
    FillRect,
    FontSpec,
    Gradient,
    GradientStop,
    PathGradient,
    PopClip,
    PopGroup,
    PopPathClip,
    PopTransform,
    PushClip,
    PushGroup,
    PushPathClip,
    PushTransform,
    TextShadow,
)
from .fonts.bitmap import BitmapFontMeasurer
from .fonts.matched import MatchingMeasurer
from .fonts.matching import DEFAULT_GENERIC_FAMILIES, FontMatch, FontMatcher
from .fonts.metrics import CellMeasurer, TextMeasurer, TextMetrics
from .fonts.source import FontFace, FontSource, SystemFontSource
from .fonts.truetype import (
    FontError,
    TrueTypeFont,
    TrueTypeMeasurer,
    VectorFont,
    parse_truetype,
)
from .fonts.web import WebFontSource
from .geometry import Edges, NaturalSize, Point, Rect, Size
from .hit import HitIndex, HitResult, TextMatch, overlay_commands
from .images import (
    BUILTIN_DECODERS,
    BmpDecoder,
    DecodedImage,
    DecodeRequest,
    GifDecoder,
    Image,
    ImageDecodeError,
    ImageDecoder,
    ImageFrame,
    ImageLoadError,
    JpegDecoder,
    PngDecoder,
    UnsupportedImageError,
    WebpDecoder,
    decode_bmp,
    decode_gif,
    decode_image,
    decode_jpeg,
    decode_png,
    decode_webp,
    encode_png,
    scale_image,
    write_png,
)
from .page import Page
from .vector import (
    BuiltinPathRasterizer,
    Mask,
    Path,
    PathBuilder,
    PathRasterizer,
    PathRasterizerError,
    Stroke,
    Transform,
)

__all__ = [
    "BUILTIN_DECODERS",
    "DEFAULT_GENERIC_FAMILIES",
    "BitmapFontMeasurer",
    "BlockBox",
    "BmpDecoder",
    "Box",
    "BuiltinPathRasterizer",
    "Cell",
    "CellMeasurer",
    "DecodeRequest",
    "DecodedImage",
    "DisplayList",
    "DrawBorder",
    "DrawGradient",
    "DrawImage",
    "DrawLine",
    "DrawPath",
    "DrawShadow",
    "DrawText",
    "DrawTextClip",
    "DrawTiledImage",
    "Edges",
    "FillCanvas",
    "FillRect",
    "FontError",
    "FontFace",
    "FontMatch",
    "FontMatcher",
    "FontSource",
    "FontSpec",
    "GifDecoder",
    "Gradient",
    "GradientStop",
    "HitIndex",
    "HitResult",
    "Image",
    "ImageDecodeError",
    "ImageDecoder",
    "ImageFrame",
    "ImageLoadError",
    "ImagePlacement",
    "InlineBox",
    "InlineBoxFragment",
    "InlineFragment",
    "JpegDecoder",
    "LineBox",
    "LineBreakBox",
    "MarkerBox",
    "Mask",
    "MatchingMeasurer",
    "NaturalSize",
    "Page",
    "Path",
    "PathBuilder",
    "PathGradient",
    "PathRasterizer",
    "PathRasterizerError",
    "PngDecoder",
    "Point",
    "PopClip",
    "PopGroup",
    "PopPathClip",
    "PopTransform",
    "PushClip",
    "PushGroup",
    "PushPathClip",
    "PushTransform",
    "RasterBackend",
    "Rect",
    "ReplacedBox",
    "Resource",
    "Size",
    "Stroke",
    "SystemFontSource",
    "TextBackend",
    "TextBox",
    "TextGrid",
    "TextMatch",
    "TextMeasurer",
    "TextMetrics",
    "TextShadow",
    "Transform",
    "TrueTypeFont",
    "TrueTypeMeasurer",
    "UnsupportedImageError",
    "VectorFont",
    "WebFontSource",
    "WebpDecoder",
    "decode_bmp",
    "decode_gif",
    "decode_image",
    "decode_jpeg",
    "decode_png",
    "decode_webp",
    "encode_png",
    "image_urls",
    "overlay_commands",
    "parse_truetype",
    "reverse_cells",
    "scale_image",
    "write_png",
]
