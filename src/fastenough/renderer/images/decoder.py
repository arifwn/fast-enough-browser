"""Replaceable image decoders and the rule that picks one (ADR 0019).

:func:`decode_image` asks the caller's decoders first and the built-in ones
after. The bytes pick the decoder, the MIME type only when no decoder
recognizes them, and the failure of the chosen decoder is final.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol

from fastenough.utils.resource import mime_essence

from . import Image, ImageDecodeError
from .jpeg import decode_jpeg
from .png import decode_png

__all__ = [
    "BUILTIN_DECODERS",
    "DecodeRequest",
    "DecodedImage",
    "ImageDecoder",
    "ImageFrame",
    "JpegDecoder",
    "PngDecoder",
    "UnsupportedImageError",
    "decode_image",
]

_HEADER_LENGTH = 1024
_DEFAULT_MAX_PIXELS = 50_000_000


class UnsupportedImageError(ImageDecodeError):
    """Raised when no decoder handles an image."""


@dataclass(frozen=True, slots=True)
class ImageFrame:
    """One frame of a decoded image: the full canvas, already composited."""

    image: Image
    duration_ms: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.image, Image):
            raise TypeError(
                f"ImageFrame image must be an Image, got {type(self.image).__name__}"
            )
        if not isinstance(self.duration_ms, int):
            raise TypeError(
                "ImageFrame duration_ms must be an int, "
                f"got {type(self.duration_ms).__name__}"
            )
        if self.duration_ms < 0:
            raise ValueError(
                f"ImageFrame duration_ms must be >= 0, got {self.duration_ms}"
            )


@dataclass(frozen=True, slots=True)
class DecodedImage:
    """Every decoded frame of an image, all of one non-zero size.

    ``loop_count`` is how many times to play an animation; 0 means forever.
    """

    frames: tuple[ImageFrame, ...]
    loop_count: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.frames, tuple):
            raise TypeError(
                f"DecodedImage frames must be a tuple, got {type(self.frames).__name__}"
            )
        if not self.frames:
            raise ValueError("DecodedImage needs at least one frame")
        for frame in self.frames:
            if not isinstance(frame, ImageFrame):
                raise TypeError(
                    "DecodedImage frames must be ImageFrame objects, "
                    f"got {type(frame).__name__}"
                )
        width, height = self.width, self.height
        if width <= 0 or height <= 0:
            raise ValueError(f"DecodedImage is empty: {width}x{height}")
        for index, frame in enumerate(self.frames):
            if frame.image.width != width or frame.image.height != height:
                raise ValueError(
                    f"DecodedImage frame {index} is "
                    f"{frame.image.width}x{frame.image.height}, "
                    f"frame 0 is {width}x{height}"
                )
        if not isinstance(self.loop_count, int):
            raise TypeError(
                "DecodedImage loop_count must be an int, "
                f"got {type(self.loop_count).__name__}"
            )
        if self.loop_count < 0:
            raise ValueError(
                f"DecodedImage loop_count must be >= 0, got {self.loop_count}"
            )

    @property
    def image(self) -> Image:
        """The first frame's image."""
        return self.frames[0].image

    @property
    def width(self) -> int:
        """Canvas width in pixels."""
        return self.frames[0].image.width

    @property
    def height(self) -> int:
        """Canvas height in pixels."""
        return self.frames[0].image.height

    @property
    def is_animated(self) -> bool:
        """Whether more than one frame was returned."""
        return len(self.frames) > 1


@dataclass(frozen=True, slots=True, kw_only=True)
class DecodeRequest:
    """What the caller of a decoder asks for.

    A decoder must not return more than ``max_frames`` frames (``None`` means
    every frame) nor more than ``max_pixels`` pixels, counted over all
    returned frames.
    """

    max_pixels: int = _DEFAULT_MAX_PIXELS
    max_frames: int | None = None
    mime_type: str | None = None

    def __post_init__(self) -> None:
        if self.max_frames is not None and self.max_frames < 1:
            raise ValueError(f"max_frames must be >= 1 or None, got {self.max_frames}")
        if self.max_pixels < 1:
            raise ValueError(f"max_pixels must be >= 1, got {self.max_pixels}")


class ImageDecoder(Protocol):
    """What a decoder implements to be passed to :func:`decode_image`."""

    mime_types: Collection[str]

    def matches(self, header: bytes) -> bool:
        """Whether ``header``, the first bytes of a file, is a format we decode."""
        ...

    def decode(self, data: bytes, request: DecodeRequest) -> DecodedImage:
        """Decode ``data``, raising on a broken or oversized image.

        Frames are returned upright, with the file's orientation applied.
        """
        ...


class PngDecoder:
    """The built-in PNG decoder, over :func:`decode_png`."""

    mime_types: Collection[str] = ("image/png",)

    def matches(self, header: bytes) -> bool:
        """Whether ``header`` starts with the PNG signature."""
        return header.startswith(b"\x89PNG\r\n\x1a\n")

    def decode(self, data: bytes, request: DecodeRequest) -> DecodedImage:
        """Decode ``data`` as a single still frame."""
        image = decode_png(data, max_pixels=request.max_pixels)
        return DecodedImage((ImageFrame(image),))


class JpegDecoder:
    """The built-in JPEG decoder, over :func:`decode_jpeg`."""

    mime_types: Collection[str] = ("image/jpeg",)

    def matches(self, header: bytes) -> bool:
        """Whether ``header`` starts with a JPEG SOI marker."""
        return header.startswith(b"\xff\xd8\xff")

    def decode(self, data: bytes, request: DecodeRequest) -> DecodedImage:
        """Decode ``data`` as a single still frame."""
        image = decode_jpeg(data, max_pixels=request.max_pixels)
        return DecodedImage((ImageFrame(image),))


BUILTIN_DECODERS: tuple[ImageDecoder, ...] = (PngDecoder(), JpegDecoder())


def decode_image(
    data: bytes | bytearray | memoryview,
    *,
    decoders: Sequence[ImageDecoder] = (),
    mime_type: str | None = None,
    max_frames: int | None = None,
    max_pixels: int = _DEFAULT_MAX_PIXELS,
) -> DecodedImage:
    """Decode ``data`` with the first decoder that handles it.

    ``decoders`` are tried before :data:`BUILTIN_DECODERS`. The first one whose
    ``matches`` accepts the first 1,024 bytes wins. If none does, the first one
    listing the essence of ``mime_type`` in ``mime_types`` wins. No other
    decoder is tried when the chosen one fails.

    Raises :class:`UnsupportedImageError` when no decoder handles the image,
    and :class:`ImageDecodeError` when the chosen decoder fails or returns
    something outside what was asked for. An exception of another type from a
    decoder is chained as ``__cause__``.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f"image data must be bytes, got {type(data).__name__}")
    data = bytes(data)
    essence = mime_essence(mime_type)
    request = DecodeRequest(
        max_pixels=max_pixels, max_frames=max_frames, mime_type=essence
    )
    decoder = _select(data[:_HEADER_LENGTH], essence, (*decoders, *BUILTIN_DECODERS))
    name = type(decoder).__name__
    try:
        result = decoder.decode(data, request)
    except ImageDecodeError:
        raise
    except Exception as error:
        raise ImageDecodeError(f"{name} failed: {error!r:.500}") from error
    _check_result(name, result, request)
    return result


def _select(
    header: bytes, essence: str | None, candidates: tuple[ImageDecoder, ...]
) -> ImageDecoder:
    for decoder in candidates:
        try:
            matched = decoder.matches(header)
        except ImageDecodeError:
            raise
        except Exception as error:
            raise ImageDecodeError(
                f"{type(decoder).__name__}.matches failed: {error!r:.500}"
            ) from error
        if matched:
            return decoder
    if essence is None:
        raise UnsupportedImageError("no image decoder recognizes the data")
    for decoder in candidates:
        if essence in decoder.mime_types:
            return decoder
    raise UnsupportedImageError(f"no image decoder for {essence:.200}")


def _check_result(name: str, result: object, request: DecodeRequest) -> None:
    if not isinstance(result, DecodedImage):
        raise ImageDecodeError(
            f"{name} returned {type(result).__name__}, not DecodedImage"
        )
    count = len(result.frames)
    if request.max_frames is not None and count > request.max_frames:
        raise ImageDecodeError(
            f"{name} returned {count} frames, max_frames={request.max_frames}"
        )
    if result.width * result.height * count > request.max_pixels:
        raise ImageDecodeError(
            f"{name} returned {result.width}x{result.height}x{count} pixels, "
            f"max_pixels={request.max_pixels}"
        )
