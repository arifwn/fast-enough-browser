"""Pixel-level and determinism tests for ``RasterBackend``."""

from __future__ import annotations

import hashlib

from fastenough import dom, renderer
from fastenough.renderer.backends.raster import RasterBackend
from fastenough.renderer.display_list import (
    DisplayList,
    DrawText,
    FillRect,
    FontSpec,
    PopClip,
    PushClip,
)
from fastenough.renderer.fonts.bitmap import load_spleen_font
from fastenough.renderer.geometry import Point, Rect


def _px(buf: RasterBackend, x: int, y: int) -> tuple[int, int, int, int]:
    idx = (y * buf.width + x) * 4
    return (buf.rgba[idx], buf.rgba[idx + 1], buf.rgba[idx + 2], buf.rgba[idx + 3])


def test_fill_rect_corners_and_outside_pixels() -> None:
    buf = RasterBackend(20, 20, background=(255, 255, 255, 255))
    dl = DisplayList([FillRect(Rect(3, 4, 5, 6), (10, 20, 30, 255))])
    buf.draw(dl)

    # Corners inside: (3, 4), (7, 4), (3, 9), (7, 9).
    for x, y in ((3, 4), (7, 4), (3, 9), (7, 9)):
        assert _px(buf, x, y) == (10, 20, 30, 255)
    # Just outside: (2, 4), (8, 4), (3, 3), (3, 10).
    for x, y in ((2, 4), (8, 4), (3, 3), (3, 10)):
        assert _px(buf, x, y) == (255, 255, 255, 255)


def test_translucent_blending_exact_bytes() -> None:
    # 1) Over opaque white (255, 255, 255, 255) with (100, 0, 200, 128).
    # sa=128, inv_sa=127:
    # r = (100*128 + 255*127 + 127) // 255 = (12800 + 32385 + 127) // 255 = 45312 // 255 = 177
    # g = (0*128 + 255*127 + 127) // 255 = 32512 // 255 = 127
    # b = (200*128 + 255*127 + 127) // 255 = 58112 // 255 = 227
    buf = RasterBackend(4, 4, background=(255, 255, 255, 255))
    buf.draw(DisplayList([FillRect(Rect(0, 0, 4, 4), (100, 0, 200, 128))]))
    assert _px(buf, 0, 0) == (177, 127, 227, 255)

    # 2) Over transparent (0, 0, 0, 0): straight alpha copies source directly.
    buf2 = RasterBackend(4, 4, background=(0, 0, 0, 0))
    buf2.draw(DisplayList([FillRect(Rect(0, 0, 4, 4), (100, 50, 200, 128))]))
    assert _px(buf2, 0, 0) == (100, 50, 200, 128)


def test_clipping_and_scroll_offset() -> None:
    buf = RasterBackend(16, 16, background=(0, 0, 0, 255))
    dl = DisplayList(
        [
            PushClip(Rect(4, 4, 6, 6)),
            FillRect(Rect(0, 0, 20, 20), (255, 0, 0, 255)),
            PopClip(),
        ]
    )
    buf.draw(dl, offset=(2, 2))
    # Shifted by (-2, -2): clip is [2, 8) x [2, 8).
    assert _px(buf, 2, 2) == (255, 0, 0, 255)
    assert _px(buf, 7, 7) == (255, 0, 0, 255)
    assert _px(buf, 1, 2) == (0, 0, 0, 255)
    assert _px(buf, 8, 7) == (0, 0, 0, 255)


def test_glyph_pixels_set_and_unset_at_16px() -> None:
    font = load_spleen_font(16)
    g = font.glyph(ord("H"))
    buf = RasterBackend(16, 20, background=(255, 255, 255, 255))
    spec = FontSpec(size=16.0, weight=400, style="normal", key="spleen-8x16@1")
    buf.draw(DisplayList([DrawText(Point(0, 12), "H", spec, (0, 0, 0, 255))]))

    # Compare every pixel in the glyph bounding box against the BDF bitmap.
    gy_top = 12 - (g.y_offset + g.height)
    gx_left = g.x_offset
    set_count = 0
    unset_count = 0
    for r, row_bits in enumerate(g.rows):
        for c in range(g.width):
            bit = (row_bits >> (g.width - 1 - c)) & 1
            px = _px(buf, gx_left + c, gy_top + r)
            if bit:
                assert px == (0, 0, 0, 255)
                set_count += 1
            else:
                assert px == (255, 255, 255, 255)
                unset_count += 1
    assert set_count > 0
    assert unset_count > 0


def test_bold_and_italic_glyph_rendering() -> None:
    buf_normal = RasterBackend(20, 20, background=(255, 255, 255, 255))
    buf_bold = RasterBackend(20, 20, background=(255, 255, 255, 255))
    buf_italic = RasterBackend(20, 20, background=(255, 255, 255, 255))
    buf_normal.draw(
        DisplayList(
            [
                DrawText(
                    Point(2, 14),
                    "I",
                    FontSpec(16.0, 400, "normal", "spleen-8x16@1"),
                    (0, 0, 0, 255),
                )
            ]
        )
    )
    buf_bold.draw(
        DisplayList(
            [
                DrawText(
                    Point(2, 14),
                    "I",
                    FontSpec(16.0, 700, "normal", "spleen-8x16@1"),
                    (0, 0, 0, 255),
                )
            ]
        )
    )
    buf_italic.draw(
        DisplayList(
            [
                DrawText(
                    Point(2, 14),
                    "I",
                    FontSpec(16.0, 400, "italic", "spleen-8x16@1"),
                    (0, 0, 0, 255),
                )
            ]
        )
    )
    assert buf_bold.rgba != buf_normal.rgba
    assert buf_italic.rgba != buf_normal.rgba
    # Bold has strictly more black pixels than normal.
    black_normal = sum(
        1 for i in range(0, len(buf_normal.rgba), 4) if buf_normal.rgba[i] == 0
    )
    black_bold = sum(
        1 for i in range(0, len(buf_bold.rgba), 4) if buf_bold.rgba[i] == 0
    )
    assert black_bold > black_normal


def test_page_paint_determinism_sha256() -> None:
    html1 = (
        "<body style='margin:0;background:#f8f9fa'>"
        "<div style='margin:8px;padding:6px;border:2px solid #224466;background:#ffffff'>"
        "<h1 style='margin:0;font-size:32px'>Title</h1>"
        "<p style='margin:4px 0;text-decoration:underline'>Hello world</p>"
        "</div></body>"
    )
    html2 = (
        "<body style='margin:0'>"
        "<div style='width:80px;height:40px;background:rgba(200,50,50,0.5)'></div>"
        "<ul><li>One</li><li>Two</li></ul>"
        "</body>"
    )

    hashes = []
    for html in (html1, html2):
        page = renderer.Page(dom.parse(html), viewport_width=200)
        buf_a = RasterBackend(200, 120)
        buf_b = RasterBackend(200, 120)
        page.paint(buf_a)
        page.paint(buf_b)
        assert buf_a.rgba == buf_b.rgba
        hashes.append(hashlib.sha256(buf_a.rgba).hexdigest())

    assert hashes == [
        "28cf59cafa471cbb47716dffc6042da42900aaf3291b29d0f602b45c321ca5c5",
        "d2a37fce454ff03620d275088676875e468224b02eb40d6c513c75102a132a33",
    ]


def test_border_top_bottom_cover_corners() -> None:
    html = (
        "<body style='margin:0'>"
        "<div style='width:6px;height:6px;"
        "border-top:2px solid #ff0000;border-bottom:2px solid #00ff00;"
        "border-left:2px solid #0000ff;border-right:2px solid #ffff00'>"
        "</div></body>"
    )
    buf = RasterBackend(12, 12, background=(255, 255, 255, 255))
    renderer.Page(dom.parse(html), viewport_width=12).paint(buf)
    # Top-left and top-right corners belong to top border (red).
    assert _px(buf, 0, 0) == (255, 0, 0, 255)
    assert _px(buf, 9, 0) == (255, 0, 0, 255)
    # Bottom-left and bottom-right corners belong to bottom border (green).
    assert _px(buf, 0, 9) == (0, 255, 0, 255)
    assert _px(buf, 9, 9) == (0, 255, 0, 255)
    # Middle left/right are blue/yellow; center is white.
    assert _px(buf, 0, 4) == (0, 0, 255, 255)
    assert _px(buf, 9, 4) == (255, 255, 0, 255)
    assert _px(buf, 4, 4) == (255, 255, 255, 255)


def test_canvas_background_fills_the_whole_buffer() -> None:
    # The canvas is infinite: a body background covers the buffer below the
    # content and at any scroll offset, not a rectangle the size of the page.
    html = "<body style='margin:0;background:#112233'><p style='margin:0'>hi</p></body>"
    page = renderer.Page(dom.parse(html), viewport_width=40)
    for offset in ((0, 0), (0, 500), (-30, -30)):
        buf = RasterBackend(40, 300)
        buf.draw(page.display_list(), offset=offset)
        for x, y in ((0, 0), (39, 299), (20, 150)):
            i = (y * 40 + x) * 4
            assert tuple(buf.rgba[i : i + 4]) == (0x11, 0x22, 0x33, 255), (offset, x, y)


def test_synthetic_bold_widens_strokes_with_the_font_size() -> None:
    from fastenough.renderer.fonts.bitmap import font_key

    def ink(weight: int, height: int) -> int:
        buf = RasterBackend(80, 80, background=(255, 255, 255, 255))
        spec = FontSpec(float(height), weight, "normal", font_key(height, 1))
        buf.draw(DisplayList([DrawText(Point(4, height), "l", spec, (0, 0, 0, 255))]))
        return sum(1 for i in range(0, len(buf.rgba), 4) if buf.rgba[i] == 0)

    # One extra column of ink per glyph row at 16px, four at 64px.
    assert ink(700, 16) > ink(400, 16)
    assert ink(700, 64) - ink(400, 64) >= 3 * (ink(700, 16) - ink(400, 16))
