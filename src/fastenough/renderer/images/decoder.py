"""Replaceable image decoders and the rule that picks one (ADR 0019).

:func:`decode_image` asks the caller's decoders first and the built-in ones
after. The bytes pick the decoder, the MIME type only when no decoder
recognizes them, and the failure of the chosen decoder is final.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from fastenough.utils.progress import _Guard
from fastenough.utils.resource import mime_essence

from . import ImageDecodeError
from .bmp import decode_bmp
from .frames import DecodedImage, ImageFrame
from .gif import decode_gif
from .jpeg import decode_jpeg
from .png import decode_png
from .webp import decode_webp

__all__ = [
    "BUILTIN_DECODERS",
    "BmpDecoder",
    "DecodeRequest",
    "DecodedImage",
    "GifDecoder",
    "ImageDecoder",
    "ImageFrame",
    "JpegDecoder",
    "PngDecoder",
    "UnsupportedImageError",
    "WebpDecoder",
    "decode_image",
]

_HEADER_LENGTH = 1024
_DEFAULT_MAX_PIXELS = 50_000_000


class UnsupportedImageError(ImageDecodeError):
    """Raised when no decoder handles an image."""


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
    #: ``progress(done, total)``, which a decoder may call to say how far it
    #: is (``total`` may be ``None``). It raises to cancel.
    progress: Callable[[int, int | None], object] | None = field(
        default=None, compare=False, repr=False
    )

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
        image = decode_png(
            data, max_pixels=request.max_pixels, progress=request.progress
        )
        return DecodedImage((ImageFrame(image),))


class JpegDecoder:
    """The built-in JPEG decoder, over :func:`decode_jpeg`."""

    mime_types: Collection[str] = ("image/jpeg",)

    def matches(self, header: bytes) -> bool:
        """Whether ``header`` starts with a JPEG SOI marker."""
        return header.startswith(b"\xff\xd8\xff")

    def decode(self, data: bytes, request: DecodeRequest) -> DecodedImage:
        """Decode ``data`` as a single still frame."""
        image = decode_jpeg(
            data, max_pixels=request.max_pixels, progress=request.progress
        )
        return DecodedImage((ImageFrame(image),))


class BmpDecoder:
    """The built-in BMP decoder, over :func:`decode_bmp`."""

    mime_types: Collection[str] = ("image/bmp", "image/x-ms-bmp")

    def matches(self, header: bytes) -> bool:
        """Whether ``header`` starts with the ``BM`` bitmap signature."""
        return header.startswith(b"BM")

    def decode(self, data: bytes, request: DecodeRequest) -> DecodedImage:
        """Decode ``data`` as a single still frame."""
        return decode_bmp(
            data, max_pixels=request.max_pixels, progress=request.progress
        )


class GifDecoder:
    """The built-in GIF decoder, over :func:`decode_gif`."""

    mime_types: Collection[str] = ("image/gif",)

    def matches(self, header: bytes) -> bool:
        """Whether ``header`` starts with a GIF87a or GIF89a signature."""
        return header.startswith((b"GIF87a", b"GIF89a"))

    def decode(self, data: bytes, request: DecodeRequest) -> DecodedImage:
        """Decode ``data``, up to ``request.max_frames`` composited frames."""
        return decode_gif(
            data,
            max_pixels=request.max_pixels,
            max_frames=request.max_frames,
            progress=request.progress,
        )


class WebpDecoder:
    """The built-in WebP decoder, over :func:`decode_webp`.

    It returns one frame whatever ``request.max_frames`` says: of an animated
    file the first one, also when ``max_frames`` is ``None``, which elsewhere
    means every frame.
    """

    mime_types: Collection[str] = ("image/webp",)

    def matches(self, header: bytes) -> bool:
        """Whether ``header`` starts a RIFF file of the WebP form."""
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"

    def decode(self, data: bytes, request: DecodeRequest) -> DecodedImage:
        """Decode the picture, or the first frame, of ``data``."""
        return decode_webp(
            data, max_pixels=request.max_pixels, progress=request.progress
        )


BUILTIN_DECODERS: tuple[ImageDecoder, ...] = (
    PngDecoder(),
    JpegDecoder(),
    GifDecoder(),
    WebpDecoder(),
    BmpDecoder(),
)
BUILTIN_MIME_TYPES = frozenset(
    mime for decoder in BUILTIN_DECODERS for mime in decoder.mime_types
)


def decode_image(
    data: bytes | bytearray | memoryview,
    *,
    decoders: Sequence[ImageDecoder] = (),
    mime_type: str | None = None,
    max_frames: int | None = None,
    max_pixels: int = _DEFAULT_MAX_PIXELS,
    progress: Callable[[int, int | None], object] | None = None,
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

    ``progress(done, total)`` is called with what the decoder reports, checked
    first. An exception it raises leaves this function unchanged, also when the
    decoder caught it.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f"image data must be bytes, got {type(data).__name__}")
    data = bytes(data)
    essence = mime_essence(mime_type)
    guard = None if progress is None else _Guard(progress)
    request = DecodeRequest(
        max_pixels=max_pixels,
        max_frames=max_frames,
        mime_type=essence,
        progress=guard,
    )
    decoder = _select(data[:_HEADER_LENGTH], essence, (*decoders, *BUILTIN_DECODERS))
    name = type(decoder).__name__
    try:
        try:
            result = decoder.decode(data, request)
        finally:
            # What ``progress`` raised wins over what the decoder made of it.
            if guard is not None:
                guard.close()
    except ImageDecodeError:
        raise
    except Exception as error:
        if guard is not None and error is guard.raised:
            raise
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
