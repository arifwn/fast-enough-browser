"""PNG encoding with ``zlib`` and ``struct`` (step 1b; decoder in step 1c).

Implements :func:`encode_png` and :func:`write_png` for 8-bit straight-alpha
RGBA buffers (PNG color type 6, no interlace). Each scanline is filtered using
the PNG specification §12.8 minimum sum of absolute differences heuristic over
all five filter types (0=None, 1=Sub, 2=Up, 3=Average, 4=Paeth), with ties
broken deterministically in favour of the lower filter type.
"""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path
from typing import Any, BinaryIO

__all__ = ["encode_png", "write_png"]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_ABS_TABLE = bytes(min(i, 256 - i) for i in range(256))
_MASK_CACHE: dict[int, tuple[int, int]] = {}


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
