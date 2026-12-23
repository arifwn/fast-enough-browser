"""WOFF 1 decoding and hostile container checks."""

from __future__ import annotations

import importlib.util
import pathlib
import random
import struct
import zlib

import pytest

from fastenough.renderer import FontError, parse_truetype

_PATH = pathlib.Path(__file__).parent / "data" / "ttf" / "make.py"
_SPEC = importlib.util.spec_from_file_location("_woff_ttf_make", _PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
_MAKE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MAKE)


def _woff(sfnt: bytes) -> bytes:
    flavor, count = struct.unpack_from(">IH", sfnt)
    directory = bytearray()
    payload = bytearray()
    for i in range(count):
        tag, checksum, offset, length = struct.unpack_from(">4sIII", sfnt, 12 + i * 16)
        raw = sfnt[offset : offset + length]
        compressed = zlib.compress(raw)
        block = compressed if len(compressed) < len(raw) else raw
        block_offset = 44 + count * 20 + len(payload)
        directory.extend(
            struct.pack(">4sIIII", tag, block_offset, len(block), length, checksum)
        )
        payload.extend(block)
        payload.extend(b"\0" * (-len(payload) % 4))
    total = 12 + count * 16
    for i in range(count):
        length = struct.unpack_from(">I", directory, i * 20 + 12)[0]
        total += (length + 3) & ~3
    header = struct.pack(
        ">4sIIHHIHHIIIII",
        b"wOFF",
        flavor,
        44 + len(directory) + len(payload),
        count,
        0,
        total,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
    )
    return header + directory + payload


def test_woff_roundtrip() -> None:
    sfnt = _MAKE.make_sample_font()
    a, b = parse_truetype(sfnt), parse_truetype(_woff(sfnt))
    assert b.family == a.family
    assert b.glyph_id(ord("A")) == a.glyph_id(ord("A"))
    assert b.advance_width(b.glyph_id(ord("A"))) == a.advance_width(
        a.glyph_id(ord("A"))
    )


@pytest.mark.parametrize(("offset", "value"), [(8, 1), (48, 0), (56, 0xFFFFFFFF)])
def test_woff_rejects_bad_lengths(offset: int, value: int) -> None:
    data = bytearray(_woff(_MAKE.make_sample_font()))
    struct.pack_into(">I", data, offset, value)
    with pytest.raises(FontError):
        parse_truetype(data)


def test_woff2_reports_unsupported() -> None:
    with pytest.raises(FontError, match="WOFF2"):
        parse_truetype(b"wOF2" + bytes(100))


def test_woff_rejects_expansion_beyond_declared_table_size() -> None:
    compressed = zlib.compress(b"x" * 100_000)
    claimed_size = len(compressed) + 1
    total = 28 + ((claimed_size + 3) & ~3)
    length = 64 + len(compressed)
    header = struct.pack(
        ">4sIIHHIHHIIIII",
        b"wOFF",
        0x10000,
        length,
        1,
        0,
        total,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
    )
    record = struct.pack(">4sIIII", b"head", 64, len(compressed), claimed_size, 0)
    with pytest.raises(FontError, match="compressed table size"):
        parse_truetype(header + record + compressed)


def test_total_sfnt_size_is_only_a_hint() -> None:
    data = bytearray(_woff(_MAKE.make_sample_font()))
    struct.pack_into(">I", data, 16, 0xFFFFFFFF)
    assert parse_truetype(data).family


def test_woff_fuzz() -> None:
    rng = random.Random(6101)
    original = _woff(_MAKE.make_sample_font())
    for _ in range(1000):
        data = bytearray(original)
        for _ in range(rng.randrange(1, 8)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        try:
            parse_truetype(data)
        except FontError:
            pass
