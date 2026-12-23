"""Tests for SVG group ``opacity`` on ``<g>``, ``<use>``, and nested ``<svg>`` (step 6i-1)."""

from __future__ import annotations

import base64

from fastenough import dom, renderer
from fastenough.renderer.display_list import PopGroup, PushGroup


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


def test_g_opacity_isolates_overlapping_children() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="80" height="40" viewBox="0 0 80 40">
      <g opacity="0.5">
        <rect x="0" y="0" width="30" height="30" fill="#f00"/>
        <rect x="10" y="0" width="30" height="30" fill="#00f"/>
      </g>
      <g opacity="1">
        <rect x="50" y="0" width="20" height="20" fill="#0a0"/>
      </g>
      <g opacity="0">
        <rect x="50" y="20" width="20" height="20" fill="#000"/>
      </g>
    </svg></body>"""
    page = renderer.Page(dom.parse(html), viewport_width=80, viewport_height=40)
    dl = page.display_list()
    push_groups = [c for c in dl if isinstance(c, PushGroup)]
    pop_groups = [c for c in dl if isinstance(c, PopGroup)]
    assert len(push_groups) == 1
    assert len(pop_groups) == 1

    rgba = _render_rgba(html, 80, 40)
    # Red-only portion: 50% red on white -> ~ (255, 128, 128)
    r_only = _pixel(rgba, 80, 5, 15)
    assert r_only[0] == 255
    assert 125 <= r_only[1] <= 130
    assert 125 <= r_only[2] <= 130
    # Overlap portion: blue knocks out red in group, then 50% blue on white -> ~ (128, 128, 255)
    overlap = _pixel(rgba, 80, 20, 15)
    assert overlap[2] == 255
    assert 125 <= overlap[0] <= 130
    assert 125 <= overlap[1] <= 130
    # Opacity 1 green rect
    assert _pixel(rgba, 80, 60, 10) == (0, 170, 0, 255)
    # Opacity 0 black rect stays white
    assert _pixel(rgba, 80, 60, 30) == (255, 255, 255, 255)


def test_use_and_nested_svg_opacity() -> None:
    html = """<!DOCTYPE html><body style="margin:0;background:#fff">
    <svg width="100" height="50" viewBox="0 0 100 50">
      <defs>
        <g id="pair">
          <rect x="0" y="0" width="25" height="25" fill="#f00"/>
          <rect x="10" y="0" width="25" height="25" fill="#00f"/>
        </g>
      </defs>
      <use href="#pair" x="0" y="0" opacity="0.5"/>
      <svg x="50" y="0" width="40" height="40" opacity="0.5">
        <rect x="0" y="0" width="25" height="25" fill="#0f0"/>
        <rect x="10" y="0" width="25" height="25" fill="#f0f"/>
      </svg>
      <svg x="0" y="30" width="20" height="20" opacity="0">
        <rect x="0" y="0" width="20" height="20" fill="#000"/>
      </svg>
    </svg></body>"""
    rgba = _render_rgba(html, 100, 50)
    # <use opacity="0.5">: overlap (x=20, y=10) is isolated blue over white
    use_ov = _pixel(rgba, 100, 20, 10)
    assert use_ov[2] == 255
    assert 125 <= use_ov[0] <= 130
    assert 125 <= use_ov[1] <= 130
    # Nested <svg opacity="0.5">: overlap (x=70, y=10) is isolated magenta (#f0f) over white -> (255, ~128, 255)
    vp_ov = _pixel(rgba, 100, 70, 10)
    assert vp_ov[0] == 255
    assert vp_ov[2] == 255
    assert 125 <= vp_ov[1] <= 130
    # Nested <svg opacity="0"> is skipped -> stays white
    assert _pixel(rgba, 100, 10, 40) == (255, 255, 255, 255)


def test_group_opacity_with_clip_path_and_gradient_in_img() -> None:
    svg = """<svg xmlns="http://www.w3.org/2000/svg" width="60" height="40" viewBox="0 0 60 40">
      <defs>
        <linearGradient id="g"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/></linearGradient>
        <clipPath id="c"><circle cx="30" cy="20" r="15"/></clipPath>
      </defs>
      <g opacity="0.5" clip-path="url(#c)">
        <rect x="0" y="0" width="60" height="40" fill="#0f0"/>
        <rect x="10" y="0" width="40" height="40" fill="url(#g)"/>
      </g>
    </svg>"""
    html = f'<body style="margin:0;background:#fff"><img src="{_b64_svg(svg)}"></body>'
    rgba = _render_rgba(html, 60, 40)
    # Outside clip circle -> pure white
    assert _pixel(rgba, 60, 2, 2) == (255, 255, 255, 255)
    # Center inside circle & gradient rect -> 50% middle gradient (~#800080) on white
    center = _pixel(rgba, 60, 30, 20)
    assert 120 <= center[1] <= 135
    assert center[0] > 180
    assert center[2] > 180
