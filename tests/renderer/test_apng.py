"""APNG: frames, timing and what Chrome 158 does with broken files."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from fastenough.renderer import ImageDecodeError, decode_image, decode_png
from fastenough.renderer.images.apng import apng_timing, decode_apng

DATA = Path(__file__).parent / "data" / "apng"
RED = bytes((255, 0, 0, 255))
GREEN = bytes((0, 255, 0, 255))
BLUE = bytes((0, 0, 255, 255))
CLEAR = bytes(4)
W, H = 4, 2


def chunk(tag, body):
    crc = zlib.crc32(tag + body)
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)


def png(*chunks, width=W, height=H, end=True):
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    tail = chunk(b"IEND", b"") if end else b""
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + b"".join(chunks) + tail


def stream(colour, width=W, height=H):
    return zlib.compress((b"\0" + colour * width) * height)


def actl(count, plays=0):
    return chunk(b"acTL", struct.pack(">II", count, plays))


def fctl(number, width=W, height=H, x=0, y=0, num=10, den=100, dispose=0, blend=0):
    body = struct.pack(
        ">IIIIIHHBB", number, width, height, x, y, num, den, dispose, blend
    )
    return chunk(b"fcTL", body)


def idat(colour=RED):
    return chunk(b"IDAT", stream(colour))


def fdat(number, colour, width=W, height=H):
    return chunk(b"fdAT", struct.pack(">I", number) + stream(colour, width, height))


def bad_crc(data):
    return data[:-1] + bytes([data[-1] ^ 1])


ONE = (fctl(0), idat())
TWO = (fctl(1), fdat(2, GREEN))
THREE = (fctl(3), fdat(4, BLUE))


def colours(data, **kwargs):
    """The first pixel of every frame."""
    return [f.image.rgba[:4] for f in decode_apng(data, **kwargs).frames]


@pytest.mark.parametrize("plays", [0, 1, 3, 0x7FFFFFFF])
def test_frames_and_plays(plays):
    data = png(actl(3, plays), *ONE, *TWO, *THREE)
    assert colours(data) == [RED, GREEN, BLUE]
    assert decode_apng(data).loop_count == plays
    assert apng_timing(data, 10**6) == ([100, 100, 100], plays)


def test_delays_are_whole_milliseconds_and_a_zero_denominator_is_100():
    frames = [fctl(0, num=1, den=100), idat()]
    delays = [(0, 0), (101, 10000), (2, 0), (1, 60)]
    for index, (num, den) in enumerate(delays):
        frames += [fctl(2 * index + 1, num=num, den=den), fdat(2 * index + 2, GREEN)]
    data = png(actl(5), *frames)
    assert apng_timing(data, 10**6) == ([10, 0, 10, 20, 16], 0)
    assert [f.duration_ms for f in decode_apng(data).frames] == [10, 0, 10, 20, 16]


def test_an_idat_image_outside_the_animation_is_not_a_frame():
    data = png(actl(2), idat(), fctl(0), fdat(1, GREEN), fctl(2), fdat(3, BLUE))
    assert colours(data) == [GREEN, BLUE]
    assert colours(data, max_frames=1) == [GREEN]
    assert decode_png(data).rgba[:4] == RED
    single = png(actl(1), idat(), fctl(0), fdat(1, GREEN))
    assert colours(single) == [GREEN]
    assert apng_timing(single, 10**6) is None


@pytest.mark.parametrize(
    "chunks",
    [
        pytest.param((*ONE, *TWO), id="no acTL"),
        pytest.param((bad_crc(actl(2)), *ONE, *TWO), id="acTL CRC"),
        pytest.param((actl(0), *ONE, *TWO), id="no frames"),
        pytest.param((actl(0x80000000), *ONE, *TWO), id="too many frames"),
        pytest.param((actl(2, 0x80000000), *ONE, *TWO), id="too many plays"),
        pytest.param((chunk(b"acTL", bytes(4)), *ONE, *TWO), id="short acTL"),
        pytest.param((*ONE, actl(2), *TWO), id="acTL after IDAT"),
        # Chrome refuses these three files; here the still image is kept.
        pytest.param((actl(2), fctl(1), idat(), *TWO), id="first number"),
        pytest.param((actl(2), fctl(0, 2, 2), idat(), *TWO), id="first is small"),
        pytest.param((actl(2), fctl(0, x=1), idat(), *TWO), id="first is offset"),
    ],
)
def test_no_animation_is_the_still_image(chunks):
    data = png(*chunks)
    result = decode_apng(data)
    assert result.image.rgba == decode_png(data).rgba
    assert not result.is_animated
    assert apng_timing(data, 10**6) is None


@pytest.mark.parametrize(
    ("chunks", "expected"),
    [
        pytest.param((fctl(5), fdat(6, GREEN), *THREE), [RED], id="fcTL number"),
        pytest.param((bad_crc(fctl(1)), fdat(2, GREEN), *THREE), [RED], id="fcTL CRC"),
        pytest.param((fctl(1, x=1), fdat(2, GREEN)), [RED], id="outside"),
        pytest.param((fctl(1, 0), fdat(2, GREEN)), [RED], id="empty"),
        pytest.param((fctl(1, dispose=3), fdat(2, GREEN)), [RED], id="dispose"),
        pytest.param((fctl(1, blend=2), fdat(2, GREEN)), [RED], id="blend"),
        pytest.param((fdat(1, GREEN), fctl(2), fdat(3, BLUE)), [RED], id="stray fdAT"),
        pytest.param((*TWO, fctl(3)), [RED, GREEN], id="no data at the end"),
        pytest.param(
            (fctl(1), fctl(2), fdat(3, BLUE)), [RED, BLUE], id="no data between"
        ),
        pytest.param(
            (*TWO, fctl(3), fdat(9, BLUE)), [RED, GREEN, CLEAR], id="fdAT number"
        ),
        pytest.param(
            (fctl(1), chunk(b"fdAT", struct.pack(">I", 2) + b"junk"), *THREE),
            [RED, CLEAR, CLEAR],
            id="bad stream",
        ),
        pytest.param(
            (fctl(1), fdat(2, GREEN, height=1), *THREE),
            [RED, CLEAR, CLEAR],
            id="short frame",
        ),
        pytest.param((fctl(1), fdat(2, GREEN, height=4)), [RED, GREEN], id="long"),
        pytest.param((fctl(1), bad_crc(fdat(2, GREEN))), [RED, GREEN], id="fdAT CRC"),
        pytest.param((actl(9), *TWO, *THREE), [RED, GREEN, BLUE], id="second acTL"),
    ],
)
def test_broken_animations(chunks, expected):
    data = png(actl(3), *ONE, *chunks)
    assert colours(data) == expected
    assert decode_png(data).rgba[:4] == RED
    timing = apng_timing(data, 10**6)
    assert (timing is None) == (len(expected) == 1)
    if timing is not None:
        assert len(timing[0]) == len(expected)


def test_a_frames_checksum_is_not_checked():
    good = stream(GREEN)
    body = struct.pack(">I", 2) + good[:-1] + bytes([good[-1] ^ 1])
    data = png(actl(2), *ONE, fctl(1), chunk(b"fdAT", body))
    assert colours(data) == [RED, GREEN]


def test_frames_past_the_count_are_left_out():
    data = png(actl(2), *ONE, *TWO, *THREE)
    assert colours(data) == [RED, GREEN]


def test_a_broken_first_frame_outside_idat_is_the_still_image():
    junk = chunk(b"fdAT", struct.pack(">I", 1) + b"junk")
    data = png(actl(2), idat(), fctl(0), junk, fctl(2), fdat(3, BLUE))
    assert colours(data) == [RED]


def test_a_truncated_file_is_broken():
    with pytest.raises(ImageDecodeError):
        decode_apng(png(actl(2), *ONE, *TWO, end=False))


def test_the_limit_counts_every_frame_before_decompressing():
    junk = chunk(b"fdAT", struct.pack(">I", 2) + b"junk")
    data = png(actl(2), *ONE, fctl(1), junk)
    with pytest.raises(ImageDecodeError, match="2 frames"):
        decode_apng(data, max_pixels=W * H)
    assert apng_timing(data, W * H) is None
    assert colours(data, max_pixels=W * H, max_frames=1) == [RED]
    assert len(decode_image(data, max_pixels=W * H, max_frames=1).frames) == 1


def test_interlaced_frames():
    header = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 1)
    body = zlib.compress(b"\0" + GREEN)
    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + actl(2)
        + fctl(0, 1, 1)
        + chunk(b"IDAT", zlib.compress(b"\0" + RED))
        + fctl(1, 1, 1)
        + chunk(b"fdAT", struct.pack(">I", 2) + body)
        + chunk(b"IEND", b"")
    )
    assert colours(data) == [RED, GREEN]


def _premultiplied(rgba):
    out = bytearray(rgba)
    for at in range(0, len(out), 4):
        for k in range(3):
            out[at + k] = (out[at + k] * out[at + 3] + 127) // 255
    return bytes(out)


@pytest.mark.parametrize("name", ["rgb", "testsrc", "alpha", "matrix"])
def test_fixtures(name):
    expected = decode_png((DATA / f"{name}.png").read_bytes())
    data = (DATA / f"{name}.apng").read_bytes()
    result = decode_apng(data)
    pixels = b"".join(f.image.rgba for f in result.frames)
    if name == "matrix":
        pixels = _premultiplied(pixels)
    assert pixels == expected.rgba
    durations, loop_count = apng_timing(data, 10**6)
    assert durations == [f.duration_ms for f in result.frames]
    assert loop_count == result.loop_count


def test_a_still_png_keeps_its_progress_total():
    calls = []
    decode_image(png(idat()), progress=lambda *args: calls.append(args))
    assert calls
    assert calls[-1] == (2 * H, 2 * H)
