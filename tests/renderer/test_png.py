"""Tests for ``encode_png`` and ``write_png`` with a self-contained PNG reader."""

from __future__ import annotations

import io
import struct
import time
import zlib
from pathlib import Path

import pytest

from fastenough import dom, renderer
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
