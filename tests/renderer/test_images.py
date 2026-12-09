"""Tests for ``<img>`` replaced boxes, ``Page(loader=...)``, ``data:`` URLs, and ``DrawImage``."""

from __future__ import annotations

import base64
from urllib.parse import quote

import pytest

from fastenough import dom, renderer
from fastenough.renderer.display_list import DrawImage, PopClip, PushClip
from fastenough.renderer.geometry import Rect
from fastenough.renderer.images import Image, encode_png, scale_image


def _solid_png(w: int, h: int, r: int, g: int, b: int, a: int = 255) -> bytes:
    return encode_png(w, h, bytes((r, g, b, a)) * (w * h))


def _pixel(buf: renderer.RasterBackend, x: int, y: int) -> tuple[int, int, int, int]:
    i = (y * buf.width + x) * 4
    return (buf.rgba[i], buf.rgba[i + 1], buf.rgba[i + 2], buf.rgba[i + 3])


def test_img_intrinsic_size_and_attributes() -> None:
    png = _solid_png(40, 20, 200, 100, 50)
    calls: list[str] = []

    def loader(url: str) -> bytes | None:
        calls.append(url)
        return png

    html = (
        "<body style='margin:0'>"
        "<img id='a' src='pic.png'>"
        "<img id='b' src='pic.png' width='80'>"
        "<img id='c' src='pic.png' height='10'>"
        "<img id='d' src='pic.png' width='50' height='50'>"
        "</body>"
    )
    page = renderer.Page(
        dom.parse(html), viewport_width=400, url="https://example.com/", loader=loader
    )
    root = page.layout()
    # Loader called once per URL even across 4 <img> tags and re-layouts.
    assert calls == ["https://example.com/pic.png"]
    page.layout(width=300)
    assert calls == ["https://example.com/pic.png"]

    line = root.children[0].lines[0]
    boxes = [f.box for f in line.fragments]
    assert [b.content_box.width for b in boxes] == [40.0, 80.0, 20.0, 50.0]
    assert [b.content_box.height for b in boxes] == [20.0, 40.0, 10.0, 50.0]


def test_img_max_width_100_percent_and_box_sizing() -> None:
    png = _solid_png(200, 100, 10, 20, 30)
    page = renderer.Page(
        dom.parse(
            "<body style='margin:0'>"
            "<div style='width:100px'>"
            "<img src='x.png' style='max-width:100%'> "
            "<img src='x.png' style='width:60px;padding:5px;border:5px solid #000;box-sizing:border-box'>"
            "</div></body>"
        ),
        viewport_width=200,
        loader=lambda _u: png,
    )
    root = page.layout()
    div = root.children[0].children[0]
    img1 = div.lines[0].fragments[0].box
    img2 = div.lines[1].fragments[0].box
    assert img1.content_box.width == 100.0
    assert img1.content_box.height == 50.0
    # border-box 60px minus 2*(5+5) = 40px content width; height auto -> 20px.
    assert img2.border_box.width == 60.0
    assert img2.content_box.width == 40.0
    assert img2.content_box.height == 20.0


def test_img_inline_baseline_and_display_block() -> None:
    png = _solid_png(16, 32, 0, 128, 255)
    html = (
        "<body style='margin:0'>"
        "<p style='margin:0'>hi<img src='a.png' style='margin-bottom:4px'></p>"
        "<img src='a.png' style='display:block;margin:0 auto'>"
        "</body>"
    )
    page = renderer.Page(dom.parse(html), viewport_width=200, loader=lambda _u: png)
    root = page.layout()
    p = root.children[0].children[0]
    # Inline replaced baseline = bottom margin edge: 32 + 4 = 36.
    assert p.lines[0].baseline == 36.0
    img_inline = p.lines[0].fragments[1].box
    assert img_inline.border_box.bottom + img_inline.margin.bottom == 36.0
    # Block img centered in 200px viewport: (200 - 16) / 2 = 92.
    img_block = root.children[0].children[1]
    assert img_block.border_box.x == 92.0
    assert img_block.border_box.y == 40.0  # 36 (line) + 4 (descent of p) = 40


def test_img_failed_load_and_failed_decode_fall_back_to_alt() -> None:
    def loader(url: str) -> bytes | None:
        if url.endswith("bad.png"):
            return b"not a png"
        if url.endswith("raise.png"):
            raise RuntimeError("boom")
        return None

    html = (
        "<body style='margin:0'>"
        "<img src='missing.png' alt='logo'>"
        "<img src='bad.png' alt='broken'>"
        "<img src='raise.png' alt=''>"
        "</body>"
    )
    page = renderer.Page(dom.parse(html), viewport_width=200, loader=loader)
    grid = renderer.TextBackend(columns=40).render(page)
    assert grid.to_string() == "[logo][broken]"
    assert not any(isinstance(c, DrawImage) for c in page.display_list())


def test_data_urls_and_link_stylesheet_through_loader() -> None:
    png = _solid_png(10, 10, 255, 0, 0)
    b64 = base64.b64encode(png).decode("ascii")
    pct = quote(png)
    calls: list[str] = []

    def loader(url: str) -> tuple[bytes, str] | bytes | None:
        calls.append(url)
        if url.endswith("s.css"):
            return (b"body { background: #123456; }", "utf-8")
        return None

    html = (
        "<head><link rel='stylesheet' href='s.css'></head>"
        "<body style='margin:0'>"
        f"<img src='data:image/png;base64,{b64}'>"
        f"<img src='data:image/png,{pct}'>"
        "</body>"
    )
    page = renderer.Page(
        dom.parse(html), viewport_width=200, url="https://example.com/", loader=loader
    )
    dl = page.display_list()
    # Loader called only for stylesheet, never for data: URLs.
    assert calls == ["https://example.com/s.css"]
    imgs = [c for c in dl if isinstance(c, DrawImage)]
    assert len(imgs) == 2
    assert dl.dump().splitlines()[0] == "FillCanvas rgba(18, 52, 86, 255)"
    assert "DrawImage (0, 2, 10, 10) 10x10" in dl.dump()


def test_object_fit_and_object_position() -> None:
    png = _solid_png(20, 10, 0, 255, 0)
    html = (
        "<body style='margin:0'>"
        "<img src='a.png' style='width:40px;height:40px;object-fit:contain'>"
        "<img src='a.png' style='width:40px;height:40px;object-fit:cover;object-position:0% 0%'>"
        "</body>"
    )
    dl = renderer.Page(
        dom.parse(html), viewport_width=200, loader=lambda _u: png
    ).display_list()
    imgs = [c for c in dl if isinstance(c, DrawImage)]
    assert len(imgs) == 2
    # contain: 20x10 in 40x40 -> 40x20 centered at y=10
    assert (
        imgs[0].rect.x,
        imgs[0].rect.y,
        imgs[0].rect.width,
        imgs[0].rect.height,
    ) == (
        0.0,
        10.0,
        40.0,
        20.0,
    )
    # cover: 20x10 in 40x40 -> 80x40 at object-position 0% 0%, clipped to content box
    assert (
        imgs[1].rect.x,
        imgs[1].rect.y,
        imgs[1].rect.width,
        imgs[1].rect.height,
    ) == (
        40.0,
        0.0,
        80.0,
        40.0,
    )
    assert any(isinstance(c, PushClip) for c in dl)
    assert any(isinstance(c, PopClip) for c in dl)


def test_raster_draw_image_scaling_and_compositing_and_determinism() -> None:
    # 1) 2x2 enlarged to 4x4 (bilinear)
    rgba2 = bytes(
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
        ]
    )
    png2 = encode_png(2, 2, rgba2)
    page_enlarge = renderer.Page(
        dom.parse(
            "<body style='margin:0'><img src='a.png' width='4' height='4' style='display:block'></body>"
        ),
        viewport_width=4,
        loader=lambda _u: png2,
    )
    buf1 = renderer.RasterBackend(4, 4)
    buf2 = renderer.RasterBackend(4, 4)
    page_enlarge.paint(buf1)
    page_enlarge.paint(buf2)
    assert buf1.rgba == buf2.rgba
    # Corners keep exact source colors; center blends all 4.
    assert _pixel(buf1, 0, 0) == (0, 0, 0, 255)
    assert _pixel(buf1, 3, 0) == (255, 0, 0, 255)
    assert _pixel(buf1, 0, 3) == (0, 255, 0, 255)
    assert _pixel(buf1, 3, 3) == (0, 0, 255, 255)
    assert _pixel(buf1, 1, 1)[0] > 0

    # 2) 4x4 checkerboard shrunk to 2x2 (box filter: average of black & white = 128)
    rgba4 = bytearray()
    for y in range(4):
        for x in range(4):
            v = 255 if (x + y) % 2 == 0 else 0
            rgba4.extend((v, v, v, 255))
    png4 = encode_png(4, 4, bytes(rgba4))
    page_shrink = renderer.Page(
        dom.parse(
            "<body style='margin:0'><img src='b.png' width='2' height='2' style='display:block'></body>"
        ),
        viewport_width=2,
        loader=lambda _u: png4,
    )
    buf_s = renderer.RasterBackend(2, 2)
    page_shrink.paint(buf_s)
    for y in range(2):
        for x in range(2):
            assert _pixel(buf_s, x, y) == (128, 128, 128, 255)

    # 3) Translucent compositing over white background: (0, 0, 255, 128) -> ~(127, 127, 255, 255)
    png_trans = _solid_png(2, 2, 0, 0, 255, 128)
    page_trans = renderer.Page(
        dom.parse(
            "<body style='margin:0'><img src='t.png' style='display:block'></body>"
        ),
        viewport_width=2,
        loader=lambda _u: png_trans,
    )
    buf_t = renderer.RasterBackend(2, 2, background=(255, 255, 255, 255))
    page_trans.paint(buf_t)
    r, g, b, a = _pixel(buf_t, 0, 0)
    assert a == 255
    assert 125 <= r <= 129
    assert 125 <= g <= 129
    assert b == 255


def test_scale_image_identity_enlarge_shrink_and_crop() -> None:
    # 1) Identity
    rgba2 = bytes(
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
        ]
    )
    img2 = Image(2, 2, rgba2)
    ident = scale_image(img2, 2, 2)
    assert ident.width == 2
    assert ident.height == 2
    assert ident.rgba == rgba2

    # 2) 2x up (bilinear)
    up = scale_image(img2, 4, 4)
    assert up.width == 4
    assert up.height == 4
    assert up.rgba[:4] == b"\x00\x00\x00\xff"
    assert up.rgba[3 * 4 : 4 * 4] == b"\xff\x00\x00\xff"
    assert up.rgba[(3 * 4 + 0) * 4 : (3 * 4 + 1) * 4] == b"\x00\xff\x00\xff"
    assert up.rgba[(3 * 4 + 3) * 4 : (3 * 4 + 4) * 4] == b"\x00\x00\xff\xff"

    # 3) 1/2 down (box filter)
    rgba4 = bytearray()
    for y in range(4):
        for x in range(4):
            v = 255 if (x + y) % 2 == 0 else 0
            rgba4.extend((v, v, v, 255))
    img4 = Image(4, 4, bytes(rgba4))
    down = scale_image(img4, 2, 2)
    assert down.width == 2
    assert down.height == 2
    assert down.rgba == bytes((128, 128, 128, 255)) * 4

    # 4) Exact crop and fractional source rect
    cropped = scale_image(img2, 1, 1, source=Rect(1.0, 0.0, 1.0, 1.0))
    assert cropped.rgba == b"\xff\x00\x00\xff"
    frac = scale_image(img2, 2, 2, source=Rect(0.6, 0.6, 1.0, 1.0))
    assert frac.rgba == bytes((0, 0, 255, 255)) * 4

    # 5) Zero target size and invalid arguments
    assert scale_image(img2, 0, 2).rgba == b""
    with pytest.raises(ValueError, match="target dimensions"):
        scale_image(img2, -1, 2)
    with pytest.raises(ValueError, match="positive width and height"):
        scale_image(img2, 2, 2, source=Rect(0.0, 0.0, 0.0, 1.0))
    with pytest.raises(ValueError, match="outside image bounds"):
        scale_image(img2, 2, 2, source=Rect(5.0, 0.0, 1.0, 1.0))


def test_raster_backend_to_image() -> None:
    buf = renderer.RasterBackend(3, 2, background=(10, 20, 30, 255))
    img = buf.to_image()
    assert isinstance(img, Image)
    assert img.width == 3
    assert img.height == 2
    assert img.rgba == bytes((10, 20, 30, 255)) * 6
    # Snapshot is independent of later mutations to buf.rgba.
    buf.rgba[0] = 99
    assert img.rgba[0] == 10
