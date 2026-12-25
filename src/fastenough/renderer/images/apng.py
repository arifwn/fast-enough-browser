"""APNG: the animation chunks of a PNG file, composited.

What a broken animation does follows Chrome 158. A bad ``fcTL`` (CRC,
sequence number, size, place or operation) or a misplaced ``fdAT`` ends the
animation before that frame. A frame whose data does not decode is blank, and
so are the frames after it. Without a usable first frame the file is the still ``IDAT``
image. An ``IDAT`` image that no ``fcTL`` precedes is not part of the
animation and is not shown.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass, field

from fastenough.utils.progress import _Counter

from . import Image, ImageDecodeError
from .frames import DecodedImage, ImageFrame
from .png import _PNG_SIGNATURE, _passes, _pixels, _Png, _read

__all__ = ["apng_timing", "decode_apng"]

_MAX_UINT = 0x7FFFFFFF
_DISPOSE_BACKGROUND = 1
_DISPOSE_PREVIOUS = 2
_BLEND_OVER = 1


@dataclass(slots=True)
class _Frame:
    width: int
    height: int
    left: int
    top: int
    duration: int
    dispose: int
    blend: int
    # Whether its data is the ``IDAT`` stream; else ``data`` holds it.
    default: bool = False
    data: list[bytes] = field(default_factory=list)
    broken: bool = False

    @property
    def usable(self) -> bool:
        return self.default or self.broken or bool(self.data)


def decode_apng(
    data: bytes,
    *,
    max_pixels: int = 50_000_000,
    max_frames: int | None = None,
    progress: Callable[[int, int | None], object] | None = None,
) -> DecodedImage:
    """Decode a PNG file, with every frame of its animation if it has one.

    The frames are full canvases. A file without an animation is one frame.
    At most ``max_frames`` frames are decoded (``None`` means all of them).

    Raises :class:`ImageDecodeError` as :func:`~.png.decode_png` does, and when
    the canvas times the number of frames is more than ``max_pixels``.

    ``progress(done, total)`` is called now and then while decoding, with a
    count that only goes up and ``None`` as total. An exception it raises
    leaves this function.
    """
    if max_frames is not None and max_frames < 1:
        raise ValueError(f"max_frames must be >= 1 or None, got {max_frames}")
    png = _read(data, max_pixels)
    frames, loop_count = _animation(png)
    report = None
    if progress is not None:
        # Rows, twice each, as ``decode_png`` counts them. An animation has
        # no total: a broken frame may stop short of it.
        total = None if frames else _rows(png)
        report = _Counter(progress, total)
    wanted = frames[:max_frames]
    if png.width * png.height * len(wanted) > max_pixels:
        raise ImageDecodeError(
            f"APNG of {png.width}x{png.height} with {len(wanted)} frames "
            f"exceeds max_pixels={max_pixels}"
        )
    composited = _composite(png, wanted, report) if wanted else ()
    if composited:
        return DecodedImage(composited, loop_count)
    still = _pixels(png, png.width, png.height, png.idat, report)
    return DecodedImage((ImageFrame(Image(png.width, png.height, bytes(still))),))


def _rows(png: _Png) -> int:
    """What decoding the ``IDAT`` image reports in all."""
    passes = _passes(png.width, png.height, png.interlace)
    return 2 * sum(rows for *_, rows in passes)


def apng_timing(data: bytes, max_pixels: int) -> tuple[list[int], int] | None:
    """The delays of an animated PNG in milliseconds and its play count, from
    the chunks alone: nothing is decompressed. ``None`` for a still or broken
    file, or one over ``max_pixels``."""
    if data[:8] != _PNG_SIGNATURE or not _has_actl(data):
        return None
    try:
        png = _read(data, max_pixels)
    except ImageDecodeError:
        return None
    frames, loop_count = _animation(png)
    if len(frames) < 2 or png.width * png.height * len(frames) > max_pixels:
        return None
    return [frame.duration for frame in frames], loop_count


def _has_actl(data: bytes) -> bool:
    """Whether an ``acTL`` chunk comes before the image data."""
    at = 8
    while at + 8 <= len(data):
        tag = data[at + 4 : at + 8]
        if tag in (b"acTL", b"IDAT"):
            return tag == b"acTL"
        at += 12 + int.from_bytes(data[at : at + 4], "big")
    return False


def _animation(png: _Png) -> tuple[list[_Frame], int]:
    """The frames the chunks describe and the play count (0: forever)."""
    count = plays = 0
    for tag, body, good in png.animation:
        if tag == b"IDAT":
            break
        if tag == b"acTL":
            if good and len(body) == 8:
                count, plays = struct.unpack(">II", body)
            break
    if not 0 < count <= _MAX_UINT or plays > _MAX_UINT:
        return [], 1

    frames: list[_Frame] = []
    frame: _Frame | None = None
    sequence = 0
    seen_idat = False
    for tag, body, good in png.animation:
        if tag == b"IDAT":
            seen_idat = True
            if frame is not None:
                frame.default = True
        elif tag == b"fcTL":
            if frame is not None and frame.usable:
                frames.append(frame)
                if len(frames) == count:
                    return frames, plays
            previous, frame = frame, None
            if not good or len(body) != 26:
                break
            number, width, height, left, top, num, den, dispose, blend = struct.unpack(
                ">IIIIIHHBB", body
            )
            if (
                number != sequence
                or not width
                or not height
                or left + width > png.width
                or top + height > png.height
                or dispose > _DISPOSE_PREVIOUS
                or blend > _BLEND_OVER
                # The frame of the ``IDAT`` image fills the canvas, and is one.
                or (
                    not seen_idat
                    and (
                        previous is not None
                        or (width, height) != (png.width, png.height)
                    )
                )
            ):
                break
            sequence += 1
            # Chrome counts in whole milliseconds.
            duration = num * 1000 // (den or 100)
            frame = _Frame(width, height, left, top, duration, dispose, blend)
        elif tag == b"fdAT":
            if frame is None or frame.default or not seen_idat:
                break
            if len(body) < 4 or int.from_bytes(body[:4], "big") != sequence:
                frame.broken = True
                break
            sequence += 1
            frame.data.append(body[4:])
    if frame is not None and frame.usable:
        frames.append(frame)
    return frames, plays


def _composite(
    png: _Png, frames: list[_Frame], report: _Counter | None
) -> tuple[ImageFrame, ...]:
    """The canvas after each frame; empty if the first one does not decode."""
    stride = 4 * png.width
    canvas = bytearray(stride * png.height)
    result: list[ImageFrame] = []
    for number, frame in enumerate(frames):
        rgba = None
        if not frame.broken:
            chunks = png.idat if frame.default else frame.data
            try:
                rgba = _pixels(
                    png,
                    frame.width,
                    frame.height,
                    chunks,
                    report,
                    strict=frame.default,
                )
            except ImageDecodeError:
                if frame.default:
                    raise
        if rgba is None:
            if not result:
                return ()
            blank = Image(png.width, png.height, bytes(stride * png.height))
            result += [ImageFrame(blank, later.duration) for later in frames[number:]]
            break
        row = 4 * frame.width
        starts = [
            (frame.top + y) * stride + 4 * frame.left for y in range(frame.height)
        ]
        dispose = frame.dispose
        # Before the first frame there is nothing to go back to.
        if dispose == _DISPOSE_PREVIOUS and number == 0:
            dispose = _DISPOSE_BACKGROUND
        saved = None
        if dispose == _DISPOSE_PREVIOUS:
            saved = [canvas[at : at + row] for at in starts]
        for y, at in enumerate(starts):
            source = rgba[y * row : (y + 1) * row]
            if frame.blend == _BLEND_OVER:
                _blend_over(canvas, at, source)
            else:
                canvas[at : at + row] = source
        image = Image(png.width, png.height, bytes(canvas))
        result.append(ImageFrame(image, frame.duration))
        if saved is not None:
            for at, old in zip(starts, saved, strict=True):
                canvas[at : at + row] = old
        elif dispose == _DISPOSE_BACKGROUND:
            blank = bytes(row)
            for at in starts:
                canvas[at : at + row] = blank
        if report is not None:
            report(frame.height)
    return tuple(result)


def _blend_over(canvas: bytearray, at: int, source: bytearray) -> None:
    """Blend the row ``source`` over the pixels of ``canvas`` from ``at``.

    The colours are those Chrome shows, to the step: straight alpha, rounded.
    """
    alpha = source[3::4]
    if alpha.count(255) == len(alpha):
        canvas[at : at + len(source)] = source
        return
    for x, a in enumerate(alpha):
        if not a:
            continue
        i, j = 4 * x, at + 4 * x
        if a == 255:
            canvas[j : j + 4] = source[i : i + 4]
            continue
        over = a * 255
        under = (255 - a) * canvas[j + 3]
        total = over + under
        half = total >> 1
        canvas[j] = (source[i] * over + canvas[j] * under + half) // total
        canvas[j + 1] = (source[i + 1] * over + canvas[j + 1] * under + half) // total
        canvas[j + 2] = (source[i + 2] * over + canvas[j + 2] * under + half) // total
        canvas[j + 3] = (total + 127) // 255
