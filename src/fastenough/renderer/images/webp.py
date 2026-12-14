"""WebP decoder (RFC 9649): the container, alpha and colour conversion.

The chunks are walked first, so that both pixel limits are checked before any
picture is decoded. ``_vp8`` decodes lossy pictures into Y, U and V planes and
``_vp8l`` lossless ones, which also carry compressed alpha.

The pixels are those of ``dwebp -nofancy -nodither``: chroma samples are
repeated, not interpolated. Where files are unusual, what is accepted and what
is shown follows Chrome.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import accumulate
from operator import add
from typing import NamedTuple

from fastenough.utils.progress import _Counter

from . import Image, ImageDecodeError
from ._vp8 import decode_vp8, vp8_header
from ._vp8l import _add_bytes, decode_alpha_stream, decode_vp8l, vp8l_header
from .frames import DecodedImage, ImageFrame

__all__ = ["decode_webp"]

_DEFAULT_MAX_PIXELS = 50_000_000
_ANIMATION_FLAG = 0x02
_ALPHA_FLAG = 0x10
_IMAGE_TAGS = (b"VP8 ", b"VP8L")
# The chunks whose place matters; all others are skipped.
_STRUCTURE_TAGS = (b"VP8 ", b"VP8L", b"ALPH", b"VP8X", b"ANIM", b"ANMF")
_REPORT_PIXELS = 4096

# The colour conversion of libwebp, in 1/64 steps. The sums are indices into
# ``_CLIP``, whose upper end holds the zeros for negative ones.
_Y = [y * 19077 >> 8 for y in range(256)]
_RED_V = [(v * 26149 >> 8) - 14234 for v in range(256)]
_GREEN_U = [-(u * 6419 >> 8) for u in range(256)]
_GREEN_V = [8708 - (v * 13320 >> 8) for v in range(256)]
_BLUE_U = [(u * 33050 >> 8) - 17685 for u in range(256)]
_CLIP = bytes(min(255, i >> 6) for i in range(40000)) + bytes(65536 - 40000)


class _Picture(NamedTuple):
    """One stored picture: its chunk and, for a lossy one, its alpha chunk."""

    lossless: bool
    data: bytes
    alpha: bytes | None
    width: int
    height: int


class _File(NamedTuple):
    canvas_width: int
    canvas_height: int
    left: int
    top: int
    picture: _Picture
    duration: int
    loop_count: int


def decode_webp(
    data: bytes,
    *,
    max_pixels: int = _DEFAULT_MAX_PIXELS,
    progress: Callable[[int, int | None], object] | None = None,
) -> DecodedImage:
    """Decode a WebP file: lossy or lossless, with or without alpha.

    The result always has **one frame**. Of an animated file that is the first
    one, placed on a transparent canvas, with the duration and loop count the
    file states; the later frames are not decoded, and damage in them goes
    unnoticed. A still picture has duration 0 and loop count 1.

    Colours are not premultiplied by alpha. ICC profiles and EXIF orientation
    are not applied.

    Raises :class:`ImageDecodeError` for a malformed or truncated file and when
    the canvas or the stored picture has more than ``max_pixels`` pixels.

    ``progress(done, total)`` is called now and then while decoding, with a
    count that only goes up and ``None`` as total. An exception it raises
    leaves this function.
    """
    data = bytes(data)
    parsed = _parse(data, max_pixels)
    report = None if progress is None else _Counter(progress)
    rgba = _decode_picture(parsed.picture, max_pixels, report)
    width, height = parsed.canvas_width, parsed.canvas_height
    picture = parsed.picture
    if (picture.width, picture.height) != (width, height):
        canvas = bytearray(4 * width * height)
        row = 4 * picture.width
        for y in range(picture.height):
            at = 4 * ((parsed.top + y) * width + parsed.left)
            canvas[at : at + row] = rgba[y * row : (y + 1) * row]
        rgba = canvas
    image = Image(width, height, bytes(rgba))
    return DecodedImage((ImageFrame(image, parsed.duration),), parsed.loop_count)


# -- the container ----------------------------------------------------------------


def _uint24(data: bytes, at: int) -> int:
    return data[at] | data[at + 1] << 8 | data[at + 2] << 16


def _chunk(data: bytes, at: int, end: int) -> tuple[bytes, int, int, int]:
    """``(tag, payload start, payload size, next chunk)`` of the chunk at ``at``.

    The chunk and its padding byte must lie before ``end``.
    """
    if at + 8 > end:
        raise ImageDecodeError("truncated WebP: a chunk is missing")
    size = int.from_bytes(data[at + 4 : at + 8], "little")
    start = at + 8
    if size + (size & 1) > end - start:
        raise ImageDecodeError("truncated WebP chunk")
    return data[at : at + 4], start, size, start + size + (size & 1)


def _check_area(width: int, height: int, max_pixels: int) -> None:
    if width * height > max_pixels:
        raise ImageDecodeError(
            f"WebP image of {width}x{height} exceeds max_pixels={max_pixels}"
        )


def _picture(tag: bytes, payload: bytes, alpha: bytes | None) -> _Picture:
    if tag == b"VP8L":
        width, height, _ = vp8l_header(payload)
        return _Picture(True, payload, None, width, height)
    width, height = vp8_header(payload)
    return _Picture(False, payload, alpha, width, height)


def _parse(data: bytes, max_pixels: int) -> _File:
    """Check the chunks and find the picture to show."""
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ImageDecodeError("not a WebP file")
    end = 8 + int.from_bytes(data[4:8], "little")
    if end > len(data):
        raise ImageDecodeError("truncated WebP: shorter than its RIFF size")
    tag, start, size, at = _chunk(data, 12, end)
    if tag in _IMAGE_TAGS:
        picture = _picture(tag, data[start : start + size], None)
        _check_area(picture.width, picture.height, max_pixels)
        # Like Chrome, look at the header of one more chunk and no further.
        if at < end:
            _chunk(data, at, end)
        return _File(picture.width, picture.height, 0, 0, picture, 0, 1)
    if tag != b"VP8X" or size != 10:
        raise ImageDecodeError("WebP file does not start with a picture or VP8X")
    flags = data[start]
    width = _uint24(data, start + 4) + 1
    height = _uint24(data, start + 7) + 1
    _check_area(width, height, max_pixels)
    if flags & _ANIMATION_FLAG:
        return _parse_animation(data, at, end, width, height)

    with_alpha = bool(flags & _ALPHA_FLAG)
    picture = None
    while at < end:
        tag, start, size, at = _chunk(data, at, end)
        if tag not in _STRUCTURE_TAGS:
            continue
        if picture is not None or tag not in (b"ALPH", *_IMAGE_TAGS):
            raise ImageDecodeError(f"unexpected WebP {_name(tag)} chunk")
        picture, at = _read_picture(data, tag, start, size, at, end, with_alpha)
    if picture is None:
        raise ImageDecodeError("truncated WebP: no picture")
    if (picture.width, picture.height) != (width, height):
        raise ImageDecodeError("WebP picture and canvas sizes differ")
    return _File(width, height, 0, 0, picture, 0, 1)


def _name(tag: bytes) -> str:
    return tag.decode("ascii", "replace").strip()


def _read_picture(
    data: bytes,
    tag: bytes,
    start: int,
    size: int,
    at: int,
    end: int,
    with_alpha: bool,
) -> tuple[_Picture, int]:
    """The picture that starts with the given chunk, and where the next one is.

    An ``ALPH`` chunk must be followed by its ``VP8 `` chunk.
    """
    alpha = None
    if tag == b"ALPH":
        alpha = data[start : start + size]
        tag, start, size, at = _chunk(data, at, end)
        if tag != b"VP8 ":
            raise ImageDecodeError("WebP ALPH chunk without a VP8 chunk after it")
    payload = data[start : start + size]
    return _picture(tag, payload, alpha if with_alpha else None), at


def _parse_animation(data: bytes, at: int, end: int, width: int, height: int) -> _File:
    """The chunks up to the first frame; nothing after it is read."""
    loop_count = None
    while True:
        tag, start, size, at = _chunk(data, at, end)
        if tag == b"ANIM":
            if size < 6:
                raise ImageDecodeError("truncated WebP ANIM chunk")
            if loop_count is None:
                loop_count = data[start + 4] | data[start + 5] << 8
        elif tag == b"ANMF":
            if loop_count is None:
                raise ImageDecodeError("WebP animation frame before ANIM")
            return _frame(data, start, start + size, width, height, loop_count)
        elif tag in _STRUCTURE_TAGS:
            raise ImageDecodeError(f"unexpected WebP {_name(tag)} chunk")


def _frame(
    data: bytes,
    start: int,
    end: int,
    canvas_width: int,
    canvas_height: int,
    loop_count: int,
) -> _File:
    """An ``ANMF`` chunk, from ``start`` to ``end``."""
    if end - start < 16:
        raise ImageDecodeError("truncated WebP ANMF chunk")
    left = 2 * _uint24(data, start)
    top = 2 * _uint24(data, start + 3)
    duration = _uint24(data, start + 12)
    tag, begin, size, at = _chunk(data, start + 16, end)
    if tag not in (b"ALPH", *_IMAGE_TAGS):
        raise ImageDecodeError("WebP frame does not start with its picture")
    # In a frame, Chrome applies ALPH whatever VP8X says.
    picture, at = _read_picture(data, tag, begin, size, at, end, True)
    while at < end:
        tag, _, _, at = _chunk(data, at, end)
        if tag in _STRUCTURE_TAGS:
            raise ImageDecodeError(f"unexpected WebP {_name(tag)} chunk")
    if left + picture.width > canvas_width or top + picture.height > canvas_height:
        raise ImageDecodeError("WebP frame does not fit the canvas")
    return _File(canvas_width, canvas_height, left, top, picture, duration, loop_count)


# -- pixels -----------------------------------------------------------------------


def _decode_picture(
    picture: _Picture, max_pixels: int, report: _Counter | None
) -> bytearray:
    """The RGBA pixels of one stored picture."""
    if picture.lossless:
        width, height, rgba = decode_vp8l(picture.data, max_pixels, report)
        blue = rgba[0::4]
        rgba[0::4] = rgba[2::4]
        rgba[2::4] = blue
        return rgba
    alpha = None
    if picture.alpha is not None:
        alpha = _decode_alpha(picture.alpha, picture.width, picture.height, report)
    width, height, y, u, v = decode_vp8(picture.data, max_pixels, report)
    rgba = _to_rgba(width, height, y, u, v, report)
    if alpha is not None:
        rgba[3::4] = alpha
    return rgba


def _twice(values: list[int], width: int) -> list[int]:
    """Every chroma value for two pixels, cut to ``width``."""
    out = [0] * width
    out[0::2] = values
    out[1::2] = values[: width >> 1]
    return out


def _to_rgba(
    width: int,
    height: int,
    y: bytes,
    u: bytes,
    v: bytes,
    report: _Counter | None,
) -> bytearray:
    rgba = bytearray(b"\x00\x00\x00\xff") * (width * height)
    chroma_width = (width + 1) >> 1
    clip = _CLIP.__getitem__
    due = 0
    for row in range(height):
        if not row & 1:
            start = (row >> 1) * chroma_width
            us = u[start : start + chroma_width]
            vs = v[start : start + chroma_width]
            red = _twice(list(map(_RED_V.__getitem__, vs)), width)
            green = _twice(
                list(
                    map(
                        add,
                        map(_GREEN_U.__getitem__, us),
                        map(_GREEN_V.__getitem__, vs),
                    )
                ),
                width,
            )
            blue = _twice(list(map(_BLUE_U.__getitem__, us)), width)
        luma = list(map(_Y.__getitem__, y[row * width : (row + 1) * width]))
        s = 4 * width * row
        e = s + 4 * width
        rgba[s:e:4] = bytes(map(clip, map(add, luma, red)))
        rgba[s + 1 : e : 4] = bytes(map(clip, map(add, luma, green)))
        rgba[s + 2 : e : 4] = bytes(map(clip, map(add, luma, blue)))
        due += width
        if report is not None and due >= _REPORT_PIXELS:
            report(due)
            due = 0
    return rgba


def _decode_alpha(
    chunk: bytes, width: int, height: int, report: _Counter | None
) -> bytearray:
    """The alpha plane of an ``ALPH`` chunk."""
    if len(chunk) <= 1:
        raise ImageDecodeError("truncated WebP ALPH chunk")
    header = chunk[0]
    method = header & 3
    filtering = header >> 2 & 3
    # Pre-processing 1 asks for dithering, which is not done.
    if method > 1 or header >> 4 & 3 > 1 or header >> 6:
        raise ImageDecodeError(f"invalid WebP ALPH header 0x{header:02x}")
    if method:
        plane = decode_alpha_stream(chunk[1:], width, height, report)
    else:
        if len(chunk) - 1 < width * height:
            raise ImageDecodeError("truncated WebP ALPH chunk")
        plane = bytearray(chunk[1 : 1 + width * height])
    if filtering:
        _unfilter(plane, width, height, filtering, report)
    return plane


def _unfilter(
    plane: bytearray,
    width: int,
    height: int,
    filtering: int,
    report: _Counter | None,
) -> None:
    """Undo the horizontal (1), vertical (2) or gradient (3) alpha filter."""
    low = (255).__and__
    plane[:width] = bytes(map(low, accumulate(plane[:width])))
    due = 0
    for s in range(width, width * height, width):
        e = s + width
        if filtering == 2:
            plane[s:e] = _add_bytes(plane[s:e], plane[s - width : s])
        else:
            plane[s] = (plane[s] + plane[s - width]) & 255
            if filtering == 1:
                plane[s:e] = bytes(map(low, accumulate(plane[s:e])))
            else:
                for i in range(s + 1, e):
                    value = plane[i - 1] + plane[i - width] - plane[i - width - 1]
                    if value < 0:
                        value = 0
                    elif value > 255:
                        value = 255
                    plane[i] = (plane[i] + value) & 255
        due += width
        if report is not None and due >= _REPORT_PIXELS:
            report(due)
            due = 0
