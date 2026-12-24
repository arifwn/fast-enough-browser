"""Tests for SVG ``<text>`` and ``<tspan>`` layout and fills (step 6i-2)."""

from __future__ import annotations

import pytest

from fastenough import dom, renderer
from fastenough.renderer.display_list import DrawPath, PushGroup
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
