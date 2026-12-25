"""Tests of the WebP decoder: ``decode_webp``, ``_vp8``, ``_vp8l`` and ``Page``.

The expected pixels of ``data/webp`` are those of ``dwebp -nofancy -nodither``
(see its README); what is done with unusual containers is what Chrome does.
"""

import base64
import random
import time
import tracemalloc
from pathlib import Path

import pytest

from fastenough import dom, renderer
from fastenough.renderer import (
    DecodedImage,
    Image,
    ImageDecodeError,
    ImageFrame,
    Page,
    WebpDecoder,
    decode_image,
    decode_png,
    decode_webp,
    encode_png,
)
from fastenough.renderer.images._vp8 import decode_vp8, vp8_header
from fastenough.renderer.images._vp8l import decode_vp8l, vp8l_header
from fastenough.renderer.images.webp import webp_timing

DATA = Path(__file__).parent / "data" / "webp"
FIXTURES = sorted(DATA.glob("*.webp"))


def read(name):
    return (DATA / f"{name}.webp").read_bytes()


def expected(name):
    return decode_png((DATA / f"{name.split('--')[0]}.png").read_bytes())


def chunks_of(data):
    """The chunks of a WebP file, by tag."""
    out = {}
    at = 12
    while at < len(data):
        size = int.from_bytes(data[at + 4 : at + 8], "little")
        out[data[at : at + 4]] = data[at + 8 : at + 8 + size]
        at += 8 + size + (size & 1)
    return out


def chunk(tag, payload, size=None):
    length = len(payload) if size is None else size
    return tag + length.to_bytes(4, "little") + payload + bytes(len(payload) & 1)


def riff(*chunks, size=None):
    body = b"WEBP" + b"".join(chunks)
    length = len(body) if size is None else size
    return b"RIFF" + length.to_bytes(4, "little") + body


def u24(value):
    return value.to_bytes(3, "little")


def vp8x(width, height, flags=0):
    return chunk(b"VP8X", bytes((flags, 0, 0, 0)) + u24(width - 1) + u24(height - 1))


ANIMATED = 0x02
ALPHA = 0x10


def anim(loops=0, background=b"\xff\x00\x00\xff"):
    return chunk(b"ANIM", background + loops.to_bytes(2, "little"))


def anmf(x, y, width, height, *chunks, duration=100):
    header = u24(x // 2) + u24(y // 2) + u24(width - 1) + u24(height - 1)
    return chunk(b"ANMF", header + u24(duration) + b"\x00" + b"".join(chunks))


# A 29x19 lossy picture with an alpha chunk, and a 29x21 lossless one.
LOSSY = chunks_of(read("alph--packed-gradient"))[b"VP8 "]
ALPH = chunks_of(read("alph--packed-gradient"))[b"ALPH"]
LOSSLESS = chunks_of(read("written-predictors"))[b"VP8L"]
V = chunk(b"VP8 ", LOSSY)
A = chunk(b"ALPH", ALPH)
L = chunk(b"VP8L", LOSSLESS)
UNKNOWN = chunk(b"zzzz", b"abc")
OPAQUE = decode_webp(riff(V)).image
TRANSLUCENT = decode_webp(riff(vp8x(29, 19, ALPHA), A, V)).image
EXACT = decode_webp(riff(L)).image


def vp8_of(width, height):
    """A lossy picture with a good header and nothing decodable after it."""
    size = width.to_bytes(2, "little") + height.to_bytes(2, "little")
    return b"\x10\x00\x00\x9d\x01\x2a" + size + bytes(8)


def test_the_fixtures_are_all_there():
    assert len(FIXTURES) == 55
    assert TRANSLUCENT.rgba == expected("alph--packed-gradient").rgba
    assert OPAQUE.rgba != TRANSLUCENT.rgba


@pytest.mark.parametrize("path", FIXTURES, ids=lambda path: path.stem)
def test_pixels_match_dwebp(path):
    result = decode_webp(path.read_bytes())
    want = expected(path.stem)
    assert (result.width, result.height) == (want.width, want.height)
    assert result.image.rgba == want.rgba
    assert len(result.frames) == 1
    assert result.frames[0].duration_ms == 0
    assert result.loop_count == 1


def test_a_still_picture_has_the_timing_of_a_png():
    png = renderer.PngDecoder().decode(
        encode_png(1, 1, bytes(4)), renderer.DecodeRequest()
    )
    webp = decode_webp(read("size-1x1"))
    assert webp.loop_count == png.loop_count
    assert webp.frames[0].duration_ms == png.frames[0].duration_ms


def test_the_parts_decode_by_themselves():
    assert vp8_header(LOSSY) == (29, 19)
    width, height, y, u, v = decode_vp8(LOSSY, 29 * 19)
    assert (width, height, len(y), len(u), len(v)) == (29, 19, 551, 150, 150)
    assert vp8l_header(LOSSLESS) == (29, 21, True)
    width, height, bgra = decode_vp8l(LOSSLESS, 29 * 21)
    assert (width, height) == (29, 21)
    assert bytes(bgra[2::4]) == EXACT.rgba[0::4]
    assert bytes(bgra[3::4]) == EXACT.rgba[3::4]
    for decode, data in ((decode_vp8, LOSSY), (decode_vp8l, LOSSLESS)):
        with pytest.raises(ImageDecodeError, match="max_pixels"):
            decode(data, 100)


def test_the_loop_filter_can_be_left_out():
    data = chunks_of(read("filter-simple"))[b"VP8 "]
    assert decode_vp8(data, 10_000)[2] != decode_vp8(data, 10_000, loop_filter=False)[2]


@pytest.mark.parametrize(
    "data", [bytearray(read("size-7x9")), memoryview(read("size-7x9"))]
)
def test_other_bytes_types(data):
    assert decode_webp(data).image.rgba == expected("size-7x9").rgba


# -- the container ----------------------------------------------------------------

_EXIF = chunk(
    b"EXIF",
    b"MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0",
)
_OPAQUE_ALPH = chunk(b"ALPH", b"\x00" + b"\xff" * (29 * 19))


@pytest.mark.parametrize(
    ("data", "image"),
    [
        pytest.param(riff(V) + b"garbage!", OPAQUE, id="bytes after the RIFF size"),
        pytest.param(riff(V, UNKNOWN), OPAQUE, id="unknown chunk after"),
        pytest.param(
            riff(vp8x(29, 19), UNKNOWN, V, UNKNOWN), OPAQUE, id="unknown chunks"
        ),
        pytest.param(riff(vp8x(29, 19, ALPHA), V), OPAQUE, id="alpha flag, no ALPH"),
        pytest.param(riff(vp8x(29, 19), A, V), OPAQUE, id="ALPH, no alpha flag"),
        pytest.param(
            riff(vp8x(29, 19), chunk(b"ALPH", b"\0"), V),
            OPAQUE,
            id="broken ALPH, no alpha flag",
        ),
        pytest.param(
            riff(vp8x(29, 19, ALPHA), UNKNOWN, A, V),
            TRANSLUCENT,
            id="unknown chunk before ALPH",
        ),
        pytest.param(
            riff(V, chunk(b"VP8 ", b"junk")), OPAQUE, id="two VP8 chunks: the first"
        ),
        pytest.param(riff(V, V, UNKNOWN), OPAQUE, id="only one chunk more is read"),
        pytest.param(riff(vp8x(29, 19, 0x08), V, _EXIF), OPAQUE, id="EXIF orientation"),
        pytest.param(riff(vp8x(29, 19), L.replace(L, L)), None, id="canvas differs"),
    ],
)
def test_unusual_files_decode(data, image):
    if image is None:
        with pytest.raises(ImageDecodeError, match="canvas"):
            decode_webp(data)
    else:
        assert decode_webp(data).image.rgba == image.rgba


def _setbit(payload, on):
    value = int.from_bytes(payload[1:5], "little")
    value = value | 1 << 28 if on else value & ~(1 << 28)
    return payload[:1] + value.to_bytes(4, "little") + payload[5:]


@pytest.mark.parametrize("header_bit", [False, True])
@pytest.mark.parametrize("container", [None, 0, ALPHA])
def test_the_alpha_of_vp8l_pixels_is_kept_whatever_the_flags_say(header_bit, container):
    lossless = chunk(b"VP8L", _setbit(LOSSLESS, header_bit))
    if container is None:
        data = riff(lossless)
    else:
        data = riff(vp8x(29, 21, container), lossless)
    assert EXACT.rgba[3::4] != b"\xff" * (29 * 21)
    assert decode_webp(data).image.rgba == EXACT.rgba


def _alph(header, body=b"\x80" * (29 * 19)):
    return riff(vp8x(29, 19, ALPHA), chunk(b"ALPH", bytes((header,)) + body), V)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "not a WebP"),
        (b"RIFF\x0c\0\0\0WAVEVP8 \0\0\0\0", "not a WebP"),
        (riff(V, size=len(V) + 6), "RIFF size"),
        (riff(V, size=len(V)), "truncated WebP chunk"),
        (riff(V)[:-1], "RIFF size"),
        (riff(chunk(b"VP8 ", LOSSY[:40])), "partition"),
        (riff(chunk(b"VP8 ", LOSSY[:-9])), "truncated VP8"),
        (riff(chunk(b"VP8L", LOSSLESS[:-9])), "truncated VP8L"),
        (riff(A, V), "does not start with"),
        (riff(UNKNOWN, V), "does not start with"),
        (riff(chunk(b"VP8X", bytes(12)), V), "does not start with"),
        # A chunk of odd length without its padding byte.
        (riff(b"VP8 \x0b\0\0\0" + b"x" * 11), "truncated WebP chunk"),
        # Junk after the picture: the next chunk header must be whole.
        (riff(V, b"abc"), "a chunk is missing"),
        (riff(V, b"JUNK\xe8\x03\0\0ab"), "truncated WebP chunk"),
        (riff(vp8x(29, 19), V, b"abc"), "a chunk is missing"),
        (riff(vp8x(29, 19), V, UNKNOWN, b"JUNK\xe8\x03\0\0ab"), "truncated"),
        (riff(vp8x(29, 19)), "no picture"),
        (riff(vp8x(30, 19), V), "canvas"),
        (riff(vp8x(28, 19), V), "canvas"),
        (riff(vp8x(29, 19), V, V), "unexpected WebP VP8 chunk"),
        (riff(vp8x(29, 19), V, A), "unexpected WebP ALPH chunk"),
        (riff(vp8x(29, 19), vp8x(29, 19), V), "unexpected WebP VP8X chunk"),
        (riff(vp8x(29, 19), anim(), V), "unexpected WebP ANIM chunk"),
        (riff(vp8x(29, 19), V, anmf(0, 0, 29, 19, V)), "unexpected WebP ANMF"),
        (riff(vp8x(29, 19, ALPHA), A, UNKNOWN, V), "without a VP8 chunk"),
        (riff(vp8x(29, 19, ALPHA), A, A, V), "without a VP8 chunk"),
        (riff(vp8x(29, 21, ALPHA), A, L), "without a VP8 chunk"),
        (_alph(0, b""), "truncated WebP ALPH"),
        (_alph(0, b"abc"), "truncated WebP ALPH"),
        (_alph(1, b"abc"), "VP8L"),
        (_alph(2), "ALPH header"),
        (_alph(0x20), "ALPH header"),
        (_alph(0x40), "ALPH header"),
    ],
)
def test_broken_containers(data, message):
    with pytest.raises(ImageDecodeError, match=message):
        decode_webp(data)


def test_alpha_preprocessing_is_accepted_and_ignored():
    assert decode_webp(_alph(0x10)).image.rgba == decode_webp(_alph(0)).image.rgba


def _vp8_with(change, at):
    data = bytearray(LOSSY)
    data[at : at + len(change)] = change
    return riff(chunk(b"VP8 ", bytes(data)))


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (riff(chunk(b"VP8 ", LOSSY[:9])), "frame header"),
        (_vp8_with(bytes((LOSSY[0] | 1,)), 0), "inter frames"),
        (_vp8_with(bytes((LOSSY[0] | 0x0E,)), 0), "profile"),
        (_vp8_with(bytes((LOSSY[0] & ~0x10,)), 0), "not for display"),
        (_vp8_with(b"\xff\xff\xff", 0), "inter frames"),
        (_vp8_with(b"\xf0\xff\xff", 0), "first partition"),
        (_vp8_with(b"\x00", 3), "start code"),
        (_vp8_with(b"\0\0", 6), "empty VP8 picture"),
        (riff(chunk(b"VP8L", b"\x2f\0\0")), "not a VP8L"),
        (riff(chunk(b"VP8L", b"\x2e" + LOSSLESS[1:])), "not a VP8L"),
        (riff(chunk(b"VP8L", LOSSLESS[:4] + b"\xff" + LOSSLESS[5:])), "version"),
    ],
)
def test_broken_bitstream_headers(data, message):
    with pytest.raises(ImageDecodeError, match=message):
        decode_webp(data)


def _vp8l_bits(*fields, width=4, height=4):
    """A ``VP8L`` chunk from ``(value, bits)`` pairs after its header."""
    value, count = 0, 0
    for field, bits in ((width - 1, 14), (height - 1, 14), (0, 4), *fields):
        value |= field << count
        count += bits
    body = value.to_bytes((count + 7) // 8, "little")
    return riff(chunk(b"VP8L", b"\x2f" + body + bytes(8)))


def _simple(*symbols):
    """A simple prefix code of one or two 8 bit symbols."""
    fields = [(1, 1), (len(symbols) - 1, 1), (1, 1), (symbols[0], 8)]
    return fields + [(symbol, 8) for symbol in symbols[1:]]


_PLAIN = [(0, 1), (0, 1), (0, 1)]  # No transform, colour cache or meta codes.


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ([(1, 1), (2, 2), (1, 1), (2, 2)], "used twice"),
        ([(0, 1), (1, 1), (0, 4)], "colour cache"),
        ([(0, 1), (1, 1), (12, 4)], "colour cache"),
        # A normal code whose code length code has no symbol at all.
        ([*_PLAIN, (0, 1), (0, 4), (0, 12)], "prefix code"),
        # A distance symbol outside the alphabet leaves no symbol.
        (
            [
                *_PLAIN,
                *_simple(0),
                *_simple(0),
                *_simple(0),
                *_simple(0),
                *_simple(200),
            ],
            "prefix code",
        ),
        # A copy before there is anything to copy: green is length 1.
        ([*_PLAIN, *_simple(0), *_simple(0), *_simple(0), *_simple(0)], None),
    ],
)
def test_broken_vp8l_streams(fields, message):
    data = _vp8l_bits(*fields)
    if message is None:
        assert decode_webp(_vp8l_bits(*fields, *_simple(0))).image.rgba == bytes(64)
    else:
        with pytest.raises(ImageDecodeError, match=message):
            decode_webp(data)


def test_a_code_of_one_symbol_reads_no_bits():
    codes = [_simple(5), _simple(10), _simple(20), _simple(255), _simple(0)]
    data = _vp8l_bits(*_PLAIN, *(field for code in codes for field in code))
    assert decode_webp(data).image.rgba == bytes((10, 5, 20, 255)) * 16


# -- animations -------------------------------------------------------------------


def _animation(*frames, width=40, height=30, flags=ANIMATED | ALPHA, loops=3):
    return riff(vp8x(width, height, flags), anim(loops), *frames)


def _placed(picture, x, y, width=40, height=30):
    canvas = bytearray(width * height * 4)
    row = picture.width * 4
    for line in range(picture.height):
        at = ((y + line) * width + x) * 4
        canvas[at : at + row] = picture.rgba[line * row : (line + 1) * row]
    # In an animation a fully transparent pixel is all zero.
    for at in range(0, len(canvas), 4):
        if not canvas[at + 3]:
            canvas[at : at + 4] = bytes(4)
    return bytes(canvas)


@pytest.mark.parametrize(
    ("chunks", "picture", "flags"),
    [
        pytest.param((V,), OPAQUE, ANIMATED, id="lossy"),
        pytest.param((A, V), TRANSLUCENT, ANIMATED | ALPHA, id="alpha"),
        pytest.param((A, V), TRANSLUCENT, ANIMATED, id="alpha without the flag"),
        pytest.param((L,), EXACT, ANIMATED, id="lossless"),
        pytest.param((V, UNKNOWN), OPAQUE, ANIMATED, id="unknown chunk in the frame"),
    ],
)
def test_the_first_frame_on_a_transparent_canvas(chunks, picture, flags):
    data = _animation(anmf(10, 6, 29, 21, *chunks, duration=1234), flags=flags)
    result = decode_webp(data)
    assert result.image.rgba == _placed(picture, 10, 6)
    assert result.frames[0].duration_ms == 1234
    assert result.loop_count == 3
    assert not result.is_animated


def test_the_size_in_the_frame_header_is_not_used():
    result = decode_webp(_animation(anmf(0, 0, 4, 4, V)))
    assert result.image.rgba == _placed(OPAQUE, 0, 0)


def test_a_frame_that_fills_the_canvas():
    data = _animation(anmf(0, 0, 29, 19, V), width=29, height=19)
    assert decode_webp(data).image.rgba == OPAQUE.rgba


@pytest.mark.parametrize(
    "later",
    [
        anmf(0, 0, 29, 19, chunk(b"VP8 ", b"junkjunkjunk")),
        anmf(100, 100, 29, 19, V),
        b"JUNK\xe8\x03\0\0ab",
        V,
        b"xyz",
    ],
)
def test_damage_after_the_first_frame_goes_unnoticed(later):
    first = anmf(10, 6, 29, 19, V)
    result = decode_webp(_animation(first, later), max_frames=1)
    assert result.image.rgba == _placed(OPAQUE, 10, 6)


def test_max_frames():
    data = _animation(*[anmf(0, 0, 29, 19, V, duration=d) for d in (7, 80, 90)])
    for max_frames, count in ((None, 3), (1, 1), (2, 2), (5, 3)):
        assert len(decode_image(data, max_frames=max_frames).frames) == count
    assert [f.duration_ms for f in decode_webp(data).frames] == [7, 80, 90]
    with pytest.raises(ValueError, match="max_frames"):
        decode_webp(data, max_frames=0)


def test_the_limit_counts_every_frame_before_anything_is_decoded():
    junk = anmf(0, 0, 29, 19, chunk(b"VP8 ", vp8_of(29, 19)))
    data = _animation(*[junk] * 3)
    with pytest.raises(ImageDecodeError, match="3 or more frames"):
        decode_webp(data, max_pixels=40 * 30 * 2)
    assert webp_timing(data, 40 * 30 * 2) is None
    assert webp_timing(data, 40 * 30 * 3) == ([100] * 3, 3)


def test_timing_of_still_and_broken_files():
    frame = anmf(0, 0, 29, 19, V)
    assert webp_timing(riff(V), 10**6) is None
    assert webp_timing(_animation(frame), 10**6) is None
    assert webp_timing(_animation(frame, frame[:-4]), 10**6) is None
    assert webp_timing(b"RIFF", 10**6) is None


ANIMATIONS = sorted((DATA / "anim").glob("*.webp"))


def test_the_animation_fixtures_are_all_there():
    assert len(ANIMATIONS) == 10


@pytest.mark.parametrize("path", ANIMATIONS, ids=lambda path: path.stem)
def test_animations_match_libwebp(path):
    expected = decode_png(path.with_suffix(".png").read_bytes())
    data = path.read_bytes()
    result = decode_webp(data)
    assert b"".join(f.image.rgba for f in result.frames) == expected.rgba
    durations, loop_count = webp_timing(data, 10**6)
    assert durations == [f.duration_ms for f in result.frames]
    assert loop_count == result.loop_count
    first = decode_webp(data, max_frames=1)
    assert first.image.rgba == result.image.rgba


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (_animation(anmf(12, 0, 29, 19, V)), "does not fit"),
        (_animation(anmf(0, 12, 29, 19, V)), "does not fit"),
        (riff(vp8x(40, 30, ANIMATED), anmf(0, 0, 29, 19, V)), "before ANIM"),
        (riff(vp8x(40, 30, ANIMATED), chunk(b"ANIM", b"1234")), "ANIM chunk"),
        (_animation(), "a chunk is missing"),
        (_animation(V, anmf(0, 0, 29, 19, V)), "unexpected WebP VP8 chunk"),
        (_animation(chunk(b"ANMF", bytes(12))), "ANMF chunk"),
        (_animation(anmf(0, 0, 29, 19)), "a chunk is missing"),
        (_animation(anmf(0, 0, 29, 19, UNKNOWN, V)), "does not start with"),
        (_animation(anmf(0, 0, 29, 19, A)), "a chunk is missing"),
        (_animation(anmf(0, 0, 29, 19, A, UNKNOWN, V)), "without a VP8"),
        (_animation(anmf(0, 0, 29, 21, A, L)), "without a VP8"),
        (_animation(anmf(0, 0, 29, 19, V, V)), "unexpected WebP VP8 chunk"),
        (_animation(anmf(0, 0, 29, 19, V, b"abc")), "a chunk is missing"),
        (_animation(anmf(0, 0, 29, 19, chunk(b"ALPH", b"\0"), V)), "ALPH"),
        (_animation(anmf(0, 0, 29, 19, chunk(b"VP8 ", b"junk" * 9))), "VP8"),
    ],
)
def test_broken_animations(data, message):
    with pytest.raises(ImageDecodeError, match=message):
        decode_webp(data)


# -- limits and broken files ------------------------------------------------------


def _huge_vp8l(width, height):
    """A valid black picture of any size in a few bytes."""
    codes = [_simple(0) for _ in range(5)]
    return _vp8l_bits(
        *_PLAIN,
        *(field for code in codes for field in code),
        width=width,
        height=height,
    )


def _sized_vp8(width, height):
    size = width.to_bytes(2, "little") + height.to_bytes(2, "little")
    return chunk(b"VP8 ", LOSSY[:6] + size + LOSSY[10:])


@pytest.mark.parametrize(
    "data",
    [
        _huge_vp8l(16384, 16384),
        riff(_sized_vp8(16383, 16383)),
        riff(vp8x(2**24, 200), V),
        riff(vp8x(29, 19), _sized_vp8(16383, 16383)),
        _animation(anmf(0, 0, 29, 19, _sized_vp8(16383, 16383))),
        _animation(anmf(0, 0, 29, 19, V), width=2**20, height=2**12),
    ],
    ids=["vp8l", "vp8", "canvas", "stored", "frame", "animation canvas"],
)
def test_both_pixel_limits_come_before_any_allocation(data):
    tracemalloc.start()
    try:
        # A stored picture larger than a canvas within the limit is refused
        # for not fitting it.
        with pytest.raises(ImageDecodeError, match=r"max_pixels|canvas"):
            decode_webp(data)
        assert tracemalloc.get_traced_memory()[1] < 100_000
    finally:
        tracemalloc.stop()


def test_the_limit_is_inclusive():
    data = riff(V)
    assert decode_webp(data, max_pixels=29 * 19).image.rgba == OPAQUE.rgba
    with pytest.raises(ImageDecodeError, match="max_pixels"):
        decode_webp(data, max_pixels=29 * 19 - 1)


def _peak(data):
    tracemalloc.start()
    try:
        try:
            decode_webp(data)
        except ImageDecodeError:
            pass
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize(
    "data",
    [
        _huge_vp8l(512, 512),
        riff(vp8x(29, 21), chunk(b"VP8L", LOSSLESS)),
        read("written-meta-cache"),
        read("scene-q75"),
        read("alph--packed-gradient"),
    ],
    ids=["solid", "lossless", "meta", "lossy", "alpha"],
)
def test_memory_follows_the_pixels_and_the_file(data):
    result = decode_webp(data)
    # The fixed part covers interpreter overhead: the same decode peaks at
    # about 490 KB on Python 3.15 and 550 KB on 3.11 to 3.14 for "meta".
    assert _peak(data) < 250_000 + 16 * result.width * result.height + 40 * len(data)


@pytest.mark.slow
def test_many_prefix_code_groups_and_large_caches_stay_small():
    # An entropy image that names group 65535 declares 65,536 of them in a
    # few bytes: the stream ends long before they are read.
    one = [field for code in (_simple(0),) * 5 for field in code]
    entropy = [(0, 1), *_simple(255), *_simple(255), *_simple(0), *_simple(0)]
    data = _vp8l_bits(
        (0, 1), (1, 1), (11, 4), (1, 1), (0, 3), *entropy, *_simple(0), *one,
        width=2048, height=2048,
    )  # fmt: skip
    # Far less than the pixels the file declares.
    assert _peak(data) < 4 * 2048 * 2048
    # Timed without tracemalloc, which makes Python 3.11 several times slower.
    started = time.perf_counter()
    with pytest.raises(ImageDecodeError, match=r"prefix code|truncated"):
        decode_webp(data)
    assert time.perf_counter() - started < 5


def _outcome(data, whole):
    started = time.perf_counter()
    try:
        result = decode_webp(data, max_pixels=20_000)
    except ImageDecodeError:
        result = None
    assert time.perf_counter() - started < 5
    if result is not None:
        assert isinstance(result, DecodedImage)
    return result


_SMALL = [
    "size-7x9",
    "written-palette-first",
    "alph--packed-none",
    "alph--raw-gradient",
]


@pytest.mark.slow
@pytest.mark.parametrize("name", _SMALL)
def test_cut_at_every_byte(name):
    data = read(name)
    whole = decode_webp(data).image
    for end in range(len(data)):
        assert _outcome(data[:end], whole) is None
    # With the sizes rewritten, the bitstream itself ends early.
    parts = list(chunks_of(data).items())
    for index, (tag, body) in enumerate(parts):
        for end in range(len(body)):
            cut = [*parts]
            cut[index] = (tag, body[:end])
            result = _outcome(riff(*(chunk(*part) for part in cut)), whole)
            if result is not None:
                assert result.image.rgba == whole.rgba, (tag, end)


@pytest.mark.slow
@pytest.mark.parametrize(
    "names",
    [
        ("size-7x9", "size-16x16", "written-segments", "written-simple"),
        ("written-palette-first", "written-meta-cache", "level--9", "colours-4"),
        ("alph--packed-gradient", "alph--raw-none", "alph-cwebp-fast"),
    ],
    ids=["lossy", "lossless", "alpha"],
)
def test_flipped_bytes(names):
    files = [read(name) for name in names]
    rng = random.Random(1234)
    for case in range(3000):
        data = bytearray(files[case % len(files)])
        # Headers matter most: half the changes are near the front.
        limit = len(data) if case & 1 else min(len(data), 80)
        for _ in range(rng.choice((1, 1, 2, 4, 16))):
            data[rng.randrange(12, limit)] ^= rng.randrange(1, 256)
        _outcome(bytes(data), None)


# -- progress ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        riff(V),
        riff(vp8x(29, 19, ALPHA), A, V),
        riff(L),
        _huge_vp8l(200, 200),
        read("written-meta-cache"),
        read("alph--raw-vertical"),
    ],
)
def test_progress_counts_up_and_changes_nothing(data):
    reports = []
    result = decode_webp(data, progress=lambda done, total: reports.append(done))
    assert reports
    assert reports == sorted(reports)
    assert result.image.rgba == decode_webp(data).image.rgba


@pytest.mark.parametrize("name", ["alph--packed-gradient", "written-predictors"])
def test_what_the_callback_raises_comes_out(name):
    class Stop(Exception):
        pass

    data = read(name)
    count = 0

    def stop_at(n):
        seen = 0

        def progress(done, total):
            nonlocal seen
            seen += 1
            assert total is None
            if seen == n:
                raise Stop

        return progress

    def counting(done, total):
        nonlocal count
        count += 1

    decode_webp(data, progress=counting)
    for n in range(1, count + 1):
        with pytest.raises(Stop):
            decode_webp(data, progress=stop_at(n))
        with pytest.raises(Stop):
            decode_image(data, progress=stop_at(n))
    assert decode_webp(data).image.rgba == expected(name).rgba


# -- the decoder and the page -----------------------------------------------------


def test_the_decoder_and_the_exports():
    decoder = WebpDecoder()
    assert decoder.mime_types == ("image/webp",)
    assert decoder.matches(b"RIFF\x01\x02\x03\x04WEBPVP8 ")
    assert not decoder.matches(b"RIFF\x01\x02\x03\x04WAVE")
    assert not decoder.matches(b"RIFF")
    assert any(isinstance(d, WebpDecoder) for d in renderer.BUILTIN_DECODERS)
    data = read("size-16x16")
    assert decode_image(data).image.rgba == decode_webp(data).image.rgba
    with pytest.raises(ImageDecodeError, match="not a WebP"):
        decode_image(b"nope", mime_type="image/webp")
    with pytest.raises(ImageDecodeError, match="max_pixels"):
        decode_image(data, max_pixels=10)


def _page(html, resources, **kwargs):
    return Page(
        dom.parse(f"<style>body{{margin:0}} img{{display:block}}</style>{html}"),
        viewport_width=64,
        viewport_height=48,
        url="https://x/",
        loader=lambda url: resources[url.rsplit("/", 1)[-1]],
        **kwargs,
    )


def _drawn(page):
    return [c for c in page.display_list() if isinstance(c, renderer.DrawImage)]


def _pixel(page, x, y):
    backend = renderer.RasterBackend(64, 48)
    page.paint(backend)
    image = backend.to_image()
    at = (y * image.width + x) * 4
    return tuple(image.rgba[at : at + 4])


def _solid(r, g, b, a=255, width=8, height=6):
    """A lossless picture of one colour."""
    codes = [_simple(g), _simple(r), _simple(b), _simple(a), _simple(0)]
    fields = [field for code in codes for field in code]
    return _vp8l_bits(*_PLAIN, *fields, width=width, height=height)


def test_an_img_has_the_size_and_pixels_of_the_picture():
    page = _page("<img src=a.webp>", {"a.webp": read("size-16x16")})
    (command,) = _drawn(page)
    assert (command.rect.width, command.rect.height) == (16, 16)
    assert command.image.rgba == decode_webp(read("size-16x16")).image.rgba
    assert not page.image_errors


def test_an_img_with_alpha_over_a_background():
    page = _page(
        "<div style='background:#00f'><img src=a.webp></div>",
        {"a.webp": _solid(255, 0, 0, 128)},
    )
    red, green, blue, _ = _pixel(page, 2, 2)
    assert 126 <= red <= 130
    assert green == 0
    assert 125 <= blue <= 129


def test_a_background_image():
    page = _page(
        "<div style='width:8px;height:6px;background-image:url(a.webp)'></div>",
        {"a.webp": _solid(1, 2, 3)},
    )
    assert _pixel(page, 4, 3) == (1, 2, 3, 255)


@pytest.mark.parametrize("mime", ["image/png", "image/webp", "text/plain"])
def test_the_bytes_decide_over_the_mime_type(mime):
    url = f"data:{mime};base64," + base64.b64encode(_solid(9, 8, 7)).decode()
    page = _page(f"<img src='{url}'>", {})
    assert _pixel(page, 0, 0) == (9, 8, 7, 255)
    assert not page.image_errors


def test_a_webp_source_is_chosen_over_a_png_fallback():
    fallback = encode_png(2, 2, bytes(16))
    page = _page(
        "<picture><source srcset=a.webp type=image/webp><img src=b.png></picture>",
        {"a.webp": _solid(9, 8, 7), "b.png": fallback},
    )
    (command,) = _drawn(page)
    assert (command.image.width, command.image.height) == (8, 6)


def test_a_broken_webp_is_reported():
    page = _page("<img src=a.webp alt=x>", {"a.webp": riff(V)[:-4]})
    assert not _drawn(page)
    (error,) = page.image_errors.values()
    assert isinstance(error, ImageDecodeError)


def test_a_users_webp_decoder_wins():
    class Mine:
        mime_types = ("image/webp",)

        def matches(self, header):
            return header[8:12] == b"WEBP"

        def decode(self, data, request):
            return DecodedImage((ImageFrame(Image(3, 2, bytes(24))),))

    page = _page(
        "<img src=a.webp>", {"a.webp": _solid(9, 8, 7)}, image_decoders=[Mine()]
    )
    (command,) = _drawn(page)
    assert (command.image.width, command.image.height) == (3, 2)


def test_the_mask_cache_stays_small():
    from fastenough.renderer.images import _vp8l

    for length in range(1, 2000):
        assert _vp8l._add_bytes(b"\xff" * length, b"\x02" * length) == b"\x01" * length
    assert len(_vp8l._masks_by_length) <= _vp8l._MAX_MASKS
