"""Tests for the BMP decoder (bmp 1).

The files under ``data/bmp`` are made by ``make.sh`` with ImageMagick and
decoded back with ImageMagick, so the expected PNG says exactly what the file
holds. The hand-built files cover what ImageMagick will not write: a 32-bit
image, a top-down one, 16-bit BI_RGB and the error cases.
"""

from __future__ import annotations

import base64
import struct
import time
import tracemalloc
from pathlib import Path

import pytest

from fastenough import dom, renderer
from fastenough.renderer import (
    BmpDecoder,
    DecodedImage,
    Image,
    ImageDecodeError,
    decode_bmp,
    decode_image,
    decode_png,
)
from fastenough.utils.progress import ProgressCancelled

DATA = Path(__file__).parent / "data" / "bmp"

Pixel = tuple[int, int, int, int]
RED: Pixel = (255, 0, 0, 255)
GREEN: Pixel = (0, 255, 0, 255)
BLUE: Pixel = (0, 0, 255, 255)
WHITE: Pixel = (255, 255, 255, 255)
CLEAR: Pixel = (0, 0, 0, 0)


# --- Building files by hand -------------------------------------------------


def _info(
    width: int,
    height: int,
    bits: int,
    compression: int = 0,
    *,
    colors_used: int = 0,
    size_image: int = 0,
    extra: bytes = b"",
) -> bytes:
    """A 40-byte ``BITMAPINFOHEADER``, plus ``extra`` right after it."""
    base = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        height,
        1,
        bits,
        compression,
        size_image,
        0,
        0,
        colors_used,
        0,
    )
    return base + extra


def _core(width: int, height: int, bits: int) -> bytes:
    """A 12-byte ``BITMAPCOREHEADER``."""
    return struct.pack("<IHHHH", 12, width, height, 1, bits)


def _palette(colors: list[Pixel], entry: int = 4) -> bytes:
    out = bytearray()
    for red, green, blue, *_ in colors:
        out += (
            bytes((blue, green, red))[:3]
            if entry == 3
            else bytes((blue, green, red, 0))
        )
    return bytes(out)


def _wrap(dib: bytes, palette: bytes = b"", pixels: bytes = b"") -> bytes:
    offset = 14 + len(dib) + len(palette)
    header = b"BM" + struct.pack("<IHHI", offset + len(pixels), 0, 0, offset)
    return header + dib + palette + pixels


def _pad(row: bytes) -> bytes:
    return row + bytes(-len(row) % 4)


def _rows(rows: list[list[Pixel]], *, top_down: bool) -> list[list[Pixel]]:
    """The file's row order: as given when top-down, reversed otherwise."""
    return rows if top_down else list(reversed(rows))


def _bmp_rgb24(rows: list[list[Pixel]], *, top_down: bool = False) -> bytes:
    height = len(rows)
    width = len(rows[0])
    data = b"".join(
        _pad(b"".join(bytes((p[2], p[1], p[0])) for p in row))
        for row in _rows(rows, top_down=top_down)
    )
    return _wrap(_info(width, -height if top_down else height, 24), pixels=data)


def _bmp_rgb32(rows: list[list[Pixel]], *, top_down: bool = False) -> bytes:
    height = len(rows)
    width = len(rows[0])
    data = b"".join(
        _pad(b"".join(bytes((p[2], p[1], p[0], p[3])) for p in row))
        for row in _rows(rows, top_down=top_down)
    )
    return _wrap(_info(width, -height if top_down else height, 32), pixels=data)


def _bmp_rgb16(words: list[list[int]], *, bits: int = 16) -> bytes:
    """A 16-bit file whose pixel words are given as written."""
    height = len(words)
    width = len(words[0])
    step = bits // 8
    data = b"".join(
        _pad(b"".join(word.to_bytes(step, "little") for word in row))
        for row in reversed(words)
    )
    return _wrap(_info(width, height, bits), pixels=data)


def _bmp_indexed(
    rows: list[list[int]],
    colors: list[Pixel],
    bits: int,
    *,
    entry: int = 4,
    colors_used: int = 0,
) -> bytes:
    """An uncompressed palette file; rows are indices, given top-down."""
    height = len(rows)
    width = len(rows[0])
    if bits == 8:
        packed = [bytes(row) for row in rows]
    elif bits == 4:
        packed = [
            bytes(
                (row[i] << 4) | (row[i + 1] if i + 1 < width else 0)
                for i in range(0, width, 2)
            )
            for row in rows
        ]
    else:
        packed = [
            bytes(
                sum(
                    (row[i] << (7 - (i & 7))) if i < width else 0
                    for i in range(x * 8, x * 8 + 8)
                )
                for x in range((width + 7) // 8)
            )
            for row in rows
        ]
    data = b"".join(_pad(row) for row in reversed(packed))
    full = list(colors) + [(0, 0, 0, 255)] * ((1 << bits) - len(colors))
    dib = (
        _core(width, height, bits)
        if entry == 3
        else _info(width, height, bits, colors_used=colors_used)
    )
    return _wrap(dib, _palette(full, entry), data)


def _bmp_rle(
    width: int,
    height: int,
    bits: int,
    colors: list[Pixel],
    stream: bytes,
    *,
    top_down: bool = False,
    colors_used: int = 0,
) -> bytes:
    """A BI_RLE8 or BI_RLE4 file; ``stream`` is the record stream as written."""
    full = list(colors) + [(0, 0, 0, 255)] * ((1 << bits) - len(colors))
    compression = 1 if bits == 8 else 2
    dib = _info(
        width,
        -height if top_down else height,
        bits,
        compression,
        colors_used=colors_used,
    )
    return _wrap(dib, _palette(full), stream)


def _pixels(image: Image) -> list[list[Pixel]]:
    rgba = image.rgba
    flat = [tuple(rgba[i : i + 4]) for i in range(0, len(rgba), 4)]
    width = image.width
    return [flat[i : i + width] for i in range(0, len(flat), width)]


def _flat(image: Image) -> list[Pixel]:
    rgba = image.rgba
    return [tuple(rgba[i : i + 4]) for i in range(0, len(rgba), 4)]


def _one(data: bytes, **options: object) -> list[Pixel]:
    return _flat(decode_bmp(data, **options).image)  # type: ignore[arg-type]


# --- The files made by make.sh ----------------------------------------------

FIXTURES = ["rgb24", "rgb16", "rgb555", "pal8", "pal4", "pal1", "core", "rle8", "rle4"]


@pytest.mark.parametrize("name", FIXTURES)
def test_fixtures_equal_imagemagick(name: str) -> None:
    decoded = decode_bmp((DATA / f"{name}.bmp").read_bytes())
    expected = decode_png((DATA / f"{name}.png").read_bytes())
    assert decoded.image.rgba == expected.rgba
    assert (decoded.width, decoded.height) == (expected.width, expected.height)
    assert not decoded.is_animated


def test_8bit_fixture_is_uncompressed() -> None:
    data = (DATA / "pal8.bmp").read_bytes()
    compression = int.from_bytes(data[30:34], "little")
    assert compression == 0


# --- Depths and masks -------------------------------------------------------


def test_24bit_bottom_up_and_padding() -> None:
    rows = [[RED, GREEN, BLUE], [WHITE, CLEAR, (10, 20, 30, 255)]]
    image = decode_bmp(_bmp_rgb24(rows)).image
    # Width 3 makes a 9-byte row, padded to 12.
    assert _pixels(image) == [
        [RED, GREEN, BLUE],
        [WHITE, (0, 0, 0, 255), (10, 20, 30, 255)],
    ]


def test_top_down_matches_bottom_up() -> None:
    rows = [[RED, GREEN], [BLUE, WHITE], [(1, 2, 3, 255), (4, 5, 6, 255)]]
    down = _bmp_rgb24(rows, top_down=True)
    up = _bmp_rgb24(rows)
    assert int.from_bytes(down[22:26], "little", signed=True) == -3
    assert _pixels(decode_bmp(down).image) == rows
    assert _one(down) == _one(up)


def test_16bit_rgb_is_555() -> None:
    words = [[(31 << 10), (31 << 5), 31]]
    assert _one(_bmp_rgb16(words)) == [RED, GREEN, BLUE]
    # A mid 5-bit value, scaled the way browsers and ImageMagick round it.
    assert _one(_bmp_rgb16([[16 << 10]])) == [(132, 0, 0, 255)]


def test_16bit_bitfields_565() -> None:
    masks = struct.pack("<III", 0xF800, 0x07E0, 0x001F)
    words = [[(31 << 11), (32 << 5), 31]]
    data = _wrap(
        _info(3, 1, 16, 3, extra=masks),
        pixels=_pad(b"".join(w.to_bytes(2, "little") for w in words[0])),
    )
    assert _one(data) == [RED, (0, 130, 0, 255), BLUE]


def test_five_bit_scale_matches_imagemagick() -> None:
    # Written by hand and read back through ImageMagick to fix the rounding.
    expected = [
        0,
        8,
        16,
        25,
        33,
        41,
        49,
        58,
        66,
        74,
        82,
        90,
        99,
        107,
        115,
        123,
        132,
        140,
        148,
        156,
        165,
        173,
        181,
        189,
        197,
        206,
        214,
        222,
        230,
        239,
        247,
        255,
    ]
    masks = struct.pack("<III", 0xF800, 0x07E0, 0x001F)
    pixel = b"".join((v << 11).to_bytes(2, "little") for v in range(32))
    data = _wrap(_info(32, 1, 16, 3, extra=masks), pixels=pixel)
    assert [p[0] for p in _one(data)] == expected


def test_32bit_rgb_is_opaque_when_no_fourth_byte_is_set() -> None:
    rows = [[(10, 20, 30, 0), (40, 50, 60, 0)]]
    assert _one(_bmp_rgb32(rows)) == [(10, 20, 30, 255), (40, 50, 60, 255)]


def test_32bit_rgb_uses_the_fourth_byte_when_any_is_set() -> None:
    rows = [[(10, 20, 30, 0), (40, 50, 60, 128)]]
    assert _one(_bmp_rgb32(rows)) == [(10, 20, 30, 0), (40, 50, 60, 128)]


def test_32bit_bitfields_with_an_alpha_mask() -> None:
    # BITMAPV3INFOHEADER: the four masks live in the DIB header.
    masks = struct.pack("<IIII", 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    dib = struct.pack("<IiiHHIIiiII", 56, 1, 1, 1, 32, 3, 0, 0, 0, 0, 0) + masks
    word = (255 << 24) | (128 << 16) | (64 << 8) | 32
    data = _wrap(dib, pixels=word.to_bytes(4, "little"))
    assert _one(data) == [(128, 64, 32, 255)]
    assert _one(data, max_pixels=1) == [(128, 64, 32, 255)]


def test_core_header_uses_three_byte_palette_entries() -> None:
    rows = [[0, 1], [2, 3]]
    data = _bmp_indexed(rows, [RED, GREEN, BLUE, WHITE], 8, entry=3)
    assert int.from_bytes(data[14:18], "little") == 12
    assert _pixels(decode_bmp(data).image) == [
        [RED, GREEN],
        [BLUE, WHITE],
    ]


def test_colors_used_limits_the_palette() -> None:
    data = _bmp_indexed([[0, 1]], [RED, GREEN, BLUE, WHITE], 8, colors_used=2)
    assert _one(data) == [RED, GREEN]


def test_four_and_one_bit_rows() -> None:
    four = _bmp_indexed([[0, 1, 2, 3], [3, 2, 1, 0]], [RED, GREEN, BLUE, WHITE], 4)
    assert _pixels(decode_bmp(four).image) == [
        [RED, GREEN, BLUE, WHITE],
        [WHITE, BLUE, GREEN, RED],
    ]
    one = _bmp_indexed([[0, 1, 1, 0]], [RED, GREEN], 1)
    assert _pixels(decode_bmp(one).image) == [[RED, GREEN, GREEN, RED]]


# --- RLE --------------------------------------------------------------------

AMBER: Pixel = (255, 165, 0, 255)
TEAL: Pixel = (0, 128, 128, 255)
RLE_COLORS = [RED, GREEN, BLUE, WHITE, AMBER, TEAL]


def test_rle8_encoded_and_absolute_runs() -> None:
    colors = [RED, GREEN, BLUE, WHITE]
    # Stored bottom-up: a run of 5 white, then 2 red and an absolute run of
    # green, blue, white, padded to four bytes.
    stream = (
        bytes((5, 0x03))
        + bytes((0, 0))
        + bytes((2, 0x00))
        + bytes((0, 3))
        + bytes((0x01, 0x02, 0x03, 0x00))
        + bytes((0, 0))
        + bytes((0, 1))
    )
    data = _bmp_rle(5, 2, 8, colors, stream)
    assert _pixels(decode_bmp(data).image) == [
        [RED, RED, GREEN, BLUE, WHITE],
        [WHITE, WHITE, WHITE, WHITE, WHITE],
    ]


def test_rle4_nibbles() -> None:
    stream = (
        bytes((6, 0x12))
        + bytes((0, 0))  # 1,2,1,2,1,2
        + bytes((0, 6))
        + bytes((0x01, 0x23, 0x45, 0x00))  # an absolute run, padded to four
        + bytes((0, 0))
        + bytes((0, 1))
    )
    data = _bmp_rle(6, 2, 4, RLE_COLORS, stream)
    assert _pixels(decode_bmp(data).image) == [
        [
            RLE_COLORS[0],
            RLE_COLORS[1],
            RLE_COLORS[2],
            RLE_COLORS[3],
            RLE_COLORS[4],
            RLE_COLORS[5],
        ],
        [
            RLE_COLORS[1],
            RLE_COLORS[2],
            RLE_COLORS[1],
            RLE_COLORS[2],
            RLE_COLORS[1],
            RLE_COLORS[2],
        ],
    ]


def test_rle4_absolute_run_is_packed_two_nibbles_a_byte() -> None:
    # A three-pixel absolute run: 0 and 4 share the first byte, 5 leads the next.
    stream = bytes((0, 3)) + bytes((0x04, 0x50)) + bytes((0, 0)) + bytes((0, 1))
    data = _bmp_rle(4, 1, 4, RLE_COLORS, stream)
    assert _pixels(decode_bmp(data).image) == [
        [RLE_COLORS[0], RLE_COLORS[4], RLE_COLORS[5], CLEAR]
    ]


def test_rle_delta_leaves_the_skipped_pixels_transparent() -> None:
    stream = (
        bytes((0, 2, 2, 0))
        + bytes((2, 0x02))
        + bytes((0, 0))  # skip two, two blue
        + bytes((2, 0x00))
        + bytes((0, 0))
        + bytes((0, 1))
    )
    data = _bmp_rle(4, 2, 8, [RED, GREEN, BLUE, WHITE], stream)
    assert _pixels(decode_bmp(data).image) == [
        [RED, RED, CLEAR, CLEAR],
        [CLEAR, CLEAR, BLUE, BLUE],
    ]


def test_rle_top_down_stream_fills_from_the_top() -> None:
    stream = (
        bytes((4, 0x00))
        + bytes((0, 0))
        + bytes((4, 0x01))
        + bytes((0, 0))
        + bytes((0, 1))
    )
    data = _bmp_rle(4, 2, 8, [RED, GREEN], stream, top_down=True)
    assert _pixels(decode_bmp(data).image) == [[RED] * 4, [GREEN] * 4]


def test_rle_stops_at_the_end_of_bitmap() -> None:
    # Everything after the end of bitmap is ignored, damage included.
    stream = bytes((4, 0x00)) + bytes((0, 1)) + b"\xff\xff\xff"
    assert _pixels(decode_bmp(_bmp_rle(4, 1, 8, [RED], stream)).image) == [[RED] * 4]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (
            _bmp_rle(4, 2, 8, [RED], bytes((4, 0x00))),
            "truncated",
        ),
        (
            _bmp_rle(4, 2, 8, [RED], bytes((5, 0x00)) + bytes((0, 0)) + bytes((0, 1))),
            "past the image",
        ),
        (
            _bmp_rle(4, 1, 8, [RED], bytes((0, 2, 200, 0)) + bytes((0, 1))),
            "past the image",
        ),
        (
            _bmp_rle(4, 1, 8, [RED], bytes((0, 2, 1))),
            "truncated",
        ),
        (
            _bmp_rle(4, 1, 8, [RED], bytes((0, 4)) + bytes((0x00, 0x00))),
            "truncated",
        ),
        (
            _bmp_rle(
                6, 1, 4, [RED], bytes((0, 5)) + bytes((0x01, 0x02)) + bytes((0, 1))
            ),
            "truncated",
        ),
    ],
    ids=[
        "no-end",
        "run-past-row",
        "delta-past-image",
        "short-delta",
        "short-absolute",
        "short-absolute-4bit",
    ],
)
def test_rle_errors(data: bytes, message: str) -> None:
    with pytest.raises(ImageDecodeError, match=message):
        decode_bmp(data)


def test_huge_rle_header_is_refused_at_once() -> None:
    data = _bmp_rle(100_000, 100_000, 8, [RED], b"", colors_used=1)
    tracemalloc.start()
    try:
        started = time.perf_counter()
        with pytest.raises(ImageDecodeError, match="max_pixels"):
            decode_bmp(data)
        peak = tracemalloc.get_traced_memory()[1]
        elapsed = time.perf_counter() - started
    finally:
        tracemalloc.stop()
    assert peak < 100_000
    assert elapsed < 1.0


# --- Errors -----------------------------------------------------------------

VALID = _bmp_rgb24([[RED]])


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "signature"),
        (b"BM", "signature"),
        (b"XX" + struct.pack("<IHHI", 14, 0, 0, 14), "signature"),
        (b"BM" + struct.pack("<IHHI", 54, 0, 0, 54) + b"\x28\x00\x00", "truncated"),
        (_wrap(_info(0, 1, 24)), "width"),
        (_wrap(_info(1, 0, 24)), "height"),
        (_wrap(_info(1, 1, 24, 99)), "compression"),
        (_wrap(_info(1, 1, 7)), "bit depth"),
        (
            _wrap(
                _info(1, 1, 16, 3, extra=struct.pack("<III", 0xF800, 0x07E0, 0x001F))
            )[:40],
            "truncated",
        ),
        (_wrap(_info(1, 1, 8, 3)), "bitfields"),
        (_wrap(_info(1, 1, 4, 1)), "RLE8"),
        (_wrap(_info(1, 1, 16, 2)), "RLE4"),
        (_wrap(_info(2, 2, 24), pixels=b"\x00" * 4), "truncated"),
        (_bmp_indexed([[1]], [RED], 8, colors_used=1), "past the palette"),
        (b"BM" + struct.pack("<IHHI", 10, 0, 0, 4) + _info(1, 1, 24), "offset"),
        (_bmp_indexed([[5]], [RED, GREEN], 8, colors_used=2), "past the palette"),
        (_bmp_indexed([[1]], [RED], 1, colors_used=1), "past the palette"),
    ],
    ids=[
        "empty",
        "magic-only",
        "bad-signature",
        "truncated-header",
        "zero-width",
        "zero-height",
        "unknown-compression",
        "bad-depth",
        "truncated-masks",
        "bitfields-8bit",
        "rle8-on-4bit",
        "rle4-on-16bit",
        "truncated-pixels",
        "palette-index",
        "bad-offset",
        "colors-used",
        "palette-index-1bit",
    ],
)
def test_errors(data: bytes, message: str) -> None:
    with pytest.raises(ImageDecodeError, match=message):
        decode_bmp(data)


def test_pixel_limit_is_checked_without_allocating() -> None:
    huge = _wrap(_info(100_000, 100_000, 24), pixels=b"\x00\x00\x00\x00")
    tracemalloc.start()
    try:
        started = time.perf_counter()
        with pytest.raises(ImageDecodeError, match="max_pixels"):
            decode_bmp(huge)
        peak = tracemalloc.get_traced_memory()[1]
        elapsed = time.perf_counter() - started
    finally:
        tracemalloc.stop()
    assert peak < 100_000
    assert elapsed < 1.0


# --- Progress ---------------------------------------------------------------


def test_progress_reports_every_row() -> None:
    rows = [[RED, GREEN]] * 5
    calls: list[tuple[int, int | None]] = []
    decode_bmp(_bmp_rgb24(rows), progress=lambda *a: calls.append(a))
    assert calls
    assert [done for done, _ in calls] == sorted(done for done, _ in calls)
    assert all(total == 5 for _, total in calls)
    assert calls[-1][0] == 5


def test_progress_can_cancel() -> None:
    def cancel(done: int, total: int | None) -> None:
        raise ProgressCancelled

    with pytest.raises(ProgressCancelled):
        decode_bmp(_bmp_rgb24([[RED], [GREEN]]), progress=cancel)


# --- The protocol -----------------------------------------------------------


def test_bmp_decoder_matches() -> None:
    decoder = BmpDecoder()
    assert decoder.matches(VALID[:1024])
    assert not decoder.matches(b"GIF89a")
    assert set(decoder.mime_types) == {"image/bmp", "image/x-ms-bmp"}


def test_decode_image_picks_the_bmp_decoder() -> None:
    rows = [[RED, GREEN], [BLUE, WHITE]]
    data = _bmp_rgb24(rows)
    decoded = decode_image(data)
    assert isinstance(decoded, DecodedImage)
    assert list(_flat(decoded.image)) == [RED, GREEN, BLUE, WHITE]
    with pytest.raises(ImageDecodeError, match="max_pixels"):
        decode_image(data, max_pixels=1)


def test_bmp_data_url_in_a_page() -> None:
    rows = [[RED, GREEN, BLUE, WHITE]]
    encoded = base64.b64encode(_bmp_rgb24(rows)).decode("ascii")
    body = f"<img src='data:image/bmp;base64,{encoded}' style='display:block'>"
    page = renderer.Page(
        dom.parse(f"<body style='margin:0'>{body}"),
        url="http://example.test/",
        loader=lambda url: b"",
    )
    buffer = renderer.RasterBackend(4, 1)
    page.paint(buffer)
    assert page.image_errors == {}
    assert _flat(Image(4, 1, bytes(buffer.rgba))) == [RED, GREEN, BLUE, WHITE]


def test_bmp_served_by_the_loader_in_a_page() -> None:
    rows = [[RED, GREEN], [BLUE, WHITE]]
    data = _bmp_rgb24(rows)
    page = renderer.Page(
        dom.parse("<body style='margin:0'><img src=a.bmp style='display:block'>"),
        url="http://example.test/",
        loader=lambda url: data,
    )
    buffer = renderer.RasterBackend(2, 2)
    page.paint(buffer)
    assert page.image_errors == {}
    assert _flat(Image(2, 2, bytes(buffer.rgba))) == [RED, GREEN, BLUE, WHITE]


def test_bmp_served_as_another_type_still_matches_by_bytes() -> None:
    # A server may send a BMP with the wrong Content-Type; the bytes decide.
    from fastenough.utils.resource import Resource

    data = _bmp_rgb24([[RED, GREEN]])
    page = renderer.Page(
        dom.parse("<body style='margin:0'><img src=a.png style='display:block'>"),
        url="http://example.test/",
        loader=lambda url: Resource(data, "image/png"),
    )
    buffer = renderer.RasterBackend(2, 1)
    page.paint(buffer)
    assert page.image_errors == {}
    assert _flat(Image(2, 1, bytes(buffer.rgba))) == [RED, GREEN]
