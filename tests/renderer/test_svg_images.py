"""End-to-end tests for SVG files as images and hostile inputs (step 6f, ADR 0032)."""

from __future__ import annotations

import base64
import time
import urllib.parse

import pytest

from fastenough import dom, renderer
from fastenough.renderer import ImageDecodeError, encode_png
from fastenough.renderer.display_list import DrawText, DrawTiledImage
from fastenough.renderer.svg import MAX_USE_ELEMENTS, SvgImage


def _render(
    html: str,
    width: int = 200,
    height: int = 150,
    *,
    loader=None,
    url: str = "https://ex/",
) -> tuple[renderer.Page, bytes]:
    page = renderer.Page(
        dom.parse(
            f"<!DOCTYPE html><body style='margin:0;background:white'>{html}</body>"
        ),
        viewport_width=float(width),
        viewport_height=float(height),
        url=url,
        loader=loader,
    )
    buf = renderer.RasterBackend(width, height)
    page.paint(buf)
    return page, bytes(buf.rgba)


def _px(rgba: bytes, width: int, x: int, y: int) -> tuple[int, int, int, int]:
    i = (y * width + x) * 4
    return (rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3])


def _b64_svg(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode("ascii")


def _pct_svg(svg: str) -> str:
    return "data:image/svg+xml," + urllib.parse.quote(svg)


# -- Regression tests from Chrome 158 comparison ------------------------------


def test_img_svg_sizing_cases_and_data_urls() -> None:
    vb_only = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10">'
        '<rect width="20" height="10" fill="#181"/><circle cx="10" cy="5" r="4" fill="#ff0"/></svg>'
    )
    pct_fixed = _pct_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40">'
        '<rect width="80" height="40" fill="#e11"/></svg>'
    )
    no_size = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<rect width="100%" height="100%" fill="#36c"/></svg>'
    )
    # viewBox-only in 120px wide block -> 120x60; percent data URL -> 80x40
    p1, rgba1 = _render(
        f'<div style="width:120px"><img src="{vb_only}" style="display:block"></div>',
        140,
        80,
    )
    assert p1.image_errors == {}
    assert _px(rgba1, 140, 10, 10) == (0x11, 0x88, 0x11, 255)
    assert _px(rgba1, 140, 60, 30) == (0xFF, 0xFF, 0x00, 255)
    assert _px(rgba1, 140, 60, 65) == (255, 255, 255, 255)

    _, rgba2 = _render(f'<img src="{pct_fixed}" style="display:block">', 100, 60)
    assert _px(rgba2, 100, 40, 20) == (0xEE, 0x11, 0x11, 255)
    assert _px(rgba2, 100, 85, 20) == (255, 255, 255, 255)

    # No width/height/viewBox defaults to 300x150
    _, rgba3 = _render(f'<img src="{no_size}" style="display:block">', 320, 170)
    assert _px(rgba3, 320, 290, 140) == (0x33, 0x66, 0xCC, 255)
    assert _px(rgba3, 320, 305, 140) == (255, 255, 255, 255)


def test_preserve_aspect_ratio_and_object_fit() -> None:
    par_max = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" width="60" height="60" '
        'viewBox="0 0 10 20" preserveAspectRatio="xMaxYMax meet">'
        '<rect width="10" height="20" fill="blue"/></svg>'
    )
    _, rgba = _render(
        f'<img src="{par_max}" style="display:block;width:160px;height:80px;object-fit:contain;background:yellow">',
        160,
        80,
    )
    # 60x60 contained in 160x80 -> 80x80 centered at x=40..120;
    # inside 80x80, xMaxYMax meet places 1:2 viewBox on right half x=80..120.
    assert _px(rgba, 160, 20, 40) == (255, 255, 0, 255)
    assert _px(rgba, 160, 60, 40) == (255, 255, 0, 255)
    assert _px(rgba, 160, 100, 40) == (0, 0, 255, 255)
    assert _px(rgba, 160, 140, 40) == (255, 255, 0, 255)

    # preserveAspectRatio="none" drops intrinsic ratio (Chrome 158)
    par_none = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10" '
        'preserveAspectRatio="none"><rect width="20" height="10" fill="red"/></svg>'
    )
    _, rgba_none = _render(
        f'<img src="{par_none}" style="display:block;width:100px;height:100px;object-fit:contain;background:yellow">',
        100,
        100,
    )
    assert _px(rgba_none, 100, 50, 5) == (255, 0, 0, 255)
    assert _px(rgba_none, 100, 50, 95) == (255, 0, 0, 255)


def test_svg_background_cover_contain_fixed_fractional_and_repeat() -> None:
    tile = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">'
        '<rect width="20" height="20" fill="#eef"/><circle cx="10" cy="10" r="8" fill="#26a"/></svg>'
    )
    vb = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10">'
        '<rect width="20" height="10" fill="#080"/></svg>'
    )
    _, rgba_cov = _render(
        f"<div style=\"width:100px;height:100px;background:yellow url('{vb}') center/cover no-repeat\"></div>",
        100,
        100,
    )
    assert _px(rgba_cov, 100, 5, 5) == (0, 0x88, 0, 255)

    _, rgba_con = _render(
        f"<div style=\"width:100px;height:100px;background:yellow url('{vb}') center/contain no-repeat\"></div>",
        100,
        100,
    )
    assert _px(rgba_con, 100, 50, 10) == (255, 255, 0, 255)
    assert _px(rgba_con, 100, 50, 50) == (0, 0x88, 0, 255)

    # Fractional background-size rasterizes at ceil tile size (34x26) and repeats at
    # fractional offsets without cumulative whole-pixel drift across repeats.
    page, rgba_frac = _render(
        f"<div style=\"width:200px;height:150px;background:url('{tile}') 0 0 / 33.4px 25.6px repeat\"></div>",
        200,
        150,
    )
    (tiled,) = [c for c in page.display_list() if isinstance(c, DrawTiledImage)]
    assert isinstance(tiled.image, SvgImage)
    assert tiled.tile_size == renderer.Size(33.4, 25.6)
    assert (34, 26) in tiled.image._cache
    assert _px(rgba_frac, 200, 16, 13) == (0x22, 0x66, 0xAA, 255)
    assert _px(rgba_frac, 200, 184, 141) == (0x22, 0x66, 0xAA, 255)


def test_list_style_image_content_url_and_responsive_picture() -> None:
    bullet = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
        '<rect width="16" height="16" fill="red"/></svg>'
    )
    svg_200 = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">'
        b'<rect width="40" height="40" fill="green"/></svg>'
    )
    png_100 = encode_png(20, 20, bytes((255, 0, 0, 255)) * 400)

    html = (
        f"<ul style=\"margin:0 0 0 30px;padding:0;list-style-image:url('{bullet}')\">"
        f"<li>item</li></ul>"
        f"<div style=\"width:60px;height:40px;object-fit:contain;background:yellow;content:url('{bullet}')\">x</div>"
        "<picture><source srcset='a.svg' type='image/svg+xml'><img src='b.png'></picture>"
    )

    def loader(url: str) -> bytes | None:
        if url.endswith("a.svg"):
            return svg_200
        if url.endswith("b.png"):
            return png_100
        return None

    page, rgba = _render(html, 150, 150, loader=loader)
    assert page.image_errors == {}
    # list-style-image red square in marker area
    assert _px(rgba, 150, 18, 10) == (255, 0, 0, 255)
    # element content:url with object-fit: contain -> 40x40 centered at x=10..50
    assert _px(rgba, 150, 5, 36) == (255, 255, 0, 255)
    assert _px(rgba, 150, 30, 36) == (255, 0, 0, 255)
    # <picture> picked a.svg over b.png
    assert _px(rgba, 150, 20, 76) == (0, 128, 0, 255)


def test_transformed_svg_rasterizes_at_scaled_size_and_real_icon_regression() -> None:
    # Lucide-style stroke icon with unitless CSS stroke-width
    icon = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        "<style>svg { stroke: #111; stroke-width: 2; stroke-linecap: round; }</style>"
        '<circle cx="12" cy="12" r="9"/></svg>'
    )
    # Drawn at 20x20 scaled 3x -> rasterized directly at 60x60!
    page, rgba = _render(
        f'<img src="{icon}" style="display:block;width:20px;height:20px;'
        f'transform-origin:0 0;transform:scale(3)">',
        80,
        80,
    )
    assert page.image_errors == {}
    # Stroke of radius 9 in 24x24 scaled to 60x60 sits at r=22.5 from (30,30) -> y=7..8
    assert _px(rgba, 80, 30, 8)[0] < 40
    assert _px(rgba, 80, 30, 30) == (255, 255, 255, 255)


def test_isolation_external_image_script_and_page_css() -> None:
    svg_iso = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">'
        b'<style>@import url("evil.css"); rect { fill: red; }</style>'
        b'<rect id="r" class="p" width="40" height="40"/>'
        b'<image href="evil.png" width="40" height="40"/>'
        b'<use href="other.svg#x"/>'
        b'<script>document.getElementById("r").setAttribute("fill","blue");</script>'
        b"</svg>"
    )
    fetched: list[str] = []

    def loader(url: str) -> bytes | None:
        fetched.append(url)
        if url.endswith("iso.svg"):
            return svg_iso
        return b"should never be fetched"

    page, rgba = _render(
        "<style>.p { fill: green !important; } rect { fill: yellow !important; }</style>"
        "<img src='iso.svg' style='display:block'>",
        50,
        50,
        loader=loader,
    )
    assert fetched == ["https://ex/iso.svg"]
    assert page.image_errors == {}
    assert _px(rgba, 50, 20, 20) == (255, 0, 0, 255)


def test_broken_svg_is_error_and_shows_alt_never_silent_blank() -> None:
    broken = b'<svg xmlns="http://www.w3.org/2000/svg"><rect'
    page, _ = _render(
        "<img src='bad.svg' alt='broken icon' style='width:100px;height:30px'>",
        120,
        50,
        loader=lambda _u: broken,
    )
    assert isinstance(page.image_errors.get("https://ex/bad.svg"), ImageDecodeError)
    texts = [c.text for c in page.display_list() if isinstance(c, DrawText)]
    assert texts == ["[broken icon]"]


def test_text_backend_shows_alt_when_images_are_off() -> None:
    svg = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="16">'
        '<rect width="32" height="16" fill="red"/></svg>'
    )
    page = renderer.Page(
        dom.parse(f"<p>a <img src='{svg}' alt='logo'> b</p>"),
        viewport_width=200,
    )
    grid = renderer.TextBackend(columns=60, images="alt").render(page)
    assert grid.images == []
    assert "a [logo] b" in grid.to_string()


# -- Hostile inputs (with ratio bounds) ---------------------------------------


@pytest.mark.slow
def test_hostile_two_megabyte_svg_scales_linearly() -> None:
    def run(target_bytes: int) -> tuple[float, tuple[int, int, int, int]]:
        unit = b'<rect width="20" height="20" fill="red"/>'
        count = target_bytes // len(unit)
        data = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
            + unit * count
            + b"</svg>"
        )
        t0 = time.perf_counter()
        page, rgba = _render(
            "<img src='big.svg' style='display:block'>",
            30,
            30,
            loader=lambda _u: data,
        )
        assert page.image_errors == {}
        return time.perf_counter() - t0, _px(rgba, 30, 10, 10)

    t1, px1 = run(1_000_000)
    t2, px2 = run(2_000_000)
    assert px1 == (255, 0, 0, 255)
    assert px2 == (255, 0, 0, 255)
    assert t2 < t1 * 5.0


def test_hostile_entity_bomb_refused() -> None:
    bomb = (
        b'<!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa">'
        + b"".join(
            f'<!ENTITY {n} "{f"&{p};" * 10}">'.encode()
            for p, n in zip("abcdefgh", "bcdefghi", strict=True)
        )
        + b']><svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
        + b'<rect width="20" height="20" data-x="&i;"/></svg>'
    )
    t0 = time.perf_counter()
    page, _ = _render("<img src='bomb.svg'>", 40, 40, loader=lambda _u: bomb)
    assert time.perf_counter() - t0 < 1.0
    assert isinstance(page.image_errors.get("https://ex/bomb.svg"), ImageDecodeError)


def test_hostile_width_1e9_renders_clipped_viewport() -> None:
    svg = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<rect width="100" height="100" fill="green"/></svg>'
    )
    t0 = time.perf_counter()
    page, rgba = _render(
        f'<img src="{svg}" style="display:block;width:1e9px;height:1e9px">',
        50,
        50,
    )
    assert time.perf_counter() - t0 < 1.0
    assert page.image_errors == {}
    assert _px(rgba, 50, 25, 25) == (0, 128, 0, 255)


def test_hostile_ten_thousand_tile_background_scales_linearly() -> None:
    tile = _b64_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        '<rect width="10" height="10" fill="blue"/></svg>'
    )

    def run(side_tiles: int) -> float:
        px = side_tiles * 2
        html = (
            f'<div style="width:{px}px;height:{px}px;'
            f"background:url('{tile}') 0 0 / 2px 2px repeat\"></div>"
        )
        t0 = time.perf_counter()
        _, rgba = _render(html, 40, 40)
        assert _px(rgba, 40, 10, 10) == (0, 0, 255, 255)
        return time.perf_counter() - t0

    t1 = run(70)  # ~4,900 tiles
    t2 = run(100)  # 10,000 tiles
    assert t2 < max(t1 * 4.0, 0.5)


def test_hostile_use_bomb_and_self_referencing_image_and_use() -> None:
    levels = ["<rect id='b0' width='20' height='20' fill='red'/>"]
    for i in range(1, 11):
        uses = f"<use href='#b{i - 1}'/>" * 10
        levels.append(f"<g id='b{i}'>{uses}</g>")
    use_bomb = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
        + f"<defs>{''.join(levels)}</defs><use href='#b10'/></svg>"
    ).encode()
    self_ref = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
        b'<rect width="20" height="20" fill="green"/>'
        b'<image href="self.svg" width="20" height="20"/>'
        b'<use id="u" href="#u"/><use href="self.svg#u"/>'
        b"</svg>"
    )

    def loader(url: str) -> bytes | None:
        if url.endswith("bomb.svg"):
            return use_bomb
        if url.endswith("self.svg"):
            return self_ref
        return None

    t0 = time.perf_counter()
    page, rgba = _render(
        "<img src='bomb.svg' style='display:block'>"
        "<img src='self.svg' style='display:block'>",
        30,
        50,
        loader=loader,
    )
    assert time.perf_counter() - t0 < 1.5
    assert page.image_errors == {}
    assert _px(rgba, 30, 10, 10) == (255, 0, 0, 255)
    assert _px(rgba, 30, 10, 30) == (0, 128, 0, 255)
    img_bomb = page._image_cache["https://ex/bomb.svg"]
    assert isinstance(img_bomb, SvgImage)
    assert len(img_bomb.scene.children) <= MAX_USE_ELEMENTS


@pytest.mark.slow
def test_hostile_thousand_imgs_parse_once_and_rasterize_once_per_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svg_bytes = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        b'<rect width="10" height="10" fill="red"/></svg>'
    )
    parse_calls = 0
    raster_renders = 0
    orig_parse = renderer.svg._document.parse_svg_document
    orig_render_win = SvgImage._render_window

    def count_parse(*args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse(*args, **kwargs)

    def count_render(self, *args, **kwargs):
        nonlocal raster_renders
        raster_renders += 1
        return orig_render_win(self, *args, **kwargs)

    monkeypatch.setattr(renderer.page, "parse_svg_document", count_parse)
    monkeypatch.setattr(SvgImage, "_render_window", count_render)

    def run(n: int) -> float:
        imgs = "<img src='icon.svg' style='width:10px;height:10px'>" * n
        t0 = time.perf_counter()
        page, rgba = _render(imgs, 200, 100, loader=lambda _u: svg_bytes)
        assert page.image_errors == {}
        assert _px(rgba, 200, 5, 5) == (255, 0, 0, 255)
        return time.perf_counter() - t0

    t1 = run(500)
    assert parse_calls == 1
    assert raster_renders == 1
    t2 = run(1000)
    assert parse_calls == 2  # 1 per Page
    assert raster_renders == 2  # 1 per Page at 10x10
    assert t2 < t1 * 4.5
