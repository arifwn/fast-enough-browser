"""Tests for SVG ``<text>`` and ``<tspan>`` layout and fills (step 6i-2)."""

from __future__ import annotations

import base64
import math

import pytest

from fastenough import dom, renderer
from fastenough.renderer.display_list import (
    DrawPath,
    PopPathClip,
    PushGroup,
    PushPathClip,
)
from fastenough.renderer.fonts.source import SystemFontSource


def _render_rgba(
    html: str,
    w: int,
    h: int,
    *,
    fonts: SystemFontSource | None = None,
) -> bytes:
    page = renderer.Page(
        dom.parse(html), viewport_width=w, viewport_height=h, fonts=fonts
    )
    buf = renderer.RasterBackend(w, h)
    page.paint(buf)
    return bytes(buf.rgba)


def _pixel(rgba: bytes, w: int, x: int, y: int) -> tuple[int, int, int, int]:
    idx = (y * w + x) * 4
    return (rgba[idx], rgba[idx + 1], rgba[idx + 2], rgba[idx + 3])


def _ink_bbox(
    rgba: bytes, w: int, h: int, bg: tuple[int, int, int, int] = (255, 255, 255, 255)
) -> tuple[int, int, int, int] | None:
    x0, y0, x1, y1 = w, h, -1, -1
    for y in range(h):
        row_off = y * w * 4
        for x in range(w):
            i = row_off + x * 4
            if (rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3]) != bg:
                x0 = min(x0, x)
                y0 = min(y0, y)
                x1 = max(x1, x + 1)
                y1 = max(y1, y + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


@pytest.fixture(scope="module")
def sys_fonts() -> SystemFontSource:
    return SystemFontSource()


def test_svg_text_basic_bitmap_and_system_fonts(sys_fonts: SystemFontSource) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="200" height="80" viewBox="0 0 200 80">
      <text x="10" y="50" font-family="Liberation Sans, sans-serif" font-size="36" fill="#d00">Hi</text>
    </svg></body>"""
    # Default bitmap font mode
    page_bmp = renderer.Page(dom.parse(html), viewport_width=200, viewport_height=80)
    dl_bmp = page_bmp.display_list()
    assert any(isinstance(c, DrawPath) for c in dl_bmp)
    rgba_bmp = _render_rgba(html, 200, 80)
    bb_bmp = _ink_bbox(rgba_bmp, 200, 80)
    assert bb_bmp is not None
    assert bb_bmp[0] >= 10
    assert bb_bmp[1] < 50
    assert bb_bmp[3] <= 55

    # System font mode
    rgba_sys = _render_rgba(html, 200, 80, fonts=sys_fonts)
    bb_sys = _ink_bbox(rgba_sys, 200, 80)
    assert bb_sys is not None
    assert bb_sys[0] >= 10
    assert bb_sys[1] < 35
    assert bb_sys[3] <= 52


def test_svg_text_whitespace_and_xml_space(sys_fonts: SystemFontSource) -> None:
    def text_width(inner: str, attrs: str = "") -> int:
        html = (
            '<!DOCTYPE html><body style="margin:0;background:#fff">'
            '<svg width="500" height="60" viewBox="0 0 500 60">'
            f'<text x="10" y="40" font-family="Liberation Sans" font-size="30" {attrs}>{inner}</text>'
            "</svg></body>"
        )
        bb = _ink_bbox(_render_rgba(html, 500, 60, fonts=sys_fonts), 500, 60)
        assert bb is not None
        return bb[2] - bb[0]

    w_ref = text_width("A B C")
    # Default collapses spaces, tabs, newlines and strips leading/trailing space.
    assert text_width("  A\n\t  B   <tspan>  C  </tspan>  ") == w_ref
    # CSS white-space: pre-line behaves like normal in SVG <text>.
    assert text_width("  A\n\t  B   C  ", 'style="white-space: pre-line"') == w_ref
    # xml:space="preserve" preserves spaces and converts \n/\t to spaces.
    w_pre = text_width("  A\n\tB  ", 'xml:space="preserve"')
    assert w_pre > text_width("A B")
    # CSS white-space overrides xml:space.
    assert text_width(
        "  A   B  ", 'xml:space="preserve" style="white-space: normal"'
    ) == text_width("A B")
    # Nested <tspan xml:space="preserve"> preserves its internal spaces.
    w_mix = text_width('  A <tspan xml:space="preserve">   </tspan> B  ')
    assert w_mix > text_width("A B")


def test_svg_text_positioning_lists_and_inheritance(
    sys_fonts: SystemFontSource,
) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="320" height="140" viewBox="0 0 320 140">
      <g font-family="Liberation Sans" font-size="24">
        <text x="10, 60 120 180" y="40 60 80 100">I<tspan x="240">I</tspan>II</text>
        <text x="10" y="120" dx="0 40 20">III</text>
      </g>
    </svg></body>"""
    rgba = _render_rgba(html, 320, 140, fonts=sys_fonts)
    # Char 0 at x=10,y=40; char 1 overridden to x=240,y=60; char 2 at x=120,y=80; char 3 at x=180,y=100.
    assert _ink_bbox(rgba, 320, 140) is not None
    # Verify pixels near each expected char location:
    assert any(_pixel(rgba, 320, x, 30) != (255, 255, 255, 255) for x in range(10, 20))
    assert any(
        _pixel(rgba, 320, x, 50) != (255, 255, 255, 255) for x in range(240, 250)
    )
    assert any(
        _pixel(rgba, 320, x, 70) != (255, 255, 255, 255) for x in range(120, 130)
    )
    assert any(
        _pixel(rgba, 320, x, 90) != (255, 255, 255, 255) for x in range(180, 190)
    )


def test_svg_text_rotate_and_transform(sys_fonts: SystemFontSource) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="240" height="120" viewBox="0 0 240 120">
      <text x="30" y="40" font-family="Liberation Sans" font-size="30" rotate="90">I</text>
      <text x="120" y="40" font-family="Liberation Sans" font-size="30" transform="translate(30, 30)">I</text>
      <text x="180" y="40" font-family="Liberation Sans" font-size="30"><tspan transform="translate(0, 40)">I</tspan></text>
    </svg></body>"""
    rgba = _render_rgba(html, 240, 120, fonts=sys_fonts)
    # Rotated 90 deg clockwise: 'I' extends rightward/downward from (30, 40), not above y=30.
    assert all(_pixel(rgba, 240, x, 20) == (255, 255, 255, 255) for x in range(15, 45))
    assert any(_pixel(rgba, 240, x, 43) != (255, 255, 255, 255) for x in range(30, 55))
    # <text transform="translate(30, 30)"> moves 'I' to (150, 70).
    assert any(
        _pixel(rgba, 240, x, 60) != (255, 255, 255, 255) for x in range(150, 160)
    )
    # <tspan transform="..."> is ignored (SVG 2), so 'I' stays at y=40.
    assert any(
        _pixel(rgba, 240, x, 30) != (255, 255, 255, 255) for x in range(180, 190)
    )


def test_svg_text_anchor_chunks(sys_fonts: SystemFontSource) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="300" height="140" viewBox="0 0 300 140" font-family="Liberation Sans" font-size="24">
      <text x="150" y="40" text-anchor="middle" fill="#f00">MMMM</text>
      <text x="150" y="80" text-anchor="end" fill="#00f">MMMM</text>
      <text x="20" y="120" text-anchor="start" fill="#0a0">A<tspan x="250" text-anchor="end">MMMM</tspan></text>
    </svg></body>"""
    rgba = _render_rgba(html, 300, 140, fonts=sys_fonts)
    # Row 1: centered on x=150
    row1 = [x for x in range(300) if _pixel(rgba, 300, x, 30)[1] < 200]
    assert row1
    assert abs((row1[0] + row1[-1]) / 2.0 - 150.0) <= 2.0
    # Row 2: ends at x=150
    row2 = [x for x in range(300) if _pixel(rgba, 300, x, 70)[0] < 200]
    assert row2
    assert row2[-1] <= 151
    assert row2[0] < 120
    # Row 3: 'A' at x=20, 'MMMM' ends at x=250
    row3 = [x for x in range(300) if _pixel(rgba, 300, x, 110)[0] < 200]
    assert row3
    assert row3[0] >= 18
    assert row3[-1] <= 251


def test_svg_text_baselines_and_baseline_shift(sys_fonts: SystemFontSource) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="420" height="120" viewBox="0 0 420 120" font-family="Liberation Sans" font-size="40">
      <text x="10" y="60" dominant-baseline="alphabetic">H</text>
      <text x="60" y="60" dominant-baseline="middle">H</text>
      <text x="110" y="60" dominant-baseline="hanging">H</text>
      <text x="160" y="60" dominant-baseline="ideographic">H</text>
      <text x="300" y="60" dominant-baseline="mathematical">H</text>
      <text x="210" y="60">H<tspan baseline-shift="sub" font-size="20">2</tspan><tspan baseline-shift="super" font-size="20">3</tspan></text>
    </svg></body>"""
    rgba = _render_rgba(html, 420, 120, fonts=sys_fonts)

    def y_range(x0: int, x1: int) -> tuple[int, int]:
        ys = [
            y
            for y in range(120)
            if any(
                _pixel(rgba, 420, x, y) != (255, 255, 255, 255) for x in range(x0, x1)
            )
        ]
        assert ys
        return ys[0], ys[-1]

    y_alpha = y_range(10, 45)
    y_mid = y_range(60, 95)
    y_hang = y_range(110, 145)
    y_ideo = y_range(160, 195)
    y_math = y_range(300, 335)
    # mathematical sits half the ascent down, between middle and hanging
    assert y_mid[0] < y_math[0] < y_hang[0]
    # ideographic < alphabetic < middle < hanging (top-to-bottom order)
    assert y_ideo[0] < y_alpha[0] < y_mid[0] < y_hang[0]
    assert y_ideo[1] < y_alpha[1] < y_mid[1] < y_hang[1]
    # sub is lower than super
    y_sub = y_range(240, 252)
    y_sup = y_range(253, 270)
    assert y_sub[0] > y_sup[0]


def test_svg_text_spacing_visibility_opacity_and_use(
    sys_fonts: SystemFontSource,
) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="320" height="120" viewBox="0 0 320 120" font-family="Liberation Sans" font-size="24">
      <defs>
        <text id="tdef" x="10" y="30" fill="#00f">USE</text>
      </defs>
      <use href="#tdef" x="200" y="10"/>
      <text x="10" y="40" letter-spacing="20">II</text>
      <text x="10" y="80" word-spacing="30">I&#xa0;I</text>
      <text x="10" y="110" opacity="0.5"><tspan style="display:none">NO</tspan><tspan style="visibility:hidden">H</tspan>V</text>
    </svg></body>"""
    page = renderer.Page(
        dom.parse(html), viewport_width=320, viewport_height=120, fonts=sys_fonts
    )
    dl = page.display_list()
    assert any(isinstance(c, PushGroup) for c in dl)
    rgba = _render_rgba(html, 320, 120, fonts=sys_fonts)
    # <use href="#tdef" x="200" y="10"> draws blue text around (210, 40)
    assert any(
        _pixel(rgba, 320, x, 30)[2] > 200 and _pixel(rgba, 320, x, 30)[0] < 50
        for x in range(210, 260)
    )
    # opacity="0.5" produces mid-gray (~128) rather than black (0)
    gray_pixels = [
        _pixel(rgba, 320, x, 100)[0]
        for x in range(15, 45)
        if _pixel(rgba, 320, x, 100)[0] < 255
    ]
    assert gray_pixels
    assert min(gray_pixels) >= 120


def test_svg_text_preserves_text_backend_accessible_name() -> None:
    html = """<svg width="100" height="40" aria-label="chart label">
      <text x="10" y="25">Hidden in text mode</text>
    </svg>"""
    page = renderer.Page(dom.parse(html), viewport_width=100, viewport_height=40)
    grid = renderer.TextBackend(columns=40).render(page)
    assert grid.to_string().strip() == "[chart label]"


def test_svg_text_stroke_dashes_paint_order_and_non_scaling(
    sys_fonts: SystemFontSource,
) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="320" height="160" viewBox="0 0 320 160" font-family="Liberation Sans" font-weight="700">
      <text x="10" y="60" font-size="50" fill="#ff0" stroke="#00f" stroke-width="6" paint-order="stroke fill" letter-spacing="-10">OO</text>
      <text x="10" y="130" font-size="50" fill="none" stroke="#0a0" stroke-width="4" stroke-dasharray="6 4">I</text>
      <svg x="160" y="80" width="120" height="60" viewBox="0 0 24 12">
        <text x="2" y="10" font-size="10" fill="none" stroke="#f00" stroke-width="2" vector-effect="non-scaling-stroke">I</text>
      </svg>
    </svg></body>"""
    rgba = _render_rgba(html, 320, 160, fonts=sys_fonts)
    # Yellow fill pixels exist inside 'OO', and blue stroke pixels surround them.
    has_yellow = any(
        _pixel(rgba, 320, x, y)[0] > 230
        and _pixel(rgba, 320, x, y)[1] > 230
        and _pixel(rgba, 320, x, y)[2] < 30
        for y in range(20, 65)
        for x in range(10, 90)
    )
    has_blue = any(
        _pixel(rgba, 320, x, y)[2] > 200 and _pixel(rgba, 320, x, y)[0] < 30
        for y in range(20, 65)
        for x in range(10, 90)
    )
    assert has_yellow
    assert has_blue
    # Dashed green stroke has both green pixels and white gaps along vertical stem.
    stem_xs = range(12, 24)
    ys_green = [
        y
        for y in range(90, 132)
        if any(
            _pixel(rgba, 320, x, y)[1] > 140 and _pixel(rgba, 320, x, y)[0] < 50
            for x in stem_xs
        )
    ]
    ys_white = [
        y
        for y in range(95, 128)
        if all(_pixel(rgba, 320, x, y) == (255, 255, 255, 255) for x in stem_xs)
    ]
    assert ys_green
    assert ys_white
    # Non-scaling-stroke inside 5x scaled viewBox stays ~2px wide, not 10px wide.
    ns_row = [
        x
        for x in range(160, 220)
        if _pixel(rgba, 320, x, 105)[0] > 200 and _pixel(rgba, 320, x, 105)[1] < 50
    ]
    assert ns_row
    assert len(ns_row) <= 12


def test_svg_text_gradients_and_tspan_bbox(sys_fonts: SystemFontSource) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="360" height="120" viewBox="0 0 360 120" font-family="Liberation Sans" font-weight="700">
      <defs>
        <linearGradient id="g_obb" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="1" stop-color="#00f"/>
        </linearGradient>
        <radialGradient id="g_rad" cx="0.5" cy="0.5" r="0.5">
          <stop offset="0" stop-color="#0f0"/>
          <stop offset="1" stop-color="#000"/>
        </radialGradient>
      </defs>
      <text x="10" y="55" font-size="45">
        <tspan fill="url(#g_obb)">MMMM</tspan><tspan fill="url(#g_obb)">MMMM</tspan>
      </text>
      <text x="10" y="105" font-size="45" fill="none" stroke="url(#g_rad)" stroke-width="4">OOO</text>
    </svg></body>"""
    rgba = _render_rgba(html, 360, 120, fonts=sys_fonts)
    # First tspan starts red on the left (not blue on the right of its own box).
    left_px = [
        _pixel(rgba, 360, x, 40)
        for x in range(10, 45)
        if _pixel(rgba, 360, x, 40) != (255, 255, 255, 255)
    ]
    assert left_px
    assert any(p[0] > 180 and p[2] < 80 for p in left_px)
    # Second tspan ends blue on the far right (sharing <text>'s objectBoundingBox).
    right_px = [
        _pixel(rgba, 360, x, 40)
        for x in range(250, 340)
        if _pixel(rgba, 360, x, 40) != (255, 255, 255, 255)
    ]
    assert right_px
    assert any(p[2] > 180 and p[0] < 80 for p in right_px)
    # Gradient stroke draws green pixels near center of 'OOO'.
    assert any(
        _pixel(rgba, 360, x, 85)[1] > 140
        for x in range(40, 90)
        if _pixel(rgba, 360, x, 85) != (255, 255, 255, 255)
    )


def test_svg_text_clip_path_and_text_inside_clip_path(
    sys_fonts: SystemFontSource,
) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="320" height="160" viewBox="0 0 320 160" font-family="Liberation Sans" font-weight="700">
      <defs>
        <clipPath id="cp_half" clipPathUnits="objectBoundingBox">
          <rect x="0" y="0" width="0.5" height="1"/>
        </clipPath>
        <clipPath id="cp_txt">
          <text x="10" y="135" font-size="60">H<tspan dy="-5">I</tspan></text>
        </clipPath>
        <clipPath id="cp_hid">
          <text x="10" y="135" font-size="60" visibility="hidden">HI</text>
        </clipPath>
      </defs>
      <text x="10" y="55" font-size="45" fill="#00f" clip-path="url(#cp_half)">MMMM</text>
      <rect x="0" y="75" width="160" height="75" fill="#f00" clip-path="url(#cp_txt)"/>
      <rect x="170" y="75" width="120" height="75" fill="#0a0" clip-path="url(#cp_hid)"/>
    </svg></body>"""
    page = renderer.Page(
        dom.parse(html), viewport_width=320, viewport_height=160, fonts=sys_fonts
    )
    dl = page.display_list()
    assert any(isinstance(c, PushPathClip) for c in dl)
    assert any(isinstance(c, PopPathClip) for c in dl)

    rgba = _render_rgba(html, 320, 160, fonts=sys_fonts)
    # Clipped 'MMMM' has blue pixels on left half and none past midpoint.
    blue_xs = [
        x
        for x in range(10, 180)
        if _pixel(rgba, 320, x, 40)[2] > 200 and _pixel(rgba, 320, x, 40)[0] < 50
    ]
    assert blue_xs
    assert blue_xs[-1] <= 90
    # Red rectangle clipped by <clipPath><text>HI</text></clipPath> shows red inside glyphs and white outside.
    assert any(_pixel(rgba, 320, x, 110) == (255, 0, 0, 255) for x in range(10, 60))
    assert _pixel(rgba, 320, 5, 110) == (255, 255, 255, 255)
    # Hidden <text> inside <clipPath> clips everything out.
    assert all(
        _pixel(rgba, 320, x, 110) == (255, 255, 255, 255) for x in range(170, 290)
    )


def test_svg_text_length_and_adjust(sys_fonts: SystemFontSource) -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="420" height="140" viewBox="0 0 420 140" font-family="Liberation Sans" font-size="30">
      <text x="10" y="40" textLength="300" lengthAdjust="spacing">ABCD</text>
      <text x="10" y="85" textLength="300" lengthAdjust="spacingAndGlyphs">ABCD</text>
      <text x="10" y="125" textLength="0">ABCD</text>
    </svg></body>"""
    rgba = _render_rgba(html, 420, 140, fonts=sys_fonts)
    row1 = [
        x
        for y in range(15, 42)
        for x in range(420)
        if _pixel(rgba, 420, x, y) != (255, 255, 255, 255)
    ]
    row2 = [
        x
        for y in range(60, 87)
        for x in range(420)
        if _pixel(rgba, 420, x, y) != (255, 255, 255, 255)
    ]
    row3 = [
        x
        for y in range(100, 127)
        for x in range(420)
        if _pixel(rgba, 420, x, y) != (255, 255, 255, 255)
    ]
    assert row1
    assert 285 <= max(row1) - min(row1) <= 305
    assert row2
    assert 285 <= max(row2) - min(row2) <= 305
    assert row3
    assert max(row3) - min(row3) < 120


def test_svg_image_document_renders_text(sys_fonts: SystemFontSource) -> None:
    svg_bytes = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="160" height="60" viewBox="0 0 160 60">'
        b'<rect width="160" height="60" fill="#eef"/>'
        b'<text x="10" y="42" font-family="Liberation Sans, sans-serif" font-size="32" fill="#c00">IMG</text>'
        b"</svg>"
    )
    b64 = base64.b64encode(svg_bytes).decode()
    html = (
        '<!DOCTYPE html><body style="margin:0;background:#fff">'
        f'<img src="data:image/svg+xml;base64,{b64}" style="display:block;width:160px;height:60px">'
        f'<div style="width:160px;height:60px;background:url(data:image/svg+xml;base64,{b64})"></div>'
        "</body>"
    )
    # Without fonts= (bitmap font mode) and with fonts=SystemFontSource()
    for fonts_arg in (None, sys_fonts):
        rgba = _render_rgba(html, 160, 120, fonts=fonts_arg)
        img_red = [
            (x, y)
            for y in range(10, 50)
            for x in range(10, 120)
            if _pixel(rgba, 160, x, y)[0] > 180 and _pixel(rgba, 160, x, y)[2] < 80
        ]
        bg_red = [
            (x, y)
            for y in range(70, 110)
            for x in range(10, 120)
            if _pixel(rgba, 160, x, y)[0] > 180 and _pixel(rgba, 160, x, y)[2] < 80
        ]
        assert img_red
        assert bg_red


def test_svg_text_innermost_rotate_wins_and_repeats_its_last_value() -> None:
    html = """<body style="margin:0"><svg width="200" height="60">
      <text y="40" rotate="1 2">a<tspan rotate="30">bc</tspan>de</text></svg></body>"""
    page = renderer.Page(dom.parse(html), viewport_width=200, viewport_height=60)
    angles = [
        round(math.degrees(math.atan2(c.transform.b, c.transform.a)))
        for c in page.display_list()
        if isinstance(c, DrawPath)
    ]
    # The outer list still counts the characters of the <tspan>.
    assert angles == [1, 30, 30, 2, 2]


def test_html_clip_path_with_text_uses_the_page_fonts(
    sys_fonts: SystemFontSource,
) -> None:
    def painted(fonts: SystemFontSource | None) -> bytes:
        html = """<body style="margin:0;background:#fff">
          <svg width="0" height="0"><defs><clipPath id="c">
            <text x="0" y="50" font-family="Liberation Serif" font-size="60">Wg</text>
          </clipPath></defs></svg>
          <div style="width:100px;height:60px;background:#000;clip-path:url(#c)"></div>
          </body>"""
        return _render_rgba(html, 120, 80, fonts=fonts)

    matched = painted(sys_fonts)
    assert matched != painted(None)
    # Outlines are anti-aliased; the bitmap font has only two colours.
    assert any(0 < matched[i] < 255 for i in range(0, len(matched), 4))


def test_svg_text_length_stops_after_its_budget() -> None:
    def xs(spans: int) -> list[float]:
        opens = '<tspan textLength="500">ab' * spans
        html = f"""<body><svg width="80" height="40"><text y="30">{opens}
          {"</tspan>" * spans}</text></svg></body>"""
        page = renderer.Page(dom.parse(html), viewport_width=80, viewport_height=40)
        return [c.transform.e for c in page.display_list() if isinstance(c, DrawPath)]

    # Within the budget the outermost span has the final say on its length.
    near = xs(3)
    assert near[-1] - near[0] == pytest.approx(500, abs=20)
    # Past it, outer spans keep their natural length, and painting still ends.
    far = xs(3000)
    assert len(far) == 6000
    assert far[-1] - far[0] > 500


def test_svg_text_nested_text_length_counts_an_inner_span_as_one(
    sys_fonts: SystemFontSource,
) -> None:
    html = """<body style="margin:0"><svg width="500" height="60"
      style="font:30px Liberation Sans"><text x="10" y="40">A<tspan textLength="240">BC<tspan
      textLength="100">DE</tspan>F</tspan>Z</text></svg></body>"""
    page = renderer.Page(
        dom.parse(html), viewport_width=500, viewport_height=60, fonts=sys_fonts
    )
    xs = [c.transform.e for c in page.display_list() if isinstance(c, DrawPath)]
    # getStartPositionOfChar of Chrome 158.
    assert xs == pytest.approx(
        [10, 30.02, 57.26, 86.15, 173.36, 251.69, 277.24], abs=0.5
    )


def test_svg_text_paint_order_can_return_to_the_outer_order_inside_a_tspan() -> None:
    html = """<body style="margin:0"><svg width="100" height="40"><text y="30"
      stroke="red"><tspan paint-order="stroke">a<tspan paint-order="fill">b</tspan>
      </tspan></text></svg></body>"""
    page = renderer.Page(dom.parse(html), viewport_width=100, viewport_height=40)
    stages = [
        "fill" if c.stroke is None else "stroke"
        for c in page.display_list()
        if isinstance(c, DrawPath)
    ]
    # "a" strokes first, "b" fills first.
    assert stages[:4] == ["stroke", "fill", "fill", "stroke"]
