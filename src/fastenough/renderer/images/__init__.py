"""Image codecs in pure Python.

``png`` holds the PNG decoder and encoder (:func:`decode_png`, :func:`encode_png`,
:func:`write_png`), ``jpeg`` the JPEG decoder (:func:`decode_jpeg`), ``gif`` the
GIF decoder (:func:`decode_gif`), ``webp`` the WebP decoder
(:func:`decode_webp`, over ``_vp8`` and ``_vp8l``). ``frames`` holds what a decoder returns.
``decoder`` holds the :class:`ImageDecoder` protocol, through
which a library user replaces or adds decoders, and :func:`decode_image`, which
picks one (ADR 0019). Decoders produce
an immutable :class:`Image` holding straight-alpha RGBA ``bytes``; fetching is the
caller's loader's job.
"""

from __future__ import annotations

__all__ = [
    "BUILTIN_DECODERS",
    "DEFAULT_ANIMATION_BUDGET",
    "AnimatedImage",
    "Animations",
    "BmpDecoder",
    "DecodeRequest",
    "DecodedImage",
    "GifDecoder",
    "Image",
    "ImageDecodeError",
    "ImageDecoder",
    "ImageFrame",
    "ImageLoadError",
    "JpegDecoder",
    "PngDecoder",
    "UnsupportedImageError",
    "WebpDecoder",
    "decode_bmp",
    "decode_gif",
    "decode_image",
    "decode_jpeg",
    "decode_png",
    "decode_webp",
    "encode_png",
    "frame_duration",
    "scale_image",
    "write_png",
]


class ImageDecodeError(ValueError):
    """Raised when an encoded image cannot be decoded or fails validation."""


class ImageLoadError(Exception):
    """An image whose data could not be obtained, as in ``Page.image_errors``."""


class Image:
    """Immutable decoded image storing 8-bit straight-alpha RGBA ``bytes``."""

    __slots__ = ("_height", "_rgba", "_width")

    def __init__(self, width: int, height: int, rgba: bytes) -> None:
        if width < 0 or height < 0:
            raise ValueError(f"Image dimensions must be >= 0, got {width}x{height}")
        if not isinstance(rgba, bytes):
            raise TypeError(f"Image rgba must be bytes, got {type(rgba).__name__}")
        expected = width * height * 4
        if len(rgba) != expected:
            raise ValueError(
                f"Expected {expected} RGBA bytes for {width}x{height}, got {len(rgba)}"
            )
        self._width = int(width)
        self._height = int(height)
        self._rgba = rgba

    @property
    def width(self) -> int:
        """Image width in pixels."""
        return self._width

    @property
    def height(self) -> int:
        """Image height in pixels."""
        return self._height

    @property
    def rgba(self) -> bytes:
        """Straight-alpha RGBA pixel buffer (``width * height * 4`` bytes)."""
        return self._rgba

    def __repr__(self) -> str:
        return f"Image({self._width}x{self._height})"


from .animation import (
    DEFAULT_ANIMATION_BUDGET,
    AnimatedImage,
    Animations,
    frame_duration,
)
from .bmp import decode_bmp
from .decoder import (
    BUILTIN_DECODERS,
    BmpDecoder,
    DecodedImage,
    DecodeRequest,
    GifDecoder,
    ImageDecoder,
    ImageFrame,
    JpegDecoder,
    PngDecoder,
    UnsupportedImageError,
    WebpDecoder,
    decode_image,
)
from .gif import decode_gif
from .jpeg import decode_jpeg
from .png import decode_png, encode_png, write_png
from .scale import scale_image
from .webp import decode_webp
