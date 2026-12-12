"""Tests for the GIF decoder (step 6c), mostly on files built by hand."""

from __future__ import annotations

import base64
import random
import struct
import time
import tracemalloc
from collections.abc import Sequence
from pathlib import Path

import pytest

from fastenough import dom, renderer
from fastenough.renderer import (
    DecodedImage,
    GifDecoder,
    Image,
    ImageDecodeError,
    ImageFrame,
    decode_gif,
    decode_image,
    decode_png,
)

DATA = Path(__file__).parent / "data" / "gif"

Pixel = tuple[int, int, int, int]
CLEAR: Pixel = (0, 0, 0, 0)
RED: Pixel = (255, 0, 0, 255)
GREEN: Pixel = (0, 255, 0, 255)
BLUE: Pixel = (0, 0, 255, 255)
WHITE: Pixel = (255, 255, 255, 255)
# Indices 0 to 3.
TABLE = [RED, GREEN, BLUE, WHITE]
R, G, B, W = TABLE


# --- Building files ---------------------------------------------------------


def _table_bits(colors: Sequence[Pixel]) -> int:
    bits = 1
    while 1 << bits < len(colors):
        bits += 1
    return bits


def _table(colors: Sequence[Pixel]) -> bytes:
    padded = list(colors) + [CLEAR] * ((1 << _table_bits(colors)) - len(colors))
    return b"".join(bytes(color[:3]) for color in padded)


def _pack(codes: Sequence[tuple[int, int]]) -> bytes:
    """``(code, width)`` pairs as an LSB-first bit stream."""
    bits = count = 0
    out = bytearray()
    for code, width in codes:
        assert code < 1 << width
        bits |= code << count
        count += width
        while count >= 8:
            out.append(bits & 0xFF)
            bits >>= 8
            count -= 8
    if count:
        out.append(bits)
    return bytes(out)


def _lzw(
    indices: Sequence[int],
    min_size: int,
    *,
    first_clear: bool = True,
    end: bool = True,
    deferred: bool = False,
) -> bytes:
    clear = 1 << min_size
    codes: list[tuple[int, int]] = []
    table: dict[tuple[int, int], int] = {}
    width = min_size + 1
    following = clear + 2
    if first_clear:
        codes.append((clear, width))
    current = -1
    for value in indices:
        if current < 0:
            current = value
        elif (current, value) in table:
            current = table[current, value]
        else:
            codes.append((current, width))
            if following < 4096:
                table[current, value] = following
                following += 1
                if following > 1 << width and width < 12:
                    width += 1
            if following == 4096 and not deferred:
                codes.append((clear, width))
                table = {}
                width = min_size + 1
                following = clear + 2
            current = value
    if current >= 0:
        codes.append((current, width))
        # The decoder adds an entry for this code too, which may widen the next.
        if following >= 1 << width and width < 12:
            width += 1
    if end:
        codes.append((clear + 1, width))
    return _pack(codes)


def _blocks(data: bytes, size: int = 255) -> bytes:
    parts = [data[i : i + size] for i in range(0, len(data), size)]
    return b"".join(bytes((len(part),)) + part for part in parts) + b"\x00"


def _image(
    width: int,
    height: int,
    indices: Sequence[int] = (),
    *,
    left: int = 0,
    top: int = 0,
    table: Sequence[Pixel] | None = None,
    min_size: int = 2,
    interlace: bool = False,
    data: bytes | None = None,
) -> bytes:
    flags = 0x40 if interlace else 0
    colors = b""
    if table is not None:
        flags |= 0x80 | _table_bits(table) - 1
        colors = _table(table)
    if data is None:
        data = _lzw(indices or [0] * (width * height), min_size)
    header = struct.pack("<HHHHB", left, top, width, height, flags)
    return b"," + header + colors + bytes((min_size,)) + _blocks(data)


def _gce(disposal: int = 0, delay: int = 0, transparent: int | None = None) -> bytes:
    flags = disposal << 2 | (transparent is not None)
    return struct.pack("<3sBHBB", b"!\xf9\x04", flags, delay, transparent or 0, 0)


def _loop(repeats: int, name: bytes = b"NETSCAPE2.0") -> bytes:
    return b"!\xff\x0b" + name + _blocks(b"\x01" + struct.pack("<H", repeats))


COMMENT = b"!\xfe" + _blocks(b"a comment")
PLAIN_TEXT = b"!\x01\x0c" + bytes(12) + _blocks(b"text")
UNKNOWN_EXTENSION = b"!\x99" + _blocks(b"??")


def _gif(
    width: int,
    height: int,
    *blocks: bytes,
    table: Sequence[Pixel] | None = TABLE,
    version: bytes = b"89a",
    background: int = 0,
    trailer: bytes = b";",
) -> bytes:
    flags = 0 if table is None else 0x80 | _table_bits(table) - 1
    screen = struct.pack("<HHBBB", width, height, flags, background, 0)
    colors = b"" if table is None else _table(table)
    return b"GIF" + version + screen + colors + b"".join(blocks) + trailer


def _pixels(image: Image) -> list[list[Pixel]]:
    rgba = image.rgba
    flat = [tuple(rgba[i : i + 4]) for i in range(0, len(rgba), 4)]
    width = image.width
    return [flat[i : i + width] for i in range(0, len(flat), width)]


def _first(data: bytes) -> list[list[Pixel]]:
    return _pixels(decode_gif(data).image)


def _rows(data: bytes) -> list[list[list[Pixel]]]:
    return [_pixels(frame.image) for frame in decode_gif(data).frames]


def _visible(rgba: bytes) -> bytes:
    """Pixels with the colour of the ones that are not opaque removed."""
    result = bytearray(rgba)
    for i in range(0, len(result), 4):
        if result[i + 3] != 255:
            result[i : i + 3] = bytes(3)
    return bytes(result)


# --- Pixels -----------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["anim", "cleared", "interlaced", "mono", "old", "photo"]
)
def test_fixtures_equal_imagemagick(name: str) -> None:
    decoded = decode_gif((DATA / f"{name}.gif").read_bytes())
    pixels = b"".join(frame.image.rgba for frame in decoded.frames)
    expected = decode_png((DATA / f"{name}.png").read_bytes())
    equal = _visible(pixels) == _visible(expected.rgba)
    assert equal


def test_fixture_timing() -> None:
    anim = decode_gif((DATA / "anim.gif").read_bytes())
    assert [frame.duration_ms for frame in anim.frames] == [70] * 6
    assert anim.loop_count == 2
    cleared = decode_gif((DATA / "cleared.gif").read_bytes())
    assert [frame.duration_ms for frame in cleared.frames] == [200] * 3
    assert cleared.loop_count == 0


@pytest.mark.parametrize("version", [b"87a", b"89a"])
@pytest.mark.parametrize("bits", [1, 2, 4, 8])
@pytest.mark.parametrize("local", [False, True])
def test_table_sizes(version: bytes, bits: int, local: bool) -> None:
    count = 1 << bits
    colors = [(i, 255 - i, i * 7 % 256, 255) for i in range(count)]
    indices = [i % count for i in range(20 * 15)]
    min_size = max(2, bits)
    if local:
        image = _image(20, 15, indices, table=colors, min_size=min_size)
        data = _gif(20, 15, image, table=TABLE, version=version)
    else:
        image = _image(20, 15, indices, min_size=min_size)
        data = _gif(20, 15, image, table=colors, version=version)
    decoded = decode_gif(data)
    assert (decoded.width, decoded.height, decoded.loop_count) == (20, 15, 1)
    assert decoded.image.rgba == b"".join(bytes(colors[i]) for i in indices)


@pytest.mark.parametrize("height", range(1, 10))
def test_interlaced_rows(height: int) -> None:
    colors = [(i * 16, 0, 0, 255) for i in range(16)]
    order = [
        y
        for first, step in ((0, 8), (4, 8), (2, 4), (1, 2))
        for y in range(first, height, step)
    ]
    stored = [y for y in order for _ in range(3)]
    image = _image(3, height, stored, min_size=4, interlace=True)
    data = _gif(3, height, image, table=colors)
    assert _first(data) == [[colors[y]] * 3 for y in range(height)]


def test_colour_index_past_the_table_is_transparent() -> None:
    data = _gif(3, 1, _image(3, 1, [0, 3, 1]), table=[RED, GREEN])
    assert _first(data) == [[R, CLEAR, G]]


def test_transparent_pixels_leave_the_canvas() -> None:
    data = _gif(
        4,
        1,
        _image(4, 1, [0, 0, 0, 0]),
        _gce(transparent=2),
        _image(4, 1, [1, 2, 2, 3]),
    )
    assert _rows(data) == [[[R, R, R, R]], [[G, R, R, W]]]


def test_transparent_pixels_of_the_first_frame_are_zero() -> None:
    data = _gif(3, 1, _gce(transparent=1), _image(3, 1, [0, 1, 2]), background=3)
    assert decode_gif(data).image.rgba == bytes((*R, 0, 0, 0, 0, *B))


# --- Disposal ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("disposal", "left_behind"),
    [
        (0, [G, G]),
        (1, [G, G]),
        (2, [CLEAR, CLEAR]),
        (3, [R, R]),
        (4, [R, R]),
        (5, [G, G]),
        (6, [G, G]),
        (7, [G, G]),
    ],
)
def test_disposal(disposal: int, left_behind: list[Pixel]) -> None:
    data = _gif(
        4,
        1,
        _image(4, 1),
        _gce(disposal),
        _image(2, 1, [1, 1], left=1),
        _image(1, 1, [2], left=3),
    )
    assert _rows(data) == [
        [[R, R, R, R]],
        [[R, G, G, R]],
        [[R, *left_behind, B]],
    ]


def test_restore_previous_on_the_first_frame_clears_it() -> None:
    data = _gif(2, 1, _gce(3), _image(2, 1), _image(1, 1, [1]))
    assert _rows(data) == [[[R, R]], [[G, CLEAR]]]


def test_restore_previous_after_restore_background() -> None:
    data = _gif(
        3,
        2,
        _image(3, 2),
        _gce(2),
        _image(2, 2, [1] * 4),
        _gce(3),
        _image(2, 2, [2] * 4, left=1),
        _image(1, 1, [3]),
    )
    assert _rows(data) == [
        [[R, R, R]] * 2,
        [[G, G, R]] * 2,
        [[CLEAR, B, B]] * 2,
        [[W, CLEAR, R], [CLEAR, CLEAR, R]],
    ]


@pytest.mark.parametrize(("disposal", "after"), [(1, G), (2, CLEAR), (3, R)])
def test_disposal_of_full_rows(disposal: int, after: Pixel) -> None:
    data = _gif(
        2,
        4,
        _image(2, 4),
        _gce(disposal),
        _image(2, 2, [1] * 4, top=1),
        _image(1, 1, [2]),
    )
    assert _rows(data)[2] == [[B, R], [after] * 2, [after] * 2, [R, R]]


def test_every_image_owns_its_pixels() -> None:
    data = _gif(2, 1, _gce(2), _image(2, 1), _image(2, 1, [1, 1]))
    frames = decode_gif(data).frames
    assert frames[0].image.rgba == bytes(R) * 2
    assert frames[1].image.rgba == bytes(G) * 2


# --- Canvas -----------------------------------------------------------------


@pytest.mark.parametrize("screen", [(0, 0), (0, 3), (5, 0), (2, 2)])
def test_canvas_grows_to_hold_the_first_frame(screen: tuple[int, int]) -> None:
    data = _gif(*screen, _image(3, 2, left=1, top=1))
    decoded = decode_gif(data)
    assert (decoded.width, decoded.height) == (max(screen[0], 4), max(screen[1], 3))
    rows = _pixels(decoded.image)
    assert rows[1][:4] == [CLEAR, R, R, R]
    assert rows[0][:4] == [CLEAR] * 4


@pytest.mark.parametrize(
    ("left", "top", "expected"),
    [
        (2, 0, [[R, R, G], [R, R, W], [R, R, R]]),
        (0, 2, [[R, R, R], [R, R, R], [G, B, R]]),
        (2, 2, [[R, R, R], [R, R, R], [R, R, G]]),
        (3, 0, [[R, R, R]] * 3),
        (0, 3, [[R, R, R]] * 3),
        (65535, 65535, [[R, R, R]] * 3),
    ],
)
@pytest.mark.parametrize("disposal", [1, 3])
def test_later_frames_are_clipped(
    left: int, top: int, expected: list[list[Pixel]], disposal: int
) -> None:
    data = _gif(
        3,
        3,
        _image(3, 3),
        _gce(disposal),
        _image(2, 2, [1, 2, 3, 0], left=left, top=top),
        _image(1, 1, [0], left=1, top=1),
    )
    frames = _rows(data)
    after = expected if disposal == 1 else [[R, R, R]] * 3
    assert frames[1] == expected
    assert frames[2][0] == after[0]
    assert frames[2][2] == after[2]


def test_clipped_frame_with_transparency_and_disposal_2() -> None:
    data = _gif(
        2,
        2,
        _image(2, 2),
        _gce(2, transparent=2),
        _image(3, 3, [1, 2, 1, 2, 1, 1, 1, 1, 1], left=1),
        _image(1, 1, [3]),
    )
    assert _rows(data)[1:] == [
        [[R, G], [R, R]],
        [[W, CLEAR], [R, CLEAR]],
    ]


# --- LZW --------------------------------------------------------------------


@pytest.mark.parametrize("min_size", range(1, 9))
def test_every_minimum_code_size(min_size: int) -> None:
    rng = random.Random(min_size)
    count = 1 << min_size
    colors = [(i, i, i, 255) for i in range(count)]
    indices = [rng.randrange(count) for _ in range(100 * 90)]
    data = _gif(100, 90, _image(100, 90, indices, min_size=min_size), table=colors)
    assert decode_gif(data).image.rgba[::4] == bytes(indices)


def test_code_equal_to_the_next_free_entry() -> None:
    # A run makes the encoder use each entry as soon as it is defined.
    data = _pack([(4, 3), (1, 3), (6, 3), (7, 3), (5, 4)])
    gif = _gif(6, 1, _image(6, 1, data=data))
    assert _first(gif) == [[G] * 6]


@pytest.mark.parametrize("deferred", [False, True])
def test_full_table(deferred: bool) -> None:
    rng = random.Random(3)
    indices = [rng.randrange(4) for _ in range(200 * 150)]
    data = _lzw(indices, 2, deferred=deferred)
    decoded = decode_gif(_gif(200, 150, _image(200, 150, data=data)))
    assert decoded.image.rgba == b"".join(bytes(TABLE[i]) for i in indices)


@pytest.mark.parametrize(
    "data",
    [
        _lzw([0, 1, 2, 3], 2, first_clear=False),
        _lzw([0, 1, 2, 3], 2, end=False),
        _pack([(4, 3), (4, 3), (4, 3), (0, 3), (1, 3), (2, 3), (3, 4), (5, 4)]),
        _pack([(4, 3), (0, 3), (1, 3), (4, 3), (2, 3), (3, 3), (5, 3)]),
        # More pixels, and then an invalid code, after the last pixel.
        _pack([(4, 3), (0, 3), (1, 3), (2, 3), (3, 4), (3, 4), (15, 4)]),
        _lzw([0, 1, 2, 3], 2) + b"\xff" * 300,
    ],
    ids=[
        "no-first-clear",
        "no-end-code",
        "clears",
        "clear-midway",
        "extra-codes",
        "extra-bytes",
    ],
)
def test_lzw_variants(data: bytes) -> None:
    assert _first(_gif(4, 1, _image(4, 1, data=data))) == [[R, G, B, W]]


@pytest.mark.parametrize("size", [1, 2, 7, 255])
def test_sub_block_sizes(size: int) -> None:
    indices = [i % 4 for i in range(400)]
    data = _lzw(indices, 2)
    header = struct.pack("<HHHHB", 0, 0, 20, 20, 0)
    gif = _gif(20, 20, b"," + header + b"\x02" + _blocks(data, size))
    assert decode_gif(gif).image.rgba == b"".join(bytes(TABLE[i]) for i in indices)


# --- Timing, loops and extensions -------------------------------------------


@pytest.mark.parametrize("delay", [0, 1, 2, 10, 65535])
def test_duration_is_the_files_own(delay: int) -> None:
    data = _gif(1, 1, _gce(delay=delay), _image(1, 1))
    assert decode_gif(data).frames[0].duration_ms == delay * 10


def test_graphic_control_applies_to_one_image() -> None:
    data = _gif(
        2,
        1,
        _gce(2, delay=5, transparent=1),
        _image(2, 1, [0, 1]),
        _image(2, 1, [1, 1]),
        _image(1, 1, [2]),
    )
    frames = decode_gif(data).frames
    assert [frame.duration_ms for frame in frames] == [50, 0, 0]
    assert _rows(data) == [[[R, CLEAR]], [[G, G]], [[B, G]]]


@pytest.mark.parametrize("between", [COMMENT, UNKNOWN_EXTENSION, _loop(0), b"\0\0"])
def test_blocks_that_keep_the_graphic_control(between: bytes) -> None:
    data = _gif(1, 1, _gce(delay=3, transparent=0), between, _image(1, 1))
    decoded = decode_gif(data)
    assert decoded.frames[0].duration_ms == 30
    assert decoded.image.rgba == bytes(4)


def test_plain_text_uses_up_the_graphic_control() -> None:
    data = _gif(1, 1, _gce(delay=3, transparent=0), PLAIN_TEXT, _image(1, 1))
    decoded = decode_gif(data)
    assert decoded.frames[0].duration_ms == 0
    assert decoded.image.rgba == bytes(R)


@pytest.mark.parametrize("name", [b"NETSCAPE2.0", b"ANIMEXTS1.0"])
@pytest.mark.parametrize(("repeats", "plays"), [(0, 0), (1, 2), (5, 6), (65535, 65536)])
def test_loop_count(name: bytes, repeats: int, plays: int) -> None:
    before = _gif(1, 1, _loop(repeats, name), _image(1, 1), _image(1, 1))
    after = _gif(1, 1, _image(1, 1), _image(1, 1), _loop(repeats, name))
    assert decode_gif(before).loop_count == plays
    assert decode_gif(after).loop_count == plays


@pytest.mark.parametrize(
    "extension",
    [
        _loop(7, b"SOMEOTHER10"),
        b"!\xff\x0bNETSCAPE2.0" + _blocks(b"\x02\x07\x00"),
        b"!\xff\x0bNETSCAPE2.0" + _blocks(b"\x01\x07"),
        b"!\xff\x0bNETSCAPE2.0\x00",
    ],
)
def test_other_application_data_does_not_loop(extension: bytes) -> None:
    assert decode_gif(_gif(1, 1, extension, _image(1, 1))).loop_count == 1


# --- max_frames -------------------------------------------------------------


@pytest.mark.parametrize(("max_frames", "count"), [(1, 1), (2, 2), (9, 3), (None, 3)])
def test_max_frames(max_frames: int | None, count: int) -> None:
    data = _gif(1, 1, _image(1, 1), _image(1, 1, [1]), _image(1, 1, [2]))
    decoded = decode_gif(data, max_frames=max_frames)
    assert [frame.image.rgba for frame in decoded.frames] == [
        bytes(color) for color in TABLE[:count]
    ]
    assert decoded.is_animated is (count > 1)


@pytest.mark.parametrize(
    "damage",
    [
        b"?",
        b",\0\0",
        b"!\xf9\x02\0\0\0",
        _image(1, 1, data=_pack([(7, 3)])),
        _image(1, 1, min_size=2)[:-3],
    ],
    ids=["unknown", "descriptor", "control", "code", "truncated"],
)
def test_damage_after_the_last_requested_frame(damage: bytes) -> None:
    data = _gif(1, 1, _image(1, 1), damage, trailer=b"")
    assert decode_gif(data, max_frames=1).image.rgba == bytes(R)
    with pytest.raises(ImageDecodeError):
        decode_gif(data)


def test_loop_extension_after_the_last_requested_frame() -> None:
    data = _gif(1, 1, _image(1, 1), _loop(0), _image(1, 1))
    assert decode_gif(data, max_frames=1).loop_count == 1
    assert decode_gif(data).loop_count == 0


@pytest.mark.parametrize("max_frames", [0, -1])
def test_max_frames_below_one(max_frames: int) -> None:
    with pytest.raises(ValueError, match="max_frames"):
        decode_gif(_gif(1, 1, _image(1, 1)), max_frames=max_frames)


# --- Errors and limits ------------------------------------------------------

ONE = _image(1, 1)


@pytest.mark.parametrize(
    "data",
    [
        _gif(1, 1, ONE, trailer=b""),
        _gif(1, 1, ONE, trailer=b";junk,!"),
        _gif(1, 1, b"\0\0", ONE, b"\0\0"),
        _gif(1, 1, ONE, _gce(), trailer=b""),
    ],
    ids=["no-trailer", "after-trailer", "zeros", "control-last"],
)
def test_accepted_irregularities(data: bytes) -> None:
    assert decode_gif(data).image.rgba == bytes(R)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "signature"),
        (b"GIF88a" + bytes(20), "signature"),
        (b"GIF89a\x01\x00", "screen descriptor"),
        (b"GIF89a" + struct.pack("<HHBBB", 1, 1, 0x87, 0, 0) + bytes(9), "table"),
        (_gif(1, 1), "no image"),
        (_gif(1, 1, trailer=b""), "no image"),
        (_gif(1, 1, COMMENT), "no image"),
        (_gif(1, 1, ONE, b"?"), "unknown GIF block"),
        (_gif(1, 1, ONE, b"!", trailer=b""), "extension"),
        (_gif(1, 1, ONE, b"!\xfe\x05ab", trailer=b""), "truncated"),
        (_gif(1, 1, ONE, b"!\xfe\x02ab", trailer=b""), "truncated"),
        (_gif(1, 1, b"!\xf9\x03\0\0\0\0", ONE), "graphic control"),
        (_gif(1, 1, b"!\xf9\x04\0\0\0\0\x01\0\0", ONE), "graphic control"),
        (_gif(1, 1, b"!\xf9\x04\0", trailer=b""), "graphic control"),
        (_gif(1, 1, b",\0\0\0\0", trailer=b""), "descriptor"),
        (_gif(1, 1, _image(0, 1, data=b"")), "empty GIF frame"),
        (_gif(1, 1, _image(1, 0, data=b"")), "empty GIF frame"),
        (_gif(1, 1, ONE, table=None), "colour table"),
        (_gif(1, 1, _image(1, 1, table=TABLE)[:15], trailer=b""), "table"),
        (_gif(1, 1, ONE[:10], trailer=b""), "image data"),
        (_gif(1, 1, ONE[:-1], trailer=b""), "truncated"),
        (_gif(1, 1, ONE[:-3], trailer=b""), "truncated"),
        (_gif(1, 1, _image(1, 1, min_size=0, data=b"\0")), "code size"),
        (_gif(1, 1, _image(1, 1, min_size=9, data=b"\0")), "code size"),
        (_gif(1, 1, _image(1, 1, min_size=12, data=b"\0")), "code size"),
        (_gif(2, 1, _image(2, 1, data=b"")), "0 of 2 pixels"),
        (_gif(2, 1, _image(2, 1, data=_lzw([0], 2))), "1 of 2 pixels"),
        (_gif(2, 1, _image(2, 1, data=_lzw([0], 2, end=False))), "1 of 2 pixels"),
        # Above the next free entry, and the next free entry with none before.
        (_gif(9, 1, _image(9, 1, data=_pack([(4, 3), (0, 3), (7, 3)]))), "code 7"),
        (_gif(9, 1, _image(9, 1, data=_pack([(4, 3), (6, 3)]))), "code 6"),
    ],
)
def test_errors(data: bytes, message: str) -> None:
    with pytest.raises(ImageDecodeError, match=message):
        decode_gif(data)


def _peak_of_rejection(data: bytes, max_pixels: int, message: str) -> int:
    tracemalloc.start()
    try:
        with pytest.raises(ImageDecodeError, match=message):
            decode_gif(data, max_pixels=max_pixels)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_pixel_limit_counts_every_returned_frame() -> None:
    data = _gif(1000, 1000, *[_image(1, 1)] * 51)
    assert _peak_of_rejection(data, 50_000_000, "max_pixels") < 200_000
    assert len(decode_gif(data, max_frames=2, max_pixels=2_000_000).frames) == 2
    with pytest.raises(ImageDecodeError, match="max_pixels"):
        decode_gif(data, max_frames=2, max_pixels=1_999_999)


def test_pixel_limit_on_a_huge_screen() -> None:
    data = _gif(65535, 65535, ONE)
    assert _peak_of_rejection(data, 50_000_000, "max_pixels") < 100_000


def test_pixel_limit_on_frames_larger_than_the_canvas() -> None:
    huge = _image(65535, 65535, data=_lzw([0], 2))
    data = _gif(1, 1, ONE, huge)
    assert _peak_of_rejection(data, 50_000_000, "frames exceed") < 100_000
    small = _image(10, 10)
    data = _gif(1, 1, ONE, small, small)
    assert len(decode_gif(data, max_pixels=201).frames) == 3
    with pytest.raises(ImageDecodeError, match="frames exceed"):
        decode_gif(data, max_pixels=200)


# --- Robustness -------------------------------------------------------------


def _animation() -> bytes:
    return _gif(
        6,
        5,
        _loop(2),
        _gce(2, 4, 1),
        _image(6, 5, [i % 4 for i in range(30)]),
        COMMENT,
        _gce(3),
        _image(3, 3, left=2, top=1, table=[BLUE, WHITE], interlace=True),
        PLAIN_TEXT,
        _image(4, 4, [1] * 16, left=4, top=3),
    )


def _check_bounded(data: bytes) -> None:
    started = time.perf_counter()
    try:
        result = decode_gif(data, max_pixels=100_000)
    except ImageDecodeError:
        pass
    else:
        assert isinstance(result, DecodedImage)
    assert time.perf_counter() - started < 1.0


def test_cut_at_every_byte() -> None:
    data = _animation()
    assert len(decode_gif(data).frames) == 3
    for length in range(len(data)):
        _check_bounded(data[:length])


def test_flipped_bytes() -> None:
    data = _animation()
    rng = random.Random(89)
    for _ in range(4000):
        damaged = bytearray(data)
        for _ in range(rng.choice((1, 1, 2, 5))):
            damaged[rng.randrange(len(damaged))] ^= rng.randrange(1, 256)
        _check_bounded(bytes(damaged))


# --- The protocol and Page --------------------------------------------------


@pytest.mark.parametrize("version", [b"87a", b"89a"])
def test_decode_image_picks_the_gif_decoder(version: bytes) -> None:
    data = _gif(1, 1, ONE, ONE, version=version)
    assert GifDecoder().matches(data[:1024])
    assert len(decode_image(data).frames) == 2
    assert len(decode_image(data, max_frames=1).frames) == 1
    with pytest.raises(ImageDecodeError, match="max_pixels"):
        decode_image(data, max_pixels=1)


def _page(body: str, data: bytes, **options: object) -> renderer.Page:
    return renderer.Page(
        dom.parse(f"<body style='margin:0'>{body}"),
        url="http://example.test/",
        loader=lambda url: data,
        **options,  # type: ignore[arg-type]
    )


def _painted(page: renderer.Page, width: int, height: int) -> list[list[Pixel]]:
    buffer = renderer.RasterBackend(width, height)
    page.paint(buffer)
    assert page.image_errors == {}
    return _pixels(Image(width, height, bytes(buffer.rgba)))


TWO_FRAMES = _gif(2, 2, _image(2, 2, [0, 1, 2, 3]), _image(2, 2, [3] * 4))


def test_page_img_draws_the_first_frame() -> None:
    page = _page("<img src=a.gif style='display:block'>", TWO_FRAMES)
    assert _painted(page, 3, 2) == [[R, G, W], [B, W, W]]


def test_page_transparent_img_over_a_background() -> None:
    data = _gif(2, 1, _gce(transparent=0), _image(2, 1, [0, 1]))
    body = "<div style='background:blue'><img src=a.gif style='display:block'></div>"
    assert _painted(_page(body, data), 2, 1) == [[B, G]]


def test_page_background_image() -> None:
    body = "<div style='width:4px;height:2px;background-image:url(a.gif)'></div>"
    assert _painted(_page(body, TWO_FRAMES), 4, 2) == [[R, G, R, G], [B, W, B, W]]


def test_page_gif_served_as_png() -> None:
    encoded = base64.b64encode(TWO_FRAMES).decode("ascii")
    body = f"<img src='data:image/png;base64,{encoded}' style='display:block'>"
    assert _painted(_page(body, b""), 2, 2) == [[R, G], [B, W]]


def test_page_user_decoder_wins_over_the_built_in() -> None:
    own = Image(2, 2, bytes(W) * 4)

    class Own:
        mime_types = ("image/gif",)

        def matches(self, header: bytes) -> bool:
            return header.startswith(b"GIF")

        def decode(self, data: bytes, request: object) -> DecodedImage:
            return DecodedImage((ImageFrame(own),))

    page = _page(
        "<img src=a.gif style='display:block'>", TWO_FRAMES, image_decoders=[Own()]
    )
    assert _painted(page, 2, 2) == [[W, W], [W, W]]
