"""A Huffman JPEG decoder (ITU T.81, SOF0, SOF1 and SOF2, 8-bit samples).

The pixels are those of ``djpeg -dct int -nosmooth`` from libjpeg-turbo: the
accurate integer inverse DCT (Loeffler, Ligtenberg and Moschytz, 13-bit
constants, two passes), 16-bit fixed-point YCbCr conversion and chroma
upsampling by replication. All of it is integer arithmetic, so the result is the
same on every machine (ADR 0016). The EXIF orientation is applied on top. The
one exception is a progressive file whose scans do not deliver the low AC
coefficients at full precision: libjpeg then smooths between the blocks, and
this decoder does not.

The stages:

1. ``_Parser`` reads the markers into a frame description;
2. a sequential file: ``_decode_sequential_scan`` entropy-decodes a scan into
   blocks of dequantized coefficients, which are transformed straight away;
3. a progressive file: the four ``_decode_dc_*`` and ``_decode_ac_*`` functions
   (T.81 annex G) add each scan to a store of coefficients per component, and
   ``_transform_coefficients`` dequantizes them after the last one;
4. ``_inverse_transform`` turns one block into samples;
5. ``_to_rgba`` upsamples and converts the colour;
6. ``_orient`` applies the orientation.

The store is an ``array("h")`` in zigzag order, so it takes two bytes per
sample, and beside it one 64-bit mask per block says which coefficients are not
zero.
"""

from __future__ import annotations

import re
from array import array
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from fastenough.utils.progress import _Counter

from . import Image, ImageDecodeError

__all__ = ["decode_jpeg"]

# The natural (row-major) position of each zigzag index (T.81 figure A.6).
_NATURAL = (
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
)  # fmt: skip

# A marker inside entropy-coded data: not a stuffed zero and not a fill byte.
_MARKER = re.compile(rb"\xff[^\x00\xff]")
_FILL = re.compile(rb"\xff*")
_STUFFED_WITH_FILL = re.compile(rb"\xff+\x00")

_UNSUPPORTED_SOF = {
    0xC3: "lossless JPEG is not supported",
    0xC5: "hierarchical JPEG is not supported",
    0xC6: "hierarchical JPEG is not supported",
    0xC7: "hierarchical lossless JPEG is not supported",
    0xC9: "arithmetic-coded JPEG is not supported",
    0xCA: "arithmetic-coded progressive JPEG is not supported",
    0xCB: "arithmetic-coded lossless JPEG is not supported",
    0xCC: "arithmetic-coded JPEG is not supported",
    0xCD: "arithmetic-coded hierarchical JPEG is not supported",
    0xCE: "arithmetic-coded hierarchical JPEG is not supported",
    0xCF: "arithmetic-coded hierarchical JPEG is not supported",
    0xDE: "hierarchical JPEG is not supported",
    0xDF: "hierarchical JPEG is not supported",
}

# A Huffman table is indexed by the next 16 bits. An entry is
# ``(bits, run, value)``: the code and its extra bits together, the zero
# coefficients before this one, and the decoded value. When code and extra bits
# do not fit in 16 bits it is ``(0, run, -(code_length << 8 | size))``.
_Entry = tuple[int, int, int]
# Kinds of table. In a progressive AC scan, a symbol of size 0 with a run below
# 15 is an end-of-band run: its run is the number of extra bits, and the entry's
# value is the number of blocks, ``(1 << run) + extra bits``.
_DC, _AC, _PROGRESSIVE_AC = 0, 1, 2
_MAX_BUILT_TABLES = 8
# The run of an entry that ends the block.
_END_OF_BLOCK = 255
_INVALID: _Entry = (0, 0, 0)

# Zero bytes appended to a restart interval, more than one block can consume
# (64 codes of at most 31 bits), so that overrunning is checked once a block.
_PADDING = bytes(272)

# Far more than the 10 or so of an ordinary progressive file. A scan can make the
# decoder visit every block for a few bytes of data.
_MAX_SCANS = 100

# One zero coefficient, repeated to make a component's store.
_ZERO = array("h", [0])


@dataclass(slots=True)
class _Component:
    ident: int
    h: int
    v: int
    quant_id: int
    # Set when the component is decoded: by its scan in a sequential file,
    # after the last scan in a progressive one.
    plane: bytearray | None = None
    stride: int = 0
    # The rest is for progressive files and is set by the first DC scan.
    # ``approx[k]`` is the successive approximation bit that zigzag coefficient
    # ``k`` has reached (0 is full precision), or -1 before its first scan.
    approx: list[int] | None = None
    quant: tuple[int, ...] = ()
    # 64 coefficients per block of the padded grid, not dequantized.
    coefficients: array[int] | None = None
    # Per block, bit ``k`` is set when AC coefficient ``k`` is not zero.
    nonzero: array[int] | None = None


@dataclass(slots=True)
class _Frame:
    width: int
    height: int
    components: list[_Component]
    h_max: int
    v_max: int
    progressive: bool

    @property
    def mcus_across(self) -> int:
        return (self.width + 8 * self.h_max - 1) // (8 * self.h_max)

    @property
    def mcus_down(self) -> int:
        return (self.height + 8 * self.v_max - 1) // (8 * self.v_max)

    def size_of(self, component: _Component) -> tuple[int, int]:
        """The component's own width and height in samples (T.81 A.1.1)."""
        return (
            (self.width * component.h + self.h_max - 1) // self.h_max,
            (self.height * component.v + self.v_max - 1) // self.v_max,
        )


@dataclass(slots=True)
class _Tables:
    """What DQT, DHT and DRI have defined so far."""

    quant: dict[int, tuple[int, ...]] = field(default_factory=dict)
    # (class, id) to (code counts per length, symbols), validated on reading.
    huffman: dict[tuple[int, int], tuple[bytes, bytes]] = field(default_factory=dict)
    restart_interval: int = 0
    _built: dict[tuple[int, bytes, bytes], list[_Entry]] = field(default_factory=dict)

    def lookup(self, table_class: int, table_id: int) -> list[_Entry]:
        spec = self.huffman.get((table_class, table_id))
        if spec is None:
            kind = "AC" if table_class else "DC"
            raise ImageDecodeError(f"JPEG scan uses undefined {kind} table {table_id}")
        return self.built(table_class, *spec)

    def built(self, kind: int, counts: bytes, symbols: bytes) -> list[_Entry]:
        key = (kind, counts, symbols)
        table = self._built.get(key)
        if table is None:
            # Encoders define new tables for every progressive scan.
            if len(self._built) >= _MAX_BUILT_TABLES:
                del self._built[next(iter(self._built))]
            table = self._built[key] = _build_table(kind, counts, symbols)
        return table

    def progressive_ac(self, table_id: int) -> list[_Entry]:
        spec = self.huffman.get((_AC, table_id))
        if spec is None:
            raise ImageDecodeError(f"JPEG scan uses undefined AC table {table_id}")
        return self.built(_PROGRESSIVE_AC, *spec)


def _build_table(kind: int, counts: bytes, symbols: bytes) -> list[_Entry]:
    table = [_INVALID] * 65536
    code = 0
    index = 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            symbol = symbols[index]
            index += 1
            end_of_band = False
            if kind:
                run, size = symbol >> 4, symbol & 15
                if not size and run != 15:
                    if kind == _PROGRESSIVE_AC:
                        end_of_band = True
                        size = run
                    run = _END_OF_BLOCK
            else:
                run, size = 0, symbol
            start = code << (16 - length)
            total = length + size
            if total > 16:
                span = 1 << (16 - length)
                entry = (0, run, -(length << 8 | size))
                table[start : start + span] = [entry] * span
            else:
                span = 1 << (16 - total)
                half = (1 << size) >> 1
                for bits in range(1 << size):
                    if end_of_band:
                        value = (1 << size) + bits
                    else:
                        value = bits if bits >= half else bits - (1 << size) + 1
                    table[start : start + span] = [(total, run, value)] * span
                    start += span
            code += 1
        code <<= 1
    return table


# -- dequantized coefficients to samples -------------------------------------

# Saturation by libjpeg's rule: the level shift and clamp, over the low 10 bits.
_LIMIT = bytes(
    min(max((i if i < 512 else i - 1024) + 128, 0), 255) for i in range(1024)
)


def _inverse_transform(
    block: list[int], plane: bytearray, offset: int, stride: int
) -> None:
    """The accurate integer IDCT of one 8x8 block in natural order."""
    workspace = [0] * 64
    for column in range(8):
        x1 = block[column + 8]
        x2 = block[column + 16]
        x3 = block[column + 24]
        x4 = block[column + 32]
        x5 = block[column + 40]
        x6 = block[column + 48]
        x7 = block[column + 56]
        if not (x1 or x2 or x3 or x4 or x5 or x6 or x7):
            workspace[column::8] = [block[column] << 2] * 8
            continue
        x0 = block[column]
        z1 = (x2 + x6) * 4433
        t2 = z1 - x6 * 15137
        t3 = z1 + x2 * 6270
        t0 = (x0 + x4 << 13) + 1024
        t1 = (x0 - x4 << 13) + 1024
        e0 = t0 + t3
        e3 = t0 - t3
        e1 = t1 + t2
        e2 = t1 - t2
        z3 = x7 + x3
        z4 = x5 + x1
        z5 = (z3 + z4) * 9633
        z1 = (x7 + x1) * -7373
        z2 = (x5 + x3) * -20995
        z3 = z3 * -16069 + z5
        z4 = z4 * -3196 + z5
        o0 = x7 * 2446 + z1 + z3
        o1 = x5 * 16819 + z2 + z4
        o2 = x3 * 25172 + z2 + z3
        o3 = x1 * 12299 + z1 + z4
        workspace[column] = e0 + o3 >> 11
        workspace[column + 56] = e0 - o3 >> 11
        workspace[column + 8] = e1 + o2 >> 11
        workspace[column + 48] = e1 - o2 >> 11
        workspace[column + 16] = e2 + o1 >> 11
        workspace[column + 40] = e2 - o1 >> 11
        workspace[column + 24] = e3 + o0 >> 11
        workspace[column + 32] = e3 - o0 >> 11

    limit = _LIMIT
    for row in range(0, 64, 8):
        x0, x1, x2, x3, x4, x5, x6, x7 = workspace[row : row + 8]
        if not (x1 or x2 or x3 or x4 or x5 or x6 or x7):
            plane[offset : offset + 8] = bytes((limit[x0 + 16 >> 5 & 1023],)) * 8
            offset += stride
            continue
        z1 = (x2 + x6) * 4433
        t2 = z1 - x6 * 15137
        t3 = z1 + x2 * 6270
        t0 = (x0 + x4 << 13) + 131072
        t1 = (x0 - x4 << 13) + 131072
        e0 = t0 + t3
        e3 = t0 - t3
        e1 = t1 + t2
        e2 = t1 - t2
        z3 = x7 + x3
        z4 = x5 + x1
        z5 = (z3 + z4) * 9633
        z1 = (x7 + x1) * -7373
        z2 = (x5 + x3) * -20995
        z3 = z3 * -16069 + z5
        z4 = z4 * -3196 + z5
        o0 = x7 * 2446 + z1 + z3
        o1 = x5 * 16819 + z2 + z4
        o2 = x3 * 25172 + z2 + z3
        o3 = x1 * 12299 + z1 + z4
        plane[offset : offset + 8] = bytes(
            (
                limit[e0 + o3 >> 18 & 1023],
                limit[e1 + o2 >> 18 & 1023],
                limit[e2 + o1 >> 18 & 1023],
                limit[e3 + o0 >> 18 & 1023],
                limit[e3 - o0 >> 18 & 1023],
                limit[e2 - o1 >> 18 & 1023],
                limit[e1 - o2 >> 18 & 1023],
                limit[e0 - o3 >> 18 & 1023],
            )
        )
        offset += stride


# -- entropy data ------------------------------------------------------------


def _unstuff(raw: bytes) -> bytes:
    """A restart interval without its stuffed zeros and fill bytes."""
    if b"\xff\xff" in raw:
        return _STUFFED_WITH_FILL.sub(b"\xff", raw)
    return raw.replace(b"\xff\x00", b"\xff")


def _check_end(number: int, intervals: list[bytes], unused_bits: int) -> None:
    """Reject whole bytes left over in an interval that a restart marker ends.

    Some encoders pad the end of a scan. Every block has been decoded by then, so
    like libjpeg we ignore the rest, although it can also be a sign of
    corruption. Before a restart marker it stays an error.
    """
    if number + 1 < len(intervals) and unused_bits >= 8:
        raise ImageDecodeError(
            "corrupt JPEG data: extraneous bytes before a restart marker"
        )


# -- a sequential scan --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Unit:
    """One block of an MCU: its tables and where its samples go."""

    predictor: int
    dc: list[_Entry]
    ac: list[_Entry]
    quant: tuple[int, ...]
    plane: bytearray
    stride: int
    offset: int
    step_x: int
    step_y: int


def _slices(
    first: int, stop: int, size: int, report: _Counter | None
) -> Iterator[range]:
    """``range(first, stop)`` in pieces of ``size``, with a report after each.

    Looping over the pieces costs nothing per item.
    """
    if report is None:
        yield range(first, stop)
        return
    for start in range(first, stop, size):
        part = range(start, min(start + size, stop))
        yield part
        report(len(part))


def _decode_sequential_scan(
    intervals: list[bytes],
    units: list[_Unit],
    mcu_count: int,
    mcus_across: int,
    restart_interval: int,
    report: _Counter | None = None,
) -> None:
    """Decode every MCU of a scan, one item of ``intervals`` per restart interval.

    Each block is dequantized while it is decoded and transformed straight away.
    """
    natural = _NATURAL
    from_bytes = int.from_bytes
    transform = _inverse_transform
    per_interval = restart_interval or mcu_count
    for number, first in enumerate(range(0, mcu_count, per_interval)):
        raw = _unstuff(intervals[number])
        data = raw + _PADDING
        limit = len(raw) * 8
        # ``buffer`` holds ``count`` unread bits in its low end.
        buffer = count = position = 0
        predictors = [0, 0, 0, 0]
        stop = min(first + per_interval, mcu_count)
        for mcus in _slices(first, stop, mcus_across, report):
            for mcu in mcus:
                row, column = divmod(mcu, mcus_across)
                for unit in units:
                    quant = unit.quant
                    if count < 32:
                        buffer = (buffer & (1 << count) - 1) << 64 | from_bytes(
                            data[position : position + 8], "big"
                        )
                        position += 8
                        count += 64
                    bits, _, value = unit.dc[buffer >> count - 16 & 65535]
                    if bits:
                        count -= bits
                    else:
                        if not value:
                            raise ImageDecodeError(
                                "corrupt JPEG data: bad Huffman code"
                            )
                        length, size = divmod(-value, 256)
                        count -= length + size
                        value = buffer >> count & (1 << size) - 1
                        if value < 1 << size - 1:
                            value -= (1 << size) - 1
                    slot = unit.predictor
                    dc = predictors[slot] = predictors[slot] + value

                    block = None
                    ac = unit.ac
                    k = 1
                    while k < 64:
                        if count < 32:
                            buffer = (buffer & (1 << count) - 1) << 64 | from_bytes(
                                data[position : position + 8], "big"
                            )
                            position += 8
                            count += 64
                        bits, run, value = ac[buffer >> count - 16 & 65535]
                        if bits:
                            count -= bits
                        else:
                            if not value:
                                raise ImageDecodeError(
                                    "corrupt JPEG data: bad Huffman code"
                                )
                            length, size = divmod(-value, 256)
                            count -= length + size
                            value = buffer >> count & (1 << size) - 1
                            if value < 1 << size - 1:
                                value -= (1 << size) - 1
                        k += run
                        if k > 63:
                            if run != _END_OF_BLOCK:
                                raise ImageDecodeError(
                                    "corrupt JPEG data: coefficient position past 63"
                                )
                            break
                        if value:
                            if block is None:
                                block = [0] * 64
                            block[natural[k]] = value * quant[k]
                        k += 1

                    if position * 8 - count > limit:
                        raise ImageDecodeError("truncated or corrupt JPEG data")
                    stride = unit.stride
                    offset = unit.offset + row * unit.step_y + column * unit.step_x
                    plane = unit.plane
                    if block is None:
                        # Only the DC coefficient: the block is one flat colour.
                        samples = bytes((_LIMIT[dc * quant[0] + 4 >> 3 & 1023],)) * 8
                        for start in range(offset, offset + 8 * stride, stride):
                            plane[start : start + 8] = samples
                    else:
                        block[0] = dc * quant[0]
                        transform(block, plane, offset, stride)
        _check_end(number, intervals, limit - (position * 8 - count))


# -- progressive scans (T.81 annex G) ----------------------------------------


@dataclass(frozen=True, slots=True)
class _DCUnit:
    """One block of an MCU of a DC scan, and where its coefficient goes."""

    predictor: int
    table: list[_Entry]
    coefficients: array[int]
    offset: int
    step_x: int
    step_y: int


def _decode_dc_first(
    intervals: list[bytes],
    units: list[_DCUnit],
    mcu_count: int,
    mcus_across: int,
    restart_interval: int,
    low: int,
    report: _Counter | None = None,
) -> None:
    from_bytes = int.from_bytes
    per_interval = restart_interval or mcu_count
    for number, first in enumerate(range(0, mcu_count, per_interval)):
        raw = _unstuff(intervals[number])
        data = raw + _PADDING
        limit = len(raw) * 8
        buffer = count = position = 0
        predictors = [0, 0, 0, 0]
        stop = min(first + per_interval, mcu_count)
        for mcus in _slices(first, stop, mcus_across, report):
            for mcu in mcus:
                row, column = divmod(mcu, mcus_across)
                for unit in units:
                    if count < 32:
                        buffer = (buffer & (1 << count) - 1) << 64 | from_bytes(
                            data[position : position + 8], "big"
                        )
                        position += 8
                        count += 64
                    bits, _, value = unit.table[buffer >> count - 16 & 65535]
                    if bits:
                        count -= bits
                    else:
                        if not value:
                            raise ImageDecodeError(
                                "corrupt JPEG data: bad Huffman code"
                            )
                        length, size = divmod(-value, 256)
                        count -= length + size
                        value = buffer >> count & (1 << size) - 1
                        if value < 1 << size - 1:
                            value -= (1 << size) - 1
                    slot = unit.predictor
                    dc = predictors[slot] = predictors[slot] + value
                    unit.coefficients[
                        unit.offset + row * unit.step_y + column * unit.step_x
                    ] = dc << low
                if position * 8 - count > limit:
                    raise ImageDecodeError("truncated or corrupt JPEG data")
        _check_end(number, intervals, limit - (position * 8 - count))


def _decode_dc_refinement(
    intervals: list[bytes],
    units: list[_DCUnit],
    mcu_count: int,
    mcus_across: int,
    restart_interval: int,
    low: int,
    report: _Counter | None = None,
) -> None:
    """Add one raw bit to the DC coefficient of every block."""
    bit = 1 << low
    per_interval = restart_interval or mcu_count
    for number, first in enumerate(range(0, mcu_count, per_interval)):
        raw = _unstuff(intervals[number])
        last = min(first + per_interval, mcu_count)
        used = (last - first) * len(units)
        if used > len(raw) * 8:
            raise ImageDecodeError("truncated or corrupt JPEG data")
        index = 0
        for mcus in _slices(first, last, mcus_across, report):
            for mcu in mcus:
                row, column = divmod(mcu, mcus_across)
                for unit in units:
                    if raw[index >> 3] & 128 >> (index & 7):
                        unit.coefficients[
                            unit.offset + row * unit.step_y + column * unit.step_x
                        ] |= bit
                    index += 1
        _check_end(number, intervals, len(raw) * 8 - used)


@dataclass(frozen=True, slots=True)
class _Band:
    """What an AC scan works on: the blocks and coefficients of one component.

    The scan covers ``count`` blocks, ``across`` to a row, and each row of the
    store is ``padding`` blocks longer. ``first`` to ``last`` are zigzag
    positions, and ``low`` is the successive approximation bit.
    """

    table: list[_Entry]
    coefficients: array[int]
    nonzero: array[int]
    across: int
    padding: int
    count: int
    first: int
    last: int
    low: int


def _decode_ac_first(
    intervals: list[bytes],
    band: _Band,
    restart_interval: int,
    report: _Counter | None = None,
) -> None:
    from_bytes = int.from_bytes
    table, coefficients, nonzero = band.table, band.coefficients, band.nonzero
    across, padding, total = band.across, band.padding, band.count
    start, end = band.first, band.last
    scale = 1 << band.low
    per_interval = restart_interval or total
    for number, first in enumerate(range(0, total, per_interval)):
        raw = _unstuff(intervals[number])
        data = raw + _PADDING
        limit = len(raw) * 8
        buffer = count = position = 0
        # Blocks still to come in which the band is all zero.
        run_of_blocks = 0
        mcu = first
        last = min(first + per_interval, total)
        for part in _slices(first, last, across, report):
            stop = part.stop
            while mcu < stop:
                if run_of_blocks:
                    skipped = min(run_of_blocks, stop - mcu)
                    mcu += skipped
                    run_of_blocks -= skipped
                    continue
                block = mcu + mcu // across * padding
                base = block * 64
                mask = 0
                k = start
                while k <= end:
                    if count < 32:
                        buffer = (buffer & (1 << count) - 1) << 64 | from_bytes(
                            data[position : position + 8], "big"
                        )
                        position += 8
                        count += 64
                    bits, run, value = table[buffer >> count - 16 & 65535]
                    if bits:
                        count -= bits
                    else:
                        if not value:
                            raise ImageDecodeError(
                                "corrupt JPEG data: bad Huffman code"
                            )
                        length, size = divmod(-value, 256)
                        count -= length + size
                        value = buffer >> count & (1 << size) - 1
                        if run == _END_OF_BLOCK:
                            value += 1 << size
                        elif value < 1 << size - 1:
                            value -= (1 << size) - 1
                    k += run
                    if k > end:
                        if run != _END_OF_BLOCK:
                            raise ImageDecodeError(
                                "corrupt JPEG data: coefficient position past the band"
                            )
                        run_of_blocks = value - 1
                        break
                    if value:
                        coefficients[base + k] = value * scale
                        mask |= 1 << k
                    k += 1
                if mask:
                    nonzero[block] |= mask
                if position * 8 - count > limit:
                    raise ImageDecodeError("truncated or corrupt JPEG data")
                mcu += 1
        if run_of_blocks:
            raise ImageDecodeError(
                "corrupt JPEG data: end-of-band run past the last block"
            )
        _check_end(number, intervals, limit - (position * 8 - count))


def _decode_ac_refinement(
    intervals: list[bytes],
    band: _Band,
    restart_interval: int,
    report: _Counter | None = None,
) -> None:
    """Add one bit of precision to a band (T.81 G.1.2.3).

    Every coefficient that is already nonzero takes one correction bit, as the
    decoding passes over it, also inside an end-of-band run. The runs of the
    Huffman symbols count only the zero coefficients. Both kinds are picked out
    of the block's mask.
    """
    from_bytes = int.from_bytes
    table, coefficients, nonzero = band.table, band.coefficients, band.nonzero
    across, padding, total = band.across, band.padding, band.count
    whole = (1 << band.last + 1) - (1 << band.first)
    step = 1 << band.low
    per_interval = restart_interval or total
    for number, first in enumerate(range(0, total, per_interval)):
        raw = _unstuff(intervals[number])
        data = raw + _PADDING
        limit = len(raw) * 8
        buffer = count = position = 0
        run_of_blocks = 0
        stop = min(first + per_interval, total)
        for mcus in _slices(first, stop, across, report):
            for mcu in mcus:
                block = mcu + mcu // across * padding
                mask = nonzero[block]
                # The positions of the band not yet passed.
                rest = whole
                added = 0
                if run_of_blocks:
                    if not mask & whole:
                        run_of_blocks -= 1
                        continue
                else:
                    while rest:
                        if count < 32:
                            buffer = (buffer & (1 << count) - 1) << 64 | from_bytes(
                                data[position : position + 8], "big"
                            )
                            position += 8
                            count += 64
                        bits, run, value = table[buffer >> count - 16 & 65535]
                        if bits:
                            count -= bits
                        else:
                            if not value:
                                raise ImageDecodeError(
                                    "corrupt JPEG data: bad Huffman code"
                                )
                            length, size = divmod(-value, 256)
                            count -= length + size
                            value = buffer >> count & (1 << size) - 1
                            if run == _END_OF_BLOCK:
                                value += 1 << size
                            elif value < 1 << size - 1:
                                value -= (1 << size) - 1
                        if run == _END_OF_BLOCK:
                            run_of_blocks = value
                            break
                        # A size above 1 gives a magnitude above 1.
                        if value and value != 1 and value != -1:
                            raise ImageDecodeError(
                                "corrupt JPEG data: refinement symbol of size above 1"
                            )
                        zeros = rest & ~mask
                        while run and zeros:
                            zeros &= zeros - 1
                            run -= 1
                        target = zeros & -zeros
                        if not target:
                            raise ImageDecodeError(
                                "corrupt JPEG data: coefficient position past the band"
                            )
                        passed = rest & mask & target - 1
                        if passed:
                            if count < 64:
                                buffer = (buffer & (1 << count) - 1) << 64 | from_bytes(
                                    data[position : position + 8], "big"
                                )
                                position += 8
                                count += 64
                            while passed:
                                lowest = passed & -passed
                                passed -= lowest
                                count -= 1
                                if buffer >> count & 1:
                                    index = block * 64 + lowest.bit_length() - 1
                                    old = coefficients[index]
                                    coefficients[index] = (
                                        old + step if old > 0 else old - step
                                    )
                        if value:
                            coefficients[block * 64 + target.bit_length() - 1] = (
                                value * step
                            )
                            added |= target
                        rest &= -(target << 1)
                if run_of_blocks:
                    run_of_blocks -= 1
                    passed = rest & mask
                    if passed:
                        if count < 64:
                            buffer = (buffer & (1 << count) - 1) << 64 | from_bytes(
                                data[position : position + 8], "big"
                            )
                            position += 8
                            count += 64
                        while passed:
                            lowest = passed & -passed
                            passed -= lowest
                            count -= 1
                            if buffer >> count & 1:
                                index = block * 64 + lowest.bit_length() - 1
                                old = coefficients[index]
                                coefficients[index] = (
                                    old + step if old > 0 else old - step
                                )
                if added:
                    nonzero[block] = mask | added
                if position * 8 - count > limit:
                    raise ImageDecodeError("truncated or corrupt JPEG data")
        if run_of_blocks:
            raise ImageDecodeError(
                "corrupt JPEG data: end-of-band run past the last block"
            )
        _check_end(number, intervals, limit - (position * 8 - count))


def _transform_coefficients(frame: _Frame, report: _Counter | None = None) -> None:
    """Dequantize and transform the stored blocks of a progressive file."""
    natural = _NATURAL
    for component in frame.components:
        coefficients, nonzero = component.coefficients, component.nonzero
        assert coefficients is not None
        assert nonzero is not None
        quant = component.quant
        own_width, own_height = frame.size_of(component)
        blocks_across = frame.mcus_across * component.h
        stride = blocks_across * 8
        plane = bytearray(stride * frame.mcus_down * component.v * 8)
        for row in range((own_height + 7) // 8):
            if report is not None:
                report()
            for column in range((own_width + 7) // 8):
                index = row * blocks_across + column
                base = index * 64
                offset = row * 8 * stride + column * 8
                dc = coefficients[base] * quant[0]
                mask = nonzero[index]
                if not mask:
                    samples = bytes((_LIMIT[dc + 4 >> 3 & 1023],)) * 8
                    for start in range(offset, offset + 8 * stride, stride):
                        plane[start : start + 8] = samples
                    continue
                block = [0] * 64
                block[0] = dc
                while mask:
                    lowest = mask & -mask
                    mask -= lowest
                    k = lowest.bit_length() - 1
                    block[natural[k]] = coefficients[base + k] * quant[k]
                _inverse_transform(block, plane, offset, stride)
        component.plane = plane
        component.stride = stride
        component.coefficients = component.nonzero = None


# -- markers -----------------------------------------------------------------


class _Parser:
    def __init__(
        self, data: bytes, max_pixels: int, report: _Counter | None = None
    ) -> None:
        self.report = report
        self.data = data
        self.max_pixels = max_pixels
        self.tables = _Tables()
        self.frame: _Frame | None = None
        self.scanned = False
        self.scan_count = 0
        self.jfif = False
        self.adobe_transform: int | None = None
        self.orientation: int | None = None

    @property
    def complete(self) -> bool:
        """Whether every component of the frame has been in a scan.

        In a progressive file, that is its first DC scan, and later scans may
        still be missing.
        """
        frame = self.frame
        if frame is None:
            return False
        if frame.progressive:
            return all(c.approx is not None for c in frame.components)
        return all(c.plane is not None for c in frame.components)

    def parse(self) -> _Frame:
        data = self.data
        size = len(data)
        if not data.startswith(b"\xff\xd8"):
            raise ImageDecodeError("not a JPEG file: no SOI marker")
        position = 2
        end_marker = False
        while True:
            fill = _FILL.match(data, position)
            assert fill is not None
            after = fill.end()
            if after >= size:
                break
            if after == position:
                raise ImageDecodeError(f"expected a JPEG marker at byte {position}")
            marker = data[after]
            position = after + 1
            if marker == 0xD9:
                end_marker = True
                break
            if marker == 0x01 or 0xD0 <= marker <= 0xD7:
                continue
            if marker == 0xD8:
                raise ImageDecodeError("JPEG has a second SOI marker")
            if marker < 0xC0:
                raise ImageDecodeError(f"invalid JPEG marker FF{marker:02X}")
            if marker in _UNSUPPORTED_SOF:
                raise ImageDecodeError(_UNSUPPORTED_SOF[marker])
            end = position + int.from_bytes(data[position : position + 2], "big")
            if position + 2 > size or end > size:
                if self.complete:
                    break  # cut off after the image data, like a missing EOI
                raise ImageDecodeError("truncated JPEG segment")
            if end < position + 2:
                raise ImageDecodeError("invalid JPEG segment length")
            body = data[position + 2 : end]
            position = end
            if marker == 0xDA:
                position = self._scan(body, end)
            else:
                self._segment(marker, body)
        if self.frame is None or not self.complete:
            raise ImageDecodeError(
                "JPEG has no image"
                if not self.scanned
                else "truncated JPEG: a component is in no scan"
            )
        if self.frame.progressive:
            # A file cut between two scans looks like one of lower quality, so
            # without EOI it must have everything.
            if not end_marker and any(
                any(c.approx or ()) for c in self.frame.components
            ):
                raise ImageDecodeError(
                    "truncated JPEG: the progressive scans are incomplete"
                )
            _transform_coefficients(self.frame, self.report)
        return self.frame

    def _segment(self, marker: int, body: bytes) -> None:
        if marker in (0xC0, 0xC1, 0xC2):
            self._frame_header(body, progressive=marker == 0xC2)
        elif marker == 0xC4:
            self._huffman_tables(body)
        elif marker == 0xDB:
            self._quant_tables(body)
        elif marker == 0xDD:
            if len(body) != 2:
                raise ImageDecodeError("invalid JPEG DRI segment")
            self.tables.restart_interval = int.from_bytes(body, "big")
        elif self.scanned:
            return  # application data counts only before the first scan
        elif marker == 0xE0:
            if len(body) >= 14 and body.startswith(b"JFIF\0"):
                self.jfif = True
        elif marker == 0xE1:
            if self.orientation is None and body.startswith(b"Exif\0\0"):
                self.orientation = _exif_orientation(body[6:])
        elif marker == 0xEE and len(body) >= 12 and body.startswith(b"Adobe"):
            self.adobe_transform = body[11]

    def _frame_header(self, body: bytes, *, progressive: bool) -> None:
        if self.frame is not None:
            raise ImageDecodeError("JPEG has a second SOF marker")
        if len(body) < 6:
            raise ImageDecodeError("truncated JPEG SOF segment")
        precision = body[0]
        height = int.from_bytes(body[1:3], "big")
        width = int.from_bytes(body[3:5], "big")
        count = body[5]
        if precision != 8:
            raise ImageDecodeError(f"{precision}-bit JPEG is not supported")
        if height == 0:
            raise ImageDecodeError(
                "JPEG height 0, to be set by a DNL marker, is not supported"
            )
        if width == 0:
            raise ImageDecodeError("JPEG width is 0")
        if width * height > self.max_pixels:
            raise ImageDecodeError(
                f"JPEG dimensions {width}x{height} exceed max_pixels={self.max_pixels}"
            )
        if count not in (1, 3, 4):
            raise ImageDecodeError(f"JPEG with {count} components is not supported")
        if len(body) != 6 + 3 * count:
            raise ImageDecodeError("invalid JPEG SOF segment length")
        components: list[_Component] = []
        for offset in range(6, len(body), 3):
            ident, sampling, quant_id = body[offset : offset + 3]
            h, v = sampling >> 4, sampling & 15
            if not (1 <= h <= 4 and 1 <= v <= 4):
                raise ImageDecodeError(f"invalid JPEG sampling factors {h}x{v}")
            if quant_id > 3:
                raise ImageDecodeError(f"invalid JPEG quantization table id {quant_id}")
            if any(c.ident == ident for c in components):
                raise ImageDecodeError(f"duplicate JPEG component id {ident}")
            components.append(_Component(ident, h, v, quant_id))
        self.frame = _Frame(
            width,
            height,
            components,
            max(c.h for c in components),
            max(c.v for c in components),
            progressive,
        )

    def _quant_tables(self, body: bytes) -> None:
        offset = 0
        while offset < len(body):
            precision, table_id = body[offset] >> 4, body[offset] & 15
            offset += 1
            if precision > 1 or table_id > 3:
                raise ImageDecodeError("invalid JPEG DQT precision or table id")
            end = offset + 64 * (precision + 1)
            if end > len(body):
                raise ImageDecodeError("truncated JPEG DQT segment")
            if precision:
                values = tuple(
                    body[i] << 8 | body[i + 1] for i in range(offset, end, 2)
                )
            else:
                values = tuple(body[offset:end])
            self.tables.quant[table_id] = values
            offset = end

    def _huffman_tables(self, body: bytes) -> None:
        offset = 0
        while offset < len(body):
            table_class, table_id = body[offset] >> 4, body[offset] & 15
            if table_class > 1 or table_id > 3:
                raise ImageDecodeError("invalid JPEG DHT class or table id")
            counts = body[offset + 1 : offset + 17]
            offset += 17
            total = sum(counts)
            symbols = body[offset : offset + total]
            if len(counts) != 16 or total > 256 or len(symbols) != total:
                raise ImageDecodeError("invalid or truncated JPEG DHT segment")
            offset += total
            code = 0
            for length, number in enumerate(counts, 1):
                code += number
                if code > 1 << length:
                    raise ImageDecodeError("oversubscribed JPEG Huffman table")
                code <<= 1
            if not table_class and any(symbol > 15 for symbol in symbols):
                raise ImageDecodeError("invalid JPEG DC Huffman symbol")
            self.tables.huffman[table_class, table_id] = (counts, symbols)

    def _scan(self, header: bytes, start: int) -> int:
        """Decode the scan whose data begins at ``start``; return where it ends."""
        frame = self.frame
        if frame is None:
            raise ImageDecodeError("JPEG SOS marker before SOF")
        count = header[0] if header else 0
        if not 1 <= count <= 4 or len(header) != 4 + 2 * count:
            raise ImageDecodeError("invalid JPEG SOS segment")
        selected: list[tuple[_Component, int, int]] = []
        for offset in range(1, 1 + 2 * count, 2):
            ident, table_ids = header[offset], header[offset + 1]
            for component in frame.components:
                if component.ident == ident:
                    break
            else:
                raise ImageDecodeError(f"JPEG scan of unknown component {ident}")
            if component.plane is not None or any(
                component is other for other, _, _ in selected
            ):
                raise ImageDecodeError(f"JPEG component {ident} is in two scans")
            if table_ids >> 4 > 3 or table_ids & 15 > 3:
                raise ImageDecodeError("invalid JPEG Huffman table id in SOS")
            selected.append((component, table_ids >> 4, table_ids & 15))
        if frame.progressive:
            return self._progressive_scan(frame, selected, header[-3:], start)

        # A scan of one component is not interleaved: its MCU is one block.
        if count == 1:
            own_width, own_height = frame.size_of(selected[0][0])
            across = (own_width + 7) // 8
            mcu_count = across * ((own_height + 7) // 8)
            blocks = mcu_count
        else:
            across = frame.mcus_across
            mcu_count = across * frame.mcus_down
            per_mcu = sum(c.h * c.v for c, _, _ in selected)
            if per_mcu > 10:
                raise ImageDecodeError(f"JPEG MCU of {per_mcu} blocks, at most 10")
            blocks = mcu_count * per_mcu

        restart = self.tables.restart_interval
        intervals, end = _split_scan(
            self.data, start, (mcu_count + restart - 1) // restart if restart else 1
        )
        # A block takes at least two bits: fail before allocating for it.
        if sum(map(len, intervals)) * 4 < blocks:
            raise ImageDecodeError("truncated JPEG: too little data for the scan")

        units: list[_Unit] = []
        for slot, (component, dc_id, ac_id) in enumerate(selected):
            quant = self.tables.quant.get(component.quant_id)
            if quant is None:
                raise ImageDecodeError(
                    f"JPEG scan uses undefined quantization table {component.quant_id}"
                )
            dc = self.tables.lookup(0, dc_id)
            ac = self.tables.lookup(1, ac_id)
            stride = frame.mcus_across * component.h * 8
            plane = bytearray(stride * frame.mcus_down * component.v * 8)
            component.plane = plane
            component.stride = stride
            h, v = (1, 1) if count == 1 else (component.h, component.v)
            units.extend(
                _Unit(
                    slot,
                    dc,
                    ac,
                    quant,
                    plane,
                    stride,
                    by * 8 * stride + bx * 8,
                    h * 8,
                    v * 8 * stride,
                )
                for by in range(v)
                for bx in range(h)
            )
        self.scanned = True
        _decode_sequential_scan(
            intervals, units, mcu_count, across, restart, self.report
        )
        return end

    def _progressive_scan(
        self,
        frame: _Frame,
        selected: list[tuple[_Component, int, int]],
        parameters: bytes,
        start: int,
    ) -> int:
        first, last = parameters[0], parameters[1]
        high, low = parameters[2] >> 4, parameters[2] & 15
        count = len(selected)
        self.scan_count += 1
        if self.scan_count > _MAX_SCANS:
            raise ImageDecodeError(f"JPEG has more than {_MAX_SCANS} scans")
        if first > last or last > 63 or (not first and last):
            raise ImageDecodeError(
                f"invalid JPEG progressive band: Ss={first}, Se={last}"
            )
        if first and count > 1:
            raise ImageDecodeError("JPEG AC scan of more than one component")
        if low > 13 or (high and high != low + 1):
            raise ImageDecodeError(
                f"invalid JPEG successive approximation: Ah={high}, Al={low}"
            )
        # A first scan needs coefficients that have not arrived, a refinement
        # the precision that its Ah names.
        expected = high or -1
        for component, _, _ in selected:
            approx = component.approx
            if first and approx is None:
                raise ImageDecodeError(
                    f"JPEG AC scan of component {component.ident} before its DC scan"
                )
            reached = [-1] if approx is None else approx[first : last + 1]
            if any(bit != expected for bit in reached):
                raise ImageDecodeError(
                    "invalid JPEG progression: "
                    + (
                        "a refinement scan does not follow on"
                        if high
                        else "a coefficient has two first scans"
                    )
                )

        # A scan of one component is not interleaved: its MCU is one block.
        if count == 1:
            own_width, own_height = frame.size_of(selected[0][0])
            across = (own_width + 7) // 8
            mcu_count = across * ((own_height + 7) // 8)
            blocks = mcu_count
        else:
            across = frame.mcus_across
            mcu_count = across * frame.mcus_down
            per_mcu = sum(c.h * c.v for c, _, _ in selected)
            if per_mcu > 10:
                raise ImageDecodeError(f"JPEG MCU of {per_mcu} blocks, at most 10")
            blocks = mcu_count * per_mcu

        restart = self.tables.restart_interval
        intervals, end = _split_scan(
            self.data, start, (mcu_count + restart - 1) // restart if restart else 1
        )
        # A DC scan takes at least a bit per block, and each component starts
        # with one: fail before allocating its store. An AC scan can cover
        # 32,767 blocks with a few bits.
        if not first and sum(map(len, intervals)) * 8 < blocks:
            raise ImageDecodeError("truncated JPEG: too little data for the scan")

        self.scanned = True
        try:
            if first:
                component, _, ac_id = selected[0]
                table = self.tables.progressive_ac(ac_id)
                assert component.coefficients is not None
                assert component.nonzero is not None
                band = _Band(
                    table,
                    component.coefficients,
                    component.nonzero,
                    across,
                    frame.mcus_across * component.h - across,
                    mcu_count,
                    first,
                    last,
                    low,
                )
                decode = _decode_ac_refinement if high else _decode_ac_first
                decode(intervals, band, restart, self.report)
            else:
                units = self._dc_units(frame, selected, high)
                decode_dc = _decode_dc_refinement if high else _decode_dc_first
                decode_dc(
                    intervals, units, mcu_count, across, restart, low, self.report
                )
        except OverflowError:
            raise ImageDecodeError(
                "corrupt JPEG data: coefficient out of range"
            ) from None

        for component, _, _ in selected:
            assert component.approx is not None
            component.approx[first : last + 1] = [low] * (last + 1 - first)
        return end

    def _dc_units(
        self,
        frame: _Frame,
        selected: list[tuple[_Component, int, int]],
        high: int,
    ) -> list[_DCUnit]:
        """The blocks of an MCU of a DC scan, allocating stores in a first scan."""
        # A refinement is raw bits, without a table.
        tables = [
            [] if high else self.tables.lookup(_DC, dc_id) for _, dc_id, _ in selected
        ]
        if not high:
            for component, _, _ in selected:
                quant = self.tables.quant.get(component.quant_id)
                if quant is None:
                    raise ImageDecodeError(
                        "JPEG scan uses undefined quantization table "
                        f"{component.quant_id}"
                    )
                component.quant = quant
                blocks = frame.mcus_across * component.h * frame.mcus_down * component.v
                component.coefficients = _ZERO * (blocks * 64)
                component.nonzero = array("Q", [0]) * blocks
                component.approx = [-1] * 64

        units: list[_DCUnit] = []
        for slot, ((component, _, _), table) in enumerate(
            zip(selected, tables, strict=True)
        ):
            coefficients = component.coefficients
            assert coefficients is not None
            stride = frame.mcus_across * component.h * 64
            h, v = (1, 1) if len(selected) == 1 else (component.h, component.v)
            units.extend(
                _DCUnit(
                    slot,
                    table,
                    coefficients,
                    by * stride + bx * 64,
                    h * 64,
                    v * stride,
                )
                for by in range(v)
                for bx in range(h)
            )
        return units


def _split_scan(data: bytes, start: int, expected: int) -> tuple[list[bytes], int]:
    """Cut the entropy data at ``start`` at its restart markers.

    Returns the ``expected`` restart intervals and the position of the marker
    that ends the scan. The markers must count from RST0 up, modulo 8.
    """
    intervals: list[bytes] = []
    end = len(data)
    for match in _MARKER.finditer(data, start):
        marker = data[match.start() + 1]
        if not 0xD0 <= marker <= 0xD7:
            end = match.start()
            break
        if len(intervals) < expected - 1 and marker != 0xD0 + len(intervals) % 8:
            raise ImageDecodeError("corrupt JPEG: misnumbered restart marker")
        intervals.append(data[start : match.start()].rstrip(b"\xff"))
        start = match.end()
    intervals.append(data[start:end].rstrip(b"\xff"))
    if len(intervals) < expected:
        raise ImageDecodeError("truncated or corrupt JPEG: missing restart marker")
    # A marker after the last MCU is harmless, data after it is not.
    if any(intervals[expected:]):
        raise ImageDecodeError("corrupt JPEG: unexpected restart marker")
    del intervals[expected:]
    return intervals, end


def _exif_orientation(tiff: bytes) -> int:
    """Tag 0x0112 of the first IFD, or 1 when absent or malformed."""
    order = {b"II": "little", b"MM": "big"}.get(tiff[:2])
    if order is None:
        return 1

    def number(offset: int, size: int) -> int:
        piece = tiff[offset : offset + size]
        return int.from_bytes(piece, order) if len(piece) == size else -1

    if number(2, 2) != 42:
        return 1
    ifd = number(4, 4)
    if ifd < 8:
        return 1
    for index in range(number(ifd, 2)):
        entry = ifd + 2 + 12 * index
        tag = number(entry, 2)
        if tag < 0:
            break
        if tag == 0x0112:
            value = number(entry + 8, 2)
            short = number(entry + 2, 2) == 3 and number(entry + 4, 4) == 1
            return value if short and 1 <= value <= 8 else 1
    return 1


# -- upsampling and colour ---------------------------------------------------

# ITU-R BT.601 YCbCr to RGB in 16-bit fixed point.
_CR_R = tuple((91881 * (i - 128) + 32768) >> 16 for i in range(256))
_CB_B = tuple((116130 * (i - 128) + 32768) >> 16 for i in range(256))
_CR_G = tuple(-46802 * (i - 128) for i in range(256))
_CB_G = tuple(-22554 * (i - 128) + 32768 for i in range(256))
# Indexed by -256..511; a negative index reads the zeros at the end.
_CLAMP = bytes(range(256)) + b"\xff" * 256 + bytes(256)


def _rows(frame: _Frame, component: _Component) -> Callable[[int], bytes]:
    """A function giving a component's samples for one row of the image."""
    plane = component.plane
    assert plane is not None
    width = frame.width
    h, v = component.h, component.v
    h_max, v_max = frame.h_max, frame.v_max
    stride = component.stride
    own_width = frame.size_of(component)[0]
    # Only ratios that do not divide need a table of source columns.
    columns = None if h_max % h == 0 else [x * h // h_max for x in range(width)]

    def row(y: int) -> bytes:
        start = y * v // v_max * stride
        samples = plane[start : start + own_width]
        if columns is not None:
            return bytes(map(samples.__getitem__, columns))
        factor = h_max // h
        if factor == 1:
            return bytes(samples)
        wide = bytearray(own_width * factor)
        for i in range(factor):
            wide[i::factor] = samples
        return bytes(wide[:width])

    return row


def _color_space(parser: _Parser, frame: _Frame) -> str:
    """The colour space by libjpeg's rules."""
    transform = parser.adobe_transform
    if len(frame.components) == 1:
        return "grey"
    if len(frame.components) == 4:
        return "ycck" if transform == 2 else "cmyk"
    if parser.jfif:
        return "ycbcr"
    if transform is not None:
        return "rgb" if transform == 0 else "ycbcr"
    ids = bytes(c.ident for c in frame.components)
    return "rgb" if ids == b"RGB" else "ycbcr"


def _to_rgba(
    frame: _Frame, space: str, adobe: bool, report: _Counter | None = None
) -> bytearray:
    width, height = frame.width, frame.height
    rgba = bytearray(b"\xff") * (width * height * 4)
    sources = [_rows(frame, component) for component in frame.components]
    clamp, cr_r, cr_g, cb_g, cb_b = _CLAMP, _CR_R, _CR_G, _CB_G, _CB_B
    stride = width * 4
    for y in range(height):
        if report is not None:
            report()
        rows = [source(y) for source in sources]
        if space == "grey":
            red = green = blue = rows[0]
        elif space == "rgb":
            red, green, blue = rows
        else:
            if space == "cmyk":
                cyan, magenta, yellow, black = rows
            else:
                luma, cbs, crs = rows[:3]
                red = bytes(
                    [clamp[s + cr_r[r]] for s, r in zip(luma, crs, strict=True)]
                )
                green = bytes(
                    [
                        clamp[s + (cb_g[b] + cr_g[r] >> 16)]
                        for s, b, r in zip(luma, cbs, crs, strict=True)
                    ]
                )
                blue = bytes(
                    [clamp[s + cb_b[b]] for s, b in zip(luma, cbs, strict=True)]
                )
                if space == "ycck":
                    cyan = red.translate(_INVERT)
                    magenta = green.translate(_INVERT)
                    yellow = blue.translate(_INVERT)
                    black = rows[3]
            if space in ("cmyk", "ycck"):
                # Adobe files store inverted inks; make the others so too.
                if not adobe:
                    cyan, magenta, yellow, black = (
                        ink.translate(_INVERT) for ink in (cyan, magenta, yellow, black)
                    )
                red, green, blue = (
                    bytes(
                        [(c * k + 127) // 255 for c, k in zip(ink, black, strict=True)]
                    )
                    for ink in (cyan, magenta, yellow)
                )
        start = y * stride
        end = start + stride
        rgba[start:end:4] = red
        rgba[start + 1 : end : 4] = green
        rgba[start + 2 : end : 4] = blue
    return rgba


_INVERT = bytes(range(255, -1, -1))


# -- orientation -------------------------------------------------------------


def _orient(
    rgba: bytearray, width: int, height: int, orientation: int
) -> tuple[int, int, bytes]:
    """Turn the image upright by EXIF orientation 1 to 8."""
    if orientation == 1:
        return width, height, bytes(rgba)
    pixels = memoryview(rgba).cast("I")
    if orientation < 5:
        rows = [pixels[y * width : (y + 1) * width] for y in range(height)]
        if orientation >= 3:
            rows.reverse()
        if orientation in (2, 3):
            rows = [row[::-1] for row in rows]
    else:
        rows = [pixels[x::width] for x in range(width)]
        if orientation >= 7:
            rows.reverse()
        if orientation in (6, 7):
            rows = [row[::-1] for row in rows]
        width, height = height, width
    return width, height, b"".join([row.tobytes() for row in rows])


def decode_jpeg(
    data: bytes,
    *,
    max_pixels: int = 50_000_000,
    progress: Callable[[int, int | None], object] | None = None,
) -> Image:
    """Decode a sequential or progressive Huffman JPEG into an upright :class:`Image`.

    Takes 8-bit greyscale, YCbCr, RGB, CMYK and YCCK files. The EXIF
    orientation is applied, so orientations 5 to 8 swap width and height.

    A progressive file that ends with an EOI marker decodes as soon as every
    component has had its DC scan. Without one, all its scans must be there.

    Raises :class:`ImageDecodeError` for arithmetic-coded, lossless,
    hierarchical and 12-bit files, for truncated or corrupt data, for a
    progressive file of more than 100 scans, and when width times height exceeds
    ``max_pixels``.

    ``progress(done, total)`` is called now and then, with a count of MCUs,
    block rows and pixel rows that only goes up and ``None`` as total: a
    progressive file does not say how many scans it has. An exception it raises
    leaves this function.
    """
    report = None if progress is None else _Counter(progress)
    parser = _Parser(bytes(data), max_pixels, report)
    frame = parser.parse()
    rgba = _to_rgba(
        frame,
        _color_space(parser, frame),
        parser.adobe_transform is not None,
        report,
    )
    width, height, pixels = _orient(
        rgba, frame.width, frame.height, parser.orientation or 1
    )
    return Image(width, height, pixels)
