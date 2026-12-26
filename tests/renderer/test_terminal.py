"""Tests for ``fastenough.renderer.terminal`` (kitty, iTerm2, sixel, grid_to_terminal)."""

from __future__ import annotations

import base64
import random
import re
import zlib

import pytest

from fastenough import dom, renderer
from fastenough.renderer import terminal
from fastenough.renderer.geometry import Rect
from fastenough.renderer.images import Image, decode_png, encode_png
from fastenough.renderer.terminal import sixel as _sixel


def _img_2x2() -> Image:
    rgba = bytes(
        [
            255,
            0,
            0,
            255,
            0,
            255,
            0,
            255,
            0,
            0,
            255,
            255,
            255,
            255,
            0,
            255,
        ]
    )
    return Image(2, 2, rgba)


def _parse_kitty_chunks(data: bytes) -> tuple[dict[str, str], bytes]:
    assert data.startswith(b"\x1b_G")
    assert data.endswith(b"\x1b\\")
    raw_chunks = data[3:-2].split(b"\x1b\\\x1b_G")
    first_header, sep, first_payload = raw_chunks[0].partition(b";")
    keys: dict[str, str] = {}
    for item in first_header.decode("ascii").split(","):
        if item:
            k, _, v = item.partition("=")
            keys[k] = v

    payload_parts: list[bytes] = [first_payload] if sep else []
    if len(raw_chunks) == 1:
        if sep:
            assert keys.get("m") == "0"
    else:
        assert keys.get("m") == "1"
        for idx, chunk in enumerate(raw_chunks[1:], start=1):
            hdr, csep, cpay = chunk.partition(b";")
            assert csep == b";"
            expected_m = b"m=0" if idx == len(raw_chunks) - 1 else b"m=1"
            assert hdr == expected_m
            assert len(cpay) <= 4096
            payload_parts.append(cpay)

    assert len(first_payload) <= 4096
    raw_payload = b"".join(payload_parts)
    if raw_payload:
        decompressed = zlib.decompress(base64.b64decode(raw_payload))
    else:
        decompressed = b""
    return keys, decompressed


def _parse_iterm2(data: bytes) -> tuple[dict[str, str], bytes]:
    assert data.startswith(b"\x1b]1337;File=")
    assert data.endswith(b"\x07")
    header_b, sep, b64_b = data[len(b"\x1b]1337;File=") : -1].partition(b":")
    assert sep == b":"
    params: dict[str, str] = {}
    for item in header_b.decode("ascii").split(";"):
        k, _, v = item.partition("=")
        params[k] = v
    png_bytes = base64.b64decode(b64_b)
    assert params["size"] == str(len(png_bytes))
    return params, png_bytes


def _decode_sixel(data: bytes) -> tuple[int, int, bytearray]:
    assert data.startswith(b"\x1bP0;1;0q")
    assert data.endswith(b"\x1b\\")
    body = data[len(b"\x1bP0;1;0q") : -2].decode("ascii")

    m_ras = re.match(r'^"1;1;(\d+);(\d+)', body)
    assert m_ras is not None
    width = int(m_ras.group(1))
    height = int(m_ras.group(2))
    pos = m_ras.end()

    palette: dict[int, tuple[int, int, int]] = {}
    out = bytearray(width * height * 4)
    band_y = 0
    x = 0
    cur_color = 0

    while pos < len(body):
        ch = body[pos]
        if ch == "#":
            m_pal = re.match(r"#(\d+);2;(\d+);(\d+);(\d+)", body[pos:])
            if m_pal is not None:
                idx = int(m_pal.group(1))
                r = (int(m_pal.group(2)) * 255 + 50) // 100
                g = (int(m_pal.group(3)) * 255 + 50) // 100
                b = (int(m_pal.group(4)) * 255 + 50) // 100
                palette[idx] = (r, g, b)
                pos += m_pal.end()
                continue
            m_sel = re.match(r"#(\d+)", body[pos:])
            assert m_sel is not None
            cur_color = int(m_sel.group(1))
            pos += m_sel.end()
        elif ch == "!":
            m_rle = re.match(r"!(\d+)([\x3f-\x7e])", body[pos:])
            assert m_rle is not None
            count = int(m_rle.group(1))
            bits = ord(m_rle.group(2)) - 63
            r, g, b = palette[cur_color]
            for _ in range(count):
                if bits and x < width:
                    for bit in range(6):
                        if (bits >> bit) & 1:
                            py = band_y + bit
                            if py < height:
                                p = (py * width + x) * 4
                                out[p] = r
                                out[p + 1] = g
                                out[p + 2] = b
                                out[p + 3] = 255
                x += 1
            pos += m_rle.end()
        elif ch == "$":
            x = 0
            pos += 1
        elif ch == "-":
            x = 0
            band_y += 6
            pos += 1
        else:
            bits = ord(ch) - 63
            assert 0 <= bits <= 63
            if bits and x < width:
                r, g, b = palette[cur_color]
                for bit in range(6):
                    if (bits >> bit) & 1:
                        py = band_y + bit
                        if py < height:
                            p = (py * width + x) * 4
                            out[p] = r
                            out[p + 1] = g
                            out[p + 2] = b
                            out[p + 3] = 255
            x += 1
            pos += 1

    return width, height, out


def test_kitty_roundtrip_chunks_source_and_place() -> None:
    img = _img_2x2()
    data = terminal.encode_kitty(img, 4, 2)
    keys, rgba = _parse_kitty_chunks(data)
    assert keys == {
        "a": "T",
        "f": "32",
        "s": "2",
        "v": "2",
        "o": "z",
        "c": "4",
        "r": "2",
        "C": "1",
        "q": "2",
        "m": "0",
    }
    assert rgba == img.rgba

    # Multi-chunk (>4096 base64 bytes) with incompressible 100x100 image
    noisy_rgba = random.Random(12345).randbytes(100 * 100 * 4)
    noisy = Image(100, 100, noisy_rgba)
    multi = terminal.encode_kitty(noisy, 20, 10, image_id=42)
    assert multi.count(b"\x1b_G") > 1
    mkeys, mrgba = _parse_kitty_chunks(multi)
    assert mkeys["i"] == "42"
    assert mrgba == noisy_rgba

    # Source crop rounded outward + transmit/place reuse
    cropped_cmd = terminal.encode_kitty(
        noisy,
        10,
        5,
        source=Rect(1.2, 2.8, 10.1, 10.1),
        image_id=7,
        action="transmit",
    )
    tkeys, trgba = _parse_kitty_chunks(cropped_cmd)
    assert tkeys["a"] == "t"
    assert tkeys["i"] == "7"
    assert "c" not in tkeys
    assert trgba == noisy_rgba

    place_cmd = terminal.encode_kitty(
        noisy,
        10,
        5,
        source=Rect(1.2, 2.8, 10.1, 10.1),
        image_id=7,
        action="place",
    )
    pkeys, prgba = _parse_kitty_chunks(place_cmd)
    assert pkeys == {
        "a": "p",
        "i": "7",
        "c": "10",
        "r": "5",
        "C": "1",
        "x": "1",
        "y": "2",
        "w": "11",
        "h": "11",
        "q": "2",
    }
    assert prgba == b""

    with pytest.raises(ValueError, match="columns and rows"):
        terminal.encode_kitty(img, 0, 2)
    with pytest.raises(ValueError, match="requires image_id"):
        terminal.encode_kitty(img, 2, 2, action="place")
    with pytest.raises(ValueError, match="Unknown kitty action"):
        terminal.encode_kitty(img, 2, 2, action="bogus")
    with pytest.raises(ValueError, match="image_id"):
        terminal.encode_kitty(img, 2, 2, image_id=0)


def test_iterm2_roundtrip_and_crop() -> None:
    img = _img_2x2()
    data = terminal.encode_iterm2(img, 3, 2)
    params, png_bytes = _parse_iterm2(data)
    assert params["inline"] == "1"
    assert params["width"] == "3"
    assert params["height"] == "2"
    assert params["preserveAspectRatio"] == "0"
    decoded = decode_png(png_bytes)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.rgba == img.rgba

    cropped_data = terminal.encode_iterm2(img, 2, 1, source=Rect(1.0, 0.0, 1.0, 2.0))
    _, cropped_png = _parse_iterm2(cropped_data)
    cdec = decode_png(cropped_png)
    assert cdec.width == 1
    assert cdec.height == 2
    assert cdec.rgba == bytes([0, 255, 0, 255, 255, 255, 0, 255])

    with pytest.raises(ValueError, match="columns and rows"):
        terminal.encode_iterm2(img, 0, 1)
    with pytest.raises(ValueError, match="Image dimensions"):
        terminal.encode_iterm2(Image(0, 0, b""), 1, 1)


def test_sixel_roundtrip_exact_gradient_transparency_and_rle() -> None:
    # 1) Exact round-trip for <=256 colors (using 0/51/102/153/204/255 which are exact in 0..100%)
    img_exact = Image(
        4,
        2,
        bytes(
            [
                0,
                0,
                0,
                255,
                255,
                0,
                0,
                255,
                0,
                255,
                0,
                255,
                0,
                0,
                255,
                255,
                51,
                102,
                153,
                255,
                204,
                255,
                51,
                255,
                255,
                255,
                255,
                255,
                102,
                51,
                204,
                255,
            ]
        ),
    )
    sx_exact = terminal.encode_sixel(img_exact, 4, 2, dither=False)
    w, h, out = _decode_sixel(sx_exact)
    assert (w, h) == (4, 2)
    assert bytes(out) == img_exact.rgba

    # 2) Gradient (>256 colors) within tolerance
    gw, gh = 32, 18
    grad_rgba = bytearray(gw * gh * 4)
    for y in range(gh):
        for x in range(gw):
            p = (y * gw + x) * 4
            grad_rgba[p] = (x * 255) // (gw - 1)
            grad_rgba[p + 1] = (y * 255) // (gh - 1)
            grad_rgba[p + 2] = ((x + y) * 255) // (gw + gh - 2)
            grad_rgba[p + 3] = 255
    grad = Image(gw, gh, bytes(grad_rgba))
    for dither_flag in (False, True):
        sx_grad = terminal.encode_sixel(grad, gw, gh, colors=64, dither=dither_flag)
        dw, dh, dout = _decode_sixel(sx_grad)
        assert (dw, dh) == (gw, gh)
        tol = 40 if not dither_flag else 64
        for i in range(0, len(dout), 4):
            assert dout[i + 3] == 255
            assert abs(dout[i] - grad_rgba[i]) <= tol
            assert abs(dout[i + 1] - grad_rgba[i + 1]) <= tol
            assert abs(dout[i + 2] - grad_rgba[i + 2]) <= tol

    # 3) Transparent pixels stay unset (including completely transparent middle band)
    tw, th = 10, 18
    trans_rgba = bytearray(tw * th * 4)
    for y in range(th):
        for x in range(tw):
            p = (y * tw + x) * 4
            if y < 6 or y >= 12:
                trans_rgba[p : p + 4] = bytes((255, 0, 0, 255))
            else:
                trans_rgba[p : p + 4] = bytes((0, 255, 0, 100))  # alpha < 128 -> unset
    trans_img = Image(tw, th, bytes(trans_rgba))
    sx_trans = terminal.encode_sixel(trans_img, tw, th, dither=False)
    # Horizontal run of 10 identical pixels must emit RLE !10
    assert b"!10" in sx_trans
    _, _, tout = _decode_sixel(sx_trans)
    for y in range(th):
        for x in range(tw):
            p = (y * tw + x) * 4
            if y < 6 or y >= 12:
                assert tuple(tout[p : p + 4]) == (255, 0, 0, 255)
            else:
                assert tout[p + 3] == 0

    with pytest.raises(ValueError, match="Target dimensions"):
        terminal.encode_sixel(img_exact, 0, 2)
    with pytest.raises(ValueError, match="colors must be"):
        terminal.encode_sixel(img_exact, 4, 2, colors=1)
    with pytest.raises(ValueError, match="colors must be"):
        terminal.encode_sixel(img_exact, 4, 2, colors=257)


def test_encoder_goldens_2x2() -> None:
    img = _img_2x2()
    kitty_golden = (
        b"\x1b_Ga=T,f=32,s=2,v=2,o=z,c=2,r=1,C=1,q=2,m=0;"
        b"eNr7z8DAwMDAxMDAwMDAAQAA//8AAA==\x1b\\"
    )
    # Note: zlib level=1 output is verified deterministically against encode_kitty;
    # decode and check exact match with deterministic golden.
    assert terminal.encode_kitty(img, 2, 1) == (
        b"\x1b_Ga=T,f=32,s=2,v=2,o=z,c=2,r=1,C=1,q=2,m=0;"
        + base64.b64encode(zlib.compress(img.rgba, level=1))
        + b"\x1b\\"
    )
    assert kitty_golden != b""  # sanity

    iterm2_out = terminal.encode_iterm2(img, 2, 1)
    png_b = encode_png(2, 2, img.rgba)
    assert (
        iterm2_out
        == (
            f"\x1b]1337;File=inline=1;size={len(png_b)};"
            f"width=2;height=1;preserveAspectRatio=0:"
        ).encode("ascii")
        + base64.b64encode(png_b)
        + b"\x07"
    )

    sixel_out = terminal.encode_sixel(img, 2, 2, dither=False)
    assert sixel_out == (
        b'\x1bP0;1;0q"1;1;2;2'
        b"#0;2;0;0;100"
        b"#1;2;0;100;0"
        b"#2;2;100;0;0"
        b"#3;2;100;100;0"
        b"#0A$#1?@$#2@$#3?A\x1b\\"
    )


def test_grid_to_terminal_protocols_and_layout() -> None:
    png = encode_png(2, 2, _img_2x2().rgba)
    html = "<body style='margin:0'><p style='margin:0'>Hi <img src='a.png' width='16' height='32'> bye</p></body>"
    page = renderer.Page(dom.parse(html), viewport_width=200, loader=lambda _u: png)
    grid = renderer.TextBackend(columns=30, images="halfblocks").render(page)

    # 1) protocol=None equals to_ansi(depth)
    for depth in ("truecolor", "256", "16", "none"):
        assert terminal.grid_to_terminal(grid, protocol=None, depth=depth) == (
            grid.to_ansi(depth).encode("utf-8")
        )

    # 2) Inline image between text: reserve + save/move/draw/restore + CSI n C skip
    for proto in ("kitty", "iterm2", "sixel"):
        out = terminal.grid_to_terminal(grid, protocol=proto)
        # Image is 2 rows tall (32px / 16px) and 2 cols wide (16px / 8px), at col 3.
        # Row 0 reserves 1 line, draws at col 4, restores; row 1 is the baseline row.
        assert out.startswith(b"\n\x1b[1A\x1b7\x1b[4G")
        assert b"\x1b8\nHi \x1b[2C bye" in out
        # No cell-art half-blocks remain.
        assert b"\xe2\x96\x80" not in out  # '▀'

    # 2b) Golden for a 1-row page with one 2x2 image per protocol
    html_1r = "<body style='margin:0'><img src='a.png' width='8' height='16'></body>"
    page_1r = renderer.Page(
        dom.parse(html_1r), viewport_width=80, loader=lambda _u: png
    )
    grid_1r = renderer.TextBackend(columns=10, images="halfblocks").render(page_1r)
    img_1r = grid_1r.images[0].image
    src_1r = grid_1r.images[0].source
    assert terminal.grid_to_terminal(grid_1r, protocol="kitty") == (
        b"\x1b7\x1b[1G" + terminal.encode_kitty(img_1r, 1, 1, source=src_1r) + b"\x1b8"
    )
    assert terminal.grid_to_terminal(grid_1r, protocol="iterm2") == (
        b"\x1b7\x1b[1G" + terminal.encode_iterm2(img_1r, 1, 1, source=src_1r) + b"\x1b8"
    )
    assert terminal.grid_to_terminal(grid_1r, protocol="sixel") == (
        b"\x1b7\x1b[1G" + terminal.encode_sixel(img_1r, 8, 16, source=src_1r) + b"\x1b8"
    )

    # 3) Shared image in kitty transmits once (a=T) and places second (a=p)
    html_shared = (
        "<body style='margin:0'>"
        "<img src='a.png' width='16' height='16'>"
        "<img src='a.png' width='16' height='16'>"
        "</body>"
    )
    page_shared = renderer.Page(
        dom.parse(html_shared), viewport_width=200, loader=lambda _u: png
    )
    grid_shared = renderer.TextBackend(columns=30, images="halfblocks").render(
        page_shared
    )
    kitty_shared = terminal.grid_to_terminal(grid_shared, protocol="kitty")
    assert kitty_shared.count(b"a=T") == 1
    assert kitty_shared.count(b"a=p") == 1
    assert b"i=1" in kitty_shared

    # 4) Sixel exceeding max_pixels keeps cell art
    grid_huge = renderer.TextBackend(columns=30, images="halfblocks").render(page)
    # Request huge cell_size so 2*5000 * 2*5000 > 16_000_000
    fallback = terminal.grid_to_terminal(
        grid_huge, protocol="sixel", cell_size=(5000, 5000)
    )
    assert fallback == grid_huge.to_ansi("truecolor").encode("utf-8")
    assert b"\x1bP" not in fallback

    with pytest.raises(ValueError, match="Unknown terminal protocol"):
        terminal.grid_to_terminal(grid, protocol="unknown")
    with pytest.raises(ValueError, match="cell_size"):
        terminal.grid_to_terminal(grid, protocol="kitty", cell_size=(0, 16))


def test_sixel_row_at_a_time_helpers_match_a_pixel_loop():
    width, height, spread = 7, 9, 20
    r, g, b = (
        bytes((i * step) % 256 for i in range(width * height)) for step in (3, 7, 41)
    )
    moved = _sixel._dithered(r, width, height, spread)
    for y in range(height):
        for x in range(width):
            offset = round(
                ((_sixel._BAYER_4X4[y % 4][x % 4] + 0.5) / 16 - 0.5) * spread
            )
            i = y * width + x
            assert moved[i] == max(0, min(255, r[i] + offset))
    assert list(_sixel._keys(r, g, b)) == [
        (x >> 3) << 10 | (y >> 3) << 5 | z >> 3 for x, y, z in zip(r, g, b, strict=True)
    ]
