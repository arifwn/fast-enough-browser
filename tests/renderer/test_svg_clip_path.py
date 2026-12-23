"""Tests for SVG ``<clipPath>`` and CSS ``clip-path`` basic shapes (step 6i-1)."""

from __future__ import annotations

import base64

from fastenough import dom, renderer
from fastenough.renderer.display_list import PopPathClip, PushPathClip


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


def test_clip_path_units_transform_clip_rule_and_use() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <style>
      .clipped { clip-path: url(#cp_obb); }
    </style>
    <svg width="200" height="80" viewBox="0 0 200 80">
      <defs>
        <rect id="cshape" x="0" y="0" width="15" height="20"/>
        <clipPath id="cp_obb" clipPathUnits="objectBoundingBox" transform="translate(2, 0)">
          <rect x="0" y="0" width="0.5" height="1"/>
        </clipPath>
        <clipPath id="cp_eo">
          <path d="M0 0 H20 V20 H0 Z M4 4 V16 H16 V4 Z" clip-rule="evenodd" fill-rule="nonzero"/>
        </clipPath>
        <clipPath id="cp_use">
          <use href="#cshape" x="5" y="40"/>
          <text x="0" y="10">ignored</text>
        </clipPath>
        <clipPath id="cp_use_obb" clipPathUnits="objectBoundingBox">
          <rect x="0.25" y="0" width="0.5" height="1"/>
        </clipPath>
      </defs>
      <rect x="0" y="0" width="40" height="20" fill="#f80" class="clipped"/>
      <g transform="translate(60, 0)">
        <rect x="0" y="0" width="20" height="20" fill="#f0f" clip-path="url(#cp_eo)"/>
      </g>
      <rect x="0" y="40" width="30" height="20" fill="#0a0" clip-path="url(#cp_use)"/>
      <use href="#cshape" x="40" y="40" fill="#00f" clip-path="url(#cp_use_obb)"/>
    </svg></body>"""
    page = renderer.Page(dom.parse(html), viewport_width=200, viewport_height=80)
    dl = page.display_list()
    assert any(isinstance(c, PushPathClip) for c in dl)
    assert any(isinstance(c, PopPathClip) for c in dl)
    assert "PushPathClip" in dl.dump()
    assert "PopPathClip" in dl.dump()

    rgba = _render_rgba(html, 200, 80)
    # cp_obb: [0..20] translated by +2px -> [2..22]
    assert _pixel(rgba, 200, 0, 10) == (255, 255, 255, 255)
    assert _pixel(rgba, 200, 10, 10) == (255, 136, 0, 255)
    assert _pixel(rgba, 200, 25, 10) == (255, 255, 255, 255)
    # cp_eo: ring filled, center hole white
    assert _pixel(rgba, 200, 62, 10) == (255, 0, 255, 255)
    assert _pixel(rgba, 200, 70, 10) == (255, 255, 255, 255)
    # cp_use: [5..20, 40..60]
    assert _pixel(rgba, 200, 2, 50) == (255, 255, 255, 255)
    assert _pixel(rgba, 200, 12, 50) == (0, 170, 0, 255)
    assert _pixel(rgba, 200, 25, 50) == (255, 255, 255, 255)
    # use + obb: [43.75..51.25, 40..60]
    assert _pixel(rgba, 200, 42, 50) == (255, 255, 255, 255)
    assert _pixel(rgba, 200, 47, 50) == (0, 0, 255, 255)
    assert _pixel(rgba, 200, 53, 50) == (255, 255, 255, 255)


def test_clip_path_intersection_cycles_and_edge_cases() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="200" height="60" viewBox="0 0 200 60">
      <defs>
        <clipPath id="empty"/>
        <clipPath id="vis_hid"><rect x="20" y="0" width="20" height="20" visibility="hidden"/></clipPath>
        <clipPath id="disp_none" style="display:none"><rect x="40" y="0" width="20" height="20"/></clipPath>
        <clipPath id="cp_a" clip-path="url(#cp_b)"><rect x="0" y="30" width="30" height="20"/></clipPath>
        <clipPath id="cp_b"><rect x="10" y="30" width="30" height="20"/></clipPath>
        <clipPath id="cp_cyc1" clip-path="url(#cp_cyc2)"><rect x="50" y="30" width="20" height="20"/></clipPath>
        <clipPath id="cp_cyc2" clip-path="url(#cp_cyc1)"><rect x="55" y="30" width="20" height="20"/></clipPath>
        <rect id="notcp" width="10" height="10"/>
      </defs>
      <rect x="0" y="0" width="20" height="20" fill="#f00" clip-path="url(#empty)"/>
      <rect x="20" y="0" width="20" height="20" fill="#f00" clip-path="url(#vis_hid)"/>
      <rect x="40" y="0" width="20" height="20" fill="#f00" clip-path="url(#disp_none)"/>
      <rect x="60" y="0" width="20" height="20" fill="#f00" clip-path="url(#missing)"/>
      <rect x="80" y="0" width="20" height="20" fill="#f00" clip-path="url(#notcp)"/>
      <rect x="0" y="30" width="40" height="20" fill="#00f" clip-path="url(#cp_a)"/>
      <rect x="50" y="30" width="30" height="20" fill="#0a0" clip-path="url(#cp_cyc1)"/>
    </svg></body>"""
    rgba = _render_rgba(html, 200, 60)
    # empty & vis_hid clip everything out
    assert _pixel(rgba, 200, 10, 10) == (255, 255, 255, 255)
    assert _pixel(rgba, 200, 30, 10) == (255, 255, 255, 255)
    # display:none clipPath, missing, wrong-type are ignored (no clip)
    assert _pixel(rgba, 200, 50, 10) == (255, 0, 0, 255)
    assert _pixel(rgba, 200, 70, 10) == (255, 0, 0, 255)
    assert _pixel(rgba, 200, 90, 10) == (255, 0, 0, 255)
    # cp_a & cp_b -> [10..30]
    assert _pixel(rgba, 200, 5, 40) == (255, 255, 255, 255)
    assert _pixel(rgba, 200, 20, 40) == (0, 0, 255, 255)
    assert _pixel(rgba, 200, 35, 40) == (255, 255, 255, 255)
    # cycle -> intersection [55..70]
    assert _pixel(rgba, 200, 52, 40) == (255, 255, 255, 255)
    assert _pixel(rgba, 200, 62, 40) == (0, 170, 0, 255)
    assert _pixel(rgba, 200, 72, 40) == (255, 255, 255, 255)


def test_css_basic_shapes_reference_boxes_and_aa_edges() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="240" height="80" viewBox="0 0 240 80">
      <rect x="0" y="0" width="40" height="40" fill="#f00" clip-path="polygon(0 0, 40px 20px, 0 40px)"/>
      <rect x="45" y="0" width="40" height="40" fill="#f00" clip-path="circle(40% at 50% 50%)"/>
      <rect x="90" y="0" width="40" height="40" fill="#f00" clip-path="ellipse(45% 30% at 50% 50%)"/>
      <rect x="135" y="0" width="40" height="40" fill="#f00" stroke="#00f" stroke-width="8" clip-path="inset(3px round 8px)"/>
      <rect x="180" y="0" width="40" height="40" fill="#f00" stroke="#00f" stroke-width="8" clip-path="inset(0px) fill-box"/>
      <rect x="0" y="40" width="40" height="40" fill="#f00" clip-path="path('M 5 5 H 35 V 35 H 5 Z')"/>
    </svg></body>"""
    rgba = _render_rgba(html, 240, 80)
    # Polygon diagonal edge at y=10 is anti-aliased at x=20 and x=21
    assert _pixel(rgba, 240, 20, 10) == (255, 64, 64, 255)
    assert _pixel(rgba, 240, 21, 10) == (255, 191, 191, 255)
    # Circle inside vs corner
    assert _pixel(rgba, 240, 65, 20) == (255, 0, 0, 255)
    assert _pixel(rgba, 240, 46, 2) == (255, 255, 255, 255)
    # Ellipse: vertical center inside, top edge outside
    assert _pixel(rgba, 240, 110, 20) == (255, 0, 0, 255)
    assert _pixel(rgba, 240, 110, 3) == (255, 255, 255, 255)
    # inset(3px round 8px) defaults to stroke-box [131..179, -4..44] -> [134..176, -1..41]:
    # corner (135, 0) is clipped by the 8px radius, while (135, 20) is blue stroke.
    assert _pixel(rgba, 240, 135, 0) == (255, 255, 255, 255)
    assert _pixel(rgba, 240, 135, 20) == (0, 0, 255, 255)
    # inset(0px) fill-box clips stroke outside [180..220]
    assert _pixel(rgba, 240, 178, 20) == (255, 255, 255, 255)
    assert _pixel(rgba, 240, 182, 20) == (0, 0, 255, 255)
    # path() relative to fill-box/stroke-box origin (0, 40)
    assert _pixel(rgba, 240, 2, 42) == (255, 255, 255, 255)
    assert _pixel(rgba, 240, 10, 50) == (255, 0, 0, 255)


def test_clip_path_on_svg_root_html_box_transform_and_svg_image() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" clip-path="circle(40%)">'
        '<rect width="40" height="40" fill="#0a0"/>'
        "</svg>"
    )
    html = f"""<!DOCTYPE html><body style="margin:0;background:#fff">
    <div style="width:60px;height:40px;background:#f00;clip-path:inset(5px round 8px);transform:translate(10px, 0);"></div>
    <img src="{_b64_svg(svg)}" style="display:block;width:40px;height:40px">
    </body>"""
    rgba = _render_rgba(html, 100, 100)
    # div translated +10px -> [10..70, 0..40], inset 5px -> [15..65, 5..35]
    assert _pixel(rgba, 100, 12, 20) == (255, 255, 255, 255)
    assert _pixel(rgba, 100, 25, 20) == (255, 0, 0, 255)
    assert _pixel(rgba, 100, 16, 6) == (255, 255, 255, 255)
    # standalone SVG image root clip-path circle(40%) at y=40..80
    assert _pixel(rgba, 100, 20, 60) == (0, 170, 0, 255)
    assert _pixel(rgba, 100, 2, 42) == (255, 255, 255, 255)
