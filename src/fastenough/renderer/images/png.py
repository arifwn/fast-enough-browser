"""PNG encoding and decoding with ``zlib`` and ``struct`` (steps 1b-1c).

Implements :func:`encode_png`, :func:`write_png`, and :func:`decode_png`.
"""

from __future__ import annotations

import os
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple

from fastenough.utils.progress import _Counter, _stride

from . import Image, ImageDecodeError

__all__ = ["decode_png", "encode_png", "write_png"]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_ABS_TABLE = bytes(min(i, 256 - i) for i in range(256))
_MASK_CACHE: dict[int, tuple[int, int]] = {}

_VALID_BIT_DEPTHS: dict[int, tuple[int, ...]] = {
    0: (1, 2, 4, 8, 16),
    2: (8, 16),
    3: (1, 2, 4, 8),
    4: (8, 16),
    6: (8, 16),
}
_CHANNELS: dict[int, int] = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_ADAM7_PASSES: tuple[tuple[int, int, int, int], ...] = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)

# Precomputed unpacking tables for 1, 2, and 4 bit depths (raw sample values).
_UNPACK_RAW_1 = tuple(
    bytes((b >> shift) & 1 for shift in (7, 6, 5, 4, 3, 2, 1, 0)) for b in range(256)
)
_UNPACK_RAW_2 = tuple(
    bytes((b >> shift) & 3 for shift in (6, 4, 2, 0)) for b in range(256)
)
_UNPACK_RAW_4 = tuple(bytes((b >> 4, b & 0xF)) for b in range(256))

# Precomputed grayscale-to-8-bit tables for 1, 2, and 4 bit depths.
_UNPACK_GRAY_1 = tuple(
    bytes(255 if ((b >> shift) & 1) else 0 for shift in (7, 6, 5, 4, 3, 2, 1, 0))
    for b in range(256)
)
_UNPACK_GRAY_2 = tuple(
    bytes(((b >> shift) & 3) * 85 for shift in (6, 4, 2, 0)) for b in range(256)
)
_UNPACK_GRAY_4 = tuple(bytes(((b >> 4) * 17, (b & 0xF) * 17)) for b in range(256))


def _lane_masks(stride: int) -> tuple[int, int]:
    """Return ``(mask_00ff, mask_0100)`` for ``stride`` bytes (even)."""
    cached = _MASK_CACHE.get(stride)
    if cached is not None:
        return cached
    pairs = stride // 2
    mask_00ff = int.from_bytes(b"\x00\xff" * pairs, "big")
    mask_0100 = int.from_bytes(b"\x01\x00" * pairs, "big")
    _MASK_CACHE[stride] = (mask_00ff, mask_0100)
    return mask_00ff, mask_0100


def _sub_bytes(
    a_int: int, b_int: int, stride: int, mask_00ff: int, mask_0100: int
) -> bytes:
    """Compute ``bytes((a[i] - b[i]) & 0xFF)`` in 16-bit SWAR lanes."""
    a_hi = (a_int >> 8) & mask_00ff
    b_hi = (b_int >> 8) & mask_00ff
    r_hi = ((a_hi | mask_0100) - b_hi) & mask_00ff

    a_lo = a_int & mask_00ff
    b_lo = b_int & mask_00ff
    r_lo = ((a_lo | mask_0100) - b_lo) & mask_00ff

    return ((r_hi << 8) | r_lo).to_bytes(stride, "big")


def _avg_bytes(
    row_int: int,
    left_int: int,
    up_int: int,
    stride: int,
    mask_00ff: int,
    mask_0100: int,
) -> bytes:
    """Compute ``bytes((row[i] - ((left[i] + up[i]) >> 1)) & 0xFF)``."""
    avg_hi = (((left_int >> 8) & mask_00ff) + ((up_int >> 8) & mask_00ff)) >> 1
    avg_lo = ((left_int & mask_00ff) + (up_int & mask_00ff)) >> 1

    r_hi = (((row_int >> 8) & mask_00ff | mask_0100) - (avg_hi & mask_00ff)) & mask_00ff
    r_lo = ((row_int & mask_00ff | mask_0100) - (avg_lo & mask_00ff)) & mask_00ff
    return ((r_hi << 8) | r_lo).to_bytes(stride, "big")


def _paeth_row(row: bytes, prev: bytes, stride: int) -> bytes:
    """Compute PNG Paeth filter (type 4, bpp=4) for one scanline."""
    out = bytearray(stride)
    # First pixel (4 bytes): left == 0, upper-left == 0, so predictor == up.
    for i in range(4):
        out[i] = (row[i] - prev[i]) & 0xFF
    for i in range(4, stride):
        a = row[i - 4]
        b = prev[i]
        c = prev[i - 4]
        p = a + b - c
        pa = p - a if p >= a else a - p
        pb = p - b if p >= b else b - p
        pc = p - c if p >= c else c - p
        if pa <= pb and pa <= pc:
            pr = a
        elif pb <= pc:
            pr = b
        else:
            pr = c
        out[i] = (row[i] - pr) & 0xFF
    return bytes(out)


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    length = struct.pack(">I", len(data))
    crc = struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    return length + chunk_type + data + crc


def encode_png(
    width: int,
    height: int,
    rgba: bytes | bytearray | memoryview,
    *,
    compress_level: int = 6,
) -> bytes:
    """Encode an 8-bit straight-alpha RGBA buffer as PNG bytes."""
    if width < 1 or height < 1:
        raise ValueError(f"PNG dimensions must be >= 1, got {width}x{height}")
    if not (0 <= compress_level <= 9):
        raise ValueError(f"compress_level must be 0..9, got {compress_level!r}")

    stride = width * 4
    expected_len = stride * height
    mv = memoryview(rgba)
    if len(mv) != expected_len:
        raise ValueError(
            f"Expected {expected_len} RGBA bytes for {width}x{height}, got {len(mv)}"
        )

    mask_00ff, mask_0100 = _lane_masks(stride)
    abs_table = _ABS_TABLE
    zero_row = b"\x00" * stride
    prev_row = zero_row
    prev_int = 0

    raw_filtered = bytearray((stride + 1) * height)
    row_out_stride = stride + 1

    for y in range(height):
        row = bytes(mv[y * stride : (y + 1) * stride])
        out_pos = y * row_out_stride

        if row == zero_row:
            raw_filtered[out_pos] = 0
            raw_filtered[out_pos + 1 : out_pos + row_out_stride] = zero_row
            prev_row = row
            prev_int = 0
            continue
        if row == prev_row:
            raw_filtered[out_pos] = 2
            raw_filtered[out_pos + 1 : out_pos + row_out_stride] = zero_row
            continue

        # 0: None
        best_type = 0
        best_data = row
        best_score = sum(row.translate(abs_table))

        row_int = int.from_bytes(row, "big")
        left_int = row_int >> 32

        # 1: Sub
        sub_data = _sub_bytes(row_int, left_int, stride, mask_00ff, mask_0100)
        sub_score = sum(sub_data.translate(abs_table))
        if sub_score < best_score:
            best_type = 1
            best_data = sub_data
            best_score = sub_score

        if best_score > 0:
            # 2: Up
            up_data = _sub_bytes(row_int, prev_int, stride, mask_00ff, mask_0100)
            up_score = sum(up_data.translate(abs_table))
            if up_score < best_score:
                best_type = 2
                best_data = up_data
                best_score = up_score

        if best_score > 0:
            # 3: Average
            avg_data = _avg_bytes(
                row_int, left_int, prev_int, stride, mask_00ff, mask_0100
            )
            avg_score = sum(avg_data.translate(abs_table))
            if avg_score < best_score:
                best_type = 3
                best_data = avg_data
                best_score = avg_score

        if best_score > 0:
            # 4: Paeth
            paeth_data = _paeth_row(row, prev_row, stride)
            paeth_score = sum(paeth_data.translate(abs_table))
            if paeth_score < best_score:
                best_type = 4
                best_data = paeth_data

        raw_filtered[out_pos] = best_type
        raw_filtered[out_pos + 1 : out_pos + row_out_stride] = best_data
        prev_row = row
        prev_int = row_int

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_filtered), level=compress_level)
    return (
        _PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def write_png(
    image: Any,
    file: str | os.PathLike[str] | BinaryIO,
    *,
    compress_level: int = 6,
) -> None:
    """Encode ``image`` (a ``RasterBackend`` or ``(width, height, rgba)``) as PNG."""
    if isinstance(image, tuple):
        width, height, rgba = image
    else:
        width = image.width
        height = image.height
        rgba = image.rgba

    data = encode_png(width, height, rgba, compress_level=compress_level)
    if isinstance(file, (str, os.PathLike)):
        Path(file).write_bytes(data)
    else:
        file.write(data)


_ANIMATION_CHUNKS = (b"acTL", b"fcTL", b"fdAT")


class _Png(NamedTuple):
    """The checked chunks of a PNG file."""

    width: int
    height: int
    bit_depth: int
    color_type: int
    interlace: int
    plte: bytes | None
    trns: bytes | None
    idat: list[bytes]
    #: ``(type, body, CRC is right)`` of the animation chunks, in file order,
    #: with one ``IDAT`` entry where the image data starts.
    animation: list[tuple[bytes, bytes, bool]]


def _unpack_subbyte(
    row: bytes, pw: int, bit_depth: int, table: tuple[bytes, ...]
) -> bytes:
    out = b"".join(table[b] for b in row)
    return out[:pw]


def _unfilter_pass(
    mv: memoryview,
    offset: int,
    ph: int,
    stride: int,
    bpp: int,
    prev: bytes | None = None,
) -> tuple[list[bytes], int]:
    """Unfilter ``ph`` scanlines of ``stride`` bytes starting at ``offset``.

    ``prev`` is the scanline above the first one, when there is one.
    """
    rows: list[bytes] = []
    if prev is None:
        prev = b"\x00" * stride
    pos = offset
    even_stride = stride + (stride & 1)
    mask_00ff, _ = _lane_masks(even_stride)
    pad = b"\x00" if (stride & 1) else b""

    for _ in range(ph):
        ftype = mv[pos]
        pos += 1
        src = mv[pos : pos + stride]
        pos += stride

        if ftype == 0:
            cur = bytes(src)
        elif ftype == 1:
            arr = bytearray(src)
            for i in range(bpp, stride):
                arr[i] = (arr[i] + arr[i - bpp]) & 0xFF
            cur = bytes(arr)
        elif ftype == 2:
            if pad:
                a_int = int.from_bytes(bytes(src) + pad, "big")
                b_int = int.from_bytes(prev + pad, "big")
            else:
                a_int = int.from_bytes(src, "big")
                b_int = int.from_bytes(prev, "big")
            hi = (((a_int >> 8) & mask_00ff) + ((b_int >> 8) & mask_00ff)) & mask_00ff
            lo = ((a_int & mask_00ff) + (b_int & mask_00ff)) & mask_00ff
            cur = ((hi << 8) | lo).to_bytes(even_stride, "big")[:stride]
        elif ftype == 3:
            arr = bytearray(src)
            for i in range(bpp):
                arr[i] = (arr[i] + (prev[i] >> 1)) & 0xFF
            for i in range(bpp, stride):
                arr[i] = (arr[i] + ((arr[i - bpp] + prev[i]) >> 1)) & 0xFF
            cur = bytes(arr)
        elif ftype == 4:
            arr = bytearray(src)
            for i in range(bpp):
                arr[i] = (arr[i] + prev[i]) & 0xFF
            for i in range(bpp, stride):
                a = arr[i - bpp]
                b = prev[i]
                c = prev[i - bpp]
                p = a + b - c
                pa = p - a
                if pa < 0:
                    pa = -pa
                pb = p - b
                if pb < 0:
                    pb = -pb
                pc = p - c
                if pc < 0:
                    pc = -pc
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = c
                arr[i] = (arr[i] + pr) & 0xFF
            cur = bytes(arr)
        else:
            raise ImageDecodeError(f"Invalid PNG filter type: {ftype}")

        rows.append(cur)
        prev = cur

    return rows, pos


def _convert_rows_to_rgba(
    rows: list[bytes],
    pw: int,
    color_type: int,
    bit_depth: int,
    pal_r: bytes,
    pal_g: bytes,
    pal_b: bytes,
    pal_a: bytes,
    pal_invalid: bytes | None,
    trns: bytes | None,
) -> bytearray:
    """Convert unfiltered scanlines for a pass of ``pw`` pixels to RGBA."""
    ph = len(rows)
    out = bytearray(pw * ph * 4)
    row_bytes_out = pw * 4
    opaque_row = b"\xff" * pw

    if color_type == 6:
        if bit_depth == 8:
            for y, row in enumerate(rows):
                off = y * row_bytes_out
                out[off : off + row_bytes_out] = row
        else:
            for y, row in enumerate(rows):
                off = y * row_bytes_out
                out[off : off + row_bytes_out] = row[0::2]
        return out

    if color_type == 2:
        if bit_depth == 8:
            if trns is None:
                for y, row in enumerate(rows):
                    off = y * row_bytes_out
                    end = off + row_bytes_out
                    out[off:end:4] = row[0::3]
                    out[off + 1 : end : 4] = row[1::3]
                    out[off + 2 : end : 4] = row[2::3]
                    out[off + 3 : end : 4] = opaque_row
            else:
                tr_r, tr_g, tr_b = trns[1], trns[3], trns[5]
                for y, row in enumerate(rows):
                    off = y * row_bytes_out
                    end = off + row_bytes_out
                    r = row[0::3]
                    g = row[1::3]
                    b = row[2::3]
                    out[off:end:4] = r
                    out[off + 1 : end : 4] = g
                    out[off + 2 : end : 4] = b
                    a_arr = bytearray(opaque_row)
                    for x in range(pw):
                        if r[x] == tr_r and g[x] == tr_g and b[x] == tr_b:
                            a_arr[x] = 0
                    out[off + 3 : end : 4] = a_arr
        else:
            if trns is None:
                for y, row in enumerate(rows):
                    off = y * row_bytes_out
                    end = off + row_bytes_out
                    out[off:end:4] = row[0::6]
                    out[off + 1 : end : 4] = row[2::6]
                    out[off + 2 : end : 4] = row[4::6]
                    out[off + 3 : end : 4] = opaque_row
            else:
                tr_r0, tr_r1, tr_g0, tr_g1, tr_b0, tr_b1 = trns
                for y, row in enumerate(rows):
                    off = y * row_bytes_out
                    end = off + row_bytes_out
                    out[off:end:4] = row[0::6]
                    out[off + 1 : end : 4] = row[2::6]
                    out[off + 2 : end : 4] = row[4::6]
                    a_arr = bytearray(opaque_row)
                    for x in range(pw):
                        p = x * 6
                        if (
                            row[p] == tr_r0
                            and row[p + 1] == tr_r1
                            and row[p + 2] == tr_g0
                            and row[p + 3] == tr_g1
                            and row[p + 4] == tr_b0
                            and row[p + 5] == tr_b1
                        ):
                            a_arr[x] = 0
                    out[off + 3 : end : 4] = a_arr
        return out

    if color_type == 4:
        step = 2 if bit_depth == 8 else 4
        a_off = 1 if bit_depth == 8 else 2
        for y, row in enumerate(rows):
            off = y * row_bytes_out
            end = off + row_bytes_out
            g = row[0::step]
            out[off:end:4] = g
            out[off + 1 : end : 4] = g
            out[off + 2 : end : 4] = g
            out[off + 3 : end : 4] = row[a_off::step]
        return out

    if color_type == 3:
        raw_table = (
            _UNPACK_RAW_1
            if bit_depth == 1
            else _UNPACK_RAW_2
            if bit_depth == 2
            else _UNPACK_RAW_4
        )
        for y, row in enumerate(rows):
            idx_bytes = (
                row
                if bit_depth == 8
                else _unpack_subbyte(row, pw, bit_depth, raw_table)
            )
            if pal_invalid is not None and b"\x01" in idx_bytes.translate(pal_invalid):
                raise ImageDecodeError("PNG palette index out of range")
            off = y * row_bytes_out
            end = off + row_bytes_out
            out[off:end:4] = idx_bytes.translate(pal_r)
            out[off + 1 : end : 4] = idx_bytes.translate(pal_g)
            out[off + 2 : end : 4] = idx_bytes.translate(pal_b)
            out[off + 3 : end : 4] = idx_bytes.translate(pal_a)
        return out

    # color_type == 0 (grayscale)
    trns_alpha_table: bytes | None = None
    trns_raw_val: int | None = None
    if trns is not None:
        trns_raw_val = struct.unpack(">H", trns)[0]
        if bit_depth < 16 and trns_raw_val < (1 << bit_depth):
            t_arr = bytearray(b"\xff" * 256)
            t_arr[trns_raw_val] = 0
            trns_alpha_table = bytes(t_arr)

    if bit_depth == 8:
        for y, row in enumerate(rows):
            off = y * row_bytes_out
            end = off + row_bytes_out
            out[off:end:4] = row
            out[off + 1 : end : 4] = row
            out[off + 2 : end : 4] = row
            out[off + 3 : end : 4] = (
                row.translate(trns_alpha_table)
                if trns_alpha_table is not None
                else opaque_row
            )
    elif bit_depth == 16:
        for y, row in enumerate(rows):
            off = y * row_bytes_out
            end = off + row_bytes_out
            g = row[0::2]
            out[off:end:4] = g
            out[off + 1 : end : 4] = g
            out[off + 2 : end : 4] = g
            if trns is None:
                out[off + 3 : end : 4] = opaque_row
            else:
                t0, t1 = trns[0], trns[1]
                a_arr = bytearray(opaque_row)
                for x in range(pw):
                    if row[x * 2] == t0 and row[x * 2 + 1] == t1:
                        a_arr[x] = 0
                out[off + 3 : end : 4] = a_arr
    else:
        gray_table = (
            _UNPACK_GRAY_1
            if bit_depth == 1
            else _UNPACK_GRAY_2
            if bit_depth == 2
            else _UNPACK_GRAY_4
        )
        raw_table = (
            _UNPACK_RAW_1
            if bit_depth == 1
            else _UNPACK_RAW_2
            if bit_depth == 2
            else _UNPACK_RAW_4
        )
        for y, row in enumerate(rows):
            g = _unpack_subbyte(row, pw, bit_depth, gray_table)
            off = y * row_bytes_out
            end = off + row_bytes_out
            out[off:end:4] = g
            out[off + 1 : end : 4] = g
            out[off + 2 : end : 4] = g
            if trns_alpha_table is not None:
                raw_vals = _unpack_subbyte(row, pw, bit_depth, raw_table)
                out[off + 3 : end : 4] = raw_vals.translate(trns_alpha_table)
            else:
                out[off + 3 : end : 4] = opaque_row
    return out


def _unfiltered(
    mv: memoryview,
    offset: int,
    ph: int,
    stride: int,
    bpp: int,
    report: _Counter | None,
) -> tuple[list[bytes], int]:
    """:func:`_unfilter_pass`, in slices with a report after each of them."""
    if report is None:
        return _unfilter_pass(mv, offset, ph, stride, bpp)
    rows: list[bytes] = []
    size = _stride(16)
    for first in range(0, ph, size):
        count = min(size, ph - first)
        part, offset = _unfilter_pass(
            mv, offset, count, stride, bpp, rows[-1] if rows else None
        )
        rows += part
        report(count)
    return rows, offset


def _converted(
    rows: list[bytes], report: _Counter | None, pw: int, *tables: Any
) -> bytearray:
    """:func:`_convert_rows_to_rgba`, in slices with a report after each."""
    if report is None:
        return _convert_rows_to_rgba(rows, pw, *tables)
    out = bytearray()
    size = _stride(16)
    for first in range(0, len(rows), size):
        part = rows[first : first + size]
        out += _convert_rows_to_rgba(part, pw, *tables)
        report(len(part))
    return out


def _read(data: bytes, max_pixels: int) -> _Png:
    """Check the chunks of ``data`` and collect them; nothing is decompressed."""
    mv = memoryview(data)
    if len(mv) < 8 or bytes(mv[:8]) != _PNG_SIGNATURE:
        raise ImageDecodeError("Invalid PNG signature")

    pos = 8
    total_len = len(mv)
    ihdr_seen = False
    plte_data: bytes | None = None
    trns_data: bytes | None = None
    idat_chunks: list[bytes] = []
    idat_seen = False
    idat_ended = False
    iend_seen = False
    animation: list[tuple[bytes, bytes, bool]] = []

    width = 0
    height = 0
    bit_depth = 0
    color_type = 0
    interlace = 0

    while pos < total_len:
        if pos + 8 > total_len:
            raise ImageDecodeError("Truncated PNG chunk header")
        length, chunk_type = struct.unpack_from(">I4s", mv, pos)
        pos += 8
        if length > 0x7FFFFFFF or pos + length + 4 > total_len:
            raise ImageDecodeError(f"Truncated PNG chunk {chunk_type!r}")
        chunk_body = bytes(mv[pos : pos + length])
        pos += length
        expected_crc = struct.unpack_from(">I", mv, pos)[0]
        pos += 4
        actual_crc = zlib.crc32(chunk_body, zlib.crc32(chunk_type)) & 0xFFFFFFFF
        if ihdr_seen and chunk_type in _ANIMATION_CHUNKS:
            # A bad one spoils the animation, never the still image.
            animation.append((chunk_type, chunk_body, actual_crc == expected_crc))
            if idat_seen:
                idat_ended = True
            continue
        if actual_crc != expected_crc:
            raise ImageDecodeError(f"PNG CRC mismatch in chunk {chunk_type!r}")

        if not ihdr_seen:
            if chunk_type != b"IHDR":
                raise ImageDecodeError("First PNG chunk must be IHDR")
            if length != 13:
                raise ImageDecodeError(f"Invalid IHDR length: {length}")
            width, height, bit_depth, color_type, comp, flt, interlace = struct.unpack(
                ">IIBBBBB", chunk_body
            )
            if width == 0 or height == 0 or width > 0x7FFFFFFF or height > 0x7FFFFFFF:
                raise ImageDecodeError(f"Invalid PNG dimensions: {width}x{height}")
            if width * height > max_pixels:
                raise ImageDecodeError(
                    f"PNG dimensions {width}x{height} exceed max_pixels={max_pixels}"
                )
            if bit_depth not in _VALID_BIT_DEPTHS.get(color_type, ()):
                raise ImageDecodeError(
                    f"Invalid PNG color_type={color_type} bit_depth={bit_depth}"
                )
            if comp != 0 or flt != 0 or interlace not in (0, 1):
                raise ImageDecodeError(
                    f"Unsupported PNG header flags: comp={comp} flt={flt} interlace={interlace}"
                )
            ihdr_seen = True
            continue

        if chunk_type == b"IHDR":
            raise ImageDecodeError("Duplicate IHDR chunk")

        if chunk_type == b"IDAT":
            if idat_ended:
                raise ImageDecodeError("Non-contiguous IDAT chunks")
            if not idat_seen:
                animation.append((b"IDAT", b"", True))
            idat_seen = True
            idat_chunks.append(chunk_body)
            continue

        if idat_seen:
            idat_ended = True

        if chunk_type == b"PLTE":
            if idat_seen or plte_data is not None:
                raise ImageDecodeError("Misplaced or duplicate PLTE chunk")
            if color_type in (0, 4):
                raise ImageDecodeError(f"PLTE forbidden for color_type={color_type}")
            if length == 0 or length > 768 or length % 3 != 0:
                raise ImageDecodeError(f"Invalid PLTE length: {length}")
            plte_data = chunk_body
        elif chunk_type == b"tRNS":
            if idat_seen or trns_data is not None:
                raise ImageDecodeError("Misplaced or duplicate tRNS chunk")
            if color_type in (4, 6):
                raise ImageDecodeError(f"tRNS forbidden for color_type={color_type}")
            if color_type == 3:
                if plte_data is None:
                    raise ImageDecodeError("tRNS before PLTE for indexed PNG")
                if length > len(plte_data) // 3:
                    raise ImageDecodeError("tRNS longer than PLTE")
            elif color_type == 0:
                if length != 2:
                    raise ImageDecodeError(f"Invalid grayscale tRNS length: {length}")
            elif color_type == 2 and length != 6:
                raise ImageDecodeError(f"Invalid RGB tRNS length: {length}")
            trns_data = chunk_body
        elif chunk_type == b"IEND":
            if length != 0:
                raise ImageDecodeError("Non-empty IEND chunk")
            iend_seen = True
            break
        else:
            # Ancillary chunks (bit 5 of first byte set) are ignored; unknown
            # critical chunks must be rejected.
            if (chunk_type[0] & 0x20) == 0:
                raise ImageDecodeError(f"Unknown critical PNG chunk: {chunk_type!r}")

    if not ihdr_seen or not iend_seen:
        raise ImageDecodeError("Missing IHDR or IEND chunk")
    if not idat_seen:
        raise ImageDecodeError("Missing IDAT chunk")
    if color_type == 3 and plte_data is None:
        raise ImageDecodeError("Missing PLTE chunk for indexed PNG")

    return _Png(
        width,
        height,
        bit_depth,
        color_type,
        interlace,
        plte_data,
        trns_data,
        idat_chunks,
        animation,
    )


def _passes(
    width: int, height: int, interlace: int
) -> tuple[tuple[int, int, int, int, int, int], ...]:
    """``(x0, y0, dx, dy, width, height)`` of each pass that holds pixels."""
    if interlace == 0:
        return ((0, 0, 1, 1, width, height),)
    passes = []
    for x0, y0, dx, dy in _ADAM7_PASSES:
        pw = (width - x0 + dx - 1) // dx if width > x0 else 0
        ph = (height - y0 + dy - 1) // dy if height > y0 else 0
        if pw > 0 and ph > 0:
            passes.append((x0, y0, dx, dy, pw, ph))
    return tuple(passes)


def _pixels(
    png: _Png,
    width: int,
    height: int,
    chunks: list[bytes],
    report: _Counter | None,
    *,
    strict: bool = True,
) -> bytearray:
    """The RGBA pixels of one ``width`` by ``height`` zlib stream of ``png``.

    ``report`` is given each row twice. Unless ``strict``, data past the last
    row is ignored.
    """
    bit_depth, color_type, interlace = png.bit_depth, png.color_type, png.interlace
    plte_data, trns_data = png.plte, png.trns
    channels = _CHANNELS[color_type]
    bpp = max(1, (channels * bit_depth + 7) // 8)

    passes = _passes(width, height, interlace)

    expected_size = sum(
        ph * (1 + (pw * channels * bit_depth + 7) // 8) for _, _, _, _, pw, ph in passes
    )

    # Bomb-safe streaming decompression bounded by exact expected_size.
    # Always pass max_length >= 1 because 0 means unlimited in stdlib zlib.
    if strict:
        decomp = zlib.decompressobj()
    else:
        # Chrome does not check the checksum of an animation frame, so only
        # the zlib header is read, and the deflate stream after it.
        stream = b"".join(chunks)
        if len(stream) < 2 or stream[0] & 15 != 8 or (stream[0] * 256 + stream[1]) % 31:
            raise ImageDecodeError("Invalid PNG zlib header")
        decomp = zlib.decompressobj(-15)
        chunks = [stream[2:]]
    out_chunks: list[bytes] = []
    remaining = expected_size
    try:
        for chunk in chunks:
            if not chunk:
                continue
            if not strict and not remaining:
                break
            # An animation frame may hold more than it needs.
            piece = decomp.decompress(chunk, remaining + (1 if strict else 0))
            if len(piece) > remaining or (strict and decomp.unconsumed_tail):
                raise ImageDecodeError("Decompressed PNG data exceeds expected size")
            remaining -= len(piece)
            if piece:
                out_chunks.append(piece)
        if strict:
            tail = decomp.flush(remaining + 1)
            if len(tail) > remaining or not decomp.eof:
                raise ImageDecodeError(
                    "Decompressed PNG data is truncated or oversized"
                )
            remaining -= len(tail)
            if tail:
                out_chunks.append(tail)
    except zlib.error as exc:
        raise ImageDecodeError(f"Invalid PNG zlib stream: {exc}") from exc

    if remaining != 0:
        raise ImageDecodeError("Truncated PNG image data")

    raw = b"".join(out_chunks)
    raw_mv = memoryview(raw)

    # Prepare palette lookup tables for color_type == 3.
    pal_r = b""
    pal_g = b""
    pal_b = b""
    pal_a = b""
    pal_invalid: bytes | None = None
    if color_type == 3:
        assert plte_data is not None
        pal_len = len(plte_data) // 3
        pr = bytearray(256)
        pg = bytearray(256)
        pb = bytearray(256)
        pa = bytearray(b"\xff" * 256)
        pr[:pal_len] = plte_data[0::3]
        pg[:pal_len] = plte_data[1::3]
        pb[:pal_len] = plte_data[2::3]
        if trns_data is not None:
            pa[: len(trns_data)] = trns_data
        pal_r = bytes(pr)
        pal_g = bytes(pg)
        pal_b = bytes(pb)
        pal_a = bytes(pa)
        if pal_len < 256:
            inv = bytearray(256)
            inv[pal_len:] = b"\x01" * (256 - pal_len)
            pal_invalid = bytes(inv)

    raw_pos = 0
    if interlace == 0:
        stride = (width * channels * bit_depth + 7) // 8
        rows, raw_pos = _unfiltered(raw_mv, raw_pos, height, stride, bpp, report)
        rgba = _converted(
            rows,
            report,
            width,
            color_type,
            bit_depth,
            pal_r,
            pal_g,
            pal_b,
            pal_a,
            pal_invalid,
            trns_data,
        )
        return rgba

    full = bytearray(width * height * 4)
    full_stride = width * 4
    for x0, y0, dx, dy, pw, ph in passes:
        stride = (pw * channels * bit_depth + 7) // 8
        rows, raw_pos = _unfiltered(raw_mv, raw_pos, ph, stride, bpp, report)
        pass_rgba = _converted(
            rows,
            report,
            pw,
            color_type,
            bit_depth,
            pal_r,
            pal_g,
            pal_b,
            pal_a,
            pal_invalid,
            trns_data,
        )
        pass_stride = pw * 4
        dx4 = dx * 4
        x0_4 = x0 * 4
        x_end_4 = (x0 + pw * dx) * 4
        for py in range(ph):
            dst_row = (y0 + py * dy) * full_stride
            src_off = py * pass_stride
            src_end = src_off + pass_stride
            for c in range(4):
                full[dst_row + x0_4 + c : dst_row + x_end_4 + c : dx4] = pass_rgba[
                    src_off + c : src_end : 4
                ]

    return full


def decode_png(
    data: bytes,
    *,
    max_pixels: int = 50_000_000,
    progress: Callable[[int, int | None], object] | None = None,
) -> Image:
    """Decode PNG ``data`` into an :class:`Image` (8-bit straight-alpha RGBA).

    Supports all PNG color types (0, 2, 3, 4, 6), bit depths (1, 2, 4, 8, 16;
    16-bit channels keep the high byte), all five filter types, ``PLTE`` and
    ``tRNS``, and Adam7 interlacing. Rejects malformed, truncated, or
    oversized images with :class:`ImageDecodeError`.

    ``progress(done, total)`` is called now and then with rows: each is
    counted once when it is unfiltered and once when it is converted. An
    exception it raises leaves this function.
    """
    png = _read(data, max_pixels)
    report = None
    if progress is not None:
        passes = _passes(png.width, png.height, png.interlace)
        report = _Counter(
            progress, 2 * sum(rows_in_pass for *_, rows_in_pass in passes)
        )
    rgba = _pixels(png, png.width, png.height, png.idat, report)
    return Image(png.width, png.height, bytes(rgba))
