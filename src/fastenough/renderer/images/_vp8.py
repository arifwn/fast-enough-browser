"""The lossy WebP bitstream: a VP8 key frame (RFC 6386).

:func:`decode_vp8` decodes a ``VP8 `` chunk into its Y, U and V planes. Modes,
coefficients and reconstruction go one macroblock at a time, the loop filter
runs over the whole picture afterwards (prediction uses unfiltered pixels).

The planes being built have one row above and one column left of the picture,
holding the fixed values prediction uses outside of it (127 and 129), and luma
has four more columns on the right for the pixels above and to the right of
the last macroblock.

Each partition is read by its own boolean decoder, kept as libwebp keeps it:
``range - 1`` and a window of bytes in an ``int``. A file is rejected, as by
``dwebp``, when a boolean is read after the partition has no byte left for the
decoder's 8 bit window. Bytes past the end read as zeros until that is checked,
after each macroblock or row of modes.
"""

from __future__ import annotations

from typing import NamedTuple

from fastenough.utils.progress import _Counter

from . import ImageDecodeError
from ._vp8_tables import (
    AC_QUANT,
    COEFF_UPDATE_PROBS,
    DC_QUANT,
    DEFAULT_COEFF_PROBS,
    KF_BMODE_PROBS,
)

__all__ = ["decode_vp8", "vp8_header"]

# Intra modes. The 16x16 and chroma modes share the numbers of the first four
# subblock modes, as the context of later subblocks needs.
_DC, _TM, _V, _H, _LD, _RD, _VR, _VL, _HD, _HU = range(10)
_BANDS = (0, 1, 2, 3, 6, 4, 5, 6, 6, 6, 6, 6, 6, 6, 6, 7)
_ZIGZAG = (0, 1, 4, 8, 5, 2, 3, 6, 9, 12, 13, 10, 7, 11, 14, 15)
_EXTRA_BITS = (
    (173, 148, 140),
    (176, 155, 140, 135),
    (180, 157, 141, 134, 130),
    (254, 254, 243, 230, 196, 177, 153, 140, 133, 130, 129),
)
# The shift that brings a range below 127 back, and the range after it.
_NORM = bytes(8 - (r + 1).bit_length() for r in range(127))
_NEW_RANGE = bytes(((r + 1) << _NORM[r]) - 1 for r in range(127))
# Macroblocks between two progress reports within a row.
_REPORT_BLOCKS = 32


def _wrapping(low: int, high: int) -> list[int]:
    """A table that clamps ``x`` in -2048..2047 to ``low..high`` as ``t[x]``."""
    values = [*range(2048), *range(-2048, 0)]
    return [low if v < low else min(v, high) for v in values]


_CLIP_PIXEL = bytes(_wrapping(0, 255))
_CLIP_SIGNED = _wrapping(-128, 127)
_CLIP_ADJUST = _wrapping(-16, 15)
# ``translate`` tables that add d (-255..255) to every byte, clamped.
_add_tables: list[bytes | None] = [None] * 511


def _add_table(delta: int) -> bytes:
    delta = -255 if delta < -255 else min(delta, 255)
    table = _add_tables[delta + 255]
    if table is None:
        table = bytes(min(255, max(0, v + delta)) for v in range(256))
        _add_tables[delta + 255] = table
    return table


def _fill(data: bytes, value: int, bits: int, pos: int) -> tuple[int, int, int]:
    """More bytes for a boolean decoder; ``pos`` past the data marks the end."""
    chunk = data[pos : pos + 7]
    if not chunk:
        return value << 56, bits + 56, len(data) + 1
    size = len(chunk)
    value = value << 8 * size | int.from_bytes(chunk, "big")
    return value, bits + 8 * size, pos + size


class _Bool:
    """The boolean entropy decoder of one partition (RFC 6386 §7)."""

    __slots__ = ("bits", "data", "pos", "rng", "value")

    def __init__(self, data: bytes) -> None:
        self.data = data
        # An empty partition is at its end before anything is read.
        self.pos = 0 if data else 1
        self.value = 0
        # Bits in ``value`` below the 8 bit window.
        self.bits = -8
        self.rng = 254  # The range minus one.

    def read(self, probability: int) -> int:
        bits = self.bits
        if bits < 0:
            self.value, bits, self.pos = _fill(self.data, self.value, bits, self.pos)
        r = self.rng
        split = (r * probability) >> 8
        if self.value >> bits > split:
            self.value -= (split + 1) << bits
            r -= split + 1
            bit = 1
        else:
            r = split
            bit = 0
        if r < 127:
            bits -= _NORM[r]
            r = _NEW_RANGE[r]
        self.rng = r
        self.bits = bits
        return bit

    def literal(self, count: int) -> int:
        value = 0
        for _ in range(count):
            value = value << 1 | self.read(128)
        return value

    def optional_signed(self, count: int) -> int:
        """A flag, then a magnitude and a sign if the flag is set, else 0."""
        if not self.read(128):
            return 0
        value = self.literal(count)
        return -value if self.read(128) else value

    def check(self) -> None:
        if self.pos > len(self.data):
            raise ImageDecodeError("truncated VP8 data")


class _Header(NamedTuple):
    """What the first partition says before the macroblocks."""

    segment_probs: tuple[int, int, int] | None
    skip_prob: int | None
    simple_filter: bool
    partitions: list[_Bool]
    probs: list
    factors: list[tuple[int, int, int, int, int, int]]
    #: Per segment, for 16x16 and for 4x4 prediction:
    #: ``(limit, interior limit, high variance threshold)`` or ``None``.
    strengths: list[tuple[tuple[int, int, int] | None, ...]]


def vp8_header(data: bytes) -> tuple[int, int]:
    """The width and height at the start of a ``VP8 `` chunk."""
    if len(data) < 10:
        raise ImageDecodeError("truncated VP8 frame header")
    tag = data[0] | data[1] << 8 | data[2] << 16
    if tag & 1:
        raise ImageDecodeError("VP8 inter frames are not supported")
    if tag >> 1 & 7 > 3:
        raise ImageDecodeError("unknown VP8 profile")
    if not tag >> 4 & 1:
        raise ImageDecodeError("VP8 frame is not for display")
    if tag >> 5 >= len(data):
        raise ImageDecodeError("VP8 first partition is larger than the data")
    if data[3:6] != b"\x9d\x01\x2a":
        raise ImageDecodeError("bad VP8 start code")
    # The two upper bits ask for upscaling, which dwebp ignores too.
    width = (data[6] | data[7] << 8) & 0x3FFF
    height = (data[8] | data[9] << 8) & 0x3FFF
    if not width or not height:
        raise ImageDecodeError(f"empty VP8 picture: {width}x{height}")
    return width, height


def _parse_header(data: bytes) -> tuple[_Bool, _Header]:
    size = (data[0] | data[1] << 8 | data[2] << 16) >> 5
    if size > len(data) - 10:
        raise ImageDecodeError("VP8 first partition is larger than the data")
    br = _Bool(data[10 : 10 + size])
    br.literal(2)  # Colour space and clamping type, both ignored.

    use_segments = br.read(128)
    update_map = False
    absolute = True
    segment_quant = [0] * 4
    segment_level = [0] * 4
    segment_probs = None
    if use_segments:
        update_map = br.read(128)
        if br.read(128):
            absolute = br.read(128)
            segment_quant = [br.optional_signed(7) for _ in range(4)]
            segment_level = [br.optional_signed(6) for _ in range(4)]
        if update_map:
            segment_probs = tuple(
                br.literal(8) if br.read(128) else 255 for _ in range(3)
            )

    simple_filter = bool(br.read(128))
    level = br.literal(6)
    sharpness = br.literal(3)
    ref_delta = mode_delta = 0
    if br.read(128):
        deltas = [0] * 8
        if br.read(128):
            deltas = [br.optional_signed(6) for _ in range(8)]
        # Only the intra frame and the 4x4 mode deltas apply to a key frame.
        ref_delta, mode_delta = deltas[0], deltas[4]

    count = 1 << br.literal(2)
    br.check()
    start = 10 + size
    sizes_end = start + 3 * (count - 1)
    if sizes_end >= len(data):
        raise ImageDecodeError("truncated VP8 partitions")
    partitions = []
    pos = sizes_end
    for index in range(count - 1):
        at = start + 3 * index
        length = data[at] | data[at + 1] << 8 | data[at + 2] << 16
        length = min(length, len(data) - pos)
        partitions.append(_Bool(data[pos : pos + length]))
        pos += length
    # libwebp wants something left for the last one, used or not.
    if pos >= len(data):
        raise ImageDecodeError("truncated VP8 partitions")
    partitions.append(_Bool(data[pos:]))

    base = br.literal(7)
    y_dc = br.optional_signed(4)
    y2_dc = br.optional_signed(4)
    y2_ac = br.optional_signed(4)
    uv_dc = br.optional_signed(4)
    uv_ac = br.optional_signed(4)
    br.read(128)  # Whether the probabilities are kept for later frames.

    probs = bytearray(DEFAULT_COEFF_PROBS)
    for index, update in enumerate(COEFF_UPDATE_PROBS):
        if br.read(update):
            probs[index] = br.literal(8)
    skip_prob = br.literal(8) if br.read(128) else None
    # For each block type, the probabilities of each position and context.
    typed = []
    for kind in range(4):
        bands = []
        for band in range(8):
            at = (kind * 8 + band) * 33
            bands.append(
                tuple(bytes(probs[i : i + 11]) for i in (at, at + 11, at + 22))
            )
        typed.append(tuple(bands[band] for band in _BANDS))

    factors = []
    strengths = []
    for segment in range(4):
        q = base
        filter_level = level
        if use_segments:
            q = segment_quant[segment] + (0 if absolute else base)
            filter_level = segment_level[segment] + (0 if absolute else level)

        def index(delta: int, q: int = q, limit: int = 127) -> int:
            return min(limit, max(0, q + delta))

        factors.append(
            (
                DC_QUANT[index(y_dc)],
                AC_QUANT[index(0)],
                DC_QUANT[index(y2_dc)] * 2,
                max(8, AC_QUANT[index(y2_ac)] * 155 // 100),
                DC_QUANT[index(uv_dc, limit=117)],
                AC_QUANT[index(uv_ac)],
            )
        )
        pair = []
        for is_4x4 in (0, 1):
            value = min(63, max(0, filter_level + ref_delta + is_4x4 * mode_delta))
            # As in libwebp, a frame level of 0 turns the filter off, also for
            # segments that set their own level.
            if not value or not level:
                pair.append(None)
                continue
            interior = value
            if sharpness:
                interior >>= 2 if sharpness > 4 else 1
                interior = min(interior, 9 - sharpness)
            interior = max(1, interior)
            hev = 2 if value >= 40 else 1 if value >= 15 else 0
            pair.append((2 * value + interior, interior, hev))
        strengths.append(tuple(pair))

    return br, _Header(
        segment_probs,
        skip_prob,
        simple_filter,
        partitions,
        typed,
        factors,
        strengths,
    )


# -- modes ------------------------------------------------------------------------


def _read_modes(
    br: _Bool, header: _Header, mb_width: int, above: bytearray
) -> list[tuple[int, int, list[int] | None, int, int]]:
    """``(segment, skip, subblock modes, 16x16 mode, chroma mode)`` of one row."""
    read = br.read
    segment_probs = header.segment_probs
    skip_prob = header.skip_prob
    left = [_DC] * 4
    row = []
    for mbx in range(mb_width):
        segment = 0
        if segment_probs is not None:
            if not read(segment_probs[0]):
                segment = read(segment_probs[1])
            else:
                segment = 2 + read(segment_probs[2])
        skip = read(skip_prob) if skip_prob is not None else 0
        first = 4 * mbx
        subblocks = None
        mode = _DC
        if read(145):
            if read(156):
                mode = _TM if read(128) else _H
            else:
                mode = _V if read(163) else _DC
            above[first : first + 4] = bytes((mode,)) * 4
            left = [mode] * 4
        else:
            subblocks = []
            for y in range(4):
                previous = left[y]
                for x in range(4):
                    at = (above[first + x] * 10 + previous) * 9
                    p = KF_BMODE_PROBS
                    if not read(p[at]):
                        previous = _DC
                    elif not read(p[at + 1]):
                        previous = _TM
                    elif not read(p[at + 2]):
                        previous = _V
                    elif not read(p[at + 3]):
                        if not read(p[at + 4]):
                            previous = _H
                        else:
                            previous = _VR if read(p[at + 5]) else _RD
                    elif not read(p[at + 6]):
                        previous = _LD
                    elif not read(p[at + 7]):
                        previous = _VL
                    else:
                        previous = _HU if read(p[at + 8]) else _HD
                    above[first + x] = previous
                    subblocks.append(previous)
                left[y] = previous
        if not read(142):
            chroma = _DC
        elif not read(114):
            chroma = _V
        else:
            chroma = _TM if read(183) else _H
        row.append((segment, skip, subblocks, mode, chroma))
    br.check()
    return row


# -- coefficients -----------------------------------------------------------------


def _read_tokens(
    br: _Bool,
    blocks: list[tuple],
    coefficients: list[int],
    ends: list[int],
    above: bytearray,
    left: bytearray,
) -> None:
    """Read and dequantize the coefficients of one macroblock (RFC 6386 §13).

    For each block, ``ends`` gets the position after its last token. The boolean
    decoder is written out at each node of the token tree, with its state in
    local variables.
    """
    data = br.data
    value = br.value
    bits = br.bits
    pos = br.pos
    r = br.rng
    norm = _NORM
    new_range = _NEW_RANGE
    for number, offset, first, bands, dc, ac, a, side in blocks:
        p = bands[first][above[a] + left[side]]
        if bits < 0:
            value, bits, pos = _fill(data, value, bits, pos)
        split = (r * p[0]) >> 8
        if value >> bits > split:
            value -= (split + 1) << bits
            r -= split + 1
        else:
            r = split
            if r < 127:
                bits -= norm[r]
                r = new_range[r]
            above[a] = left[side] = 0
            ends[number] = 0
            continue
        if r < 127:
            bits -= norm[r]
            r = new_range[r]
        i = first
        while True:
            # Zero or not.
            if bits < 0:
                value, bits, pos = _fill(data, value, bits, pos)
            split = (r * p[1]) >> 8
            if value >> bits > split:
                value -= (split + 1) << bits
                r -= split + 1
            else:
                r = split
                if r < 127:
                    bits -= norm[r]
                    r = new_range[r]
                i += 1
                if i == 16:
                    break
                p = bands[i][0]
                continue
            if r < 127:
                bits -= norm[r]
                r = new_range[r]
            # One or larger.
            if bits < 0:
                value, bits, pos = _fill(data, value, bits, pos)
            split = (r * p[2]) >> 8
            if value >> bits > split:
                value -= (split + 1) << bits
                r -= split + 1
                large = True
            else:
                r = split
                large = False
            if r < 127:
                bits -= norm[r]
                r = new_range[r]
            if not large:
                token = 1
                context = 1
            else:
                context = 2
                if bits < 0:
                    value, bits, pos = _fill(data, value, bits, pos)
                split = (r * p[3]) >> 8
                if value >> bits > split:
                    value -= (split + 1) << bits
                    r -= split + 1
                    category = True
                else:
                    r = split
                    category = False
                if r < 127:
                    bits -= norm[r]
                    r = new_range[r]
                if not category:
                    # 2, 3 or 4.
                    if bits < 0:
                        value, bits, pos = _fill(data, value, bits, pos)
                    split = (r * p[4]) >> 8
                    if value >> bits > split:
                        value -= (split + 1) << bits
                        r -= split + 1
                        if r < 127:
                            bits -= norm[r]
                            r = new_range[r]
                        if bits < 0:
                            value, bits, pos = _fill(data, value, bits, pos)
                        split = (r * p[5]) >> 8
                        if value >> bits > split:
                            value -= (split + 1) << bits
                            r -= split + 1
                            token = 4
                        else:
                            r = split
                            token = 3
                    else:
                        r = split
                        token = 2
                    if r < 127:
                        bits -= norm[r]
                        r = new_range[r]
                else:
                    if bits < 0:
                        value, bits, pos = _fill(data, value, bits, pos)
                    split = (r * p[6]) >> 8
                    if value >> bits > split:
                        value -= (split + 1) << bits
                        r -= split + 1
                        high = True
                    else:
                        r = split
                        high = False
                    if r < 127:
                        bits -= norm[r]
                        r = new_range[r]
                    # The rarer categories go through the method.
                    br.value = value
                    br.bits = bits
                    br.pos = pos
                    br.rng = r
                    read = br.read
                    if not high:
                        if not read(p[7]):
                            token = 5 + read(159)
                        else:
                            token = 7 + 2 * read(165)
                            token += read(145)
                    else:
                        second = read(p[8])
                        number_of = 2 * second + read(p[9 + second])
                        token = 0
                        for probability in _EXTRA_BITS[number_of]:
                            token += token + read(probability)
                        token += 3 + (8 << number_of)
                    value = br.value
                    bits = br.bits
                    pos = br.pos
                    r = br.rng
            # The sign, with probability one half.
            if bits < 0:
                value, bits, pos = _fill(data, value, bits, pos)
            split = r >> 1
            factor = ac if i else dc
            if value >> bits > split:
                value -= (split + 1) << bits
                r -= split + 1
                coefficient = -token * factor
            else:
                r = split
                coefficient = token * factor
            if r < 127:
                bits -= norm[r]
                r = new_range[r]
            if token > 66:
                # libwebp keeps coefficients in 16 bits.
                coefficient = ((coefficient + 32768) & 0xFFFF) - 32768
            coefficients[offset + _ZIGZAG[i]] = coefficient
            i += 1
            if i == 16:
                break
            p = bands[i][context]
            # End of block or not.
            if bits < 0:
                value, bits, pos = _fill(data, value, bits, pos)
            split = (r * p[0]) >> 8
            if value >> bits > split:
                value -= (split + 1) << bits
                r -= split + 1
            else:
                r = split
                if r < 127:
                    bits -= norm[r]
                    r = new_range[r]
                break
            if r < 127:
                bits -= norm[r]
                r = new_range[r]
        above[a] = left[side] = 1
        ends[number] = i
    br.value = value
    br.bits = bits
    br.pos = pos
    br.rng = r


def _blocks(header: _Header, segment: int, is_4x4: bool) -> list[tuple]:
    """The blocks of a macroblock in the order they are stored.

    ``(number, coefficient offset, first position, probabilities, DC factor,
    AC factor, context above, context left)``. Luma blocks are 0-15, chroma
    16-23 and the second order block 24.
    """
    probs = header.probs
    y_dc, y_ac, y2_dc, y2_ac, uv_dc, uv_ac = header.factors[segment]
    blocks = []
    if not is_4x4:
        blocks.append((24, 384, 0, probs[1], y2_dc, y2_ac, 8, 8))
    kind, first = (probs[3], 0) if is_4x4 else (probs[0], 1)
    for i in range(16):
        blocks.append((i, 16 * i, first, kind, y_dc, y_ac, i & 3, i >> 2))
    for i in range(8):
        flag = 4 + (i & 1) + 2 * (i >> 2)
        side = 4 + (i >> 1 & 1) + 2 * (i >> 2)
        number = 16 + i
        blocks.append((number, 16 * number, 0, probs[2], uv_dc, uv_ac, flag, side))
    return blocks


# -- reconstruction ---------------------------------------------------------------


def _inverse_wht(coefficients: list[int]) -> None:
    """Spread the second order block (§14.3) over the 16 luma DC values."""
    c = coefficients
    tmp = [0] * 16
    for i in range(4):
        a0 = c[384 + i] + c[396 + i]
        a1 = c[388 + i] + c[392 + i]
        a2 = c[388 + i] - c[392 + i]
        a3 = c[384 + i] - c[396 + i]
        tmp[i] = a0 + a1
        tmp[8 + i] = a0 - a1
        tmp[4 + i] = a3 + a2
        tmp[12 + i] = a3 - a2
    for i in range(4):
        dc = tmp[4 * i] + 3
        a0 = dc + tmp[4 * i + 3]
        a1 = tmp[4 * i + 1] + tmp[4 * i + 2]
        a2 = tmp[4 * i + 1] - tmp[4 * i + 2]
        a3 = dc - tmp[4 * i + 3]
        at = 64 * i
        c[at] = (a0 + a1) >> 3
        c[at + 16] = (a3 + a2) >> 3
        c[at + 32] = (a0 - a1) >> 3
        c[at + 48] = (a3 - a2) >> 3


def _add_residual(
    buf: bytearray, at: int, stride: int, coefficients: list[int], offset: int, end: int
) -> None:
    """Add the inverse transform of a block (§14.4) to its prediction.

    A block without tokens past the first one only has its DC value.
    """
    if end <= 1:
        delta = (coefficients[offset] + 4) >> 3
        if delta:
            table = _add_table(delta)
            for row in range(at, at + 4 * stride, stride):
                buf[row : row + 4] = buf[row : row + 4].translate(table)
        return
    c = coefficients
    tmp = []
    for i in range(offset, offset + 4):
        first = c[i]
        second = c[i + 4]
        third = c[i + 8]
        fourth = c[i + 12]
        a = first + third
        b = first - third
        x = ((second * 35468) >> 16) - ((fourth * 20091) >> 16) - fourth
        d = ((second * 20091) >> 16) + second + ((fourth * 35468) >> 16)
        tmp += (a + d, b + x, b - x, a - d)
    for y in range(4):
        dc = tmp[y] + 4
        second = tmp[4 + y]
        third = tmp[8 + y]
        fourth = tmp[12 + y]
        a = dc + third
        b = dc - third
        x = ((second * 35468) >> 16) - ((fourth * 20091) >> 16) - fourth
        d = ((second * 20091) >> 16) + second + ((fourth * 35468) >> 16)
        for delta in ((a + d) >> 3, (b + x) >> 3, (b - x) >> 3, (a - d) >> 3):
            pixel = buf[at] + delta
            buf[at] = pixel if 0 <= pixel <= 255 else 0 if pixel < 0 else 255
            at += 1
        at += stride - 4


def _predict_block(
    buf: bytearray,
    at: int,
    stride: int,
    size: int,
    mode: int,
    has_above: bool,
    has_left: bool,
) -> None:
    """A 16x16 luma or 8x8 chroma prediction (§12.2 and §12.3)."""
    above = at - stride
    last = at + size * stride
    if mode == _DC:
        shift = 4 if size == 16 else 3
        if has_above and has_left:
            total = sum(buf[above : above + size]) + sum(
                buf[at - 1 : last - 1 : stride]
            )
            value = (total + size) >> (shift + 1)
        elif has_above:
            value = (sum(buf[above : above + size]) + (size >> 1)) >> shift
        elif has_left:
            value = (sum(buf[at - 1 : last - 1 : stride]) + (size >> 1)) >> shift
        else:
            value = 128
        line = bytes((value,)) * size
        for row in range(at, last, stride):
            buf[row : row + size] = line
    elif mode == _V:
        line = buf[above : above + size]
        for row in range(at, last, stride):
            buf[row : row + size] = line
    elif mode == _H:
        for row in range(at, last, stride):
            buf[row : row + size] = bytes((buf[row - 1],)) * size
    else:
        line = buf[above : above + size]
        corner = buf[above - 1]
        for row in range(at, last, stride):
            buf[row : row + size] = line.translate(_add_table(buf[row - 1] - corner))


def _predict_4x4(
    buf: bytearray, at: int, stride: int, mode: int, above_right: bytes
) -> None:
    """A 4x4 subblock prediction (§12.3)."""
    up = at - stride
    if mode == _DC:
        value = (
            sum(buf[up : up + 4])
            + buf[at - 1]
            + buf[at - 1 + stride]
            + buf[at - 1 + 2 * stride]
            + buf[at - 1 + 3 * stride]
            + 4
        ) >> 3
        row = bytes((value,)) * 4
        rows = (row, row, row, row)
    elif mode == _TM:
        line = buf[up : up + 4]
        corner = buf[up - 1]
        rows = [
            line.translate(_add_table(buf[at - 1 + y * stride] - corner))
            for y in range(4)
        ]
    elif mode == _V:
        x = buf[up - 1]
        a, b, c, d = buf[up : up + 4]
        e = above_right[0]
        row = bytes(
            (
                (x + 2 * a + b + 2) >> 2,
                (a + 2 * b + c + 2) >> 2,
                (b + 2 * c + d + 2) >> 2,
                (c + 2 * d + e + 2) >> 2,
            )
        )
        rows = (row, row, row, row)
    elif mode in (_LD, _VL):
        a, b, c, d = buf[up : up + 4]
        e, f, g, h = above_right
        abc = (a + 2 * b + c + 2) >> 2
        bcd = (b + 2 * c + d + 2) >> 2
        cde = (c + 2 * d + e + 2) >> 2
        def_ = (d + 2 * e + f + 2) >> 2
        efg = (e + 2 * f + g + 2) >> 2
        fgh = (f + 2 * g + h + 2) >> 2
        if mode == _LD:
            v = bytes((abc, bcd, cde, def_, efg, fgh, (g + 3 * h + 2) >> 2))
            rows = (v[0:4], v[1:5], v[2:6], v[3:7])
        else:
            ab = (a + b + 1) >> 1
            bc = (b + c + 1) >> 1
            cd = (c + d + 1) >> 1
            de = (d + e + 1) >> 1
            rows = (
                bytes((ab, bc, cd, de)),
                bytes((abc, bcd, cde, def_)),
                bytes((bc, cd, de, efg)),
                bytes((bcd, cde, def_, fgh)),
            )
    else:
        x = buf[up - 1]
        a, b, c, d = buf[up : up + 4]
        i = buf[at - 1]
        j = buf[at - 1 + stride]
        k = buf[at - 1 + 2 * stride]
        m = buf[at - 1 + 3 * stride]
        if mode == _H:
            rows = (
                bytes(((x + 2 * i + j + 2) >> 2,)) * 4,
                bytes(((i + 2 * j + k + 2) >> 2,)) * 4,
                bytes(((j + 2 * k + m + 2) >> 2,)) * 4,
                bytes(((k + 3 * m + 2) >> 2,)) * 4,
            )
        elif mode == _HU:
            ij = (i + j + 1) >> 1
            jk = (j + k + 1) >> 1
            kl = (k + m + 1) >> 1
            ijk = (i + 2 * j + k + 2) >> 2
            jkl = (j + 2 * k + m + 2) >> 2
            kll = (k + 3 * m + 2) >> 2
            rows = (
                bytes((ij, ijk, jk, jkl)),
                bytes((jk, jkl, kl, kll)),
                bytes((kl, kll, m, m)),
                bytes((m, m, m, m)),
            )
        else:
            axi = (a + 2 * x + i + 2) >> 2
            xab = (x + 2 * a + b + 2) >> 2
            abc = (a + 2 * b + c + 2) >> 2
            bcd = (b + 2 * c + d + 2) >> 2
            ixa = (i + 2 * x + a + 2) >> 2
            jix = (j + 2 * i + x + 2) >> 2
            kji = (k + 2 * j + i + 2) >> 2
            if mode == _RD:
                lkj = (m + 2 * k + j + 2) >> 2
                v = bytes((lkj, kji, jix, axi, xab, abc, bcd))
                rows = (v[3:7], v[2:6], v[1:5], v[0:4])
            elif mode == _VR:
                xa = (x + a + 1) >> 1
                ab = (a + b + 1) >> 1
                bc = (b + c + 1) >> 1
                cd = (c + d + 1) >> 1
                rows = (
                    bytes((xa, ab, bc, cd)),
                    bytes((ixa, xab, abc, bcd)),
                    bytes((jix, xa, ab, bc)),
                    bytes((kji, ixa, xab, abc)),
                )
            else:  # _HD
                ix = (i + x + 1) >> 1
                ji = (j + i + 1) >> 1
                kj = (k + j + 1) >> 1
                lk = (m + k + 1) >> 1
                lkj = (m + 2 * k + j + 2) >> 2
                rows = (
                    bytes((ix, ixa, xab, abc)),
                    bytes((ji, jix, ix, ixa)),
                    bytes((kj, kji, ji, jix)),
                    bytes((lk, lkj, kj, kji)),
                )
    for row in rows:
        buf[at : at + 4] = row
        at += stride


def _new_plane(width: int, height: int, stride: int) -> bytearray:
    plane = bytearray(stride * (height + 1))
    plane[:stride] = b"\x7f" * stride
    plane[stride::stride] = b"\x81" * height
    return plane


# -- the loop filter (§15) --------------------------------------------------------


def _filter_simple(buf: bytearray, at: int, step: int, across: int, limit: int) -> None:
    """One edge of 16 pixels; ``at`` is the first pixel after it."""
    threshold = 2 * limit + 1
    clip = _CLIP_PIXEL
    signed = _CLIP_SIGNED
    adjust = _CLIP_ADJUST
    twice = 2 * across
    size = 16 * step
    q = at
    for p1, p0, q0, q1 in zip(
        buf[at - twice : at - twice + size : step],
        buf[at - across : at - across + size : step],
        buf[at : at + size : step],
        buf[at + across : at + across + size : step],
        strict=True,
    ):
        d = p0 - q0
        e = p1 - q1
        if 4 * (d if d >= 0 else -d) + (e if e >= 0 else -e) <= threshold:
            a = 3 * (q0 - p0) + signed[p1 - q1]
            buf[q - across] = clip[p0 + adjust[(a + 3) >> 3]]
            buf[q] = clip[q0 - adjust[(a + 4) >> 3]]
        q += step


def _filter_normal(
    buf: bytearray,
    at: int,
    step: int,
    across: int,
    count: int,
    limit: int,
    interior: int,
    variance: int,
    outer: bool,
) -> None:
    """One edge of ``count`` pixels; ``outer`` marks a macroblock edge."""
    threshold = 2 * limit + 1
    clip = _CLIP_PIXEL
    signed = _CLIP_SIGNED
    adjust = _CLIP_ADJUST
    twice = 2 * across
    thrice = 3 * across
    size = count * step
    q = at - step
    for p1, p0, q0, q1 in zip(
        buf[at - twice : at - twice + size : step],
        buf[at - across : at - across + size : step],
        buf[at : at + size : step],
        buf[at + across : at + across + size : step],
        strict=True,
    ):
        q += step
        # Test the threshold before reading further.
        d = p0 - q0
        e = p1 - q1
        if 4 * (d if d >= 0 else -d) + (e if e >= 0 else -e) > threshold:
            continue
        d = p1 - p0
        e = q1 - q0
        if d < 0:
            d = -d
        if e < 0:
            e = -e
        if d > interior or e > interior:
            continue
        p2 = buf[q - thrice]
        q2 = buf[q + twice]
        if not (
            -interior <= p2 - p1 <= interior
            and -interior <= q2 - q1 <= interior
            and -interior <= buf[q - 4 * across] - p2 <= interior
            and -interior <= buf[q + thrice] - q2 <= interior
        ):
            continue
        if d > variance or e > variance:
            a = 3 * (q0 - p0) + signed[p1 - q1]
            buf[q - across] = clip[p0 + adjust[(a + 3) >> 3]]
            buf[q] = clip[q0 - adjust[(a + 4) >> 3]]
        elif outer:
            a = signed[3 * (q0 - p0) + signed[p1 - q1]]
            # Nothing changes where a is 0: (27 * 0 + 63) >> 7 is 0.
            if a:
                first = (27 * a + 63) >> 7
                second = (18 * a + 63) >> 7
                third = (9 * a + 63) >> 7
                buf[q - thrice] = clip[p2 + third]
                buf[q - twice] = clip[p1 + second]
                buf[q - across] = clip[p0 + first]
                buf[q] = clip[q0 - first]
                buf[q + across] = clip[q1 - second]
                buf[q + twice] = clip[q2 - third]
        elif p0 != q0:
            a = 3 * (q0 - p0)
            first = adjust[(a + 4) >> 3]
            second = adjust[(a + 3) >> 3]
            third = (first + 1) >> 1
            buf[q - twice] = clip[p1 + third]
            buf[q - across] = clip[p0 + second]
            buf[q] = clip[q0 - first]
            buf[q + across] = clip[q1 - third]


def _loop_filter(
    luma: bytearray,
    chroma: tuple[bytearray, bytearray],
    luma_stride: int,
    chroma_stride: int,
    mb_width: int,
    info: list,
    simple: bool,
    report: _Counter | None,
) -> None:
    """Filter the macroblocks in raster order; ``info`` has one entry each."""
    ys = luma_stride
    cs = chroma_stride
    for index, entry in enumerate(info):
        mby, mbx = divmod(index, mb_width)
        if report is not None and not mbx % _REPORT_BLOCKS:
            report(_REPORT_BLOCKS * 64)
        if entry is None:
            continue
        (limit, interior, variance), inner = entry
        y = (16 * mby + 1) * ys + 16 * mbx + 1
        c = (8 * mby + 1) * cs + 8 * mbx + 1
        if simple:
            if mbx:
                _filter_simple(luma, y, ys, 1, limit + 4)
            if inner:
                for x in (4, 8, 12):
                    _filter_simple(luma, y + x, ys, 1, limit)
            if mby:
                _filter_simple(luma, y, 1, ys, limit + 4)
            if inner:
                for x in (4, 8, 12):
                    _filter_simple(luma, y + x * ys, 1, ys, limit)
            continue
        edge = (limit + 4, interior, variance, True)
        within = (limit, interior, variance, False)
        if mbx:
            _filter_normal(luma, y, ys, 1, 16, *edge)
            for plane in chroma:
                _filter_normal(plane, c, cs, 1, 8, *edge)
        if inner:
            for x in (4, 8, 12):
                _filter_normal(luma, y + x, ys, 1, 16, *within)
            for plane in chroma:
                _filter_normal(plane, c + 4, cs, 1, 8, *within)
        if mby:
            _filter_normal(luma, y, 1, ys, 16, *edge)
            for plane in chroma:
                _filter_normal(plane, c, 1, cs, 8, *edge)
        if inner:
            for x in (4, 8, 12):
                _filter_normal(luma, y + x * ys, 1, ys, 16, *within)
            for plane in chroma:
                _filter_normal(plane, c + 4 * cs, 1, cs, 8, *within)


# -- the frame --------------------------------------------------------------------


def _crop(plane: bytearray, stride: int, width: int, height: int) -> bytes:
    view = memoryview(plane)
    starts = range(stride + 1, stride * (height + 1), stride)
    return b"".join([view[start : start + width] for start in starts])


def decode_vp8(
    data: bytes,
    max_pixels: int,
    report: _Counter | None = None,
    *,
    loop_filter: bool = True,
) -> tuple[int, int, bytes, bytes, bytes]:
    """Decode a ``VP8 `` chunk into its width, height and Y, U and V planes.

    The chroma planes are ``(width + 1) // 2`` by ``(height + 1) // 2``.
    """
    width, height = vp8_header(data)
    if width * height > max_pixels:
        raise ImageDecodeError(
            f"WebP picture of {width}x{height} exceeds max_pixels={max_pixels}"
        )
    br, header = _parse_header(data)
    mb_width = (width + 15) >> 4
    mb_height = (height + 15) >> 4
    ys = 16 * mb_width + 5
    cs = 8 * mb_width + 1
    luma = _new_plane(mb_width, 16 * mb_height, ys)
    planes = (
        _new_plane(mb_width, 8 * mb_height, cs),
        _new_plane(mb_width, 8 * mb_height, cs),
    )
    modes_above = bytearray(4 * mb_width)  # All _DC.
    flags_above = [bytearray(9) for _ in range(mb_width)]
    blocks_by_kind: dict[tuple[int, bool], list[tuple]] = {}
    coefficients = [0] * 400
    empty = [0] * 400
    ends = [0] * 25
    info: list = []
    partitions = header.partitions
    for mby in range(mb_height):
        row = _read_modes(br, header, mb_width, modes_above)
        tokens = partitions[mby % len(partitions)]
        flags_left = bytearray(9)
        if mby:
            # Above and right of the last macroblock, its last pixel repeats.
            at = 16 * mby * ys + 16 * mb_width + 1
            luma[at : at + 4] = bytes((luma[at - 1],)) * 4
        for mbx, (segment, skip, subblocks, mode, chroma) in enumerate(row):
            if report is not None and not mbx % _REPORT_BLOCKS:
                report(_REPORT_BLOCKS * 256)
            is_4x4 = subblocks is not None
            above = flags_above[mbx]
            coded = False
            if skip:
                above[:8] = flags_left[:8] = bytes(8)
                if not is_4x4:
                    above[8] = flags_left[8] = 0
                ends[:24] = [0] * 24
            else:
                kind = (segment, is_4x4)
                blocks = blocks_by_kind.get(kind)
                if blocks is None:
                    blocks = blocks_by_kind[kind] = _blocks(header, segment, is_4x4)
                _read_tokens(tokens, blocks, coefficients, ends, above, flags_left)
                if not is_4x4:
                    _inverse_wht(coefficients)
                for i in range(24):
                    if ends[i] > 1 or coefficients[16 * i]:
                        coded = True
                        break
            tokens.check()

            strength = header.strengths[segment][is_4x4]
            info.append(None if strength is None else (strength, is_4x4 or coded))

            y = (16 * mby + 1) * ys + 16 * mbx + 1
            if subblocks is None:
                _predict_block(luma, y, ys, 16, mode, mby > 0, mbx > 0)
                if not skip:
                    for i in range(16):
                        if ends[i] > 1 or coefficients[16 * i]:
                            at = y + (i >> 2) * 4 * ys + (i & 3) * 4
                            _add_residual(luma, at, ys, coefficients, 16 * i, ends[i])
            else:
                top = y - ys + 16
                corner = luma[top : top + 4]
                for i, submode in enumerate(subblocks):
                    at = y + (i >> 2) * 4 * ys + (i & 3) * 4
                    # The right column looks above the macroblock in every row.
                    if i & 3 == 3:
                        right = corner
                    else:
                        right = luma[at - ys + 4 : at - ys + 8]
                    _predict_4x4(luma, at, ys, submode, right)
                    if not skip and (ends[i] > 1 or coefficients[16 * i]):
                        _add_residual(luma, at, ys, coefficients, 16 * i, ends[i])

            c = (8 * mby + 1) * cs + 8 * mbx + 1
            number = 16
            for plane in planes:
                _predict_block(plane, c, cs, 8, chroma, mby > 0, mbx > 0)
                for i in range(4):
                    if not skip and (ends[number] > 1 or coefficients[16 * number]):
                        at = c + (i >> 1) * 4 * cs + (i & 1) * 4
                        _add_residual(
                            plane, at, cs, coefficients, 16 * number, ends[number]
                        )
                    number += 1
            if not skip:
                coefficients[:] = empty
    br.check()

    if loop_filter and any(entry is not None for entry in info):
        _loop_filter(luma, planes, ys, cs, mb_width, info, header.simple_filter, report)
    chroma_width = (width + 1) >> 1
    chroma_height = (height + 1) >> 1
    return (
        width,
        height,
        _crop(luma, ys, width, height),
        _crop(planes[0], cs, chroma_width, chroma_height),
        _crop(planes[1], cs, chroma_width, chroma_height),
    )
