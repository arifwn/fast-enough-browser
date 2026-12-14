"""The lossless WebP bitstream, VP8L (RFC 9649 §3).

The entropy stage reads prefix codes, LZ77 copies and the colour cache into an
``array`` of ARGB values. The transforms then work on those as B, G, R, A
bytes: whole runs at a time where a value does not depend on its left
neighbour (adding in all bytes of an ``int`` at once, ``bytes.translate`` for
multiplications and the palette), one byte at a time where it does.

:func:`decode_vp8l` decodes a ``VP8L`` chunk; :func:`decode_alpha_stream` the
headerless stream of a compressed ``ALPH`` chunk.

Running out of data is an error once more bits have been used than the stream
holds. Bits past the end read as zeros until then.
"""

from __future__ import annotations

import sys
from array import array
from itertools import accumulate
from operator import add

from fastenough.utils.progress import _Counter

from . import ImageDecodeError

__all__ = ["decode_alpha_stream", "decode_vp8l", "vp8l_header"]

_GREEN_SYMBOLS = 256 + 24
_DISTANCE_SYMBOLS = 40
_CODE_LENGTH_ORDER = (
    17, 18, 0, 1, 2, 3, 4, 5, 16, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
)  # fmt: skip
# Extra bits and first value of the repeat codes 16, 17 and 18.
_REPEATS = ((2, 3), (3, 3), (7, 11))
# The (x, y) neighbours the distance codes 1 to 120 stand for (RFC 9649 §3.5.2),
# one byte each: y in the high half, 8 - x in the low one.
_DISTANCE_MAP = bytes.fromhex(
    "1807171928062729161a262a38053739151b363a252b48044749141c353b464a"
    "242c58454b343c035759131d565a232d444c555b333d68026769121e666a222e"
    "545c434d656b323e78017779535d111f646c424e767a212f757b313f636d525e"
    "00747c414f1020626e30737d515f40727e616f50717f6070"
)
# Huffman tables are flat: 256 first-level entries, then second-level tables.
# An entry is ``value << 4 | bits``.
_ROOT_BITS = 8
# With more prefix code groups than this, tables are stored as ``array``
# instead of ``list``, a quarter of the size.
_LIST_GROUPS = 32
_REPORT_PIXELS = 4096
_LOW_NIBBLE = bytes(value & 15 for value in range(256))
_PROGRESS_GROUPS = 64


class _Bits:
    """An LSB-first bit reader."""

    __slots__ = ("acc", "count", "data", "pos")

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        # Bytes taken into ``acc``, also those past the end of the data.
        self.pos = pos
        self.acc = 0
        self.count = 0

    def fill(self) -> None:
        pos = self.pos
        self.acc |= int.from_bytes(self.data[pos : pos + 8], "little") << self.count
        self.pos = pos + 8
        self.count += 64

    def read(self, bits: int) -> int:
        if self.count < bits:
            self.fill()
        value = self.acc & ((1 << bits) - 1)
        self.acc >>= bits
        self.count -= bits
        return value

    def check(self) -> None:
        if self.pos * 8 - self.count > len(self.data) * 8:
            raise ImageDecodeError("truncated VP8L data")


# -- prefix codes -----------------------------------------------------------------


def _check_code(lengths: bytearray) -> int | None:
    """The only symbol of a code, or ``None`` for a complete code of several."""
    used = len(lengths) - lengths.count(0)
    if used == 1:
        return next(i for i, length in enumerate(lengths) if length)
    space = 0
    for length in range(1, 16):
        space += lengths.count(length) << (15 - length)
    if not used or space != 1 << 15:
        raise ImageDecodeError("invalid VP8L prefix code")
    return None


def _build_table(lengths: bytearray, single: int | None) -> list[int]:
    """The decoding table of a code checked by :func:`_check_code`."""
    if single is not None:
        # A code of one symbol takes no bits.
        return [single << 4] * (1 << _ROOT_BITS)
    ordered = sorted(
        (length, symbol) for symbol, length in enumerate(lengths) if length
    )
    table = [0] * (1 << _ROOT_BITS)
    codes = []
    code = 0
    previous = ordered[0][0]
    for length, symbol in ordered:
        code <<= length - previous
        previous = length
        reverse = int(f"{code:0{length}b}"[::-1], 2)
        codes.append((length, symbol, reverse))
        code += 1
    # Codes come shortest first, so the last one with a prefix is its longest.
    longest = {
        reverse & 255: length for length, _, reverse in codes if length > _ROOT_BITS
    }
    offsets = {}
    for prefix, length in longest.items():
        offsets[prefix] = len(table)
        table[prefix] = len(table) << 4 | length
        table += [0] * (1 << (length - _ROOT_BITS))
    for length, symbol, reverse in codes:
        entry = symbol << 4 | length
        if length <= _ROOT_BITS:
            step = 1 << length
            table[reverse : 1 << _ROOT_BITS : step] = [entry] * (256 >> length)
        else:
            prefix = reverse & 255
            size = 1 << (longest[prefix] - _ROOT_BITS)
            step = 1 << (length - _ROOT_BITS)
            start = offsets[prefix]
            table[start + (reverse >> _ROOT_BITS) : start + size : step] = [entry] * (
                size // step
            )
    return table


def _read_code_lengths(bits: _Bits, size: int) -> bytearray:
    """One prefix code's lengths, in the simple or the normal form."""
    lengths = bytearray(size)
    if bits.read(1):
        count = bits.read(1) + 1
        symbols = [bits.read(8 if bits.read(1) else 1)]
        if count == 2:
            symbols.append(bits.read(8))
        for symbol in symbols:
            # A symbol outside the alphabet is ignored.
            if symbol < size:
                lengths[symbol] = 1
        return lengths

    meta = bytearray(19)
    for i in range(4 + bits.read(4)):
        meta[_CODE_LENGTH_ORDER[i]] = bits.read(3)
    table = _build_table(meta, _check_code(meta))
    if bits.read(1):
        left = 2 + bits.read(2 + 2 * bits.read(3))
        if left > size:
            raise ImageDecodeError("invalid VP8L code length count")
    else:
        left = size
    symbol = 0
    previous = 8
    while symbol < size and left:
        left -= 1
        if bits.count < 16:
            bits.fill()
        entry = table[bits.acc & 255]
        bits.acc >>= entry & 15
        bits.count -= entry & 15
        value = entry >> 4
        if value < 16:
            lengths[symbol] = value
            symbol += 1
            if value:
                previous = value
            continue
        extra, first = _REPEATS[value - 16]
        repeat = first + bits.read(extra)
        if symbol + repeat > size:
            raise ImageDecodeError("VP8L code lengths overrun the alphabet")
        if value == 16:
            lengths[symbol : symbol + repeat] = bytes((previous,)) * repeat
        symbol += repeat
    return lengths


def _read_groups(
    bits: _Bits,
    count: int,
    used: set[int],
    cache_size: int,
    report: _Counter | None,
) -> dict[int, tuple]:
    """The prefix code groups; tables are built only for those in ``used``.

    A group is ``(green, red, blue, alpha, distance, constant)``. ``constant``
    is the ARGB value without its green of every literal, when red, blue and
    alpha have a code of one symbol each.
    """
    sizes = (_GREEN_SYMBOLS + cache_size, 256, 256, 256, _DISTANCE_SYMBOLS)
    compact = len(used) > _LIST_GROUPS
    shared: dict[bytes, object] = {}
    groups = {}
    for index in range(count):
        if report is not None and not index % _PROGRESS_GROUPS:
            report(_PROGRESS_GROUPS)
        tables = []
        singles = []
        for size in sizes:
            lengths = _read_code_lengths(bits, size)
            single = _check_code(lengths)
            if index in used:
                key = bytes(lengths)
                table = shared.get(key)
                if table is None:
                    table = _build_table(lengths, single)
                    if compact:
                        table = array("I", table)
                    shared[key] = table
                tables.append(table)
                singles.append(single)
        bits.check()
        if index in used:
            _, red, blue, alpha, _ = singles
            constant = None
            if red is not None and blue is not None and alpha is not None:
                constant = alpha << 24 | red << 16 | blue
            groups[index] = (*tables, constant)
    return groups


# -- the entropy stage ------------------------------------------------------------


def _decode_image_stream(
    bits: _Bits, width: int, height: int, main: bool, report: _Counter | None
) -> array:
    """One entropy coded image as ARGB values. ``main`` may use meta codes."""
    cache_bits = 0
    if bits.read(1):
        cache_bits = bits.read(4)
        if not 1 <= cache_bits <= 11:
            raise ImageDecodeError(f"invalid VP8L colour cache size {cache_bits}")
    cache_size = 1 << cache_bits if cache_bits else 0

    tiles = None
    tile_bits = tile_width = 0
    group_count = 1
    used = {0}
    if main and bits.read(1):
        tile_bits = bits.read(3) + 2
        tile_width = _subsample(width, tile_bits)
        image = _decode_image_stream(
            bits, tile_width, _subsample(height, tile_bits), False, report
        )
        # The group number is in the red and green channels.
        channels = _to_bgra(image)
        del image
        numbers = bytearray(len(channels) >> 1)
        numbers[0::2] = channels[1::4]
        numbers[1::2] = channels[2::4]
        del channels
        tiles = array("H", bytes(numbers))
        if sys.byteorder == "big":
            tiles.byteswap()
        del numbers
        used = set(tiles)
        group_count = max(used) + 1
    groups = _read_groups(bits, group_count, used, cache_size, report)

    end = width * height
    out = array("I")
    append = out.append
    extend = out.extend
    cache = [0] * cache_size
    cache_shift = 32 - cache_bits
    cached = 0  # Pixels already put into the cache.
    data = bits.data
    acc = bits.acc
    count = bits.count
    at = bits.pos
    from_bytes = int.from_bytes
    pos = 0
    limit = 0
    due = 0
    mask = (1 << tile_bits) - 1
    green, red, blue, alpha, distance, constant = groups.get(0, (None,) * 6)
    while True:
        if pos >= limit:
            if pos >= due:
                if report is not None and pos:
                    report(_REPORT_PIXELS)
                if at * 8 - count > len(data) * 8:
                    raise ImageDecodeError("truncated VP8L data")
                due = pos + _REPORT_PIXELS
            if pos >= end:
                break
            limit = min(due, end)
            if tiles is not None:
                y, x = divmod(pos, width)
                index = tiles[(y >> tile_bits) * tile_width + (x >> tile_bits)]
                green, red, blue, alpha, distance, constant = groups[index]
                limit = min(limit, pos - x + min((x | mask) + 1, width))
        # A symbol and what follows it take at most 63 bits.
        if count < 64:
            acc |= from_bytes(data[at : at + 8], "little") << count
            at += 8
            count += 64
        entry = green[acc & 255]
        size = entry & 15
        if size > 8:
            entry = green[(entry >> 4) + ((acc >> 8) & ((1 << (size - 8)) - 1))]
            size = entry & 15
        acc >>= size
        count -= size
        symbol = entry >> 4
        if symbol < 256:
            if constant is not None:
                append(constant | symbol << 8)
                pos += 1
                continue
            entry = red[acc & 255]
            size = entry & 15
            if size > 8:
                entry = red[(entry >> 4) + ((acc >> 8) & ((1 << (size - 8)) - 1))]
                size = entry & 15
            acc >>= size
            count -= size
            value = symbol << 8 | (entry >> 4) << 16
            entry = blue[acc & 255]
            size = entry & 15
            if size > 8:
                entry = blue[(entry >> 4) + ((acc >> 8) & ((1 << (size - 8)) - 1))]
                size = entry & 15
            acc >>= size
            count -= size
            value |= entry >> 4
            entry = alpha[acc & 255]
            size = entry & 15
            if size > 8:
                entry = alpha[(entry >> 4) + ((acc >> 8) & ((1 << (size - 8)) - 1))]
                size = entry & 15
            acc >>= size
            count -= size
            append(value | (entry >> 4) << 24)
            pos += 1
        elif symbol < _GREEN_SYMBOLS:
            code = symbol - 256
            if code < 4:
                length = code + 1
            else:
                extra = (code - 2) >> 1
                length = ((2 + (code & 1)) << extra) + 1 + (acc & ((1 << extra) - 1))
                acc >>= extra
                count -= extra
            entry = distance[acc & 255]
            size = entry & 15
            if size > 8:
                entry = distance[(entry >> 4) + ((acc >> 8) & ((1 << (size - 8)) - 1))]
                size = entry & 15
            acc >>= size
            count -= size
            code = entry >> 4
            if code < 4:
                offset = code + 1
            else:
                extra = (code - 2) >> 1
                offset = ((2 + (code & 1)) << extra) + 1 + (acc & ((1 << extra) - 1))
                acc >>= extra
                count -= extra
            if offset > 120:
                offset -= 120
            else:
                near = _DISTANCE_MAP[offset - 1]
                offset = (near >> 4) * width + 8 - (near & 15)
                offset = max(offset, 1)
            if offset > pos or length > end - pos:
                raise ImageDecodeError("VP8L copy outside the image")
            start = pos - offset
            if offset >= length:
                extend(out[start : start + length])
            else:
                extend((out[start:] * (length // offset + 1))[:length])
            pos += length
        else:
            # The cache is filled only when something is read from it.
            for value in out[cached:]:
                cache[((value * 0x1E35A7BD) & 0xFFFFFFFF) >> cache_shift] = value
            cached = pos
            append(cache[symbol - _GREEN_SYMBOLS])
            pos += 1
    bits.acc = acc
    bits.count = count
    bits.pos = at
    return out


def _subsample(size: int, bits: int) -> int:
    return (size + (1 << bits) - 1) >> bits


# -- transforms -------------------------------------------------------------------

# For a run of n bytes: the low 7 bits, the high bit and all but the low bit.
_masks_by_length: dict[int, tuple[int, int, int]] = {}
_MAX_MASKS = 256


def _masks(length: int) -> tuple[int, int, int]:
    masks = _masks_by_length.get(length)
    if masks is None:
        ones = int.from_bytes(b"\x01" * length, "little")
        masks = (ones * 0x7F, ones * 0x80, ones * 0xFE)
        # Only the lengths of tiles and common rows are worth keeping, and not
        # those of every picture a long session has shown.
        if length <= 4096:
            if len(_masks_by_length) >= _MAX_MASKS:
                _masks_by_length.clear()
            _masks_by_length[length] = masks
    return masks


def _add_bytes(first: bytes, second: bytes) -> bytes:
    """``first + second`` byte by byte, modulo 256."""
    length = len(first)
    low, high, _ = _masks(length)
    a = int.from_bytes(first, "little")
    b = int.from_bytes(second, "little")
    return (((a & low) + (b & low)) ^ ((a ^ b) & high)).to_bytes(length, "little")


def _average_bytes(first: bytes, second: bytes) -> bytes:
    length = len(first)
    even = _masks(length)[2]
    a = int.from_bytes(first, "little")
    b = int.from_bytes(second, "little")
    return ((a & b) + (((a ^ b) & even) >> 1)).to_bytes(length, "little")


# The clamped value of -255..510 and the magnitude of -255..255, as ``t[x]``.
_CLAMP = bytes([*range(256), *(255,) * 256, *(0,) * 256])
_MAGNITUDE = [*range(256), *range(255, 0, -1)]
# Byte-wise operations on a whole pixel in one ``int``.
_LOW = 0x7F7F7F7F
_HIGH = 0x80808080
_EVEN = 0xFEFEFEFE


def _predict(
    buf: bytearray,
    width: int,
    height: int,
    bits: int,
    modes: bytes,
    report: _Counter | None,
) -> None:
    """Undo the predictor transform in place; ``modes`` has one byte per tile.

    The averaging modes work on a pixel at a time, through a view of 32 bit
    words; byte order does not matter to them.
    """
    stride = 4 * width
    words = memoryview(buf).cast("I")
    buf[3] = (buf[3] + 255) & 255
    _predict_left(buf, 4, stride)
    tiles_wide = _subsample(width, bits)
    tile = 1 << bits
    black = b"\x00\x00\x00\xff"
    low, high, even = _LOW, _HIGH, _EVEN
    for y in range(1, height):
        row = y * stride
        # The left column predicts from above.
        for i in range(row, row + 4):
            buf[i] = (buf[i] + buf[i - stride]) & 255
        first = (y >> bits) * tiles_wide
        x = 1
        while x < width:
            stop = min((x | (tile - 1)) + 1, width)
            mode = modes[first + (x >> bits)]
            s = row + 4 * x
            e = row + 4 * stop
            # The same run in words.
            ws = y * width + x
            we = y * width + stop
            x = stop
            up = s - stride
            end = e - stride
            if mode == 1:
                _predict_left(buf, s, e)
            elif mode == 2:
                buf[s:e] = _add_bytes(buf[s:e], buf[up:end])
            elif mode == 3:
                # Above the last pixel of a row, this is the start of this row.
                buf[s:e] = _add_bytes(buf[s:e], buf[up + 4 : end + 4])
            elif mode == 4:
                buf[s:e] = _add_bytes(buf[s:e], buf[up - 4 : end - 4])
            elif mode == 8:
                average = _average_bytes(buf[up - 4 : end - 4], buf[up:end])
                buf[s:e] = _add_bytes(buf[s:e], average)
            elif mode == 9:
                average = _average_bytes(buf[up:end], buf[up + 4 : end + 4])
                buf[s:e] = _add_bytes(buf[s:e], average)
            elif mode == 5:
                left = words[ws - 1]
                for i, above, right in zip(
                    range(ws, we),
                    words[ws - width : we - width],
                    words[ws - width + 1 : we - width + 1],
                    strict=True,
                ):
                    other = (left & right) + (((left ^ right) & even) >> 1)
                    other = (other & above) + (((other ^ above) & even) >> 1)
                    value = words[i]
                    words[i] = left = ((value & low) + (other & low)) ^ (
                        (value ^ other) & high
                    )
            elif mode == 6 or mode == 7:
                left = words[ws - 1]
                offset = width + (mode == 6)
                for i, above in zip(
                    range(ws, we), words[ws - offset : we - offset], strict=True
                ):
                    other = (left & above) + (((left ^ above) & even) >> 1)
                    value = words[i]
                    words[i] = left = ((value & low) + (other & low)) ^ (
                        (value ^ other) & high
                    )
            elif mode == 10:
                left = words[ws - 1]
                # The half that only needs the row above, for the whole run.
                halves = _average_bytes(buf[up:end], buf[up + 4 : end + 4])
                for i, corner, above in zip(
                    range(ws, we),
                    words[ws - width - 1 : we - width - 1],
                    memoryview(halves).cast("I"),
                    strict=True,
                ):
                    other = (left & corner) + (((left ^ corner) & even) >> 1)
                    other = (other & above) + (((other ^ above) & even) >> 1)
                    value = words[i]
                    words[i] = left = ((value & low) + (other & low)) ^ (
                        (value ^ other) & high
                    )
            elif mode == 11:
                _predict_select(buf, s, e, stride)
            elif mode == 12:
                clamp = _CLAMP
                for i in range(s, e):
                    above = i - stride
                    buf[i] = (
                        buf[i] + clamp[buf[i - 4] + buf[above] - buf[above - 4]]
                    ) & 255
            elif mode == 13:
                clamp = _CLAMP
                for i in range(s, e):
                    above = i - stride
                    value = (buf[i - 4] + buf[above]) >> 1
                    difference = value - buf[above - 4]
                    # Division rounds towards zero.
                    value += difference >> 1 if difference >= 0 else -(-difference >> 1)
                    buf[i] = (buf[i] + clamp[value]) & 255
            else:
                # Mode 0 predicts opaque black; so do the unused 14 and 15.
                buf[s:e] = _add_bytes(buf[s:e], black * ((e - s) >> 2))
        if report is not None:
            report(width)
    words.release()


def _predict_left(buf: bytearray, start: int, stop: int) -> None:
    """Predictor 1: a running sum in each channel."""
    if start >= stop:
        return
    low = (255).__and__
    for channel in range(4):
        first = start + channel
        run = accumulate(buf[first:stop:4], add, initial=buf[first - 4])
        next(run)
        buf[first:stop:4] = bytes(map(low, run))


def _predict_select(buf: bytearray, start: int, stop: int, stride: int) -> None:
    magnitude = _MAGNITUDE
    a = buf[start - 4]
    b = buf[start - 3]
    c = buf[start - 2]
    d = buf[start - 1]
    for i in range(start, stop, 4):
        above = i - stride
        p = buf[above]
        q = buf[above + 1]
        r = buf[above + 2]
        t = buf[above + 3]
        e = buf[above - 4]
        f = buf[above - 3]
        g = buf[above - 2]
        h = buf[above - 1]
        if (
            magnitude[p - e] + magnitude[q - f] + magnitude[r - g] + magnitude[t - h]
            < magnitude[a - e] + magnitude[b - f] + magnitude[c - g] + magnitude[d - h]
        ):
            p, q, r, t = a, b, c, d
        buf[i] = a = (buf[i] + p) & 255
        buf[i + 1] = b = (buf[i + 1] + q) & 255
        buf[i + 2] = c = (buf[i + 2] + r) & 255
        buf[i + 3] = d = (buf[i + 3] + t) & 255


def _delta_table(multiplier: int) -> bytes:
    """``(signed multiplier * signed colour) >> 5`` for every colour byte."""
    m = multiplier - 256 if multiplier > 127 else multiplier
    return bytes(((m * (c - 256 if c > 127 else c)) >> 5) & 255 for c in range(256))


def _color_transform(
    buf: bytearray,
    width: int,
    height: int,
    bits: int,
    data: bytes,
    report: _Counter | None,
) -> None:
    """Undo the colour transform; ``data`` holds B, G, R, A bytes per tile."""
    tables: dict[int, bytes] = {}
    tile = 1 << bits
    tiles_wide = _subsample(width, bits)
    for y in range(height):
        row = y * 4 * width
        first = (y >> bits) * tiles_wide * 4
        for index, x in enumerate(range(0, width, tile)):
            s = row + 4 * x
            e = row + 4 * min(x + tile, width)
            at = first + 4 * index
            green_to_red, green_to_blue, red_to_blue = data[at : at + 3]
            green = buf[s + 1 : e : 4]
            red = buf[s + 2 : e : 4]
            if green_to_red:
                table = tables.get(green_to_red)
                if table is None:
                    table = tables[green_to_red] = _delta_table(green_to_red)
                red = _add_bytes(red, green.translate(table))
                buf[s + 2 : e : 4] = red
            if green_to_blue:
                table = tables.get(green_to_blue)
                if table is None:
                    table = tables[green_to_blue] = _delta_table(green_to_blue)
                buf[s:e:4] = _add_bytes(buf[s:e:4], green.translate(table))
            if red_to_blue:
                table = tables.get(red_to_blue)
                if table is None:
                    table = tables[red_to_blue] = _delta_table(red_to_blue)
                buf[s:e:4] = _add_bytes(buf[s:e:4], red.translate(table))
        if report is not None:
            report(width)


def _add_green(buf: bytearray, width: int, report: _Counter | None) -> None:
    stride = 4 * width
    for s in range(0, len(buf), stride):
        green = buf[s + 1 : s + stride : 4]
        buf[s : s + stride : 4] = _add_bytes(buf[s : s + stride : 4], green)
        buf[s + 2 : s + stride : 4] = _add_bytes(buf[s + 2 : s + stride : 4], green)
        if report is not None:
            report(width)


def _color_index(
    buf: bytearray,
    width: int,
    height: int,
    bits: int,
    palette: list[bytes],
    report: _Counter | None,
) -> bytearray:
    """Replace the indices in the green channel by the colours of ``palette``.

    With ``bits``, each index byte holds ``1 << bits`` pixels.
    """
    per_byte = 1 << bits
    size = 8 >> bits
    unpack = [
        bytes((value >> (i * size)) & ((1 << size) - 1) for value in range(256))
        for i in range(per_byte)
    ]
    packed_width = _subsample(width, bits)
    out = bytearray(4 * width * height)
    indices = bytearray(packed_width * per_byte)
    for y in range(height):
        start = 4 * packed_width * y
        row = buf[start + 1 : start + 4 * packed_width : 4]
        if bits:
            for i, table in enumerate(unpack):
                indices[i::per_byte] = row.translate(table)
            row = indices[:width]
        s = 4 * width * y
        e = s + 4 * width
        for channel, table in enumerate(palette):
            out[s + channel : e : 4] = row.translate(table)
        if report is not None:
            report(width)
    return out


def _to_bgra(pixels: array) -> bytearray:
    if sys.byteorder == "big":
        pixels.byteswap()
    return bytearray(memoryview(pixels))


def _decode_stream(
    bits: _Bits, width: int, height: int, report: _Counter | None
) -> bytearray:
    """Everything after the header: the transforms and the image, as BGRA."""
    transforms = []
    seen = set()
    coded_width = width
    while bits.read(1):
        kind = bits.read(2)
        if kind in seen:
            raise ImageDecodeError("VP8L transform used twice")
        seen.add(kind)
        if kind < 2:
            size_bits = bits.read(3) + 2
            data = _to_bgra(
                _decode_image_stream(
                    bits,
                    _subsample(coded_width, size_bits),
                    _subsample(height, size_bits),
                    False,
                    report,
                )
            )
            if kind == 0:
                data = data[1::4].translate(_LOW_NIBBLE)
            transforms.append((kind, coded_width, size_bits, bytes(data)))
        elif kind == 2:
            transforms.append((kind, coded_width, 0, None))
        else:
            colors = bits.read(8) + 1
            data = _to_bgra(_decode_image_stream(bits, colors, 1, False, report))
            palette = []
            for channel in range(4):
                run = accumulate(data[channel::4], add)
                table = bytes(map((255).__and__, run))
                palette.append(table + bytes(256 - colors))
            size_bits = 0 if colors > 16 else 1 if colors > 4 else 2
            if colors <= 2:
                size_bits = 3
            transforms.append((kind, coded_width, size_bits, palette))
            coded_width = _subsample(coded_width, size_bits)

    pixels = _decode_image_stream(bits, coded_width, height, True, report)
    bits.check()
    buf = _to_bgra(pixels)
    del pixels
    for kind, image_width, size_bits, data in reversed(transforms):
        if kind == 0:
            _predict(buf, image_width, height, size_bits, data, report)
        elif kind == 1:
            _color_transform(buf, image_width, height, size_bits, data, report)
        elif kind == 2:
            _add_green(buf, image_width, report)
        else:
            buf = _color_index(buf, image_width, height, size_bits, data, report)
    return buf


def vp8l_header(data: bytes) -> tuple[int, int, bool]:
    """The width, height and alpha flag at the start of a ``VP8L`` chunk."""
    if len(data) < 5 or data[0] != 0x2F:
        raise ImageDecodeError("not a VP8L stream")
    value = int.from_bytes(data[1:5], "little")
    if value >> 29:
        raise ImageDecodeError("unknown VP8L version")
    width = (value & 0x3FFF) + 1
    height = ((value >> 14) & 0x3FFF) + 1
    return width, height, bool(value >> 28 & 1)


def decode_vp8l(
    data: bytes, max_pixels: int, report: _Counter | None = None
) -> tuple[int, int, bytearray]:
    """Decode a ``VP8L`` chunk into its width, height and B, G, R, A bytes."""
    width, height, _ = vp8l_header(data)
    if width * height > max_pixels:
        raise ImageDecodeError(
            f"WebP picture of {width}x{height} exceeds max_pixels={max_pixels}"
        )
    return width, height, _decode_stream(_Bits(data, 5), width, height, report)


def decode_alpha_stream(
    data: bytes, width: int, height: int, report: _Counter | None = None
) -> bytearray:
    """Decode a headerless VP8L stream; its green channel is returned."""
    return _decode_stream(_Bits(data), width, height, report)[1::4]
