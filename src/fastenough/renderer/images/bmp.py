"""Microsoft Windows bitmap (BMP) decoder.

Only the forms a browser needs are read: the OS/2 v1 header
(``BITMAPCOREHEADER``) and the Windows info headers, bit depths 1, 4, 8, 16, 24
and 32, ``BI_RGB`` and ``BI_BITFIELDS`` masks, and the RLE8 and RLE4 forms. The
header is read and its sizes checked against ``max_pixels`` before any pixel
buffer is allocated, so a hostile file cannot make the decoder reserve memory
from its own size fields.

Colour channels wider or narrower than eight bits are scaled to eight with
rounding, the way ImageMagick and Chrome do it, so that 5-5-5 and 5-6-5 files
come out with the same shades.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

from fastenough.utils.progress import _Counter

from . import Image, ImageDecodeError
from .frames import DecodedImage, ImageFrame

__all__ = ["decode_bmp"]

_CORE_HEADER = 12
_INFO_HEADER = 40
_BITFIELDS_FROM = 52
_ALPHA_FROM = 56

_BI_RGB = 0
_BI_RLE8 = 1
_BI_RLE4 = 2
_BI_BITFIELDS = 3

_PALETTE_DEPTHS = (1, 4, 8)
_DEPTHS = (1, 4, 8, 16, 24, 32)


class _Channel(NamedTuple):
    """One colour channel: the shift, the maximum and half of it."""

    shift: int
    max: int
    half: int


#: The masks 16-bit BI_RGB stands for: X1R5G5B5.
_RGB555 = (
    _Channel(10, 31, 15),
    _Channel(5, 31, 15),
    _Channel(0, 31, 15),
)
_NO_ALPHA = _Channel(0, 0, 0)


class _Header(NamedTuple):
    """What the file and DIB headers say, before any pixel is read."""

    width: int
    height: int
    top_down: bool
    bit_count: int
    compression: int
    data_start: int
    palette_start: int
    palette_count: int
    palette_entry: int
    #: The red, green and blue channels, or ``None`` for BI_RGB.
    masks: tuple[_Channel, _Channel, _Channel] | None
    #: The alpha channel, or :data:`_NO_ALPHA` when the file has none.
    alpha: _Channel


def decode_bmp(
    data: bytes,
    *,
    max_pixels: int = 50_000_000,
    progress: Callable[[int, int | None], object] | None = None,
) -> DecodedImage:
    """Decode a BMP into its one frame, as straight-alpha RGBA.

    Palette, 16-, 24- and 32-bit images and the RLE8 and RLE4 forms are read.
    A 32-bit image without an alpha mask is opaque unless any fourth byte is
    set, in which case the fourth bytes are the alpha, as browsers show it.

    Raises :class:`ImageDecodeError` for a malformed file, a palette index past
    the palette, an unknown compression, or an image of more than ``max_pixels``
    pixels, which is refused before anything is allocated.

    ``progress(done, total)`` is called once per row, with the height as total.
    An exception it raises leaves this function.
    """
    header = _parse_header(data, max_pixels)
    report = None if progress is None else _Counter(progress, abs(header.height))
    rgba = _decode(data, header, report)
    image = Image(header.width, abs(header.height), rgba)
    return DecodedImage((ImageFrame(image),))


def _parse_header(data: bytes, max_pixels: int) -> _Header:
    """Read the headers and check everything that needs no pixel buffer."""
    end = len(data)
    if end < 14 or data[:2] != b"BM":
        raise ImageDecodeError("not a BMP: bad signature")
    data_start = int.from_bytes(data[10:14], "little")
    if end < 18:
        raise ImageDecodeError("truncated BMP: no DIB header")
    dib = int.from_bytes(data[14:18], "little")
    if dib == _CORE_HEADER:
        if end < 14 + _CORE_HEADER:
            raise ImageDecodeError("truncated BMP: no core header")
        width = int.from_bytes(data[18:20], "little")
        height = int.from_bytes(data[20:22], "little")
        bit_count = int.from_bytes(data[24:26], "little")
        compression = _BI_RGB
        colors_used = 0
        palette_entry = 3
        palette_start = 14 + _CORE_HEADER
        masks = None
        alpha = _NO_ALPHA
    elif dib >= _INFO_HEADER:
        if end < 14 + _INFO_HEADER:
            raise ImageDecodeError("truncated BMP: no info header")
        width = int.from_bytes(data[18:22], "little", signed=True)
        height = int.from_bytes(data[22:26], "little", signed=True)
        bit_count = int.from_bytes(data[28:30], "little")
        compression = int.from_bytes(data[30:34], "little")
        colors_used = int.from_bytes(data[46:50], "little")
        palette_entry = 4
        palette_start = 14 + dib
        masks = None
        alpha = _NO_ALPHA
    else:
        raise ImageDecodeError(f"unsupported BMP DIB header size {dib}")

    if width <= 0:
        raise ImageDecodeError(f"BMP width must be positive, got {width}")
    if height == 0:
        raise ImageDecodeError("BMP height must not be zero")
    if bit_count not in _DEPTHS:
        raise ImageDecodeError(f"unsupported BMP bit depth {bit_count}")
    if compression not in (_BI_RGB, _BI_RLE8, _BI_RLE4, _BI_BITFIELDS):
        raise ImageDecodeError(f"unknown BMP compression {compression}")

    if compression == _BI_BITFIELDS:
        if bit_count not in (16, 32):
            raise ImageDecodeError(f"BMP bitfields need 16 or 32 bits, got {bit_count}")
        if dib >= _BITFIELDS_FROM:
            if end < 14 + _ALPHA_FROM:
                raise ImageDecodeError("truncated BMP: no bitfield masks")
            red = int.from_bytes(data[54:58], "little")
            green = int.from_bytes(data[58:62], "little")
            blue = int.from_bytes(data[62:66], "little")
            alpha_mask = (
                int.from_bytes(data[66:70], "little") if dib >= _ALPHA_FROM else 0
            )
        else:
            if end < 14 + _INFO_HEADER + 12:
                raise ImageDecodeError("truncated BMP: no bitfield masks")
            red = int.from_bytes(data[54:58], "little")
            green = int.from_bytes(data[58:62], "little")
            blue = int.from_bytes(data[62:66], "little")
            alpha_mask = 0
            palette_start = 14 + _INFO_HEADER + 12
        masks = (_channel(red), _channel(green), _channel(blue))
        alpha = _channel(alpha_mask) if alpha_mask else _NO_ALPHA
    elif bit_count == 16:
        masks = _RGB555
    else:
        masks = None

    if bit_count in _PALETTE_DEPTHS:
        full = 1 << bit_count
        palette_count = min(colors_used, full) if colors_used else full
    else:
        palette_count = 0
    if compression == _BI_RLE8 and bit_count != 8:
        raise ImageDecodeError(f"BMP RLE8 needs 8 bits, got {bit_count}")
    if compression == _BI_RLE4 and bit_count != 4:
        raise ImageDecodeError(f"BMP RLE4 needs 4 bits, got {bit_count}")
    if compression in (_BI_RLE8, _BI_RLE4) and bit_count not in _PALETTE_DEPTHS:
        raise ImageDecodeError(f"BMP RLE needs 4 or 8 bits, got {bit_count}")

    pixels = width * abs(height)
    if pixels > max_pixels:
        raise ImageDecodeError(
            f"BMP of {width}x{abs(height)} is {pixels} pixels, max_pixels={max_pixels}"
        )
    if not 14 <= data_start <= end:
        raise ImageDecodeError(f"invalid BMP pixel data offset {data_start}")

    return _Header(
        width,
        height,
        height < 0,
        bit_count,
        compression,
        data_start,
        palette_start,
        palette_count,
        palette_entry,
        masks,
        alpha,
    )


def _channel(mask: int) -> _Channel:
    """The shift and scale of a channel mask, which must be contiguous bits."""
    if mask == 0:
        return _Channel(0, 0, 0)
    shift = (mask & -mask).bit_length() - 1
    bits = mask.bit_count()
    if mask >> shift != (1 << bits) - 1:
        raise ImageDecodeError(f"BMP channel mask {mask:#x} is not contiguous")
    top = (1 << bits) - 1
    return _Channel(shift, top, top >> 1)


def _decode(data: bytes, header: _Header, report: _Counter | None) -> bytes:
    """Turn the pixel data into top-down straight-alpha RGBA bytes."""
    width = header.width
    height = abs(header.height)
    table = _palette_table(data, header)
    if header.compression in (_BI_RLE8, _BI_RLE4):
        canvas = _decode_rle(data, header, table, report)
        return bytes(canvas)

    row_bytes = ((width * header.bit_count + 31) // 32) * 4
    need = header.data_start + row_bytes * height
    if need > len(data):
        raise ImageDecodeError(
            f"truncated BMP pixel data: need {need} bytes, have {len(data)}"
        )
    canvas = bytearray(width * height * 4)
    stride = width * 4
    bit_count = header.bit_count
    for row in range(height):
        start = header.data_start + row * row_bytes
        line = data[start : start + row_bytes]
        target = (row if header.top_down else height - 1 - row) * stride
        if bit_count in _PALETTE_DEPTHS:
            _draw_indexed(canvas, target, line, width, bit_count, table)
        elif bit_count == 24:
            _draw_rgb24(canvas, target, line, width)
        elif bit_count == 32 and header.masks is None:
            _draw_rgb32(canvas, target, line, width)
        else:
            _draw_masked(canvas, target, line, width, bit_count, header)
        if report is not None:
            report()
    if bit_count == 32 and header.alpha.max == 0:
        _fix_alpha(canvas)
    return bytes(canvas)


def _palette_table(data: bytes, header: _Header) -> bytes:
    """The palette as RGBA bytes, or empty when the depth needs none."""
    if header.bit_count not in _PALETTE_DEPTHS:
        return b""
    count = header.palette_count
    end = header.palette_start + count * header.palette_entry
    if end > len(data):
        raise ImageDecodeError(
            f"truncated BMP palette: need {end} bytes, have {len(data)}"
        )
    table = bytearray(count * 4)
    entry = header.palette_entry
    for index in range(count):
        source = header.palette_start + index * entry
        target = index * 4
        table[target] = data[source + 2]
        table[target + 1] = data[source + 1]
        table[target + 2] = data[source]
        table[target + 3] = 255
    return bytes(table)


def _draw_indexed(
    canvas: bytearray, target: int, line: bytes, width: int, bits: int, table: bytes
) -> None:
    """Draw one row of 1-, 4- or 8-bit palette indices."""
    if bits == 8:
        for x in range(width):
            index = line[x]
            if index * 4 >= len(table):
                raise ImageDecodeError(f"BMP palette index {index} is past the palette")
            source = index * 4
            offset = target + x * 4
            canvas[offset] = table[source]
            canvas[offset + 1] = table[source + 1]
            canvas[offset + 2] = table[source + 2]
            canvas[offset + 3] = 255
    elif bits == 4:
        for x in range(width):
            byte = line[x >> 1]
            index = byte >> 4 if not x & 1 else byte & 0x0F
            if index * 4 >= len(table):
                raise ImageDecodeError(f"BMP palette index {index} is past the palette")
            source = index * 4
            offset = target + x * 4
            canvas[offset] = table[source]
            canvas[offset + 1] = table[source + 1]
            canvas[offset + 2] = table[source + 2]
            canvas[offset + 3] = 255
    else:
        for x in range(width):
            index = (line[x >> 3] >> (7 - (x & 7))) & 1
            if index * 4 >= len(table):
                raise ImageDecodeError(f"BMP palette index {index} is past the palette")
            source = index * 4
            offset = target + x * 4
            canvas[offset] = table[source]
            canvas[offset + 1] = table[source + 1]
            canvas[offset + 2] = table[source + 2]
            canvas[offset + 3] = 255


def _draw_rgb24(canvas: bytearray, target: int, line: bytes, width: int) -> None:
    """Draw one row of 24-bit BGR pixels, opaque."""
    for x in range(width):
        source = x * 3
        offset = target + x * 4
        canvas[offset] = line[source + 2]
        canvas[offset + 1] = line[source + 1]
        canvas[offset + 2] = line[source]
        canvas[offset + 3] = 255


def _draw_rgb32(canvas: bytearray, target: int, line: bytes, width: int) -> None:
    """Draw one row of 32-bit BGRA pixels, alpha decided later."""
    for x in range(width):
        source = x * 4
        offset = target + x * 4
        canvas[offset] = line[source + 2]
        canvas[offset + 1] = line[source + 1]
        canvas[offset + 2] = line[source]
        canvas[offset + 3] = line[source + 3]


def _draw_masked(
    canvas: bytearray,
    target: int,
    line: bytes,
    width: int,
    bits: int,
    header: _Header,
) -> None:
    """Draw one row of 16- or 32-bit pixels through the channel masks."""
    assert header.masks is not None
    red, green, blue = header.masks
    alpha = header.alpha
    step = bits // 8
    for x in range(width):
        source = x * step
        word = int.from_bytes(line[source : source + step], "little")
        offset = target + x * 4
        canvas[offset] = _scale(word, red)
        canvas[offset + 1] = _scale(word, green)
        canvas[offset + 2] = _scale(word, blue)
        canvas[offset + 3] = _scale(word, alpha) if alpha.max else 255


def _scale(word: int, channel: _Channel) -> int:
    """One masked channel of ``word``, scaled from its own width to 8 bits."""
    if channel.max == 255:
        return (word >> channel.shift) & 255
    value = (word >> channel.shift) & channel.max
    return (value * 255 + channel.half) // channel.max


def _fix_alpha(canvas: bytearray) -> None:
    """32-bit BI_RGB: opaque unless any fourth byte is set."""
    if any(canvas[3::4]):
        return
    canvas[3::4] = b"\xff" * (len(canvas) // 4)


def _decode_rle(
    data: bytes, header: _Header, table: bytes, report: _Counter | None
) -> bytearray:
    """Decode a BI_RLE8 or BI_RLE4 image.

    The stream holds two-byte records: a nonzero first byte is a run of its
    count, each pixel the second byte (RLE8) or its two nibbles in turn (RLE4);
    a zero first byte is an end of line, an end of bitmap, a delta, or the
    count of an absolute run of indices that follow. Pixels the stream never
    writes stay transparent, as a browser shows them.
    """
    width = header.width
    height = abs(header.height)
    top_down = header.top_down
    bits = header.bit_count
    stride = width * 4
    canvas = bytearray(width * height * 4)
    end = len(data)
    pos = header.data_start
    x = y = 0

    def plot(index: int) -> None:
        nonlocal x
        if index * 4 >= len(table):
            raise ImageDecodeError(f"BMP palette index {index} is past the palette")
        if x >= width or y >= height:
            raise ImageDecodeError("BMP RLE run past the image")
        row = y if top_down else height - 1 - y
        offset = row * stride + x * 4
        source = index * 4
        canvas[offset] = table[source]
        canvas[offset + 1] = table[source + 1]
        canvas[offset + 2] = table[source + 2]
        canvas[offset + 3] = 255
        x += 1

    while True:
        if pos + 2 > end:
            raise ImageDecodeError("truncated BMP RLE stream")
        count = data[pos]
        value = data[pos + 1]
        pos += 2
        if count:
            for step in range(count):
                if bits == 8:
                    plot(value)
                else:
                    plot(value >> 4 if not step & 1 else value & 0x0F)
            continue
        if value == 0:  # end of line
            x = 0
            y += 1
            if y < height and report is not None:
                report()
        elif value == 1:  # end of bitmap
            break
        elif value == 2:  # delta
            if pos + 2 > end:
                raise ImageDecodeError("truncated BMP RLE delta")
            x += data[pos]
            y += data[pos + 1]
            pos += 2
            if x > width or y > height:
                raise ImageDecodeError("BMP RLE delta past the image")
        else:  # an absolute run of ``value`` indices
            if bits == 8:
                if pos + value > end:
                    raise ImageDecodeError("truncated BMP RLE absolute run")
                for step in range(value):
                    plot(data[pos + step])
                pos += value + (value & 1)
            else:
                span = (value + 1) // 2
                if pos + span > end:
                    raise ImageDecodeError("truncated BMP RLE absolute run")
                for step in range(value):
                    byte = data[pos + (step >> 1)]
                    plot(byte >> 4 if not step & 1 else byte & 0x0F)
                pos += span + (span & 1)
    return canvas
