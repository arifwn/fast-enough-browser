"""Image codecs in pure Python.

``png`` holds the PNG decoder and encoder (:func:`decode_png`, :func:`encode_png`,
:func:`write_png`). GIF and baseline JPEG decoders come later. Decoders produce
an immutable :class:`Image` holding straight-alpha RGBA ``bytes``; fetching is the
caller's loader's job.
"""

from __future__ import annotations

__all__ = [
    "Image",
    "ImageDecodeError",
    "decode_png",
    "encode_png",
    "scale_image",
    "write_png",
]


class ImageDecodeError(ValueError):
    """Raised when an encoded image cannot be decoded or fails validation."""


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


from .png import decode_png, encode_png, write_png
from .scale import scale_image
