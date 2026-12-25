"""GIF87a and GIF89a decoder with every frame composited, as browsers do it.

The block structure is walked first, without decompressing anything, so that
the pixel limits are checked before an image is allocated. Each frame is then
LZW-decoded into colour indices, turned into RGBA with ``bytes.translate`` and
drawn onto the canvas.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

from fastenough.utils.progress import _Counter, _stride

from . import Image, ImageDecodeError
from .frames import DecodedImage, ImageFrame

__all__ = ["decode_gif"]

_MAX_CODES = 4096
# Bytes moved into the LZW bit buffer at a time.
_REFILL = 32
_LOOP_APPLICATIONS = (b"NETSCAPE2.0", b"ANIMEXTS1.0")
# The one-byte strings an LZW table starts with.
_ROOTS = [bytes((value,)) for value in range(256)]


class _Control(NamedTuple):
    """A graphic control extension."""

    disposal: int
    delay: int
    transparent: int | None


_NO_CONTROL = _Control(0, 0, None)


class _Frame(NamedTuple):
    """One image of the file, its pixel data not yet decompressed."""

    left: int
    top: int
    width: int
    height: int
    interlaced: bool
    palette: bytes
    min_code_size: int
    data_start: int
    control: _Control


class _Palette(NamedTuple):
    """``bytes.translate`` tables from colour indices.

    Transparent indices give 0 in every channel, so that a transparent pixel
    is four zero bytes, and 0xFF in ``keep``.
    """

    red: bytes
    green: bytes
    blue: bytes
    alpha: bytes
    keep: bytes


def decode_gif(
    data: bytes,
    *,
    max_pixels: int = 50_000_000,
    max_frames: int | None = None,
    progress: Callable[[int, int | None], object] | None = None,
) -> DecodedImage:
    """Decode a GIF into its composited frames, each the size of the canvas.

    ``duration_ms`` is the file's delay as it is. Browsers play very short
    delays as 100 ms, but that is a rule for the player, not the decoder.
    ``loop_count`` is how many times to play, 0 for ever.

    At most ``max_frames`` frames are decoded (``None`` means all of them) and
    nothing after the last of them is read: damage there goes unnoticed, and a
    loop extension there leaves ``loop_count`` at 1.

    Raises :class:`ImageDecodeError` for a malformed file, when the canvas area
    times the number of frames is above ``max_pixels``, or when the areas of
    the frames themselves add up to more than that.

    ``progress(done, total)`` is called now and then while the frames are
    decompressed, with a count that only goes up and ``None`` as total. An
    exception it raises leaves this function.
    """
    if max_frames is not None and max_frames < 1:
        raise ValueError(f"max_frames must be >= 1 or None, got {max_frames}")
    width, height, frames, loop_count = _parse(data, max_pixels, max_frames)
    report = None if progress is None else _Counter(progress)
    return DecodedImage(_composite(data, width, height, frames, report), loop_count)


def gif_timing(data: bytes, max_pixels: int) -> tuple[list[int], int] | None:
    """The delays of an animated GIF in milliseconds and its play count, from
    the blocks alone: nothing is decompressed. ``None`` for a still or broken
    file, or one over ``max_pixels``."""
    try:
        _, _, frames, loop_count = _parse(data, max_pixels, None)
    except ImageDecodeError:
        return None
    if len(frames) < 2:
        return None
    return [frame.control.delay * 10 for frame in frames], loop_count


def _parse(
    data: bytes, max_pixels: int, max_frames: int | None
) -> tuple[int, int, list[_Frame], int]:
    """Walk the blocks: the canvas size, the frames to decode and the loop count."""
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ImageDecodeError("not a GIF: bad signature")
    end = len(data)
    if end < 13:
        raise ImageDecodeError("truncated GIF: no logical screen descriptor")
    width = data[6] | data[7] << 8
    height = data[8] | data[9] << 8
    pos = 13
    global_palette = b""
    if data[10] & 0x80:
        global_palette, pos = _color_table(data, pos, data[10])

    frames: list[_Frame] = []
    control = _NO_CONTROL
    loop_count = 1
    frame_area = 0
    while pos < end:
        block = data[pos]
        pos += 1
        if block == 0x3B:
            break
        if block == 0x00:
            continue
        if block == 0x21:
            if pos >= end:
                raise ImageDecodeError("truncated GIF extension")
            label = data[pos]
            pos += 1
            if label == 0xF9:
                control = _graphic_control(data, pos)
                pos += 6
                continue
            if label == 0x01:
                control = _NO_CONTROL
            elif label == 0xFF:
                loops = _loop_count(data, pos)
                if loops is not None:
                    loop_count = loops
            pos = _skip_sub_blocks(data, pos)
            continue
        if block != 0x2C:
            raise ImageDecodeError(f"unknown GIF block 0x{block:02x}")

        if pos + 9 > end:
            raise ImageDecodeError("truncated GIF image descriptor")
        left = data[pos] | data[pos + 1] << 8
        top = data[pos + 2] | data[pos + 3] << 8
        frame_width = data[pos + 4] | data[pos + 5] << 8
        frame_height = data[pos + 6] | data[pos + 7] << 8
        flags = data[pos + 8]
        pos += 9
        if not frame_width or not frame_height:
            raise ImageDecodeError(f"empty GIF frame: {frame_width}x{frame_height}")
        palette = global_palette
        if flags & 0x80:
            palette, pos = _color_table(data, pos, flags)
        if not palette:
            raise ImageDecodeError("GIF frame without a colour table")
        if pos >= end:
            raise ImageDecodeError("truncated GIF image data")
        min_code_size = data[pos]
        if not 1 <= min_code_size <= 8:
            raise ImageDecodeError(f"invalid GIF LZW code size {min_code_size}")

        if not frames and (
            not width
            or not height
            or left + frame_width > width
            or top + frame_height > height
        ):
            width = max(width, left + frame_width)
            height = max(height, top + frame_height)
        frame_area += frame_width * frame_height
        count = len(frames) + 1
        if width * height * count > max_pixels:
            raise ImageDecodeError(
                f"GIF of {width}x{height} with {count} or more frames "
                f"exceeds max_pixels={max_pixels}"
            )
        if frame_area > max_pixels:
            raise ImageDecodeError(f"GIF frames exceed max_pixels={max_pixels}")

        frames.append(
            _Frame(
                left,
                top,
                frame_width,
                frame_height,
                bool(flags & 0x40),
                palette,
                min_code_size,
                pos + 1,
                control,
            )
        )
        control = _NO_CONTROL
        pos = _skip_sub_blocks(data, pos + 1)
        if len(frames) == max_frames:
            break

    if not frames:
        raise ImageDecodeError("GIF holds no image")
    return width, height, frames, loop_count


def _color_table(data: bytes, pos: int, flags: int) -> tuple[bytes, int]:
    end = pos + (6 << (flags & 7))
    if end > len(data):
        raise ImageDecodeError("truncated GIF colour table")
    return data[pos:end], end


def _skip_sub_blocks(data: bytes, pos: int) -> int:
    """The position after the sub-blocks at ``pos`` and their terminator."""
    end = len(data)
    while pos < end:
        size = data[pos]
        pos += size + 1
        if not size:
            return pos
    raise ImageDecodeError("truncated GIF data block")


def _graphic_control(data: bytes, pos: int) -> _Control:
    """The six bytes after the label: size 4, the fields and a terminator."""
    block = data[pos : pos + 6]
    if len(block) < 6 or block[0] != 4 or block[5] != 0:
        raise ImageDecodeError("malformed GIF graphic control extension")
    flags = block[1]
    return _Control(
        flags >> 2 & 7,
        block[2] | block[3] << 8,
        block[4] if flags & 1 else None,
    )


def _loop_count(data: bytes, pos: int) -> int | None:
    """The play count of a looping application extension, if this is one."""
    if data[pos : pos + 1] != b"\x0b" or data[pos + 1 : pos + 12] not in (
        _LOOP_APPLICATIONS
    ):
        return None
    pos += 12
    result = None
    end = len(data)
    # A truncated block is reported by the caller, which skips the same blocks.
    while pos < end and (size := data[pos]):
        if size >= 3 and pos + 3 < end and data[pos + 1] == 1:
            repeats = data[pos + 2] | data[pos + 3] << 8
            result = repeats + 1 if repeats else 0
        pos += size + 1
    return result


def _composite(
    data: bytes,
    width: int,
    height: int,
    frames: list[_Frame],
    report: _Counter | None,
) -> tuple[ImageFrame, ...]:
    canvas = bytearray(width * height * 4)
    stride = width * 4
    blank = True
    # The last frame's tables, which an animation usually uses again.
    key: tuple[bytes, int | None] | None = None
    palette = _palette(b"", None)
    result = []
    for frame in frames:
        control = frame.control
        indices = _decompress(data, frame, report)
        if frame.interlaced:
            indices = _deinterlace(indices, frame.width, frame.height)

        # The part of the frame that lies on the canvas.
        columns = max(0, min(frame.width, width - frame.left))
        rows = max(0, min(frame.height, height - frame.top))
        if not columns:
            rows = 0
        row_bytes = columns * 4
        offsets = range(
            frame.top * stride + frame.left * 4,
            (frame.top + rows) * stride + frame.left * 4,
            stride,
        )
        if rows and row_bytes == stride:
            # Whole rows lie next to each other, so one slice covers them all.
            row_bytes = rows * stride
            offsets = range(frame.top * stride, frame.top * stride + 1)

        saved = None
        if control.disposal in (3, 4):
            saved = [canvas[offset : offset + row_bytes] for offset in offsets]

        if rows:
            if columns != frame.width or rows != frame.height:
                indices = b"".join(
                    [
                        indices[start : start + columns]
                        for start in range(0, rows * frame.width, frame.width)
                    ]
                )
            if key != (frame.palette, control.transparent):
                key = (frame.palette, control.transparent)
                palette = _palette(*key)
            pixels = _rgba(indices, palette)
            keep = indices.translate(palette.keep)
            if not blank and 0xFF in keep:
                old = b"".join(
                    [canvas[offset : offset + row_bytes] for offset in offsets]
                )
                pixels = _merge(old, pixels, keep)
            view = memoryview(pixels)
            for start, offset in zip(
                range(0, len(view), row_bytes), offsets, strict=True
            ):
                canvas[offset : offset + row_bytes] = view[start : start + row_bytes]
            blank = False

        image = Image(width, height, bytes(canvas))
        result.append(ImageFrame(image, control.delay * 10))

        if control.disposal == 2:
            empty = bytes(row_bytes)
            for offset in offsets:
                canvas[offset : offset + row_bytes] = empty
        elif saved is not None:
            for offset, row in zip(offsets, saved, strict=True):
                canvas[offset : offset + row_bytes] = row
    return tuple(result)


def _palette(table: bytes, transparent: int | None) -> _Palette:
    count = len(table) // 3
    # Indices past the end of the table are transparent.
    alpha = bytearray(b"\xff" * count + bytes(256 - count))
    channels = [bytearray(table[c::3] + bytes(256 - count)) for c in range(3)]
    if transparent is not None:
        for channel in (alpha, *channels):
            channel[transparent] = 0
    red, green, blue = (bytes(channel) for channel in channels)
    keep = bytes(0 if value else 0xFF for value in alpha)
    return _Palette(red, green, blue, bytes(alpha), keep)


def _rgba(indices: bytes, palette: _Palette) -> bytearray:
    pixels = bytearray(len(indices) * 4)
    pixels[0::4] = indices.translate(palette.red)
    pixels[1::4] = indices.translate(palette.green)
    pixels[2::4] = indices.translate(palette.blue)
    pixels[3::4] = indices.translate(palette.alpha)
    return pixels


def _merge(old: bytes, new: bytearray, keep: bytes) -> bytes:
    """``old`` where ``keep`` is 0xFF and ``new``, which is zero there, elsewhere."""
    mask = bytearray(len(new))
    mask[0::4] = mask[1::4] = mask[2::4] = mask[3::4] = keep
    merged = int.from_bytes(old, "little") & int.from_bytes(mask, "little")
    merged |= int.from_bytes(new, "little")
    return merged.to_bytes(len(new), "little")


def _deinterlace(indices: bytes, width: int, height: int) -> bytes:
    result = bytearray(width * height)
    start = 0
    for first, step in ((0, 8), (4, 8), (2, 4), (1, 2)):
        for row in range(first, height, step):
            result[row * width : (row + 1) * width] = indices[start : start + width]
            start += width
    return bytes(result)


def _decompress(data: bytes, frame: _Frame, report: _Counter | None) -> bytes:
    """The frame's colour indices, row by row as they are stored."""
    pos = frame.data_start
    blocks = []
    while length := data[pos]:
        blocks.append(data[pos + 1 : pos + 1 + length])
        pos += length + 1
    stream = b"".join(blocks)

    clear = 1 << frame.min_code_size
    stop = clear + 1
    # The clear and end codes are the two empty strings.
    table = [*_ROOTS[:clear], b"", b""]
    first_free = size = clear + 2
    first_width = width = frame.min_code_size + 1
    limit = 1 << width
    total = frame.width * frame.height
    out = bytearray()
    previous = b""
    bits = available = position = 0
    end = len(stream)
    # Refills of the bit buffer before the next report.
    every = refills = _stride(64)
    while True:
        if available < width:
            if report is not None:
                refills -= 1
                if not refills:
                    refills = every
                    report()
            chunk = stream[position : position + _REFILL]
            position += _REFILL
            bits |= int.from_bytes(chunk, "little") << available
            available += len(chunk) * 8
            if available < width:
                if position >= end:
                    break
                continue
        code = bits & (limit - 1)
        bits >>= width
        available -= width
        if code < size:
            entry = table[code]
            if not entry:
                if code == stop:
                    break
                del table[first_free:]
                size = first_free
                width = first_width
                limit = 1 << width
                previous = b""
                continue
            if previous and size < _MAX_CODES:
                table.append(previous + entry[:1])
                size += 1
        elif code == size and previous:
            entry = previous + previous[:1]
            table.append(entry)
            size += 1
        else:
            raise ImageDecodeError(f"corrupt GIF data: invalid LZW code {code}")
        # The first code after a clear adds no entry, but with a code size of 1
        # the table already needs the next width.
        if size >= limit and width < 12:
            width += 1
            limit <<= 1
        previous = entry
        out += entry
        if len(out) >= total:
            del out[total:]
            return bytes(out)
    raise ImageDecodeError(f"truncated GIF frame: {len(out)} of {total} pixels")
