"""WebP decoder (RFC 9649): the container, alpha and colour conversion.

The chunks are walked first, so that both pixel limits are checked before any
picture is decoded. ``_vp8`` decodes lossy pictures into Y, U and V planes and
``_vp8l`` lossless ones, which also carry compressed alpha. The frames of an
animation are composited as libwebp's ``anim_decode.c`` does it, which is what
``anim_dump`` shows.

The pixels are those of ``dwebp -nofancy -nodither``: chroma samples are
repeated, not interpolated. Where files are unusual, what is accepted and what
is shown follows Chrome.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from itertools import accumulate
from operator import add
from typing import NamedTuple

from fastenough.utils.progress import _Counter

from . import Image, ImageDecodeError
from ._vp8 import decode_vp8, vp8_header
from ._vp8l import _add_bytes, decode_alpha_stream, decode_vp8l, vp8l_header
from .frames import DecodedImage, ImageFrame

__all__ = ["decode_webp", "webp_timing"]

_DEFAULT_MAX_PIXELS = 50_000_000
_ANIMATION_FLAG = 0x02
_ALPHA_FLAG = 0x10
_IMAGE_TAGS = (b"VP8 ", b"VP8L")
# The chunks whose place matters; all others are skipped.
_STRUCTURE_TAGS = (b"VP8 ", b"VP8L", b"ALPH", b"VP8X", b"ANIM", b"ANMF")
_REPORT_PIXELS = 4096
# Runs of fully transparent and of partly transparent pixels in an alpha row.
_CLEAR = re.compile(rb"\x00+")
_NOT_OPAQUE = re.compile(rb"[^\xff]+")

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


class _Frame(NamedTuple):
    """One picture and how it goes on the canvas."""

    picture: _Picture
    left: int = 0
    top: int = 0
    duration: int = 0
    # Clear the frame's rectangle before the next frame.
    dispose: bool = False
    # Blend with what is there, instead of replacing it.
    blend: bool = False


class _File(NamedTuple):
    canvas_width: int
    canvas_height: int
    frames: list[_Frame]
    loop_count: int
    animated: bool


def decode_webp(
    data: bytes,
    *,
    max_pixels: int = _DEFAULT_MAX_PIXELS,
    max_frames: int | None = None,
    progress: Callable[[int, int | None], object] | None = None,
) -> DecodedImage:
    """Decode a WebP file: lossy or lossless, with or without alpha.

    A still picture is one frame, with duration 0 and loop count 1. The frames
    of an animated file are full canvases, composited as browsers do it: the
    canvas starts transparent (the file's background colour is ignored) and
    fully transparent pixels are all zero. At most ``max_frames`` frames are
    decoded (``None`` means all of them), and nothing after the last of them
    is read.

    Colours are not premultiplied by alpha. ICC profiles and EXIF orientation
    are not applied.

    Raises :class:`ImageDecodeError` for a malformed or truncated file and when
    the canvas times the number of frames is more than ``max_pixels``.

    ``progress(done, total)`` is called now and then while decoding, with a
    count that only goes up and ``None`` as total. An exception it raises
    leaves this function.
    """
    if max_frames is not None and max_frames < 1:
        raise ValueError(f"max_frames must be >= 1 or None, got {max_frames}")
    data = bytes(data)
    parsed = _parse(data, max_pixels, max_frames)
    report = None if progress is None else _Counter(progress)
    width, height = parsed.canvas_width, parsed.canvas_height
    if parsed.animated:
        frames = _composite(parsed, max_pixels, report)
    else:
        rgba = _decode_picture(parsed.frames[0].picture, max_pixels, report)
        frames = (ImageFrame(Image(width, height, bytes(rgba))),)
    return DecodedImage(frames, parsed.loop_count)


def webp_timing(data: bytes, max_pixels: int) -> tuple[list[int], int] | None:
    """The delays of an animated WebP in milliseconds and its play count, from
    the chunks alone: no picture is decoded. ``None`` for a still or broken
    file, or one over ``max_pixels``."""
    if data[12:16] != b"VP8X" or len(data) < 21 or not data[20] & _ANIMATION_FLAG:
        return None
    try:
        parsed = _parse(data, max_pixels, None)
    except ImageDecodeError:
        return None
    if len(parsed.frames) < 2:
        return None
    return [frame.duration for frame in parsed.frames], parsed.loop_count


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


def _parse(data: bytes, max_pixels: int, max_frames: int | None) -> _File:
    """Check the chunks and find the pictures to show."""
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
        return _File(picture.width, picture.height, [_Frame(picture)], 1, False)
    if tag != b"VP8X" or size != 10:
        raise ImageDecodeError("WebP file does not start with a picture or VP8X")
    flags = data[start]
    width = _uint24(data, start + 4) + 1
    height = _uint24(data, start + 7) + 1
    _check_area(width, height, max_pixels)
    if flags & _ANIMATION_FLAG:
        return _parse_animation(data, at, end, width, height, max_pixels, max_frames)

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
    return _File(width, height, [_Frame(picture)], 1, False)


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


def _parse_animation(
    data: bytes,
    at: int,
    end: int,
    width: int,
    height: int,
    max_pixels: int,
    max_frames: int | None,
) -> _File:
    """``ANIM`` and the ``ANMF`` chunks, up to the ``max_frames``-th of them."""
    loop_count = None
    frames: list[_Frame] = []
    while not frames or (at < end and len(frames) != max_frames):
        tag, start, size, at = _chunk(data, at, end)
        if tag == b"ANIM":
            if size < 6:
                raise ImageDecodeError("truncated WebP ANIM chunk")
            if loop_count is None:
                loop_count = data[start + 4] | data[start + 5] << 8
        elif tag == b"ANMF":
            if loop_count is None:
                raise ImageDecodeError("WebP animation frame before ANIM")
            count = len(frames) + 1
            if width * height * count > max_pixels:
                raise ImageDecodeError(
                    f"WebP image of {width}x{height} with {count} or more frames "
                    f"exceeds max_pixels={max_pixels}"
                )
            frames.append(_frame(data, start, start + size, width, height))
        elif tag in _STRUCTURE_TAGS:
            raise ImageDecodeError(f"unexpected WebP {_name(tag)} chunk")
    assert loop_count is not None
    return _File(width, height, frames, loop_count, True)


def _frame(
    data: bytes, start: int, end: int, canvas_width: int, canvas_height: int
) -> _Frame:
    """An ``ANMF`` chunk, from ``start`` to ``end``."""
    if end - start < 16:
        raise ImageDecodeError("truncated WebP ANMF chunk")
    left = 2 * _uint24(data, start)
    top = 2 * _uint24(data, start + 3)
    duration = _uint24(data, start + 12)
    flags = data[start + 15]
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
    return _Frame(picture, left, top, duration, bool(flags & 1), not flags & 2)


# -- animation --------------------------------------------------------------------


def _composite(
    parsed: _File, max_pixels: int, report: _Counter | None
) -> tuple[ImageFrame, ...]:
    """The canvas after each frame, as ``WebPAnimDecoderGetNext`` builds it."""
    width, height = parsed.canvas_width, parsed.canvas_height
    full = (width, height)
    # The canvas after the previous frame and its disposal.
    disposed = bytearray(4 * width * height)
    before: _Frame | None = None
    before_key = False
    result: list[ImageFrame] = []
    for frame in parsed.frames:
        picture = frame.picture
        size = (picture.width, picture.height)
        rgba = _decode_picture(picture, max_pixels, report)
        key = (
            before is None
            or (size == full and (not frame.blend or not _has_alpha(picture)))
            or (
                before.dispose
                and (
                    (before.picture.width, before.picture.height) == full or before_key
                )
            )
        )
        canvas = bytearray(4 * width * height) if key else bytearray(disposed)
        row = 4 * picture.width
        for y in range(picture.height):
            at = 4 * ((frame.top + y) * width + frame.left)
            canvas[at : at + row] = rgba[y * row : (y + 1) * row]
        if frame.blend and not key:
            assert before is not None
            _blend(canvas, disposed, width, frame, before if before.dispose else None)
        shown = bytearray(canvas)
        _clear_transparent(shown)
        result.append(
            ImageFrame(Image(width, height, bytes(shown)), duration_ms=frame.duration)
        )
        disposed = canvas
        if frame.dispose:
            blank = bytes(row)
            for y in range(picture.height):
                at = 4 * ((frame.top + y) * width + frame.left)
                disposed[at : at + row] = blank
        before = frame
        before_key = key
        if report is not None:
            report(width * height)
    return tuple(result)


def _has_alpha(picture: _Picture) -> bool:
    if picture.lossless:
        return vp8l_header(picture.data)[2]
    return picture.alpha is not None


def _blend(
    canvas: bytearray,
    under: bytearray,
    width: int,
    frame: _Frame,
    cleared: _Frame | None,
) -> None:
    """Blend the pixels of ``frame``, just written to ``canvas``, over ``under``.

    The rectangle of ``cleared``, the previous frame when it was disposed of,
    is left as the frame wrote it.
    """
    for y in range(frame.top, frame.top + frame.picture.height):
        left, right = frame.left, frame.left + frame.picture.width
        spans = [(left, right)]
        if cleared is not None:
            c_left = cleared.left
            c_right = c_left + cleared.picture.width
            if (
                cleared.top <= y < cleared.top + cleared.picture.height
                and left < c_right
                and c_left < right
            ):
                spans = [(left, c_left), (c_right, right)]
        for start, stop in spans:
            if start < stop:
                _blend_span(
                    canvas, under, 4 * (y * width + start), 4 * (y * width + stop)
                )


def _blend_span(canvas: bytearray, under: bytearray, start: int, stop: int) -> None:
    """libwebp's ``BlendPixelRowNonPremult``, with its rounding."""
    alpha = canvas[start + 3 : stop : 4]
    for match in _NOT_OPAQUE.finditer(alpha):
        first, last = match.span()
        if not any(match[0]):
            s, e = start + 4 * first, start + 4 * last
            canvas[s:e] = under[s:e]
            continue
        for i in range(start + 4 * first, start + 4 * last, 4):
            a = canvas[i + 3]
            if not a:
                canvas[i : i + 4] = under[i : i + 4]
                continue
            below = (under[i + 3] * (256 - a)) >> 8
            total = a + below
            scale = (1 << 24) // total
            canvas[i] = (canvas[i] * a + under[i] * below) * scale >> 24
            canvas[i + 1] = (canvas[i + 1] * a + under[i + 1] * below) * scale >> 24
            canvas[i + 2] = (canvas[i + 2] * a + under[i + 2] * below) * scale >> 24
            canvas[i + 3] = total


def _clear_transparent(rgba: bytearray) -> None:
    """Set fully transparent pixels to zero, as ``anim_dump`` writes them."""
    for match in _CLEAR.finditer(rgba[3::4]):
        s, e = match.span()
        rgba[4 * s : 4 * e] = bytes(4 * (e - s))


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
