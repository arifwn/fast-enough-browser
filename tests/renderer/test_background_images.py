"""Tests for ``background-image`` painting and rasterization (step 2a)."""

from __future__ import annotations

import base64

from fastenough import dom, renderer
from fastenough.renderer.images import encode_png


def _pixel(buf: renderer.RasterBackend, x: int, y: int) -> tuple[int, int, int, int]:
    idx = (y * buf.width + x) * 4
    return (buf.rgba[idx], buf.rgba[idx + 1], buf.rgba[idx + 2], buf.rgba[idx + 3])


def _solid_png(w: int, h: int, rgba: tuple[int, int, int, int]) -> bytes:
    return encode_png(w, h, bytes(rgba) * (w * h))


def _checker_2x2_png() -> bytes:
    # Top-left: red, top-right: green, bottom-left: blue, bottom-right: yellow
    data = bytes(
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
    return encode_png(2, 2, data)


def test_background_image_url_data_and_failed_load() -> None:
    png_red = _solid_png(4, 4, (255, 0, 0, 255))
    b64 = base64.b64encode(_solid_png(4, 4, (0, 255, 0, 255))).decode("ascii")
    html = f"""
    <style>body {{ margin: 0; }}</style>
    <div style="width:16px;height:16px;background-color:#0000ff;background-image:url('https://ex/a.png')"></div>
    <div style="width:16px;height:16px;background-image:url('data:image/png;base64,{b64}')"></div>
    <div style="width:16px;height:16px;background-color:#cccccc;background-image:url('https://ex/missing.png')"></div>
    """
    doc = dom.parse(html)
    page = renderer.Page(
        doc,
        loader=lambda u: png_red if u == "https://ex/a.png" else None,
    )
    buf = renderer.RasterBackend(20, 48)
    page.paint(buf)

    assert _pixel(buf, 8, 8) == (255, 0, 0, 255)
    assert _pixel(buf, 8, 24) == (0, 255, 0, 255)
    assert _pixel(buf, 8, 40) == (204, 204, 204, 255)


def test_background_layers_order_and_list_repetition() -> None:
    top_img = _solid_png(4, 4, (255, 0, 0, 255))
    bot_img = _solid_png(8, 8, (0, 0, 255, 255))
    html = """
    <style>
      body { margin: 0; }
      div {
        width: 32px;
        height: 32px;
        background-color: #00ff00;
        background-image: url('https://ex/top.png'), url('https://ex/bot.png');
        background-repeat: no-repeat;
        background-position: 0px 0px, 16px 16px;
      }
    </style>
    <div></div>
    """
    doc = dom.parse(html)
    assets = {"https://ex/top.png": top_img, "https://ex/bot.png": bot_img}
    page = renderer.Page(doc, loader=assets.get)
    buf = renderer.RasterBackend(32, 32)
    page.paint(buf)

    # Top layer (4x4 red) at (0,0), bottom layer (8x8 blue) at (16,16), bg color green elsewhere.
    assert _pixel(buf, 2, 2) == (255, 0, 0, 255)
    assert _pixel(buf, 18, 18) == (0, 0, 255, 255)
    assert _pixel(buf, 30, 30) == (0, 255, 0, 255)


def test_background_origin_and_clip() -> None:
    img = _solid_png(4, 4, (255, 0, 0, 255))
    html = """
    <style>
      body { margin: 0; }
      div {
        width: 20px;
        height: 20px;
        padding: 10px;
        border: 10px solid rgba(0, 0, 0, 0);
        background-color: #00ff00;
        background-image: url('https://ex/a.png');
        background-repeat: no-repeat;
        background-origin: content-box;
        background-clip: padding-box;
      }
    </style>
    <div></div>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, loader=lambda _u: img)
    buf = renderer.RasterBackend(60, 60)
    page.paint(buf)

    # Border area [0..10) is transparent border over white canvas.
    assert _pixel(buf, 5, 5) == (255, 255, 255, 255)
    # Padding area [10..20) has green background-color (clipped to padding-box).
    assert _pixel(buf, 15, 15) == (0, 255, 0, 255)
    # Content area starts at (20, 20), where 4x4 red image is placed.
    assert _pixel(buf, 22, 22) == (255, 0, 0, 255)
    assert _pixel(buf, 26, 26) == (0, 255, 0, 255)


def test_background_size_modes_and_position_percent() -> None:
    img = _checker_2x2_png()
    html = """
    <style>
      body { margin: 0; }
      .a {
        width: 40px; height: 20px;
        background-image: url('https://ex/c.png');
        background-size: contain;
        background-repeat: no-repeat;
        background-position: 100% 50%;
      }
      .b {
        width: 40px; height: 20px;
        background-image: url('https://ex/c.png');
        background-size: cover;
        background-repeat: no-repeat;
      }
      .c {
        width: 40px; height: 20px;
        background-image: url('https://ex/c.png');
        background-size: 10px auto;
        background-repeat: no-repeat;
      }
    </style>
    <div class="a"></div>
    <div class="b"></div>
    <div class="c"></div>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, loader=lambda _u: img)
    buf = renderer.RasterBackend(40, 60)
    page.paint(buf)

    # .a: contain in 40x20 -> 20x20 tile, positioned at 100% x = x=20..40
    assert _pixel(buf, 5, 10) == (255, 255, 255, 255)
    assert _pixel(buf, 22, 2) == (255, 0, 0, 255)  # top-left quadrant of 2x2
    assert _pixel(buf, 38, 18) == (255, 255, 0, 255)  # bottom-right quadrant

    # .b (y=20..40): cover in 40x20 -> 40x40 tile, clipped to 40x20
    assert _pixel(buf, 5, 25) == (255, 0, 0, 255)
    assert _pixel(buf, 35, 25) == (0, 255, 0, 255)

    # .c (y=40..60): 10px auto -> 10x10 tile
    assert _pixel(buf, 2, 42) == (255, 0, 0, 255)
    assert _pixel(buf, 15, 42) == (255, 255, 255, 255)


def test_background_repeat_space_and_round() -> None:
    img = _solid_png(10, 10, (255, 0, 0, 255))
    html = """
    <style>
      body { margin: 0; }
      .sp2 {
        width: 30px; height: 10px;
        background-color: #0000ff;
        background-image: url('https://ex/s.png');
        background-repeat: space no-repeat;
      }
      .sp1 {
        width: 16px; height: 10px;
        background-color: #0000ff;
        background-image: url('https://ex/s.png');
        background-repeat: space no-repeat;
      }
      .rnd {
        width: 24px; height: 10px;
        background-color: #0000ff;
        background-image: url('https://ex/s.png');
        background-repeat: round no-repeat;
      }
    </style>
    <div class="sp2"></div>
    <div class="sp1"></div>
    <div class="rnd"></div>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, loader=lambda _u: img)
    buf = renderer.RasterBackend(30, 30)
    page.paint(buf)

    # .sp2 (y=0..10): 30px / 10px = 3 tiles, spacing = 0 -> full red
    # Let's check with width 26px? Here 30px fits 3 tiles.
    assert _pixel(buf, 5, 5) == (255, 0, 0, 255)
    assert _pixel(buf, 25, 5) == (255, 0, 0, 255)

    # .sp1 (y=10..20): 16px fits 1 tile, which ``background-position``
    # places (0% here), as in Chrome 158 and CSS Backgrounds 3 -> x=0..10
    assert _pixel(buf, 1, 15) == (255, 0, 0, 255)
    assert _pixel(buf, 8, 15) == (255, 0, 0, 255)
    assert _pixel(buf, 11, 15) == (0, 0, 255, 255)
    assert _pixel(buf, 14, 15) == (0, 0, 255, 255)

    # .rnd (y=20..30): 24px / 10px -> rounds to 2 tiles of 12px each -> covers 0..24
    assert _pixel(buf, 22, 25) == (255, 0, 0, 255)


def test_canvas_background_image_from_body_and_root() -> None:
    img = _solid_png(4, 4, (0, 128, 255, 255))
    html = """
    <style>
      body {
        margin: 20px;
        background-image: url('https://ex/bg.png');
        background-repeat: no-repeat;
      }
    </style>
    <p>hi</p>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, loader=lambda _u: img)
    buf = renderer.RasterBackend(100, 100)
    page.paint(buf)

    # Positioning area is the root element's border-box (starts at 0,0), NOT body's (20,20).
    assert _pixel(buf, 2, 2) == (0, 128, 255, 255)
    assert _pixel(buf, 22, 22) == (255, 255, 255, 255)


def test_inline_background_image_two_lines_slice_offset() -> None:
    # 64x16 image: left half (x=0..32) red, right half (x=32..64) blue.
    row = bytes([255, 0, 0, 255] * 32 + [0, 0, 255, 255] * 32)
    img = encode_png(64, 16, row * 16)
    html = """
    <style>body { margin: 0; }</style>
    <div style="width:32px">
      <span style="color:transparent;background-image:url('https://ex/split.png');background-repeat:no-repeat">abcd efgh</span>
    </div>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, loader=lambda _u: img)
    root = page.layout(width=64.0, measurer=renderer.fonts.metrics.CellMeasurer())
    div = root.children[0].children[0]
    assert len(div.lines) == 2
    ibf1 = div.lines[0].inline_boxes[0]
    ibf2 = div.lines[1].inline_boxes[0]

    dl = page.display_list(width=64.0)
    tiled = [cmd for cmd in dl if isinstance(cmd, renderer.display_list.DrawTiledImage)]
    assert len(tiled) == 2
    assert tiled[0].origin.x == ibf1.rect.x
    assert tiled[1].origin.x == ibf2.rect.x - ibf1.rect.width

    buf = renderer.RasterBackend(64, 40)
    buf.draw(dl)
    # Line 1 fragment shows left half (red); line 2 fragment shows right half (blue).
    assert _pixel(buf, int(ibf1.rect.x + 2), int(ibf1.rect.y + 2)) == (255, 0, 0, 255)
    assert _pixel(buf, int(ibf2.rect.x + 2), int(ibf2.rect.y + 2)) == (0, 0, 255, 255)


def test_inline_background_image_no_repeat_single_fragment() -> None:
    img = _solid_png(8, 8, (0, 200, 0, 255))
    html = """
    <style>body { margin: 0; }</style>
    <a href="https://ex" style="color:transparent;background:url('https://ex/icon.png') no-repeat">link</a>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, loader=lambda _u: img)
    dl = page.display_list(width=100.0)
    tiled = [cmd for cmd in dl if isinstance(cmd, renderer.display_list.DrawTiledImage)]
    assert len(tiled) == 1
    assert not tiled[0].repeat_x
    assert not tiled[0].repeat_y
    buf = renderer.RasterBackend(100, 30)
    buf.draw(dl)
    assert _pixel(buf, 2, 2) == (0, 200, 0, 255)
    assert _pixel(buf, 20, 2) == (255, 255, 255, 255)


def test_tiny_tile_under_half_pixel_still_paints() -> None:
    img = _solid_png(4, 4, (255, 128, 0, 255))
    html = """
    <style>body { margin: 0; }</style>
    <div style="width:20px;height:20px;background-image:url('https://ex/tiny.png');background-size:0.3px 0.3px"></div>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, loader=lambda _u: img)
    buf = renderer.RasterBackend(20, 20)
    page.paint(buf)
    assert _pixel(buf, 10, 10) == (255, 128, 0, 255)


def test_background_image_set_picks_an_option_and_scales_2x() -> None:
    # At one pixel per CSS pixel the 2x image is the only candidate with a
    # type the renderer decodes, so its 8px tile is drawn 4px wide.
    png = _solid_png(8, 8, (255, 0, 0, 255))
    html = (
        "<style>body { margin: 0; } div { width: 16px; height: 16px;"
        ' background-repeat: no-repeat; background-image: image-set("x.avif"'
        ' type("image/avif"), "a.png" 2x type("image/png")) }</style><div></div>'
    )
    loaded = []

    def loader(url: str) -> bytes | None:
        loaded.append(url)
        return png

    page = renderer.Page(dom.parse(html), loader=loader)
    buf = renderer.RasterBackend(16, 16)
    page.paint(buf)

    assert loaded == ["a.png"]
    assert _pixel(buf, 2, 2) == (255, 0, 0, 255)
    assert _pixel(buf, 6, 2) != (255, 0, 0, 255)


def test_fractional_tile_sizes_do_not_drift_across_repeats() -> None:
    # 10x10 PNG: left 5px black, right 5px white. At 33.3px over 10 repeats,
    # tile 9 spans [299.7, 333.0), so its midpoint is at x=316.35 (white > 316.35).
    row = bytes([0, 0, 0, 255] * 5 + [255, 255, 255, 255] * 5)
    png = encode_png(10, 10, row * 10)
    html = """
    <style>body { margin: 0; }</style>
    <div style="width:360px;height:10px;background:url('https://ex/half.png') 0 0 / 33.3px 10px repeat-x;"></div>
    <div style="width:360px;height:10px;background:linear-gradient(to right,#000 50%,#fff 50%) 0 0 / 33.3px 10px repeat-x;"></div>
    <div style="width:100px;height:10px;background:linear-gradient(to right,#000 50%,#fff 50%) 0 0 / 40px 10px round no-repeat;"></div>
    """
    page = renderer.Page(dom.parse(html), viewport_width=360, loader=lambda _u: png)
    buf = renderer.RasterBackend(360, 30)
    page.paint(buf)

    # Tile 9 of 33.3px starts at 299.7 and switches at 316.35 (snapped 33px would be 297..313.5).
    assert _pixel(buf, 314, 5) == (0, 0, 0, 255)
    assert _pixel(buf, 318, 5) == (255, 255, 255, 255)
    assert _pixel(buf, 314, 15) == (0, 0, 0, 255)
    assert _pixel(buf, 318, 15) == (255, 255, 255, 255)

    # round 40px in 100px -> 3 tiles of 33.333px (tile 2 ends at 100, mid at 83.333).
    assert _pixel(buf, 82, 25) == (0, 0, 0, 255)
    assert _pixel(buf, 85, 25) == (255, 255, 255, 255)
