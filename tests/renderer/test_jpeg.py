"""Tests for the built-in JPEG decoder.

The fixtures and the ``djpeg`` pixels they must decode to are described in
``data/jpeg/README.md``. Files no tool here writes (flat blocks of known
samples, broken files) are built or edited by the helpers below.
"""

from __future__ import annotations

import random
import re
import struct
import time
import tracemalloc
from collections.abc import Sequence
from pathlib import Path

import pytest

from fastenough import dom, renderer
from fastenough.renderer import (
    DecodedImage,
    Image,
    ImageDecodeError,
    ImageFrame,
    JpegDecoder,
    decode_image,
    decode_jpeg,
    decode_png,
)
from fastenough.renderer.display_list import DrawImage

DATA = Path(__file__).parent / "data" / "jpeg"


def _read(name: str) -> bytes:
    return (DATA / f"{name}.jpg").read_bytes()


def _expected(name: str) -> Image:
    return decode_png((DATA / f"{name}.png").read_bytes())


def _same(image: Image, expected: Image) -> None:
    assert (image.width, image.height) == (expected.width, expected.height)
    # Compared as a bool, so that a failure does not print the pixels.
    equal = image.rgba == expected.rgba
    assert equal, "pixels differ"


# -- editing markers ---------------------------------------------------------

_NEXT_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")


def _split(data: bytes) -> list[tuple[int, bytes, bytes]]:
    """``(marker, body, entropy data)`` for every segment between SOI and EOI."""
    parts = []
    position = 2
    while data[position + 1] != 0xD9:
        marker = data[position + 1]
        end = position + 2 + int.from_bytes(data[position + 2 : position + 4], "big")
        body = data[position + 4 : end]
        position = end
        if marker == 0xDA:
            match = _NEXT_MARKER.search(data, end)
            assert match is not None
            position = match.start()
        parts.append((marker, body, data[end:position]))
    return parts


def _segment(marker: int, body: bytes, scan: bytes = b"") -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body + scan


def _join(parts: Sequence[tuple[int, bytes, bytes]]) -> bytes:
    return b"\xff\xd8" + b"".join(_segment(*part) for part in parts) + b"\xff\xd9"


def _change(data: bytes, marker: int, offset: int, *values: int) -> bytes:
    """Overwrite bytes in the body of the first segment with ``marker``."""
    parts = _split(data)
    for index, (found, body, scan) in enumerate(parts):
        if found == marker:
            changed = bytearray(body)
            changed[offset : offset + len(values)] = bytes(values)
            parts[index] = (found, bytes(changed), scan)
            return _join(parts)
    raise AssertionError(f"no FF{marker:02X} segment")


def _insert(data: bytes, segment: bytes) -> bytes:
    """Put ``segment`` right after SOI."""
    return data[:2] + segment + data[2:]


def _without(data: bytes, marker: int) -> bytes:
    return _join([part for part in _split(data) if part[0] != marker])


# -- writing flat JPEGs ------------------------------------------------------


class _Bits:
    def __init__(self) -> None:
        self.text = ""

    def add(self, value: int, size: int) -> None:
        if size:
            self.text += format(value, f"0{size}b")

    def data(self) -> bytes:
        text = self.text + "1" * (-len(self.text) % 8)
        raw = bytes(int(text[i : i + 8], 2) for i in range(0, len(text), 8))
        return raw.replace(b"\xff", b"\xff\x00")


_DC_TABLE = b"\x00" + bytes((0, 0, 0, 12)) + bytes(12) + bytes(range(12))
_AC_TABLE = b"\x10" + bytes((1,)) + bytes(15) + b"\x00"


def _flat_scan(
    width: int,
    height: int,
    samplings: Sequence[tuple[int, int]],
    values: Sequence[int],
    members: Sequence[int],
    restart: int = 0,
) -> bytes:
    """The data of a scan in which every block is one sample value (quant 8)."""
    h_max = max(h for h, _ in samplings)
    v_max = max(v for _, v in samplings)
    if len(members) == 1:
        h, v = samplings[members[0]]
        own_width = (width * h + h_max - 1) // h_max
        own_height = (height * v + v_max - 1) // v_max
        mcus = ((own_width + 7) // 8) * ((own_height + 7) // 8)
        per_mcu = {members[0]: 1}
    else:
        across = (width + 8 * h_max - 1) // (8 * h_max)
        mcus = across * ((height + 8 * v_max - 1) // (8 * v_max))
        per_mcu = {m: samplings[m][0] * samplings[m][1] for m in members}
    out = b""
    bits = _Bits()
    previous = dict.fromkeys(members, 0)
    for mcu in range(mcus):
        if restart and mcu and mcu % restart == 0:
            out += bits.data() + bytes((0xFF, 0xD0 + (mcu // restart - 1) % 8))
            bits = _Bits()
            previous = dict.fromkeys(members, 0)
        for member in members:
            for _ in range(per_mcu[member]):
                dc = values[member] - 128
                difference = dc - previous[member]
                previous[member] = dc
                size = abs(difference).bit_length()
                bits.add(size, 4)
                if difference < 0:
                    difference += (1 << size) - 1
                bits.add(difference, size)
                bits.add(0, 1)  # end of block
    return out + bits.data()


def _sof(
    width: int,
    height: int,
    samplings: Sequence[tuple[int, int]],
    ids: Sequence[int],
) -> bytes:
    body = struct.pack(">BHHB", 8, height, width, len(samplings))
    for ident, (h, v) in zip(ids, samplings, strict=True):
        body += bytes((ident, h << 4 | v, 0))
    return body


def _sos(ids: Sequence[int]) -> bytes:
    tables = b"".join(bytes((ident, 0)) for ident in ids)
    return bytes((len(ids),)) + tables + b"\x00\x3f\x00"


_JFIF = _segment(0xE0, b"JFIF\0\x01\x01\x00\x00\x01\x00\x01\x00\x00")


def _adobe(transform: int) -> bytes:
    return _segment(0xEE, b"Adobe\x00\x64\x00\x00\x00\x00" + bytes((transform,)))


def _flat(
    values: Sequence[int],
    *,
    width: int = 8,
    height: int = 8,
    samplings: Sequence[tuple[int, int]] | None = None,
    ids: Sequence[int] | None = None,
    markers: bytes = b"",
) -> bytes:
    """A JPEG whose component ``i`` is the flat value ``values[i]``."""
    samplings = samplings or [(1, 1)] * len(values)
    ids = ids or list(range(1, len(values) + 1))
    scan = _flat_scan(width, height, samplings, values, range(len(values)))
    return (
        b"\xff\xd8"
        + markers
        + _segment(0xDB, b"\x00" + b"\x08" * 64)
        + _segment(0xC0, _sof(width, height, samplings, ids))
        + _segment(0xC4, _DC_TABLE + _AC_TABLE)
        + _segment(0xDA, _sos(ids), scan)
        + b"\xff\xd9"
    )


def _pixel(data: bytes) -> tuple[int, ...]:
    """The single colour of a flat JPEG."""
    image = decode_jpeg(data)
    assert image.rgba == image.rgba[:4] * (image.width * image.height)
    return tuple(image.rgba[:4])


# -- exact pixels ------------------------------------------------------------

EXACT = [
    "grey", "s444", "s422", "s420", "s440", "s411", "s31", "rgb", "scans",
    "scans2", "restart1", "restart3", "q10", "q75", "q100", "q16bit",
    "size1x1", "size7x9", "size8x8", "size16x16", "size17x33",
]  # fmt: skip


@pytest.mark.parametrize("name", EXACT)
def test_pixels_equal_djpeg(name: str) -> None:
    _same(decode_jpeg(_read(name)), _expected(name))


def test_every_expected_file_is_tested() -> None:
    assert sorted([*EXACT, "p-flat"]) == sorted(
        path.stem for path in DATA.glob("*.png")
    )


def test_the_16_bit_fixture_has_a_16_bit_table() -> None:
    tables = [body for marker, body, _ in _split(_read("q16bit")) if marker == 0xDB]
    assert any(body[0] >> 4 == 1 for body in tables)


def test_bytearray_and_memoryview_are_accepted() -> None:
    data = _read("s420")
    _same(decode_jpeg(bytearray(data)), _expected("s420"))
    _same(decode_jpeg(memoryview(data)), _expected("s420"))


def test_fractional_sampling_ratios_replicate_the_nearest_sample() -> None:
    # djpeg refuses these, so there is no reference.
    data = _flat([90, 120, 200], width=30, height=9, samplings=[(3, 1), (2, 1), (1, 1)])
    assert _pixel(data) == _pixel(_flat([90, 120, 200]))


# -- colour ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("markers", "ids", "expected"),
    [
        (b"", (1, 2, 3), "ycbcr"),
        (b"", (7, 8, 9), "ycbcr"),
        (b"", tuple(b"RGB"), "rgb"),
        (_JFIF, tuple(b"RGB"), "ycbcr"),
        (_JFIF + _adobe(0), (1, 2, 3), "ycbcr"),
        (_adobe(0), (1, 2, 3), "rgb"),
        (_adobe(1), tuple(b"RGB"), "ycbcr"),
    ],
)
def test_three_component_colour_space(
    markers: bytes, ids: tuple[int, ...], expected: str
) -> None:
    colour = _pixel(_flat([100, 90, 200], ids=ids, markers=markers))
    if expected == "rgb":
        assert colour == (100, 90, 200, 255)
    else:
        # R = Y + 1.402 (Cr - 128) and so on, in fixed point.
        assert colour == (201, 62, 33, 255)


def _ink(c: int, k: int) -> int:
    return round(c * k / 255)


@pytest.mark.parametrize("values", [(200, 100, 50, 180), (0, 255, 128, 77)])
def test_cmyk_with_an_adobe_marker_is_inverted_already(
    values: tuple[int, int, int, int],
) -> None:
    c, m, y, k = values
    data = _flat(values, markers=_adobe(0))
    assert _pixel(data) == (_ink(c, k), _ink(m, k), _ink(y, k), 255)


def test_cmyk_without_an_adobe_marker() -> None:
    assert _pixel(_flat([200, 100, 50, 180])) == (
        _ink(55, 75),
        _ink(155, 75),
        _ink(205, 75),
        255,
    )


def test_ycck() -> None:
    # Y, Cb, Cr of the rule above give (201, 62, 33), so C, M, Y are inverted.
    data = _flat([100, 90, 200, 180], markers=_adobe(2))
    assert _pixel(data) == (_ink(54, 180), _ink(193, 180), _ink(222, 180), 255)


# -- orientation -------------------------------------------------------------


def _exif(value: int, order: str, *, kind: int = 3, tag: int = 0x0112) -> bytes:
    mark, code = (b"II", "<") if order == "little" else (b"MM", ">")
    tiff = mark + struct.pack(code + "HIH", 42, 8, 2)
    # An unrelated tag first, then the orientation.
    tiff += struct.pack(code + "HHIHH", 0x0100, 3, 1, 64, 0)
    tiff += struct.pack(code + "HHIHH", tag, kind, 1, value, 0)
    return _segment(0xE1, b"Exif\0\0" + tiff + bytes(4))


def _oriented(image: Image, orientation: int) -> Image:
    width, height = image.width, image.height

    def at(x: int, y: int) -> bytes:
        return image.rgba[(y * width + x) * 4 :][:4]

    source = {
        1: lambda x, y: (x, y),
        2: lambda x, y: (width - 1 - x, y),
        3: lambda x, y: (width - 1 - x, height - 1 - y),
        4: lambda x, y: (x, height - 1 - y),
        5: lambda x, y: (y, x),
        6: lambda x, y: (y, height - 1 - x),
        7: lambda x, y: (width - 1 - y, height - 1 - x),
        8: lambda x, y: (width - 1 - y, x),
    }[orientation]
    if orientation > 4:
        out_width, out_height = height, width
    else:
        out_width, out_height = width, height
    return Image(
        out_width,
        out_height,
        b"".join(
            at(*source(x, y)) for y in range(out_height) for x in range(out_width)
        ),
    )


@pytest.mark.parametrize("order", ["little", "big"])
@pytest.mark.parametrize("orientation", range(1, 9))
def test_exif_orientation(orientation: int, order: str) -> None:
    data = _insert(_read("s420"), _exif(orientation, order))
    image = decode_jpeg(data)
    assert (image.width, image.height) == ((27, 37) if orientation > 4 else (37, 27))
    _same(image, _oriented(_expected("s420"), orientation))


@pytest.mark.parametrize(
    "segment",
    [
        _exif(0, "little"),
        _exif(9, "big"),
        _exif(6, "little", kind=4),
        _exif(6, "little", tag=0x0113),
        _segment(0xE1, b"Exif\0\0"),
        _segment(0xE1, b"Exif\0\0XX\x00\x2a\x00\x00\x00\x08"),
        _segment(0xE1, b"Exif\0\0MM\x00\x2b\x00\x00\x00\x08"),
        _segment(0xE1, b"Exif\0\0MM\x00\x2a\xff\xff\xff\xff"),
        _segment(0xE1, b"Exif\0\0MM\x00\x2a\x00\x00\x00\x08\xff\xff"),
        _segment(0xE1, b"Exif\0\0MM\x00\x2a\x00\x00\x00\x08\x00\x01\x01\x12"),
        _segment(0xE1, b"http://ns.adobe.com/xap/1.0/\0<x/>"),
    ],
)
def test_broken_or_foreign_exif_leaves_the_image_as_stored(segment: bytes) -> None:
    _same(decode_jpeg(_insert(_read("s420"), segment)), _expected("s420"))


def test_the_first_exif_segment_decides() -> None:
    data = _insert(_read("s420"), _exif(3, "little") + _exif(6, "little"))
    _same(decode_jpeg(data), _oriented(_expected("s420"), 3))


# -- tolerated variations ----------------------------------------------------


def test_fill_bytes_extra_segments_and_padding() -> None:
    parts = _split(_read("restart1"))
    data = b"\xff\xd8" + b"".join(
        b"\xff\xff" + _segment(*part) + b"\xff" for part in parts
    )
    data += (
        b"\xff\xfe\x00\x05abc" + _segment(0xE7, b"x" * 100) + _segment(0xDC, b"\0\1")
    )
    _same(decode_jpeg(data + b"\xff\xd9" + b"\0padding\xff" * 9), _expected("restart1"))


def test_fill_bytes_before_restart_markers() -> None:
    data = _read("restart1").replace(b"\xff\xd1", b"\xff\xff\xff\xd1")
    _same(decode_jpeg(data), _expected("restart1"))


@pytest.mark.parametrize("name", ["s420", "restart1", "scans"])
def test_missing_eoi_is_accepted(name: str) -> None:
    data = _read(name)
    assert data.endswith(b"\xff\xd9")
    _same(decode_jpeg(data[:-2]), _expected(name))
    _same(decode_jpeg(data[:-1]), _expected(name))
    _same(decode_jpeg(data[:-2] + b"\xff\xfe\x00\x40cut"), _expected(name))


def test_a_restart_marker_after_the_last_mcu_is_accepted() -> None:
    data = _read("s420")
    _same(decode_jpeg(data[:-2] + b"\xff\xd0\xff\xd9"), _expected("s420"))


def test_tables_split_over_segments_or_merged_into_one() -> None:
    parts = _split(_read("s420"))
    tables = {m: [b for f, b, _ in parts if f == m] for m in (0xDB, 0xC4)}
    merged = [part for part in parts if part[0] not in tables]
    merged[1:1] = [(m, b"".join(bodies), b"") for m, bodies in tables.items()]
    _same(decode_jpeg(_join(merged)), _expected("s420"))


def test_a_16_bit_table_means_the_same_as_an_8_bit_one() -> None:
    def widen(body: bytes) -> bytes:
        return bytes((body[0] | 0x10,)) + b"".join(bytes((0, v)) for v in body[1:65])

    parts = [
        (m, widen(body) if m == 0xDB else body, scan)
        for m, body, scan in _split(_read("s420"))
    ]
    _same(decode_jpeg(_join(parts)), _expected("s420"))


def test_tables_and_restart_interval_redefined_between_scans() -> None:
    values = [100, 90, 200]
    samplings = [(1, 1)] * 3
    data = (
        b"\xff\xd8"
        + _segment(0xC1, _sof(40, 8, samplings, (1, 2, 3)))
        + _segment(0xC4, _DC_TABLE + _AC_TABLE)
    )
    for member, restart in enumerate((0, 2, 1)):
        # Another step size each time, with the values adjusted to it.
        step = 8 << member
        flat = [(value - 128) // (1 << member) + 128 for value in values]
        data += (
            _segment(0xDB, b"\x00" + bytes((step,)) * 64)
            + _segment(0xDD, struct.pack(">H", restart))
            + _segment(
                0xDA,
                _sos((member + 1,)),
                _flat_scan(40, 8, samplings, flat, [member], restart),
            )
        )
    colour = [(v - 128) // (1 << i) * (1 << i) + 128 for i, v in enumerate(values)]
    assert _pixel(data + b"\xff\xd9") == _pixel(_flat(colour))


# -- unsupported and invalid files --------------------------------------------


@pytest.mark.parametrize(
    ("marker", "message"),
    [
        (0xC3, "lossless"),
        (0xC5, "hierarchical"),
        (0xC6, "hierarchical"),
        (0xC7, "hierarchical lossless"),
        (0xC9, "arithmetic"),
        (0xCA, "arithmetic-coded progressive"),
        (0xCB, "arithmetic-coded lossless"),
        (0xCC, "arithmetic"),
        (0xCD, "arithmetic-coded hierarchical"),
        (0xCE, "arithmetic-coded hierarchical"),
        (0xCF, "arithmetic-coded hierarchical"),
        (0xDE, "hierarchical"),
        (0xDF, "hierarchical"),
    ],
)
def test_unsupported_types(marker: int, message: str) -> None:
    data = _read("s420").replace(b"\xff\xc0", bytes((0xFF, marker)), 1)
    with pytest.raises(ImageDecodeError, match=message):
        decode_jpeg(data)


def test_12_bit_samples() -> None:
    data = _read("s420").replace(b"\xff\xc0", b"\xff\xc1", 1)
    with pytest.raises(ImageDecodeError, match="12-bit"):
        decode_jpeg(_change(data, 0xC1, 0, 12))


def _rejects(data: bytes, message: str) -> None:
    with pytest.raises(ImageDecodeError, match=message):
        decode_jpeg(data)


def test_not_a_jpeg() -> None:
    _rejects(b"", "SOI")
    _rejects(b"\x89PNG\r\n\x1a\n", "SOI")


@pytest.mark.parametrize(
    ("offset", "values", "message"),
    [
        (1, (0, 0), "DNL"),
        (3, (0, 0), "width is 0"),
        (5, (0,), "0 components"),
        (5, (2,), "2 components"),
        (5, (5,), "5 components"),
        (5, (1,), "SOF segment length"),
        (7, (0x01,), "sampling"),
        (7, (0x10,), "sampling"),
        (7, (0x51,), "sampling"),
        (7, (0x15,), "sampling"),
        (8, (4,), "quantization table id"),
        (8, (3,), "undefined quantization table"),
        (9, (1,), "duplicate"),
        (7, (0x44,), "blocks, at most 10"),
    ],
)
def test_invalid_frame_header(
    offset: int, values: tuple[int, ...], message: str
) -> None:
    _rejects(_change(_read("s420"), 0xC0, offset, *values), message)


@pytest.mark.parametrize(
    ("marker", "offset", "values", "message"),
    [
        (0xDB, 0, (0x20,), "DQT"),
        (0xDB, 0, (0x04,), "DQT"),
        (0xDB, 0, (0x10,), "truncated JPEG DQT"),
        (0xC4, 0, (0x20,), "DHT class"),
        (0xC4, 0, (0x04,), "DHT class"),
        (0xC4, 1, (3, 1, 2), "oversubscribed"),
        (0xC4, 16, (255,), "DHT"),
        (0xC4, 17, (16,), "DC Huffman symbol"),
        (0xDA, 0, (0,), "SOS"),
        (0xDA, 0, (5,), "SOS"),
        (0xDA, 0, (2,), "SOS"),
        (0xDA, 1, (9,), "unknown component"),
        (0xDA, 3, (1,), "two scans"),
        (0xDA, 2, (0x40,), "Huffman table id"),
        (0xDA, 2, (0x04,), "Huffman table id"),
        (0xDA, 2, (0x30,), "undefined DC"),
        (0xDA, 2, (0x03,), "undefined AC"),
    ],
)
def test_invalid_segments(
    marker: int, offset: int, values: tuple[int, ...], message: str
) -> None:
    _rejects(_change(_read("s420"), marker, offset, *values), message)


def test_broken_marker_stream() -> None:
    data = _read("s420")
    _rejects(_insert(data, _segment(0xDD, b"\0")), "DRI")
    _rejects(_insert(data, b"\x00"), "expected a JPEG marker")
    _rejects(_insert(data, b"\xff\x00"), "invalid JPEG marker")
    _rejects(_insert(data, b"\xff\xd8"), "second SOI")
    _rejects(_insert(data, b"\xff\xfe\x00\x01"), "segment length")
    _rejects(_insert(data, _segment(0xDA, _sos((1,)))), "SOS marker before SOF")
    _rejects(data[:30], "truncated JPEG segment")
    _rejects(_insert(data, _segment(0xC0, _sof(8, 8, [(1, 1)], (1,)))), "second SOF")
    _rejects(_insert(data, _segment(0xC4, b"\x00\x01")), "DHT")
    _rejects(b"\xff\xd8\xff\xd9", "no image")
    _rejects(_without(data, 0xDA), "no image")
    _rejects(_without(data, 0xC4), "undefined DC")
    _rejects(_without(data, 0xDB), "undefined quantization")
    _rejects(_insert(data, _segment(0xC0, b"\x08\0\x08")), "truncated JPEG SOF")


def test_a_component_in_no_scan() -> None:
    parts = _split(_read("scans"))
    last = max(i for i, part in enumerate(parts) if part[0] == 0xDA)
    _rejects(_join(parts[:last]), "in no scan")


def test_a_component_in_two_scans() -> None:
    parts = _split(_read("scans"))
    _rejects(_join(parts + [p for p in parts if p[0] == 0xDA][:1]), "in two scans")


def _grey_scan(scan: bytes, ac: bytes = _AC_TABLE, quant: int = 8) -> bytes:
    return (
        b"\xff\xd8"
        + _segment(0xDB, b"\x00" + bytes((quant,)) * 64)
        + _segment(0xC0, _sof(8, 8, [(1, 1)], (1,)))
        + _segment(0xC4, _DC_TABLE + ac)
        + _segment(0xDA, _sos((1,)), scan)
        + b"\xff\xd9"
    )


def _ac_table(symbol: int) -> bytes:
    """A table whose only code, ``0``, means ``symbol``."""
    return b"\x10\x01" + bytes(15) + bytes((symbol,))


@pytest.mark.parametrize(
    ("scan", "symbol"),
    [
        # Five runs of 15 zeros and a coefficient: the fourth passes 63.
        (b"\x05\x57", 0xF1),
        # Four runs of 16 zeros.
        (b"\x00\x00", 0xF0),
    ],
)
def test_coefficient_position_past_63(scan: bytes, symbol: int) -> None:
    _rejects(_grey_scan(scan, _ac_table(symbol)), "past 63")


def test_bad_huffman_code() -> None:
    # DC codes are 0000 to 1011 and the only AC code is 0.
    _rejects(_grey_scan(b"\xf0\x00"), "bad Huffman code")
    _rejects(_grey_scan(b"\x0c\x00"), "bad Huffman code")


def test_a_code_too_long_to_share_the_lookup_with_its_value() -> None:
    # A 9-bit AC code with 10 value bits does not fit in 16 bits.
    ac = b"\x10" + bytes(8) + b"\x02" + bytes(7) + b"\x0a\x00"
    bits = _Bits()
    bits.add(0, 4)  # DC difference 0
    bits.add(0, 9)  # a coefficient of 10 value bits follows
    bits.add(512, 10)
    bits.add(1, 9)  # end of block
    image = decode_jpeg(_grey_scan(bits.data(), ac, quant=1))
    # The first horizontal frequency is a falling cosine.
    row = list(image.rgba[0:32:4])
    assert row == sorted(row, reverse=True)
    assert row[0] > row[-1]


def test_restart_markers_must_be_there_and_in_order() -> None:
    data = _read("restart1")
    _rejects(data.replace(b"\xff\xd1", b"\xff\xd2", 1), "misnumbered")
    _rejects(data.replace(b"\xff\xd1", b"", 1), "misnumbered|missing")
    last = max(data.rfind(bytes((0xFF, 0xD0 + n))) for n in range(8))
    _rejects(data[:last] + data[last + 2 :], "missing restart")
    _rejects(data[:-2] + b"\xff\xd0abc\xff\xd9", "unexpected restart")
    _rejects(_without(data, 0xDD), "unexpected restart")


@pytest.mark.parametrize("name", ["s420", "restart1", "scans"])
@pytest.mark.parametrize("extra", [b"\0\0", b"\x12\x34", b"\xff\x00" * 40, bytes(5000)])
def test_extra_bytes_after_a_complete_scan_are_ignored(name: str, extra: bytes) -> None:
    parts = _split(_read(name))
    padded = [(m, body, scan + extra if m == 0xDA else scan) for m, body, scan in parts]
    _same(decode_jpeg(_join(padded)), _expected(name))


def test_extra_bytes_before_a_restart_marker() -> None:
    data = _read("restart1")
    _rejects(data.replace(b"\xff\xd1", b"\x12\x34\xff\xd1", 1), "before a restart")


def test_extra_bytes_do_not_hide_a_truncated_scan() -> None:
    data = _read("q100")
    _rejects(data[: len(data) - 400] + b"\0\0\xff\xd9", "truncated")


def test_truncated_scan() -> None:
    data = _read("q100")
    _rejects(data[: len(data) - 40], "truncated")
    _rejects(data[: len(data) - 40] + b"\xff\xd9", "truncated")


def test_oversized_dimensions_are_rejected_before_allocating() -> None:
    with pytest.raises(ImageDecodeError, match="max_pixels"):
        decode_jpeg(_read("s420"), max_pixels=37 * 27 - 1)
    assert decode_jpeg(_read("s420"), max_pixels=37 * 27).width == 37
    for name in ("s420", "scans", "grey"):
        data = _change(_read(name), 0xC0, 1, *struct.pack(">HH", 700, 65_000))
        tracemalloc.start()
        try:
            start = time.perf_counter()
            _rejects(data, "too little data")
            assert time.perf_counter() - start < 0.2
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert peak < 1_000_000


# -- robustness --------------------------------------------------------------


def _outcome(data: bytes) -> Image | None:
    start = time.perf_counter()
    try:
        image = decode_jpeg(data)
    except ImageDecodeError:
        image = None
    assert time.perf_counter() - start < 2.0
    return image


@pytest.mark.parametrize("name", ["size16x16", "restart1", "scans2"])
def test_cut_at_every_byte(name: str) -> None:
    data = _insert(_read(name), _exif(1, "big"))
    complete = decode_jpeg(data)
    for length in range(len(data)):
        image = _outcome(data[:length])
        if image is not None:
            _same(image, complete)


@pytest.mark.slow
@pytest.mark.parametrize("name", ["size16x16", "restart3", "scans2", "q16bit"])
def test_flipped_bytes(name: str) -> None:
    data = _insert(_read(name), _exif(6, "little"))
    generator = random.Random(name)
    for _ in range(1_200):
        broken = bytearray(data)
        for _ in range(generator.choice((1, 1, 2, 8))):
            broken[generator.randrange(2, len(broken))] = generator.randrange(256)
        _outcome(bytes(broken))


# -- the decoder protocol and Page -------------------------------------------


def test_decode_image_picks_the_jpeg_decoder() -> None:
    result = decode_image(_read("s420"))
    assert not result.is_animated
    _same(result.image, _expected("s420"))
    assert JpegDecoder().matches(b"\xff\xd8\xff\xe0")
    assert not JpegDecoder().matches(b"\x89PNG")


def _page(html: str, data: object, **kwargs: object) -> renderer.Page:
    return renderer.Page(
        dom.parse(f"<body style='margin:0'>{html}"),
        viewport_width=200,
        loader=lambda _url: data,
        **kwargs,
    )


def _drawn(page: renderer.Page) -> DrawImage:
    (command,) = [c for c in page.display_list() if isinstance(c, DrawImage)]
    assert page.image_errors == {}
    return command


def test_page_img() -> None:
    command = _drawn(_page("<img src=a.jpg style='display:block'>", _read("s420")))
    assert (command.rect.width, command.rect.height) == (37, 27)
    _same(command.image, _expected("s420"))


def test_page_rotated_img_has_its_sides_swapped() -> None:
    data = _insert(_read("s420"), _exif(6, "little"))
    command = _drawn(_page("<img src=a.jpg style='display:block'>", data))
    assert (command.rect.width, command.rect.height) == (27, 37)
    _same(command.image, _oriented(_expected("s420"), 6))


def test_page_jpeg_served_as_png() -> None:
    data = renderer.Resource(_read("s420"), "image/png")
    _same(_drawn(_page("<img src=a.png>", data)).image, _expected("s420"))


def test_page_jpeg_background_image() -> None:
    page = _page(
        "<div style='width:37px;height:27px;background-image:url(a.jpg)'></div>",
        _read("s420"),
    )
    buffer = renderer.RasterBackend(37, 27)
    page.paint(buffer)
    assert page.image_errors == {}
    equal = bytes(buffer.rgba) == _expected("s420").rgba
    assert equal


def test_a_user_decoder_wins_over_the_built_in() -> None:
    own = Image(2, 3, b"\x01\x02\x03\xff" * 6)

    class Own:
        mime_types = ("image/jpeg",)

        def matches(self, header: bytes) -> bool:
            return header.startswith(b"\xff\xd8")

        def decode(self, data: bytes, request: renderer.DecodeRequest) -> DecodedImage:
            return DecodedImage((ImageFrame(own),))

    page = _page("<img src=a.jpg>", _read("s420"), image_decoders=[Own()])
    assert _drawn(page).image is own


# -- progressive -------------------------------------------------------------

# Progressive rewrites of the sequential files of the same name.
REWRITTEN = [
    "grey", "s444", "s422", "s420", "s440", "s411", "s31", "rgb", "q10", "q100",
    "restart1", "restart3", "size1x1", "size7x9", "size8x8", "size16x16",
    "size17x33",
]  # fmt: skip
# Scan scripts of s420: see the README.
SCRIPTS = ["spectral", "successive", "deep", "separate"]


@pytest.mark.parametrize("name", REWRITTEN)
def test_progressive_pixels_equal_djpeg(name: str) -> None:
    data = _read(f"p-{name}")
    assert b"\xff\xc2" in data
    _same(decode_jpeg(data), _expected(name))


@pytest.mark.parametrize("name", SCRIPTS)
def test_progressive_scan_scripts(name: str) -> None:
    _same(decode_jpeg(_read(f"p-{name}")), _expected("s420"))


def test_end_of_band_runs_over_a_flat_image() -> None:
    _same(decode_jpeg(_read("p-flat")), _expected("p-flat"))


def test_progressive_cmyk_equals_sequential() -> None:
    _same(decode_jpeg(_read("p-cmyk")), decode_jpeg(_read("cmyk")))


def test_progressive_exif_orientation() -> None:
    data = _insert(_read("p-s420"), _exif(6, "big"))
    _same(decode_jpeg(data), _oriented(_expected("s420"), 6))


def _scan_indexes(parts: Sequence[tuple[int, bytes, bytes]]) -> list[int]:
    return [i for i, part in enumerate(parts) if part[0] == 0xDA]


def test_scans_that_stop_early_need_eoi() -> None:
    parts = _split(_read("p-s420"))
    complete = decode_jpeg(_read("p-s420"))
    scans = _scan_indexes(parts)
    # p-s420 starts with the DC scan of all three components.
    for index in scans[1:]:
        data = _join(parts[:index])
        image = decode_jpeg(data)
        assert (image.width, image.height) == (37, 27)
        unequal = image.rgba != complete.rgba
        assert unequal
        _rejects(data[:-2], "scans are incomplete")
        _rejects(data[:-2] + b"\xff\xfe\x00\x40cut", "scans are incomplete")


def test_every_component_needs_its_dc_scan() -> None:
    parts = _split(_read("p-separate"))
    first, second, third = _scan_indexes(parts)[:3]
    for end in (second, third):
        _rejects(_join(parts[:end]), "in no scan")
        _rejects(_join(parts[:end])[:-2], "in no scan")
    _rejects(_join(parts[:first]), "no image")


# -- hand written progressive scans ------------------------------------------

# (Ss, Se, Ah, Al, entropy data) of a grey image.
_Scan = tuple[int, int, int, int, bytes]


def _progressive(
    scans: Sequence[_Scan],
    *,
    symbol: int = 0x00,
    width: int = 8,
    height: int = 8,
) -> bytes:
    """A grey progressive file whose only AC code, ``0``, means ``symbol``."""
    data = (
        b"\xff\xd8"
        + _segment(0xDB, b"\x00" + b"\x08" * 64)
        + _segment(0xC2, _sof(width, height, [(1, 1)], (1,)))
        + _segment(0xC4, _DC_TABLE + _ac_table(symbol))
    )
    for ss, se, ah, al, scan in scans:
        data += _segment(0xDA, bytes((1, 1, 0, ss, se, ah << 4 | al)), scan)
    return data + b"\xff\xd9"


# A DC difference of 0, a refinement bit of 0 and an end of band, padded with ones.
_DC = (0, 0, 0, 0, b"\x0f")
_EOB = b"\x7f"


@pytest.mark.parametrize(
    ("scans", "message"),
    [
        ([(64, 64, 0, 0, _EOB)], "progressive band"),
        ([(1, 64, 0, 0, _EOB)], "progressive band"),
        ([(5, 4, 0, 0, _EOB)], "progressive band"),
        ([(0, 1, 0, 0, _EOB)], "progressive band"),
        ([(0, 0, 0, 14, b"\x0f")], "successive approximation"),
        ([(0, 0, 2, 0, b"\x0f")], "successive approximation"),
        ([(0, 0, 1, 1, b"\x0f")], "successive approximation"),
        ([(1, 63, 0, 0, _EOB)], "before its DC scan"),
        ([(1, 63, 1, 0, _EOB)], "before its DC scan"),
        ([(0, 0, 1, 0, b"\x7f")], "does not follow on"),
        ([_DC, _DC], "two first scans"),
        ([_DC, (1, 9, 0, 0, _EOB), (9, 63, 0, 0, _EOB)], "two first scans"),
        ([_DC, (1, 63, 1, 0, _EOB)], "does not follow on"),
        ([(0, 0, 0, 2, b"\x0f"), (0, 0, 1, 0, b"\x7f")], "does not follow on"),
        ([_DC, (1, 9, 0, 1, _EOB), (1, 10, 1, 0, _EOB)], "does not follow on"),
    ],
)
def test_invalid_progression(scans: list[_Scan], message: str) -> None:
    _rejects(_progressive(scans), message)


def test_an_ac_scan_of_two_components() -> None:
    # The first scan of p-s420 is DC only: give it an AC band.
    data = _change(_read("p-s420"), 0xDA, 7, 1, 5)
    _rejects(data, "more than one component")


@pytest.mark.parametrize(
    ("symbol", "scan", "message"),
    [
        # A run of 15 zeros and a coefficient, or 16 zeros, in a band of 5.
        (0xF1, b"\x7f", "past the band"),
        (0xF0, b"\x7f", "past the band"),
        # An end-of-band run of 2 or more blocks in an image of one.
        (0x10, b"\x3f", "past the last block"),
    ],
)
@pytest.mark.parametrize("refinement", [False, True])
def test_invalid_ac_symbols(
    symbol: int, scan: bytes, message: str, refinement: bool
) -> None:
    scans = [_DC, (1, 5, 0, int(refinement), _EOB)]
    if not refinement:
        scans[1] = (1, 5, 0, 0, scan)
        _rejects(_progressive(scans, symbol=symbol), message)
        return
    # The first scan is an end of band under a table of its own.
    head = _progressive(scans)[:-2]
    tail = _segment(0xC4, _ac_table(symbol))
    tail += _segment(0xDA, bytes((1, 1, 0, 1, 5, 0x10)), scan)
    _rejects(head + tail + b"\xff\xd9", message)


def test_a_refinement_symbol_of_size_2() -> None:
    head = _progressive([_DC, (1, 5, 0, 1, _EOB)])[:-2]
    tail = _segment(0xC4, _ac_table(0x02))
    tail += _segment(0xDA, bytes((1, 1, 0, 1, 5, 0x10)), b"\x7f")
    _rejects(head + tail + b"\xff\xd9", "size above 1")


def test_bad_huffman_code_in_progressive_scans() -> None:
    _rejects(_progressive([(0, 0, 0, 0, b"\xf0\x00")]), "bad Huffman code")
    _rejects(_progressive([_DC, (1, 63, 0, 0, b"\x80")]), "bad Huffman code")
    refinement = [_DC, (1, 63, 0, 1, _EOB), (1, 63, 1, 0, b"\x80")]
    _rejects(_progressive(refinement), "bad Huffman code")


@pytest.mark.parametrize(
    "scans",
    [
        [(0, 0, 0, 0, b"")],
        [_DC, (0, 63, 0, 0, b"")],
        [(0, 0, 0, 1, b"\x0f"), (0, 0, 1, 0, b"")],
        [_DC, (1, 63, 0, 0, b"")],
        [_DC, (1, 63, 0, 1, _EOB), (1, 63, 1, 0, b"")],
    ],
)
def test_empty_scans(scans: list[_Scan]) -> None:
    message = "truncated|progressive band"
    _rejects(_progressive(scans), message)


def test_coefficient_out_of_range() -> None:
    # A DC difference of 2047, shifted by 13 bits.
    _rejects(_progressive([(0, 0, 0, 13, b"\xb7\xff\x00")]), "out of range")
    # A coefficient of 3 bits, shifted by 13.
    scans = [_DC, (1, 1, 0, 13, b"\x7f")]
    _rejects(_progressive(scans, symbol=0x03), "out of range")


def _many_scans(count: int) -> bytes:
    scans = [_DC]
    scans += [(k, k, 0, 1, _EOB) for k in range(1, 64)]
    scans += [(k, k, 1, 0, _EOB) for k in range(1, 64)]
    return _progressive(scans[:count])


def test_at_most_100_scans() -> None:
    assert _pixel(_many_scans(100)) == (128, 128, 128, 255)
    _rejects(_many_scans(101), "more than 100 scans")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (_without(_read("p-s420"), 0xC4), "undefined DC"),
        (_without(_read("p-s420"), 0xDB), "undefined quantization"),
        (_change(_read("p-s420"), 0xC2, 7, 0x44), "blocks, at most 10"),
        (_change(_read("p-s420"), 0xDA, 3, 1), "two scans"),
    ],
)
def test_invalid_progressive_files(data: bytes, message: str) -> None:
    _rejects(data, message)


def test_ac_scan_with_an_undefined_table() -> None:
    parts = _split(_read("p-grey"))
    first_ac = _scan_indexes(parts)[1]
    kept = [
        part
        for i, part in enumerate(parts)
        if not (part[0] == 0xC4 and i < first_ac and part[1][0] >> 4)
    ]
    _rejects(_join(kept), "undefined AC")


def test_scans_need_only_their_own_tables() -> None:
    # No AC table for DC scans, and none at all for a DC refinement.
    data = (
        b"\xff\xd8"
        + _segment(0xDB, b"\x00" + b"\x08" * 64)
        + _segment(0xC2, _sof(8, 8, [(1, 1)], (1,)))
        + _segment(0xC4, _DC_TABLE)
        + _segment(0xDA, bytes((1, 1, 0, 0, 0, 0x01)), b"\x0f")
    )
    without_tables = data.replace(_segment(0xC4, _DC_TABLE), b"")
    assert _pixel(data + b"\xff\xd9") == (128, 128, 128, 255)
    refinement = _segment(0xDA, bytes((1, 1, 0, 0, 0, 0x10)), b"\xff\x00")
    # A refinement bit of 1 adds 1 to the DC coefficient of 0, times 8.
    assert _pixel(data + refinement + b"\xff\xd9") == (129, 129, 129, 255)
    _rejects(without_tables + b"\xff\xd9", "undefined DC")


def test_the_quantization_table_of_the_first_scan_is_used() -> None:
    parts = _split(_read("p-s420"))
    second = _scan_indexes(parts)[1]
    redefined = [(0xDB, bytes((i,)) + b"\x01" * 64, b"") for i in (0, 1)]
    _same(
        decode_jpeg(_join(parts[:second] + redefined + parts[second:])),
        _expected("s420"),
    )


def test_progressive_restart_markers() -> None:
    data = _read("p-restart1")
    _rejects(data.replace(b"\xff\xd1", b"\xff\xd2", 1), "misnumbered")
    _rejects(data.replace(b"\xff\xd1", b"", 1), "misnumbered|missing")
    _rejects(_without(data, 0xDD), "unexpected restart")


@pytest.mark.parametrize("name", ["p-restart1", "p-restart3"])
def test_extra_bytes_before_a_progressive_restart_marker(name: str) -> None:
    parts = _split(_read(name))
    kinds = set()
    for index in _scan_indexes(parts):
        marker, body, scan = parts[index]
        if b"\xff\xd0" not in scan:
            continue
        broken = list(parts)
        broken[index] = (marker, body, scan.replace(b"\xff\xd0", b"ab\xff\xd0"))
        _rejects(_join(broken), "before a restart")
        kinds.add((body[-3] > 0, body[-1] >> 4 > 0))
    # DC and AC, first scans and refinements.
    assert len(kinds) == 4


@pytest.mark.parametrize("name", ["p-restart1", "p-s420", "p-deep"])
def test_extra_bytes_after_progressive_scans_are_ignored(name: str) -> None:
    parts = _split(_read(name))
    padded = [
        (m, body, scan + b"\x12\x34" if m == 0xDA else scan) for m, body, scan in parts
    ]
    source = "restart1" if name == "p-restart1" else "s420"
    _same(decode_jpeg(_join(padded)), _expected(source))


@pytest.mark.parametrize("name", ["p-s420", "p-deep", "p-restart1"])
def test_each_truncated_scan_is_rejected(name: str) -> None:
    parts = _split(_read(name))
    for index in _scan_indexes(parts):
        marker, body, scan = parts[index]
        broken = list(parts)
        broken[index] = (marker, body, scan[: len(scan) // 3])
        _rejects(_join(broken), "truncated|end-of-band|bad Huffman|past the band")


def test_oversized_progressive_dimensions_are_rejected_before_allocating() -> None:
    for name in ("p-s420", "p-separate", "p-grey"):
        data = _change(_read(name), 0xC2, 1, *struct.pack(">HH", 700, 65_000))
        tracemalloc.start()
        try:
            start = time.perf_counter()
            _rejects(data, "too little data")
            assert time.perf_counter() - start < 0.2
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert peak < 1_000_000


@pytest.mark.slow
@pytest.mark.parametrize("name", ["p-size16x16", "p-restart1", "p-deep"])
def test_cut_progressive_at_every_byte(name: str) -> None:
    data = _insert(_read(name), _exif(1, "big"))
    complete = decode_jpeg(data)
    for length in range(len(data)):
        image = _outcome(data[:length])
        if image is not None:
            _same(image, complete)


@pytest.mark.slow
@pytest.mark.parametrize(
    "name", ["p-size16x16", "p-restart3", "p-deep", "p-spectral", "p-separate"]
)
def test_flipped_progressive_bytes(name: str) -> None:
    data = _insert(_read(name), _exif(6, "little"))
    generator = random.Random(name)
    for _ in range(1_200):
        broken = bytearray(data)
        for _ in range(generator.choice((1, 1, 2, 8))):
            broken[generator.randrange(2, len(broken))] = generator.randrange(256)
        _outcome(bytes(broken))


def test_page_progressive_img() -> None:
    command = _drawn(_page("<img src=a.jpg style='display:block'>", _read("p-s420")))
    assert (command.rect.width, command.rect.height) == (37, 27)
    _same(command.image, _expected("s420"))
