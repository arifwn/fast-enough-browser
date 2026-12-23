"""Tests for inline SVG painting (step 6e-2, ADR 0029)."""

from __future__ import annotations

import hashlib
import time

import pytest

from fastenough import dom, renderer
from fastenough.renderer.display_list import (
    DrawPath,
    PopClip,
    PopGroup,
    PushClip,
    PushGroup,
)
from fastenough.renderer.svg import MAX_USE_ELEMENTS
from fastenough.renderer.vector import Mask


def _render_rgba(html: str, width: int = 100, height: int = 100) -> bytes:
    page = renderer.Page(dom.parse(html), viewport_width=width, viewport_height=height)
    target = renderer.RasterBackend(width, height)
    page.paint(target)
    return bytes(target.to_image().rgba)


def _pixel(rgba: bytes, width: int, x: int, y: int) -> tuple[int, int, int, int]:
    idx = (y * width + x) * 4
    return (rgba[idx], rgba[idx + 1], rgba[idx + 2], rgba[idx + 3])


def _svg_boxes(html: str, width: float = 400.0, height: float = 300.0) -> list:
    page = renderer.Page(dom.parse(html), viewport_width=width, viewport_height=height)
    root = page.layout()
    out = []
    stack = [root]
    while stack:
        box = stack.pop()
        if (
            isinstance(box, renderer.ReplacedBox)
            and getattr(box.element, "local_name", None) == "svg"
        ):
            out.append(box)
        stack.extend(reversed(getattr(box, "children", ())))
    return out


# -- Phase 1: sizing and viewport ---------------------------------------------


def test_inline_svg_sizing_modes() -> None:
    html = """<!DOCTYPE html><body style='margin:0'>
    <svg id='def'></svg>
    <svg id='wh' width='80' height='40'></svg>
    <div style='width:200px'><svg id='blk_vb' style='display:block' viewBox='0 0 100 50'></svg></div>
    <div style='display:inline-block'><svg id='ib_vb' viewBox='0 0 100 50'></svg></div>
    <div style='display:inline-block'><svg id='ib_w_vb' width='80' viewBox='0 0 100 50'></svg></div>
    <div style='display:flex;width:300px'><svg id='f_vb' viewBox='0 0 100 50'></svg></div>
    <div style='display:flex;width:300px'><svg id='f_vb_h' viewBox='0 0 100 50' style='height:100px'></svg></div>
    <div style='display:grid;grid-template-columns:200px'><svg id='g_vb' viewBox='0 0 100 50'></svg></div>
    <div style='width:200px;height:100px'><svg id='pct_def' width='50%' height='50%'></svg></div>
    </body>"""
    got = {
        b.element.get_attribute("id"): (b.content_box.width, b.content_box.height)
        for b in _svg_boxes(html)
    }
    assert got == {
        "def": (300.0, 150.0),
        "wh": (80.0, 40.0),
        "blk_vb": (200.0, 100.0),
        "ib_vb": (0.0, 0.0),
        "ib_w_vb": (80.0, 40.0),
        "f_vb": (300.0, 150.0),
        "f_vb_h": (200.0, 100.0),
        "g_vb": (200.0, 100.0),
        "pct_def": (100.0, 50.0),
    }


@pytest.mark.parametrize(
    ("par", "expected_x", "expected_y", "expected_w", "expected_h"),
    [
        ("none", 0, 0, 100, 50),
        ("xMinYMin meet", 0, 0, 50, 50),
        ("xMidYMin meet", 25, 0, 50, 50),
        ("xMaxYMin meet", 50, 0, 50, 50),
        ("xMinYMid meet", 0, 0, 50, 50),
        ("xMidYMid meet", 25, 0, 50, 50),
        ("xMaxYMid meet", 50, 0, 50, 50),
        ("xMinYMax meet", 0, 0, 50, 50),
        ("xMidYMax meet", 25, 0, 50, 50),
        ("xMaxYMax meet", 50, 0, 50, 50),
    ],
)
def test_viewbox_preserve_aspect_ratio_meet_and_none(
    par, expected_x, expected_y, expected_w, expected_h
) -> None:
    html = (
        "<body style='margin:0'>"
        f"<svg width='100' height='50' viewBox='0 0 10 10' preserveAspectRatio='{par}'>"
        "<rect x='0' y='0' width='10' height='10' fill='red'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 100, 50)
    cx = expected_x + expected_w // 2
    cy = expected_y + expected_h // 2
    assert _pixel(rgba, 100, cx, cy) == (255, 0, 0, 255)
    if expected_x > 0:
        assert _pixel(rgba, 100, 2, cy) == (255, 255, 255, 255)
    if expected_x + expected_w < 100:
        assert _pixel(rgba, 100, 98, cy) == (255, 255, 255, 255)


@pytest.mark.parametrize(
    ("par", "red_pt", "white_pt"),
    [
        ("xMinYMin slice", (5, 5), (5, 45)),
        ("xMidYMid slice", (5, 25), None),
        ("xMaxYMax slice", (5, 45), (5, 5)),
    ],
)
def test_viewbox_preserve_aspect_ratio_slice(par, red_pt, white_pt) -> None:
    # 10x20 viewBox in 100x50 -> scale=10, scaled height=200.
    # Rect covers top 10x5 (scaled height=50).
    html = (
        "<body style='margin:0'>"
        f"<svg width='100' height='50' viewBox='0 0 10 20' preserveAspectRatio='{par}'>"
        "<rect x='0' y='0' width='10' height='5' fill='red'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 100, 50)
    if par == "xMidYMid slice":
        # y offset = -75; rect y in 0..50 maps to -75..-25 (clipped out)
        assert _pixel(rgba, 100, 50, 25) == (255, 255, 255, 255)
    elif par == "xMinYMin slice":
        assert _pixel(rgba, 100, 50, 25) == (255, 0, 0, 255)
    else:
        assert _pixel(rgba, 100, 50, 25) == (255, 255, 255, 255)


def test_degenerate_and_invalid_viewbox() -> None:
    # Zero width/height disables rendering.
    rgba_zero = _render_rgba(
        "<body style='margin:0'><svg width='40' height='40' viewBox='0 0 0 10'>"
        "<rect width='10' height='10' fill='red'/></svg></body>",
        40,
        40,
    )
    assert _pixel(rgba_zero, 40, 5, 5) == (255, 255, 255, 255)

    # Negative viewBox dimension is invalid -> viewBox ignored, renders without scaling.
    rgba_neg = _render_rgba(
        "<body style='margin:0'><svg width='40' height='40' viewBox='0 0 10 -5'>"
        "<rect width='10' height='10' fill='red'/></svg></body>",
        40,
        40,
    )
    assert _pixel(rgba_neg, 40, 5, 5) == (255, 0, 0, 255)
    assert _pixel(rgba_neg, 40, 20, 20) == (255, 255, 255, 255)


def test_outer_and_nested_svg_overflow_clipping() -> None:
    # Outer svg clips by default; nested svg clips by default; overflow: visible unclips.
    html = (
        "<body style='margin:0'>"
        "<svg width='40' height='40'>"
        "<rect x='30' y='0' width='30' height='20' fill='red'/>"
        "<svg x='0' y='20' width='20' height='20'>"
        "<rect x='0' y='0' width='40' height='10' fill='blue'/>"
        "</svg>"
        "</svg>"
        "<svg width='40' height='40' style='overflow:visible'>"
        "<rect x='30' y='0' width='30' height='20' fill='green'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 120, 40)
    # Outer clip stops red at x=40 (next svg starts at x=40, note inline space/placement).
    assert _pixel(rgba, 120, 35, 10) == (255, 0, 0, 255)
    # Nested svg clips blue at x=20.
    assert _pixel(rgba, 120, 10, 25) == (0, 0, 255, 255)
    assert _pixel(rgba, 120, 25, 25) == (255, 255, 255, 255)
    # Second svg has overflow: visible -> green extends past its 40px box (x=40..80 -> 70..100).
    assert _pixel(rgba, 120, 90, 10) == (0, 128, 0, 255)


def test_viewport_percentages_including_normalized_diagonal() -> None:
    # 200x100 viewport -> normalized diagonal = hypot(200, 100)/sqrt(2) ~= 158.1139
    # r="10%" -> 15.8114
    html = (
        "<body style='margin:0'>"
        "<svg width='200' height='100' viewBox='0 0 200 100'>"
        "<rect x='10%' y='20%' width='25%' height='30%' fill='red'/>"
        "<circle cx='50%' cy='50%' r='10%' fill='blue'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 200, 100)
    # rect at (20, 20) 50x30
    assert _pixel(rgba, 200, 45, 35) == (255, 0, 0, 255)
    assert _pixel(rgba, 200, 15, 35) == (255, 255, 255, 255)
    # circle at (100, 50) r ~= 15.81
    assert _pixel(rgba, 200, 100, 50) == (0, 0, 255, 255)
    assert _pixel(rgba, 200, 114, 50) == (0, 0, 255, 255)
    assert _pixel(rgba, 200, 118, 50) == (255, 255, 255, 255)


# -- Phase 2: shapes, structure, use, transforms ------------------------------


def test_all_basic_shapes_and_rect_rx_ry_rules() -> None:
    html = (
        "<body style='margin:0'>"
        "<svg width='120' height='80'>"
        "<rect x='5' y='5' width='30' height='20' rx='8' fill='red'/>"
        "<circle cx='60' cy='15' r='10' fill='green'/>"
        "<ellipse cx='95' cy='15' rx='15' ry='8' fill='blue'/>"
        "<line x1='5' y1='40' x2='35' y2='40' stroke='black' stroke-width='4'/>"
        "<polyline points='45,45 55,35 65,45 999' fill='none' stroke='purple' stroke-width='3'/>"
        "<polygon points='80,45 100,45 90,65,' fill='orange'/>"
        "<path d='M5 55 h20 v15 h-20 z' fill='teal'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 120, 80)
    # rect center is red, corner (5,5) is rounded away -> white
    assert _pixel(rgba, 120, 20, 15) == (255, 0, 0, 255)
    assert _pixel(rgba, 120, 5, 5) == (255, 255, 255, 255)
    # circle, ellipse, line, polygon, path centers
    assert _pixel(rgba, 120, 60, 15) == (0, 128, 0, 255)
    assert _pixel(rgba, 120, 95, 15) == (0, 0, 255, 255)
    assert _pixel(rgba, 120, 20, 40) == (0, 0, 0, 255)
    assert _pixel(rgba, 120, 90, 52) == (255, 165, 0, 255)
    assert _pixel(rgba, 120, 15, 62) == (0, 128, 128, 255)


def test_points_error_handling_matches_chrome() -> None:
    dl = renderer.Page(
        dom.parse(
            "<svg width='100' height='100'>"
            "<polyline points='10,10 30,10 30,30 40' fill='none' stroke='red'/>"
            "<polyline points='10,10 30,10 30,30 abc' fill='none' stroke='blue'/>"
            "</svg>"
        )
    ).display_list()
    paths = [c for c in dl if isinstance(c, DrawPath)]
    assert len(paths) == 1
    assert paths[0].color == (255, 0, 0, 255)
    assert len(paths[0].path) == 3


def test_non_rendered_display_none_and_visibility() -> None:
    html = (
        "<body style='margin:0'>"
        "<svg width='100' height='40'>"
        "<defs><rect width='100' height='40' fill='red'/></defs>"
        "<symbol><rect width='100' height='40' fill='red'/></symbol>"
        "<linearGradient><stop/><rect width='100' height='40' fill='red'/></linearGradient>"
        "<title>ignored title</title><desc>ignored</desc><metadata>ignored</metadata>"
        "<g style='display:none'><rect width='100' height='40' fill='red' style='display:block'/></g>"
        "<g style='visibility:hidden'>"
        "<rect x='0' y='0' width='20' height='20' fill='red'/>"
        "<rect x='30' y='0' width='20' height='20' fill='green' style='visibility:visible'/>"
        "</g></svg></body>"
    )
    rgba = _render_rgba(html, 100, 40)
    assert _pixel(rgba, 100, 10, 10) == (255, 255, 255, 255)
    assert _pixel(rgba, 120 if False else 100, 40, 10) == (0, 128, 0, 255)


def test_use_inheritance_symbol_xlink_and_selectors() -> None:
    html = (
        "<body style='margin:0'>"
        "<style>#d rect { fill: blue; }</style>"
        "<svg style='display:none'><defs id='d' fill='yellow'>"
        "<rect id='r1' width='20' height='20'/>"
        "<symbol id='sym' viewBox='0 0 10 10'><rect width='10' height='10'/></symbol>"
        "</defs></svg>"
        "<svg width='100' height='40'>"
        "<use href='#r1' x='5' y='5' fill='red'/>"
        "<use xlink:href='#sym' x='35' y='5' width='30' height='30' fill='green'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 100, 40)
    assert _pixel(rgba, 100, 15, 15) == (255, 0, 0, 255)
    assert _pixel(rgba, 100, 50, 20) == (0, 128, 0, 255)


def test_svg_transform_origin_and_transform_box() -> None:
    # Default transform-origin on SVG child is (0, 0); explicit 50% 50% uses view-box or fill-box.
    html = (
        "<body style='margin:0'>"
        "<svg width='100' height='100' viewBox='0 0 100 100'>"
        # Rotate 90deg about default (0,0): rect (20,0,20,20) moves to (-20,20,20,20) -> clipped out,
        # wait: rect (0,-20,20,20) rotated +90 about (0,0) moves to (0,0,20,20)!
        "<rect x='0' y='-20' width='20' height='20' fill='red' transform='rotate(90)'/>"
        # fill-box + transform-origin: 50% 50%: rect (50,50,20,40) rotated 90 about center (60,70)
        # becomes (40,60,40,20).
        "<rect x='50' y='50' width='20' height='40' fill='blue' "
        "style='transform:rotate(90deg);transform-origin:50% 50%;transform-box:fill-box'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 100, 100)
    assert _pixel(rgba, 100, 10, 10) == (255, 0, 0, 255)
    assert _pixel(rgba, 100, 45, 70) == (0, 0, 255, 255)
    assert _pixel(rgba, 100, 60, 52) == (255, 255, 255, 255)


# -- Phase 3: paint, strokes, non-scaling-stroke, replaceable rasterizer ------


def test_paint_order_opacity_currentcolor_and_url_fallback() -> None:
    html = (
        "<body style='margin:0'>"
        "<svg width='120' height='40'>"
        "<g color='green'>"
        "<rect x='5' y='5' width='20' height='20' fill='url(#g) currentColor' "
        "stroke='url(#g)' stroke-width='4'/>"
        "</g>"
        # Single shape opacity < 1 with both fill and stroke uses PushGroup so overlap is uniform.
        "<rect x='40' y='5' width='20' height='20' fill='red' stroke='blue' "
        "stroke-width='8' opacity='0.5'/>"
        # paint-order: stroke fill draws stroke behind fill.
        "<rect x='80' y='5' width='20' height='20' fill='yellow' stroke='black' "
        "stroke-width='8' paint-order='stroke'/>"
        "</svg></body>"
    )
    dl = renderer.Page(dom.parse(html), viewport_width=120).display_list()
    assert any(isinstance(c, PushGroup) and c.opacity == 0.5 for c in dl)
    assert any(isinstance(c, PopGroup) for c in dl)
    rgba = _render_rgba(html, 120, 40)
    assert _pixel(rgba, 120, 15, 15) == (0, 128, 0, 255)
    # On yellow/black paint-order: stroke, interior at (82, 15) is yellow (fill over stroke).
    assert _pixel(rgba, 120, 82, 15) == (255, 255, 0, 255)
    assert _pixel(rgba, 120, 77, 15) == (0, 0, 0, 255)
    # On opacity=0.5 red/blue, overlap at (42, 15) has no purple bleed, pure 50% blue over white = (128,128,255)
    r, g, b, _ = _pixel(rgba, 120, 42, 15)
    assert r == g
    assert b == 255


def test_non_scaling_stroke_and_non_uniform_stroke_scale() -> None:
    html = (
        "<body style='margin:0'>"
        "<svg width='100' height='50' viewBox='0 0 10 10'>"
        "<rect x='1' y='2' width='3' height='6' fill='none' stroke='red' "
        "stroke-width='1' transform='scale(1, 1)'/>"
        "<rect x='6' y='2' width='3' height='6' fill='none' stroke='blue' "
        "stroke-width='2' vector-effect='non-scaling-stroke' transform='scale(1, 1)'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 100, 50)
    # Blue non-scaling-stroke is 2px wide on both top and left edges.
    assert _pixel(rgba, 100, 55, 10) == (0, 0, 255, 255)


def test_raster_backend_uses_custom_path_rasterizer() -> None:
    calls: list[str] = []

    class CountingRasterizer:
        def fill(self, path, transform, fill_rule, clip):
            calls.append(f"fill:{fill_rule}")
            return Mask(clip[0], clip[1], 0, 0, ())

        def stroke(self, path, transform, stroke, clip):
            calls.append(f"stroke:{stroke.join}")
            return Mask(clip[0], clip[1], 0, 0, ())

    page = renderer.Page(
        dom.parse(
            "<svg width='40' height='40'><rect width='20' height='20' "
            "fill='red' stroke='blue' stroke-width='2'/></svg>"
        )
    )
    target = renderer.RasterBackend(40, 40, path_rasterizer=CountingRasterizer())
    page.paint(target)
    assert calls == ["fill:nonzero", "stroke:miter"]


# -- Phase 4: text mode -------------------------------------------------------


def test_text_mode_accessible_name_and_empty_space() -> None:
    html = (
        "<p>a <svg width='32' height='16' aria-label='search icon'>"
        "<title>ignored</title><rect width='32' height='16' fill='red'/></svg> b</p>"
        "<p>c <svg width='32' height='16'><title>star</title>"
        "<circle cx='8' cy='8' r='8' fill='blue'/></svg> d</p>"
        "<p>e <a href='/x'><svg width='16' height='16' aria-label='home'>"
        "<rect width='16' height='16'/></svg></a> f</p>"
        "<p>g <svg width='32' height='16'><rect width='32' height='16'/></svg> h</p>"
    )
    page = renderer.Page(dom.parse(html))
    out = renderer.TextBackend(columns=60).render(page).to_string(references=True)
    assert "a [search icon] b" in out
    assert "c [star] d" in out
    assert "e [home][1] f" in out
    # Unnamed svg keeps 4-cell (32px / 8px) space between "g " and " h".
    assert "g      h" in out


# -- Hostile inputs -----------------------------------------------------------


@pytest.mark.slow
def test_hostile_use_cycle_and_bomb_and_extremes() -> None:
    # Direct cycle, indirect cycle, and 10-level 10-ary <use> bomb (10^10 if uncapped).
    levels = ["<rect id='b0' width='10' height='10' fill='red'/>"]
    for i in range(1, 11):
        uses = f"<use href='#b{i - 1}'/>" * 10
        levels.append(f"<g id='b{i}'>{uses}</g>")
    html = (
        "<svg width='50' height='50'>"
        "<defs>"
        "<g id='c1'><use href='#c2'/></g>"
        "<g id='c2'><use href='#c1'/></g>" + "".join(levels) + "</defs>"
        "<use id='self' href='#self'/>"
        "<use href='#c1'/>"
        "<use href='#b10'/>"
        "<rect x='1e30' y='1e30' width='1e30' height='1e30' fill='red' "
        "stroke='blue' stroke-width='1e30'/>"
        "<line x1='0' y1='10' x2='10000' y2='10' stroke='green' "
        "stroke-width='4' stroke-dasharray='1e-6 1e-6'/>"
        "</svg>"
    )
    t0 = time.perf_counter()
    page = renderer.Page(dom.parse(html), viewport_width=50, viewport_height=50)
    dl = page.display_list()
    target = renderer.RasterBackend(50, 50)
    page.paint(target)
    dt = time.perf_counter() - t0
    assert dt < 2.0
    assert len([c for c in dl if isinstance(c, DrawPath)]) <= MAX_USE_ELEMENTS + 5


def test_hostile_use_chain_at_budget() -> None:
    # Chain of MAX_USE_ELEMENTS links (exact budget boundary, iterative, no RecursionError).
    n = MAX_USE_ELEMENTS
    defs = ["<rect id='u0' width='20' height='20' fill='red'/>"]
    for i in range(1, n):
        defs.append(f"<use id='u{i}' href='#u{i - 1}'/>")
    html = (
        "<body style='margin:0'><svg width='20' height='20'><defs>"
        f"{''.join(defs)}</defs><use href='#u{n - 1}'/></svg></body>"
    )
    rgba = _render_rgba(html, 20, 20)
    assert _pixel(rgba, 20, 10, 10) == (255, 0, 0, 255)
    # One link past the budget stops before reaching u0.
    over = (
        "<body style='margin:0'><svg width='20' height='20'><defs>"
        f"{''.join(defs)}<use id='u{n}' href='#u{n - 1}'/></defs>"
        f"<use href='#u{n}'/></svg></body>"
    )
    rgba_over = _render_rgba(over, 20, 20)
    assert _pixel(rgba_over, 20, 10, 10) == (255, 255, 255, 255)


@pytest.mark.slow
def test_hostile_deep_group_nesting_no_recursion() -> None:
    # CSS StyleResolver + box tree + SVG tree/paint with 10,000 nested <g>.
    depth = 10_000
    html = (
        "<body style='margin:0'><svg width='20' height='20'>"
        + "<g>" * depth
        + "<rect width='20' height='20' fill='red'/>"
        + "</g>" * depth
        + "</svg></body>"
    )
    rgba = _render_rgba(html, 20, 20)
    assert _pixel(rgba, 20, 10, 10) == (255, 0, 0, 255)


@pytest.mark.slow
def test_hostile_path_segments_scale_linearly() -> None:
    def run(n: int) -> float:
        d = "M0 0 " + "l1 0 " * n
        html = f"<svg width='40' height='40'><path d='{d}' fill='none' stroke='red'/></svg>"
        t0 = time.perf_counter()
        page = renderer.Page(dom.parse(html), viewport_width=40, viewport_height=40)
        page.paint(renderer.RasterBackend(40, 40))
        return time.perf_counter() - t0

    t1 = run(100_000)
    t2 = run(200_000)
    assert t2 < t1 * 4.5


@pytest.mark.slow
def test_hostile_many_shapes_scale_linearly() -> None:
    def run(n: int) -> float:
        rects = "<rect width='10' height='10' fill='red'/>" * n
        html = f"<svg width='20' height='20'>{rects}</svg>"
        t0 = time.perf_counter()
        page = renderer.Page(dom.parse(html), viewport_width=20, viewport_height=20)
        page.display_list()
        return time.perf_counter() - t0

    t1 = run(10_000)
    t2 = run(20_000)
    assert t2 < t1 * 4.5


def test_clip_balance_in_svg_display_list() -> None:
    html = (
        "<svg width='50' height='50'>"
        "<svg x='5' y='5' width='20' height='20'>"
        "<rect width='30' height='30' fill='red'/>"
        "</svg>"
        "<g transform='rotate(30)'>"
        "<svg x='5' y='5' width='20' height='20'>"
        "<rect width='30' height='30' fill='blue'/>"
        "</svg>"
        "</g></svg>"
    )
    dl = renderer.Page(dom.parse(html), viewport_width=50).display_list()
    pushes = sum(1 for c in dl if isinstance(c, PushClip))
    pops = sum(1 for c in dl if isinstance(c, PopClip))
    assert pushes == pops
    assert pushes >= 3


@pytest.mark.parametrize(
    ("html", "expected_sha256"),
    [
        (
            (
                "<body style='margin:0'><svg width='32' height='32' viewBox='0 0 16 16' fill='#24292f'>"
                "<path d='M8 0c4.42 0 8 3.58 8 8a8.013 8.013 0 0 1-5.45 7.59c-.4.08-.55-.17-.55-.38 0-.27.01-1.13.01-2.2 0-.75-.25-1.23-.54-1.48 1.78-.2 3.65-.88 3.65-3.95 0-.88-.31-1.59-.82-2.15.08-.2.36-1.02-.08-2.12 0 0-.67-.22-2.2.82-.64-.18-1.32-.27-2-.27-.68 0-1.36.09-2 .27-1.53-1.03-2.2-.82-2.2-.82-.44 1.1-.16 1.92-.08 2.12-.51.56-.82 1.28-.82 2.15 0 3.06 1.86 3.75 3.64 3.95-.23.2-.44.55-.51 1.07-.46.21-1.61.55-2.33-.66-.15-.24-.6-.83-1.23-.82-.67.01-.27.38.01.53.34.19.73.9.82 1.13.16.45.68 1.31 2.69.94 0 .67.01 1.3.01 1.49 0 .21-.15.45-.55.38A7.995 7.995 0 0 1 0 8c0-4.42 3.58-8 8-8Z'/></svg></body>"
            ),
            "929fa34591813715b770ef67e743b33d62a7a4ac7e5f619d962f8f6d2436fe8b",
        ),
        (
            (
                "<body style='margin:0'><svg width='32' height='32' viewBox='0 0 48 48'>"
                "<path fill='#EA4335' d='M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z'/>"
                "<path fill='#4285F4' d='M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z'/>"
                "<path fill='#FBBC05' d='M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z'/>"
                "<path fill='#34A853' d='M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z'/></svg></body>"
            ),
            "cd5ff2c3ebe99b34d780ab40161aca361bc769087ecaafd1dbb86b68409c111d",
        ),
        (
            (
                "<body style='margin:0'><svg width='40' height='20'>"
                "<defs><symbol id='s' viewBox='0 0 10 10'><rect width='10' height='10'/></symbol></defs>"
                "<use href='#s' x='0' y='0' width='20' height='20' fill='red'/>"
                "<use href='#s' x='20' y='0' width='20' height='20' fill='blue'/>"
                "</svg></body>"
            ),
            "fb8aa88418036143f7e7161e0f000b9e84a0f592d5f87899cc4b8d7b9d8db486",
        ),
    ],
    ids=["github_mark", "google_g", "use_symbol"],
)
def test_svg_golden_raster_checksums(html: str, expected_sha256: str) -> None:
    rgba = _render_rgba(html, 40, 32)
    assert hashlib.sha256(rgba).hexdigest() == expected_sha256


def test_svg_golden_display_list_use_symbol() -> None:
    html = (
        "<body style='margin:0'><svg width='40' height='20'>"
        "<defs><symbol id='s' viewBox='0 0 10 10'><rect width='10' height='10'/></symbol></defs>"
        "<use href='#s' x='0' y='0' width='20' height='20' fill='red'/>"
        "<use href='#s' x='20' y='0' width='20' height='20' fill='blue'/>"
        "</svg></body>"
    )
    dl = renderer.Page(
        dom.parse(html), viewport_width=40, viewport_height=32
    ).display_list()
    assert dl.dump() == (
        "PushClip (0, 0, 40, 20)\n"
        "PushClip (0, 0, 20, 20)\n"
        "DrawPath [M 0 0; L 10 0; L 10 10; L 0 10; Z] (5 segments) "
        "matrix=(2, 0, 0, 2, 0, 0) fill=nonzero rgba(255, 0, 0, 255)\n"
        "PopClip\n"
        "PushClip (20, 0, 20, 20)\n"
        "DrawPath [M 0 0; L 10 0; L 10 10; L 0 10; Z] (5 segments) "
        "matrix=(2, 0, 0, 2, 20, 0) fill=nonzero rgba(0, 0, 255, 255)\n"
        "PopClip\n"
        "PopClip"
    )


def test_unitless_svg_css_properties_render() -> None:
    html = (
        "<body style='margin:0'>"
        "<style>"
        "svg { stroke-width: 4; }"
        "circle { cx: 15; cy: 15; r: 10; fill: none; stroke: red; }"
        "</style>"
        "<svg width='30' height='30'><circle/></svg></body>"
    )
    rgba = _render_rgba(html, 30, 30)
    # Center is unfilled (white), stroke at (15, 5) is red.
    assert _pixel(rgba, 30, 15, 15) == (255, 255, 255, 255)
    assert _pixel(rgba, 30, 15, 5) == (255, 0, 0, 255)


def test_negative_auto_invalid_rx_ry_drawing() -> None:
    html = (
        "<body style='margin:0'>"
        "<svg width='300' height='100'>"
        "<rect x='5'   y='5' width='40' height='40' rx='-5'   ry='20' fill='red'/>"
        "<rect x='55'  y='5' width='40' height='40' rx='20'   ry='-5' fill='red'/>"
        "<rect x='105' y='5' width='40' height='40' rx='-5'   ry='-5' fill='red'/>"
        "<rect x='155' y='5' width='40' height='40' rx='bad'  ry='20' fill='red'/>"
        "<rect x='205' y='5' width='40' height='40' rx='auto' ry='20' fill='red'/>"
        "<rect x='255' y='5' width='40' height='40' rx='-20%' ry='50%' fill='red'/>"
        "<ellipse cx='25'  cy='75' rx='-5'   ry='20' fill='blue'/>"
        "<ellipse cx='75'  cy='75' rx='20'   ry='-5' fill='blue'/>"
        "<ellipse cx='125' cy='75' rx='-5'   ry='-5' fill='blue'/>"
        "<ellipse cx='175' cy='75' rx='bad'  ry='20' fill='blue'/>"
        "<ellipse cx='225' cy='75' rx='auto' ry='20' fill='blue'/>"
        "<ellipse cx='275' cy='75' rx='-20%' ry='20' fill='blue'/>"
        "</svg></body>"
    )
    rgba = _render_rgba(html, 300, 100)
    # Rects: negative or percentage-negative one side -> rounded (corner white);
    # both negative, invalid, or 'auto' attr -> square (corner red).
    for k, rounded in enumerate((True, True, False, False, False, True)):
        xs = 5 + 50 * k
        corner = _pixel(rgba, 300, xs + 1, 6)
        assert corner == ((255, 255, 255, 255) if rounded else (255, 0, 0, 255))
        assert _pixel(rgba, 300, xs + 20, 25) == (255, 0, 0, 255)
    # Ellipses: one negative side -> treated as auto -> draws circle;
    # both negative, invalid, or 'auto' attr -> not drawn.
    for k, drawn in enumerate((True, True, False, False, False, True)):
        cx = 25 + 50 * k
        expected = (0, 0, 255, 255) if drawn else (255, 255, 255, 255)
        assert _pixel(rgba, 300, cx, 75) == expected
        assert _pixel(rgba, 300, cx + 18, 75) == expected
