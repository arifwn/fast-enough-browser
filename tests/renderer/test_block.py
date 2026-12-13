"""Tests for block layout, box geometry, margin collapsing, and media queries."""

from __future__ import annotations

import pytest

from fastenough import css, dom, renderer
from fastenough.renderer.fonts.metrics import CellMeasurer
from fastenough.renderer.geometry import Rect


def _layout_80(html: str) -> renderer.BlockBox:
    doc = dom.parse(html)
    page = renderer.Page(doc)
    return page.layout(width=640.0, measurer=CellMeasurer())


def test_body_border_box_at_80_columns() -> None:
    root = _layout_80("<!DOCTYPE html><p>hello</p>")
    body = root.children[0]
    assert body.border_box == Rect(8.0, 16.0, 624.0, 16.0)
    assert body.margin.left == 8.0
    assert body.margin.right == 8.0
    assert body.margin.top == 16.0
    assert body.margin.bottom == 16.0


def test_centered_fifty_percent_block() -> None:
    html = """
    <style>
      body { margin: 0; }
      .box { width: 50%; margin-left: auto; margin-right: auto; height: 32px; }
    </style>
    <div class="box"></div>
    """
    root = _layout_80(html)
    div = root.children[0].children[0]
    assert div.border_box == Rect(160.0, 0.0, 320.0, 32.0)


def test_box_sizing_and_min_max_width_height() -> None:
    html = """<!DOCTYPE html>
    <style>
      body { margin: 0; }
      .bb { box-sizing: border-box; width: 200px; padding: 16px; height: 64px; }
      .mm { width: 400px; max-width: 240px; min-height: 48px; }
      .pct-auto { height: 50%; }
      .parent-def { height: 128px; }
      .pct-def { height: 50%; }
    </style>
    <div class="bb"></div>
    <div class="mm"></div>
    <div class="pct-auto"></div>
    <div class="parent-def"><div class="pct-def"></div></div>
    """
    root = _layout_80(html)
    bb, mm, pct_auto, parent_def = root.children[0].children
    assert bb.border_box.width == 200.0
    assert bb.content_box.width == 168.0
    assert bb.border_box.height == 64.0
    assert mm.border_box.width == 240.0
    assert mm.border_box.height == 48.0
    assert pct_auto.border_box.height == 0.0
    assert parent_def.children[0].border_box.height == 64.0


@pytest.mark.parametrize(
    ("name", "style_and_body", "expected_y"),
    [
        (
            "adjacent_siblings_pos",
            "<div style='height:16px;margin-bottom:32px'></div><div id='t' style='height:16px;margin-top:16px'></div>",
            48.0,
        ),
        (
            "adjacent_siblings_pos_neg",
            "<div style='height:16px;margin-bottom:32px'></div><div id='t' style='height:16px;margin-top:-16px'></div>",
            32.0,
        ),
        (
            "adjacent_siblings_neg_neg",
            "<div style='height:16px;margin-bottom:-16px'></div><div id='t' style='height:16px;margin-top:-32px'></div>",
            -16.0,
        ),
        (
            "parent_first_child_collapses",
            "<div style='margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            32.0,
        ),
        (
            "parent_padding_prevents_collapse",
            "<div style='margin-top:16px;padding-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            64.0,
        ),
        (
            "empty_block_collapses_through",
            "<div style='height:16px;margin-bottom:16px'></div><div style='margin-top:32px;margin-bottom:48px'></div><div id='t' style='height:16px;margin-top:16px'></div>",
            64.0,
        ),
        (
            "bfc_flow_root_stops_child_collapse",
            "<div style='display:flow-root;margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            48.0,
        ),
        (
            "bfc_overflow_hidden_stops_child_collapse",
            "<div style='overflow:hidden;margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            48.0,
        ),
        (
            "bfc_overflow_auto_stops_child_collapse",
            "<div style='overflow:auto;margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            48.0,
        ),
        (
            "bfc_overflow_scroll_stops_child_collapse",
            "<div style='overflow:scroll;margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            48.0,
        ),
        (
            "overflow_clip_does_not_establish_bfc",
            "<div style='overflow:clip;margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            32.0,
        ),
        (
            "bfc_flex_stops_child_collapse",
            "<div style='display:flex;margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            48.0,
        ),
        (
            "bfc_grid_stops_child_collapse",
            "<div style='display:grid;margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            48.0,
        ),
        (
            "bfc_table_stops_child_collapse",
            "<div style='display:table;margin-top:16px'><div id='t' style='height:16px;margin-top:32px'></div></div>",
            48.0,
        ),
        (
            "bfc_siblings_still_collapse",
            "<div style='display:flow-root;height:16px;margin-bottom:32px'></div><div id='t' style='display:flow-root;height:16px;margin-top:16px'></div>",
            48.0,
        ),
        (
            "bfc_bottom_margin_does_not_collapse_with_child",
            "<div style='display:flow-root;margin-bottom:16px'><div style='height:16px;margin-bottom:32px'></div></div><div id='t' style='height:16px;margin-top:0'></div>",
            64.0,
        ),
    ],
)
def test_margin_collapsing_cases(
    name: str, style_and_body: str, expected_y: float
) -> None:
    html = f"<style>body {{ margin: 0; }}</style>{style_and_body}"
    root = _layout_80(html)
    # Find #t iteratively
    target = None
    stack = [root]
    while stack:
        b = stack.pop()
        if b.element is not None and b.element.get_attribute("id") == "t":
            target = b
            break
        stack.extend(c for c in b.children if isinstance(c, renderer.BlockBox))
    assert target is not None, name
    assert target.border_box.y == expected_y


def test_media_query_uses_text_backend_width_not_viewport_width() -> None:
    html = """<!DOCTYPE html>
    <style>
      body { margin: 0; }
      p { color: black; }
      @media (max-width: 700px) {
        p { background-color: #ff0000; }
      }
    </style>
    <p>hi</p>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=1024)
    # 1024px layout does NOT match max-width: 700px
    root_1024 = page.layout()
    p_1024 = root_1024.children[0].children[0]
    assert p_1024.style["background-color"].alpha == 0.0

    # 80-column TextBackend (640px) DOES match max-width: 700px
    # (<p> starts at row 1 due to default 16px top margin)
    grid = renderer.TextBackend(columns=80).render(page)
    assert grid.rows[1][0].bg == (255, 0, 0)


def test_caller_supplied_resolver_is_used_for_every_width() -> None:
    html = (
        "<style>@media (max-width: 700px) { p { margin-left: 32px; } }</style><p>hi</p>"
    )
    doc = dom.parse(html)
    # Resolver built at 1024px width
    resolver = css.StyleResolver(
        user_agent=css.default_stylesheet(),
        author=css.document_stylesheets(doc),
        viewport=(1024, 720),
    )
    page = renderer.Page(doc, viewport_width=1024, resolver=resolver)
    grid = renderer.TextBackend(columns=80).render(page)
    # Because caller resolver was at 1024px, margin-left: 32px did not match
    assert grid.to_string() == "\n hi"


def test_calc_height_with_percentage_on_auto_height_parent() -> None:
    doc = dom.parse(
        "<!DOCTYPE html><style>body{margin:0}</style><div style='height:calc(50% + 10px)'></div>"
    )
    root = renderer.Page(doc).layout(width=320.0)
    assert root.children[0].children[0].border_box.height == 0.0
