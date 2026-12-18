"""Tests for ``encode_png`` and ``write_png`` with a self-contained PNG reader."""

from __future__ import annotations

import io
import struct
import time
import zlib
from pathlib import Path

import pytest

from fastenough import dom, renderer
from fastenough.renderer.images import Image, ImageDecodeError, decode_png
from fastenough.renderer.images.png import encode_png, write_png


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _decode_png_for_test(data: bytes) -> tuple[int, int, bytearray, list[int]]:
    """Minimal PNG decoder verifying signature, CRCs, IHDR, and all 5 filter types."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    chunks: list[tuple[bytes, bytes]] = []
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        cdata = data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])
        assert (zlib.crc32(ctype + cdata) & 0xFFFFFFFF) == crc
        chunks.append((ctype, cdata))
        pos += 12 + length
        if ctype == b"IEND":
            break
    assert pos == len(data)
    assert chunks[0][0] == b"IHDR"
    assert chunks[-1][0] == b"IEND"

    w, h, bit_depth, color_type, comp, filt, interlace = struct.unpack(
        ">IIBBBBB", chunks[0][1]
    )
    assert bit_depth == 8
    assert color_type == 6
    assert comp == 0
    assert filt == 0
    assert interlace == 0

    idat = b"".join(cdata for ctype, cdata in chunks if ctype == b"IDAT")
    raw = zlib.decompress(idat)
    stride = w * 4
    assert len(raw) == (stride + 1) * h

    out = bytearray(stride * h)
    prev = bytearray(stride)
    filter_types: list[int] = []

    for y in range(h):
        ftype = raw[y * (stride + 1)]
        filter_types.append(ftype)
        src = raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)]
        row = bytearray(stride)
        if ftype == 0:
            row[:] = src
        elif ftype == 1:
            for i in range(stride):
                left = row[i - 4] if i >= 4 else 0
                row[i] = (src[i] + left) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (src[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - 4] if i >= 4 else 0
                row[i] = (src[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = row[i - 4] if i >= 4 else 0
                up = prev[i]
                ul = prev[i - 4] if i >= 4 else 0
                row[i] = (src[i] + _paeth(left, up, ul)) & 0xFF
        else:  # pragma: no cover
            raise AssertionError(f"Unknown PNG filter type {ftype}")
        out[y * stride : (y + 1) * stride] = row
        prev = row

    return w, h, out, filter_types


@pytest.mark.parametrize(("w", "h"), [(1, 1), (2, 3), (3, 5), (7, 9)])
def test_png_roundtrip_small_and_odd_dimensions(w: int, h: int) -> None:
    rgba = bytearray(
        (
            (x * 37 + y * 53) & 0xFF,
            (x * 13 + y * 97) & 0xFF,
            (x * 71 + y * 19) & 0xFF,
            255,
        )[c]
        for y in range(h)
        for x in range(w)
        for c in range(4)
    )
    png = encode_png(w, h, rgba)
    dw, dh, decoded, _ = _decode_png_for_test(png)
    assert (dw, dh) == (w, h)
    assert decoded == rgba


def test_png_fully_transparent_image() -> None:
    rgba = bytearray(4 * 4 * 4)
    png = encode_png(4, 4, rgba)
    w, h, decoded, ftypes = _decode_png_for_test(png)
    assert (w, h) == (4, 4)
    assert decoded == rgba
    assert all(f == 0 for f in ftypes)


def test_png_exercises_multiple_filter_types() -> None:
    # Row 0: flat -> None (0) or Sub (1)
    # Row 1: horizontal gradient -> Sub (1)
    # Row 2: same as row 1 -> Up (2)
    # Row 3: 2D diagonal gradient -> Paeth (4) or Average (3)
    w, h = 16, 4
    rgba = bytearray(w * h * 4)
    for x in range(w):
        # Row 0: zeros
        # Row 1: horizontal ramp
        i1 = (1 * w + x) * 4
        rgba[i1 : i1 + 4] = bytes((x * 10, x * 5, x * 3, 255))
        # Row 2: identical to row 1
        i2 = (2 * w + x) * 4
        rgba[i2 : i2 + 4] = bytes((x * 10, x * 5, x * 3, 255))
        # Row 3: 2D ramp
        i3 = (3 * w + x) * 4
        rgba[i3 : i3 + 4] = bytes((x * 10 + 17, x * 5 + 23, x * 3 + 31, 255))

    png = encode_png(w, h, rgba)
    dw, dh, decoded, ftypes = _decode_png_for_test(png)
    assert (dw, dh) == (w, h)
    assert decoded == rgba
    assert ftypes[0] == 0
    assert ftypes[1] == 1
    assert ftypes[2] == 2


def test_write_png_path_and_file_object(tmp_path: Path) -> None:
    buf = renderer.RasterBackend(8, 5, background=(12, 34, 56, 200))
    out_path = tmp_path / "out.png"
    write_png(buf, out_path)
    w, h, decoded, _ = _decode_png_for_test(out_path.read_bytes())
    assert (w, h) == (8, 5)
    assert decoded == buf.rgba

    bio = io.BytesIO()
    write_png((8, 5, buf.rgba), bio)
    assert bio.getvalue() == out_path.read_bytes()


def test_png_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="dimensions"):
        encode_png(0, 1, b"")
    with pytest.raises(ValueError, match="Expected 16 RGBA bytes"):
        encode_png(2, 2, b"\x00" * 4)
    with pytest.raises(ValueError, match="compress_level"):
        encode_png(1, 1, b"\x00" * 4, compress_level=10)


def test_png_1024x768_encode_speed() -> None:
    html = (
        "<body style='margin:0;background:#f4f4f8'>"
        "<h1>Heading</h1><p>Some paragraph text with <b>bold</b> and <i>italic</i>.</p>"
        "</body>"
    )
    buf = renderer.RasterBackend(1024, 768)
    renderer.Page(dom.parse(html), viewport_width=1024).paint(buf)
    t0 = time.perf_counter()
    png = encode_png(buf.width, buf.height, buf.rgba)
    dt = time.perf_counter() - t0
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert dt < 1.0, f"1024x768 encode_png took {dt:.3f}s"


def _make_chunk(ctype: bytes, body: bytes) -> bytes:
    return (
        struct.pack(">I", len(body))
        + ctype
        + body
        + struct.pack(">I", zlib.crc32(ctype + body) & 0xFFFFFFFF)
    )


def _build_png(
    w: int,
    h: int,
    bit_depth: int,
    color_type: int,
    raw_scanlines: bytes,
    *,
    interlace: int = 0,
    extra_chunks: list[tuple[bytes, bytes]] | None = None,
    split_idat: int | None = None,
) -> bytes:
    ihdr = struct.pack(">IIBBBBB", w, h, bit_depth, color_type, 0, 0, interlace)
    comp = zlib.compress(raw_scanlines)
    chunks = [_make_chunk(b"IHDR", ihdr)]
    if extra_chunks:
        for ct, cb in extra_chunks:
            chunks.append(_make_chunk(ct, cb))
    if split_idat is not None and split_idat > 0:
        for i in range(0, len(comp), split_idat):
            chunks.append(_make_chunk(b"IDAT", comp[i : i + split_idat]))
    else:
        chunks.append(_make_chunk(b"IDAT", comp))
    chunks.append(_make_chunk(b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


def test_image_dataclass_properties_and_validation() -> None:
    img = Image(2, 1, b"\x01\x02\x03\x04\x05\x06\x07\x08")
    assert img.width == 2
    assert img.height == 1
    assert len(img.rgba) == 8
    assert repr(img) == "Image(2x1)"
    assert hash(img) == hash(img)
    with pytest.raises(ValueError, match="dimensions"):
        Image(-1, 1, b"")
    with pytest.raises(ValueError, match="Expected 16 RGBA bytes"):
        Image(2, 2, b"\x00" * 4)
    with pytest.raises(TypeError):
        Image(1, 1, bytearray(4))  # type: ignore[arg-type]


@pytest.mark.parametrize(("w", "h"), [(1, 1), (2, 3), (5, 4), (17, 13)])
def test_decode_png_roundtrip_via_encode_png(w: int, h: int) -> None:
    rgba = bytes(
        (
            (x * 41 + y * 59) & 0xFF,
            (x * 19 + y * 83) & 0xFF,
            (x * 97 + y * 23) & 0xFF,
            ((x + y) * 37) & 0xFF,
        )[c]
        for y in range(h)
        for x in range(w)
        for c in range(4)
    )
    img = decode_png(encode_png(w, h, rgba))
    assert (img.width, img.height) == (w, h)
    assert img.rgba == rgba


def test_decode_png_all_filter_types_and_split_idat_and_ancillary() -> None:
    # 4x5 RGBA (color_type=6, bit_depth=8), one filter type per row.
    w, h = 4, 5
    stride = w * 4
    pixels = [
        bytes(
            ((x * 30 + y * 20) & 0xFF, (x * 10 + 50) & 0xFF, (y * 40) & 0xFF, 255)[c]
            for x in range(w)
            for c in range(4)
        )
        for y in range(h)
    ]
    raw = bytearray()
    prev = b"\x00" * stride
    for y in range(h):
        row = pixels[y]
        ftype = y  # 0, 1, 2, 3, 4
        raw.append(ftype)
        if ftype == 0:
            raw.extend(row)
        elif ftype == 1:
            for i in range(stride):
                left = row[i - 4] if i >= 4 else 0
                raw.append((row[i] - left) & 0xFF)
        elif ftype == 2:
            for i in range(stride):
                raw.append((row[i] - prev[i]) & 0xFF)
        elif ftype == 3:
            for i in range(stride):
                left = row[i - 4] if i >= 4 else 0
                raw.append((row[i] - ((left + prev[i]) >> 1)) & 0xFF)
        elif ftype == 4:
            for i in range(stride):
                left = row[i - 4] if i >= 4 else 0
                up = prev[i]
                ul = prev[i - 4] if i >= 4 else 0
                raw.append((row[i] - _paeth(left, up, ul)) & 0xFF)
        prev = row

    png = _build_png(
        w,
        h,
        8,
        6,
        bytes(raw),
        extra_chunks=[(b"gAMA", struct.pack(">I", 45455)), (b"tEXt", b"Key\x00Val")],
        split_idat=7,
    )
    img = decode_png(png)
    assert img.rgba == b"".join(pixels)


def test_decode_png_grayscale_all_bit_depths_and_trns() -> None:
    # 1-bit 5x1: bits 1, 0, 1, 1, 0 -> byte 0b10110000 = 0xB0
    png1 = _build_png(5, 1, 1, 0, b"\x00\xb0")
    assert decode_png(png1).rgba == (
        b"\xff\xff\xff\xff\x00\x00\x00\xff\xff\xff\xff\xff\xff\xff\xff\xff\x00\x00\x00\xff"
    )
    # 2-bit 3x1: 0, 1, 3 -> 0b00_01_11_00 = 0x1C
    png2 = _build_png(3, 1, 2, 0, b"\x00\x1c")
    assert decode_png(png2).rgba == (
        b"\x00\x00\x00\xff\x55\x55\x55\xff\xff\xff\xff\xff"
    )
    # 4-bit 3x1: 0, 5, 15 -> 0x05, 0xF0
    png4 = _build_png(3, 1, 4, 0, b"\x00\x05\xf0")
    assert decode_png(png4).rgba == (
        b"\x00\x00\x00\xff\x55\x55\x55\xff\xff\xff\xff\xff"
    )
    # 8-bit 2x1 with tRNS=10
    png8 = _build_png(
        2, 1, 8, 0, b"\x00\x0a\x80", extra_chunks=[(b"tRNS", struct.pack(">H", 10))]
    )
    assert decode_png(png8).rgba == b"\x0a\x0a\x0a\x00\x80\x80\x80\xff"
    # 16-bit 2x1 (high byte kept) with tRNS=0x1234
    png16 = _build_png(
        2,
        1,
        16,
        0,
        b"\x00\x12\x34\xab\xcd",
        extra_chunks=[(b"tRNS", b"\x12\x34")],
    )
    assert decode_png(png16).rgba == b"\x12\x12\x12\x00\xab\xab\xab\xff"


def test_decode_png_rgb_and_ga_and_16bit_rgba() -> None:
    # Color type 2, 8-bit with tRNS
    png_rgb8 = _build_png(
        2,
        1,
        8,
        2,
        b"\x00\x01\x02\x03\x04\x05\x06",
        extra_chunks=[(b"tRNS", struct.pack(">HHH", 1, 2, 3))],
    )
    assert decode_png(png_rgb8).rgba == b"\x01\x02\x03\x00\x04\x05\x06\xff"

    # Color type 2, 16-bit
    png_rgb16 = _build_png(1, 1, 16, 2, b"\x00\x11\x22\x33\x44\x55\x66")
    assert decode_png(png_rgb16).rgba == b"\x11\x33\x55\xff"

    # Color type 4, 8-bit and 16-bit
    png_ga8 = _build_png(1, 1, 8, 4, b"\x00\x7f\x40")
    assert decode_png(png_ga8).rgba == b"\x7f\x7f\x7f\x40"
    png_ga16 = _build_png(1, 1, 16, 4, b"\x00\x80\x01\x90\x02")
    assert decode_png(png_ga16).rgba == b"\x80\x80\x80\x90"

    # Color type 6, 16-bit
    png_rgba16 = _build_png(1, 1, 16, 6, b"\x00\x10\x01\x20\x02\x30\x03\x40\x04")
    assert decode_png(png_rgba16).rgba == b"\x10\x20\x30\x40"


@pytest.mark.parametrize("bit_depth", [1, 2, 4, 8])
def test_decode_png_indexed_palette_and_trns(bit_depth: int) -> None:
    plte = bytes([255, 0, 0, 0, 255, 0])  # idx 0=red, idx 1=green
    trns = bytes([128])  # idx 0 has alpha=128, idx 1 defaults to 255
    if bit_depth == 1:
        row = b"\x00\x40"  # bits 0, 1 -> 0b01000000
    elif bit_depth == 2:
        row = b"\x00\x10"  # 0b00_01_00_00
    elif bit_depth == 4:
        row = b"\x00\x01"
    else:
        row = b"\x00\x00\x01"
    png = _build_png(
        2, 1, bit_depth, 3, row, extra_chunks=[(b"PLTE", plte), (b"tRNS", trns)]
    )
    img = decode_png(png)
    assert img.rgba == bytes([255, 0, 0, 128, 0, 255, 0, 255])


@pytest.mark.parametrize(("w", "h"), [(1, 1), (3, 5), (8, 8), (11, 9)])
def test_decode_png_adam7_interlaced(w: int, h: int) -> None:
    # Build expected RGBA and encode it into the 7 Adam7 passes.
    expected = bytearray(w * h * 4)
    for y in range(h):
        for x in range(w):
            i = (y * w + x) * 4
            expected[i : i + 4] = bytes(
                ((x * 23 + 11) & 0xFF, (y * 31 + 7) & 0xFF, ((x + y) * 17) & 0xFF, 255)
            )

    adam7 = (
        (0, 0, 8, 8),
        (4, 0, 8, 8),
        (0, 4, 4, 8),
        (2, 0, 4, 4),
        (0, 2, 2, 4),
        (1, 0, 2, 2),
        (0, 1, 1, 2),
    )
    raw = bytearray()
    for x0, y0, dx, dy in adam7:
        pw = (w - x0 + dx - 1) // dx if w > x0 else 0
        ph = (h - y0 + dy - 1) // dy if h > y0 else 0
        if pw == 0 or ph == 0:
            continue
        for py in range(ph):
            raw.append(0)  # filter 0
            y = y0 + py * dy
            for px in range(pw):
                x = x0 + px * dx
                i = (y * w + x) * 4
                raw.extend(expected[i : i + 4])

    png = _build_png(w, h, 8, 6, bytes(raw), interlace=1)
    img = decode_png(png)
    assert (img.width, img.height) == (w, h)
    assert img.rgba == bytes(expected)


def test_decode_png_rejections() -> None:
    valid = encode_png(2, 2, b"\xff" * 16)

    # Bad signature
    with pytest.raises(ImageDecodeError):
        decode_png(b"not a png")
    # Bad CRC
    bad_crc = bytearray(valid)
    bad_crc[12] ^= 0xFF
    with pytest.raises(ImageDecodeError):
        decode_png(bytes(bad_crc))
    # Truncated
    with pytest.raises(ImageDecodeError):
        decode_png(valid[:-5])
    # Missing IHDR / wrong first chunk
    with pytest.raises(ImageDecodeError):
        decode_png(b"\x89PNG\r\n\x1a\n" + _make_chunk(b"IEND", b""))
    # Duplicate IHDR
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    with pytest.raises(ImageDecodeError):
        decode_png(
            b"\x89PNG\r\n\x1a\n"
            + _make_chunk(b"IHDR", ihdr)
            + _make_chunk(b"IHDR", ihdr)
            + _make_chunk(b"IEND", b"")
        )
    # Unknown critical chunk (bit 5 of first byte is 0)
    with pytest.raises(ImageDecodeError):
        decode_png(
            _build_png(
                1, 1, 8, 6, b"\x00\x00\x00\x00\xff", extra_chunks=[(b"CRIT", b"")]
            )
        )
    # Zero dimensions
    with pytest.raises(ImageDecodeError):
        decode_png(_build_png(0, 1, 8, 6, b""))
    # Over max_pixels
    with pytest.raises(ImageDecodeError):
        decode_png(
            b"\x89PNG\r\n\x1a\n"
            + _make_chunk(b"IHDR", struct.pack(">IIBBBBB", 100, 100, 8, 6, 0, 0, 0))
            + _make_chunk(b"IEND", b""),
            max_pixels=5000,
        )
    # Missing IEND
    with pytest.raises(ImageDecodeError):
        decode_png(valid[:-12])
    # Missing IDAT
    with pytest.raises(ImageDecodeError):
        decode_png(
            b"\x89PNG\r\n\x1a\n"
            + _make_chunk(b"IHDR", ihdr)
            + _make_chunk(b"IEND", b"")
        )
    # Non-contiguous IDAT
    with pytest.raises(ImageDecodeError):
        decode_png(
            b"\x89PNG\r\n\x1a\n"
            + _make_chunk(b"IHDR", ihdr)
            + _make_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\xff"))
            + _make_chunk(b"tEXt", b"a\x00b")
            + _make_chunk(b"IDAT", b"")
            + _make_chunk(b"IEND", b"")
        )
    # Misplaced PLTE after IDAT
    with pytest.raises(ImageDecodeError):
        decode_png(
            b"\x89PNG\r\n\x1a\n"
            + _make_chunk(b"IHDR", ihdr)
            + _make_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\xff"))
            + _make_chunk(b"PLTE", b"\x00\x00\x00")
            + _make_chunk(b"IEND", b"")
        )
    # Out-of-range palette index
    with pytest.raises(ImageDecodeError):
        decode_png(
            _build_png(
                1, 1, 8, 3, b"\x00\x05", extra_chunks=[(b"PLTE", b"\x00\x00\x00")]
            )
        )
    # Invalid filter byte
    with pytest.raises(ImageDecodeError):
        decode_png(_build_png(1, 1, 8, 6, b"\x09\x00\x00\x00\xff"))


def test_decode_png_decompression_bomb_fails_fast() -> None:
    # Claim 1x1 (5 uncompressed bytes), but IDAT decompresses to 10 MiB of zeros.
    bomb_payload = zlib.compress(b"\x00" * (10 * 1024 * 1024), level=9)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _make_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + _make_chunk(b"IDAT", bomb_payload)
        + _make_chunk(b"IEND", b"")
    )
    t0 = time.perf_counter()
    with pytest.raises(ImageDecodeError):
        decode_png(png)
    dt = time.perf_counter() - t0
    assert dt < 0.2


@pytest.mark.slow
def test_decode_png_1024x768_photo_like_speed() -> None:
    w, h = 1024, 768
    rgba = bytearray(w * h * 4)
    # Photo-like gradient + deterministic high-frequency variation (exercises Paeth/Sub/Avg).
    for y in range(h):
        base = y * w * 4
        for x in range(w):
            i = base + x * 4
            noise = ((x * 73856093) ^ (y * 19349663)) & 0x1F
            rgba[i] = ((x >> 2) + noise) & 0xFF
            rgba[i + 1] = ((y >> 2) + noise) & 0xFF
            rgba[i + 2] = (((x + y) >> 3) + noise) & 0xFF
            rgba[i + 3] = 255
    png = encode_png(w, h, rgba, compress_level=1)
    t0 = time.perf_counter()
    img = decode_png(png)
    dt = time.perf_counter() - t0
    assert img.width == w
    assert img.height == h
    assert img.rgba == bytes(rgba)
    assert dt < 1.5, f"1024x768 photo-like decode_png took {dt:.3f}s"
