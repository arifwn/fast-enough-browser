"""Tests for SVG linear and radial gradients (step 6i-1)."""

from __future__ import annotations

import base64

from fastenough import dom, renderer
from fastenough.renderer.display_list import DrawPath, PathGradient


def _render_rgba(html: str, w: int, h: int) -> bytes:
    page = renderer.Page(dom.parse(html), viewport_width=w, viewport_height=h)
    buf = renderer.RasterBackend(w, h)
    page.paint(buf)
    return bytes(buf.rgba)


def _pixel(rgba: bytes, w: int, x: int, y: int) -> tuple[int, int, int, int]:
    idx = (y * w + x) * 4
    return (rgba[idx], rgba[idx + 1], rgba[idx + 2], rgba[idx + 3])


def _b64_svg(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def test_linear_gradient_obb_and_userspace_and_css_transform() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="160" height="80" viewBox="0 0 160 80">
      <defs>
        <linearGradient id="obb" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="100%" stop-color="#00f"/>
        </linearGradient>
        <linearGradient id="usu" gradientUnits="userSpaceOnUse" x1="80" y1="0" x2="160" y2="0">
          <stop offset="0" stop-color="#0f0"/>
          <stop offset="1" stop-color="#00f"/>
        </linearGradient>
      </defs>
      <rect x="0" y="0" width="80" height="40" fill="url(#obb)"/>
      <rect x="80" y="0" width="80" height="40" fill="url(#usu)"/>
      <g transform="translate(0, 40)">
        <rect x="10" y="0" width="60" height="30" fill="url(#obb)"/>
      </g>
    </svg></body>"""
    page = renderer.Page(dom.parse(html), viewport_width=160, viewport_height=80)
    dl = page.display_list()
    paths = [c for c in dl if isinstance(c, DrawPath)]
    assert len(paths) == 3
    assert all(isinstance(p.gradient, PathGradient) for p in paths)
    assert "linear(0, 0, 1, 0)" in dl.dump()

    rgba = _render_rgba(html, 160, 80)
    r, g, b, _ = _pixel(rgba, 160, 2, 20)
    assert r > 235
    assert g == 0
    assert b < 20
    r, g, b, _ = _pixel(rgba, 160, 40, 20)
    assert abs(r - 128) <= 4
    assert abs(b - 127) <= 4
    r, g, b, _ = _pixel(rgba, 160, 78, 20)
    assert r < 20
    assert b > 235
    # userSpaceOnUse: [80..160) green->blue
    r, g, b, _ = _pixel(rgba, 160, 82, 20)
    assert g > 235
    assert b < 20
    r, g, b, _ = _pixel(rgba, 160, 158, 20)
    assert g < 20
    assert b > 235
    # Translated <g> rect [10..70, 40..70)
    r, g, b, _ = _pixel(rgba, 160, 12, 55)
    assert r > 230
    assert b < 25


def test_radial_gradient_focal_fr_and_outside_cone() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="120" height="40" viewBox="0 0 120 40">
      <defs>
        <radialGradient id="cen" cx="0.5" cy="0.5" r="0.5">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="1" stop-color="#00f"/>
        </radialGradient>
        <radialGradient id="foc" cx="0.5" cy="0.5" r="0.5" fx="0.2" fy="0.5" fr="0.1">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="1" stop-color="#00f"/>
        </radialGradient>
        <radialGradient id="out" cx="0.5" cy="0.5" r="0.4" fx="0.9" fy="0.5" fr="0">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="1" stop-color="#00f"/>
        </radialGradient>
      </defs>
      <rect x="0" y="0" width="40" height="40" fill="url(#cen)"/>
      <rect x="40" y="0" width="40" height="40" fill="url(#foc)"/>
      <rect x="80" y="0" width="40" height="40" fill="url(#out)"/>
    </svg></body>"""
    rgba = _render_rgba(html, 120, 40)
    # Centered: red at center (20,20), blue at corner (2,2)
    r, _, b, _ = _pixel(rgba, 120, 20, 20)
    assert r > 240
    assert b < 15
    r, _, b, _ = _pixel(rgba, 120, 2, 2)
    assert r == 0
    assert b == 255
    # Focal circle at x=48 (0.2*40): pure red inside fr=0.1
    assert _pixel(rgba, 120, 48, 20) == (255, 0, 0, 255)
    # Outside cone in #out at (118, 20) (right of fx=0.9*40): transparent -> white bg
    assert _pixel(rgba, 120, 118, 20) == (255, 255, 255, 255)


def test_spread_methods_transform_and_linear_rgb() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="160" height="80" viewBox="0 0 160 80">
      <defs>
        <linearGradient id="rep" x1="0" y1="0" x2="0.5" y2="0" spreadMethod="repeat">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="1" stop-color="#00f"/>
        </linearGradient>
        <linearGradient id="ref" x1="0" y1="0" x2="0.5" y2="0" spreadMethod="reflect">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="1" stop-color="#00f"/>
        </linearGradient>
        <linearGradient id="gt" gradientTransform="rotate(90 0.5 0.5)">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="1" stop-color="#00f"/>
        </linearGradient>
        <linearGradient id="lrgb" color-interpolation="linearRGB">
          <stop offset="0" stop-color="#f00"/>
          <stop offset="1" stop-color="#00f"/>
        </linearGradient>
      </defs>
      <rect x="0" y="0" width="80" height="40" fill="url(#rep)"/>
      <rect x="80" y="0" width="80" height="40" fill="url(#ref)"/>
      <rect x="0" y="40" width="40" height="40" fill="url(#gt)"/>
      <rect x="40" y="40" width="80" height="40" fill="url(#lrgb)"/>
    </svg></body>"""
    rgba = _render_rgba(html, 160, 80)
    # repeat: at x=42 (just past 0.5*80=40) resets near red
    r, _, b, _ = _pixel(rgba, 160, 42, 20)
    assert r > 220
    assert b < 35
    # reflect: at x=122 (just past 80 + 40) stays blue, at x=158 back to red
    r, _, b, _ = _pixel(rgba, 160, 122, 20)
    assert b > 220
    assert r < 35
    r, _, b, _ = _pixel(rgba, 160, 158, 20)
    assert r > 220
    assert b < 35
    # gt rotated 90deg: top is red, bottom is blue
    assert _pixel(rgba, 160, 20, 42)[0] > 230
    assert _pixel(rgba, 160, 20, 78)[2] > 230
    # linearRGB midpoint: gamma-encoded (~187, 0, 187) > sRGB (~128, 0, 128)
    r, _, b, _ = _pixel(rgba, 160, 80, 60)
    assert r > 175
    assert b > 175


def test_href_inheritance_cycles_stops_and_css_styling() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <style>
      .s0 { stop-color: currentColor; stop-opacity: 1; }
      .s1 { stop-color: #00f; stop-opacity: 0.5; }
    </style>
    <svg width="160" height="40" viewBox="0 0 160 40">
      <defs>
        <linearGradient id="base" x1="0" y1="0" x2="0" y2="1" color="#0f0">
          <stop offset="50%" class="s0"/>
          <stop offset="10%" class="s1"/>
        </linearGradient>
        <linearGradient id="child" href="#base" x1="0" y1="0" x2="1" y2="0"/>
        <linearGradient id="xchild" xlink:href="#base"/>
        <linearGradient id="cyc1" href="#cyc2"><stop offset="0" stop-color="#f0f"/></linearGradient>
        <linearGradient id="cyc2" href="#cyc1" x1="0" y1="0" x2="0" y2="1"/>
      </defs>
      <rect x="0" y="0" width="40" height="40" color="#f00" fill="url(#child)"/>
      <rect x="40" y="0" width="40" height="40" fill="url(#xchild)"/>
      <rect x="80" y="0" width="40" height="40" fill="url(#cyc1)"/>
      <rect x="120" y="0" width="40" height="40" fill="url(#cyc2)"/>
    </svg></body>"""
    rgba = _render_rgba(html, 160, 40)
    # #child uses x2=1 y2=0 and inherits stops: offset 50% green, then monotonic clamp -> 50% blue at a=0.5.
    # Left half x=5 is solid green (stop 0 at 0.5); right half x=35 is 50% blue over white = (128,128,255)
    assert _pixel(rgba, 160, 5, 20) == (0, 255, 0, 255)
    assert _pixel(rgba, 160, 35, 20) == (127, 127, 255, 255)
    # #xchild uses base's vertical gradient (y1=0 y2=1)
    assert _pixel(rgba, 160, 60, 5) == (0, 255, 0, 255)
    assert _pixel(rgba, 160, 60, 35) == (127, 127, 255, 255)
    # Cycles break cleanly and keep stops from the chain
    assert _pixel(rgba, 160, 100, 20) == (255, 0, 255, 255)
    assert _pixel(rgba, 160, 140, 20) == (255, 0, 255, 255)


def test_gradient_edge_cases_match_chrome() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="200" height="40" viewBox="0 0 200 40">
      <defs>
        <linearGradient id="zero"/>
        <linearGradient id="one"><stop offset="0.5" stop-color="#00f"/></linearGradient>
        <linearGradient id="degen" x1="0.5" y1="0.5" x2="0.5" y2="0.5">
          <stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/>
        </linearGradient>
        <radialGradient id="r0" r="0">
          <stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/>
        </radialGradient>
        <linearGradient id="g2"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#0f0"/></linearGradient>
        <linearGradient id="sing" gradientTransform="scale(0)">
          <stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/>
        </linearGradient>
        <rect id="notgrad" width="10" height="10"/>
      </defs>
      <rect x="0" y="0" width="20" height="40" fill="url(#zero) #ff8800"/>
      <rect x="20" y="0" width="20" height="40" fill="url(#one) #ff8800"/>
      <rect x="40" y="0" width="20" height="40" fill="url(#missing) #ff8800"/>
      <rect x="60" y="0" width="20" height="40" fill="url(#notgrad) #ff8800"/>
      <rect x="80" y="0" width="20" height="40" fill="url(#degen)"/>
      <rect x="100" y="0" width="20" height="40" fill="url(#r0)"/>
      <line x1="120" y1="20" x2="140" y2="20" stroke="url(#g2) #ff8800" stroke-width="20"/>
      <rect x="140" y="0" width="20" height="40" fill="url(#sing) #0f0"/>
    </svg></body>"""
    rgba = _render_rgba(html, 200, 40)
    # 0 stops -> paints none (white background), NOT fallback
    assert _pixel(rgba, 200, 10, 20) == (255, 255, 255, 255)
    # 1 stop -> solid stop colour
    assert _pixel(rgba, 200, 30, 20) == (0, 0, 255, 255)
    # missing / wrong type -> fallback colour
    assert _pixel(rgba, 200, 50, 20) == (255, 136, 0, 255)
    assert _pixel(rgba, 200, 70, 20) == (255, 136, 0, 255)
    # degenerate linear / radial r=0 -> last stop colour
    assert _pixel(rgba, 200, 90, 20) == (0, 0, 255, 255)
    assert _pixel(rgba, 200, 110, 20) == (0, 0, 255, 255)
    # zero-height objectBoundingBox on horizontal <line> -> fallback colour
    assert _pixel(rgba, 200, 130, 20) == (255, 136, 0, 255)
    # singular gradientTransform -> fallback colour
    assert _pixel(rgba, 200, 150, 20) == (0, 255, 0, 255)


def test_gradient_stroke_non_scaling_and_svg_image_document() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">'
        "<defs>"
        '<linearGradient id="sg" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/>'
        "</linearGradient>"
        "</defs>"
        '<rect x="5" y="5" width="30" height="30" fill="url(#sg)" '
        'stroke="url(#sg)" stroke-width="4" vector-effect="non-scaling-stroke"/>'
        "</svg>"
    )
    html = f'<body style="margin:0"><img src="{_b64_svg(svg)}" style="display:block;width:80px;height:80px"></body>'
    rgba = _render_rgba(html, 80, 80)
    r, _, b, _ = _pixel(rgba, 80, 14, 40)
    assert r > 220
    assert b < 35
    r, _, b, _ = _pixel(rgba, 80, 66, 40)
    assert b > 220
    assert r < 35
    # Text mode ignores SVG image contents and reserves box space
    txt = (
        renderer.TextBackend(columns=20)
        .render(renderer.Page(dom.parse(html), viewport_width=80))
        .to_string()
    )
    assert isinstance(txt, str)
