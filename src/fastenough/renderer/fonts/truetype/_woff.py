"""Bounded decoding of WOFF 1 containers into sfnt data."""

from __future__ import annotations

import struct
import zlib
from itertools import pairwise
from typing import TYPE_CHECKING

from ._tables import FontError

if TYPE_CHECKING:
    from fastenough.utils.progress import _Work

# Cap both the expanded file and each table before allocating or decompressing.
MAX_WOFF_SIZE = 64 * 1024 * 1024
_HEADER = struct.Struct(">4sIIHHIHHIIIII")
_RECORD = struct.Struct(">4sIIII")


def decode_woff(data: bytes, *, work: _Work | None = None) -> bytes:
    """Decode a WOFF 1 file, rejecting oversized or inconsistent containers."""
    if len(data) < _HEADER.size or len(data) > MAX_WOFF_SIZE:
        raise FontError("invalid or oversized WOFF file")
    (
        signature,
        flavor,
        length,
        count,
        reserved,
        _total,
        _major,
        _minor,
        meta_offset,
        meta_length,
        meta_original,
        private_offset,
        private_length,
    ) = _HEADER.unpack_from(data)
    if signature != b"wOFF" or length != len(data) or reserved or not 0 < count < 4096:
        raise FontError("invalid WOFF header")
    if flavor not in (0x00010000, 0x74727565, 0x4F54544F):
        raise FontError("unsupported WOFF sfnt flavor")
    directory_end = _HEADER.size + count * _RECORD.size
    if directory_end > len(data):
        raise FontError("invalid or oversized WOFF directory")
    if bool(meta_offset) != bool(meta_length) or bool(meta_length) != bool(
        meta_original
    ):
        raise FontError("invalid WOFF metadata")
    if bool(private_offset) != bool(private_length):
        raise FontError("invalid WOFF private data")
    spans = [(0, directory_end)]
    for offset, size in ((meta_offset, meta_length), (private_offset, private_length)):
        if size:
            if offset % 4 or offset + size > len(data):
                raise FontError("invalid WOFF auxiliary block")
            spans.append((offset, offset + size))
    entries = []
    tags = set()
    sfnt_size = 12 + count * 16
    for i in range(count):
        tag, offset, compressed, original, checksum = _RECORD.unpack_from(
            data, _HEADER.size + i * _RECORD.size
        )
        if (
            tag in tags
            or offset % 4
            or not original
            or not compressed
            or compressed > original
            or offset + compressed > len(data)
        ):
            raise FontError("invalid WOFF table record")
        tags.add(tag)
        spans.append((offset, offset + compressed))
        sfnt_size += (original + 3) & ~3
        if sfnt_size > MAX_WOFF_SIZE:
            raise FontError("oversized WOFF tables")
        entries.append((tag, offset, compressed, original, checksum))
        if work is not None:
            work.advance()
    spans.sort()
    if any(end > next_start for (_, end), (next_start, _) in pairwise(spans)):
        raise FontError("overlapping WOFF blocks")
    entries.sort(key=lambda entry: entry[0])
    power = 1 << (count.bit_length() - 1)
    out = bytearray(
        struct.pack(
            ">IHHHH",
            flavor,
            count,
            power * 16,
            power.bit_length() - 1,
            count * 16 - power * 16,
        )
    )
    payload = bytearray()
    for tag, offset, compressed, original, checksum in entries:
        block = data[offset : offset + compressed]
        if compressed != original:
            try:
                decoder = zlib.decompressobj()
                block = decoder.decompress(block, original + 1)
                if len(block) != original or not decoder.eof or decoder.unused_data:
                    raise FontError("invalid WOFF compressed table size")
            except zlib.error as exc:
                raise FontError("invalid WOFF compressed table") from exc
        table_offset = 12 + count * 16 + len(payload)
        out.extend(struct.pack(">4sIII", tag, checksum, table_offset, original))
        payload.extend(block)
        payload.extend(b"\0" * (-len(payload) % 4))
        if work is not None:
            work.advance()
    out.extend(payload)
    return bytes(out)
