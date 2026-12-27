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

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastenough.utils.resource import Resource, ResourcePending

    from ._sources import image_urls
    from .backends.raster import RasterBackend
    from .backends.text import TextBackend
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
        MaskLayer,
        PathGradient,
        PopClip,
        PopGroup,
        PopMask,
        PopPathClip,
        PopScrolling,
        PopTransform,
        PushClip,
        PushGroup,
        PushMask,
        PushPathClip,
        PushScrolling,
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
    from .grid import Cell, ImagePlacement, TextGrid, reverse_cells
    from .hit import HitIndex, HitResult, TextMatch, overlay_commands
    from .images import (
        BUILTIN_DECODERS,
        DEFAULT_ANIMATION_BUDGET,
        AnimatedImage,
        Animations,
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
        frame_duration,
        scale_image,
        write_png,
    )
    from .page import Page
    from .selection import Position, TextMap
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
    "DEFAULT_ANIMATION_BUDGET",
    "DEFAULT_GENERIC_FAMILIES",
    "AnimatedImage",
    "Animations",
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
    "MaskLayer",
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
    "PopMask",
    "PopPathClip",
    "PopScrolling",
    "PopTransform",
    "Position",
    "PushClip",
    "PushGroup",
    "PushMask",
    "PushPathClip",
    "PushScrolling",
    "PushTransform",
    "RasterBackend",
    "Rect",
    "ReplacedBox",
    "Resource",
    "ResourcePending",
    "Size",
    "Stroke",
    "SystemFontSource",
    "TextBackend",
    "TextBox",
    "TextGrid",
    "TextMap",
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
    "frame_duration",
    "image_urls",
    "overlay_commands",
    "parse_truetype",
    "reverse_cells",
    "scale_image",
    "write_png",
]

# Names that load no part of the engine, for the browser process (ADR 0043).
_HELPERS = {
    "Cell": "grid",
    "Image": "images",
    "ImageDecodeError": "images",
    "ImagePlacement": "grid",
    "TextGrid": "grid",
    "encode_png": "images",
    "reverse_cells": "grid",
    "scale_image": "images",
    "write_png": "images",
}
_ENGINE = {
    "BUILTIN_DECODERS": "images",
    "BitmapFontMeasurer": "fonts.bitmap",
    "BmpDecoder": "images",
    "BlockBox": "boxes",
    "Box": "boxes",
    "BuiltinPathRasterizer": "vector",
    "CellMeasurer": "fonts.metrics",
    "DEFAULT_GENERIC_FAMILIES": "fonts.matching",
    "DecodeRequest": "images",
    "DecodedImage": "images",
    "DisplayList": "display_list",
    "DrawBorder": "display_list",
    "DrawGradient": "display_list",
    "DrawImage": "display_list",
    "DrawLine": "display_list",
    "DrawPath": "display_list",
    "DrawShadow": "display_list",
    "DrawText": "display_list",
    "DrawTextClip": "display_list",
    "DrawTiledImage": "display_list",
    "Edges": "geometry",
    "FillCanvas": "display_list",
    "FillRect": "display_list",
    "FontError": "fonts.truetype",
    "FontFace": "fonts.source",
    "FontMatch": "fonts.matching",
    "FontMatcher": "fonts.matching",
    "FontSource": "fonts.source",
    "FontSpec": "display_list",
    "MaskLayer": "display_list",
    "GifDecoder": "images",
    "Gradient": "display_list",
    "GradientStop": "display_list",
    "HitIndex": "hit",
    "HitResult": "hit",
    "ImageDecoder": "images",
    "ImageFrame": "images",
    "ImageLoadError": "images",
    "InlineBox": "boxes",
    "InlineBoxFragment": "boxes",
    "InlineFragment": "boxes",
    "JpegDecoder": "images",
    "LineBox": "boxes",
    "LineBreakBox": "boxes",
    "MarkerBox": "boxes",
    "Mask": "vector",
    "MatchingMeasurer": "fonts.matched",
    "NaturalSize": "geometry",
    "Page": "page",
    "Path": "vector",
    "PathBuilder": "vector",
    "PathGradient": "display_list",
    "PathRasterizer": "vector",
    "PathRasterizerError": "vector",
    "PngDecoder": "images",
    "Point": "geometry",
    "Position": "selection",
    "PopClip": "display_list",
    "PopGroup": "display_list",
    "PopMask": "display_list",
    "PopPathClip": "display_list",
    "PopScrolling": "display_list",
    "PopTransform": "display_list",
    "PushClip": "display_list",
    "PushGroup": "display_list",
    "PushMask": "display_list",
    "PushPathClip": "display_list",
    "PushScrolling": "display_list",
    "PushTransform": "display_list",
    "RasterBackend": "backends.raster",
    "Rect": "geometry",
    "ReplacedBox": "boxes",
    "Resource": "fastenough.utils.resource",
    "ResourcePending": "fastenough.utils.resource",
    "Size": "geometry",
    "Stroke": "vector",
    "SystemFontSource": "fonts.source",
    "TextBackend": "backends.text",
    "TextBox": "boxes",
    "TextMap": "selection",
    "TextMatch": "hit",
    "TextMeasurer": "fonts.metrics",
    "TextMetrics": "fonts.metrics",
    "TextShadow": "display_list",
    "Transform": "vector",
    "TrueTypeFont": "fonts.truetype",
    "TrueTypeMeasurer": "fonts.truetype",
    "UnsupportedImageError": "images",
    "VectorFont": "fonts.truetype",
    "WebFontSource": "fonts.web",
    "WebpDecoder": "images",
    "decode_bmp": "images",
    "DEFAULT_ANIMATION_BUDGET": "images",
    "AnimatedImage": "images",
    "Animations": "images",
    "frame_duration": "images",
    "decode_gif": "images",
    "decode_image": "images",
    "decode_jpeg": "images",
    "decode_png": "images",
    "decode_webp": "images",
    "image_urls": "_sources",
    "overlay_commands": "hit",
    "parse_truetype": "fonts.truetype",
}


def __getattr__(name: str) -> object:
    module = _HELPERS.get(name)
    if module is not None:
        value = getattr(importlib.import_module(f".{module}", __name__), name)
    elif name in _ENGINE:
        # The first engine name loads every one of them, so that a process that
        # is about to lock itself (ADR 0021) has all it will need.
        for other, path in _ENGINE.items():
            full = path if path.startswith("fastenough.") else f"{__name__}.{path}"
            globals()[other] = getattr(importlib.import_module(full), other)
        value = globals()[name]
    else:
        try:
            value = importlib.import_module(f".{name}", __name__)
        except ModuleNotFoundError as error:
            if error.name != f"{__name__}.{name}":
                raise
            raise AttributeError(
                f"module {__name__!r} has no attribute {name!r}"
            ) from None
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
