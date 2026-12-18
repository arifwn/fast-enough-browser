"""Tests for CSS Flexbox 1 (renderer step 3)."""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.renderer.boxes import BlockBox, ReplacedBox, TextBox, build_box_tree
from fastenough.renderer.images import Image


def _build_tree(html: str, css_text: str = "", *, image_loader=None):
    doc = dom.parse(
        f"<!DOCTYPE html><html><head><style>{css_text}</style></head><body>{html}</body></html>"
    )
    sheets = css.document_stylesheets(doc)
    resolver = css.StyleResolver(author=sheets)
    return build_box_tree(doc, resolver, image_loader=image_loader)


def _find_first(root: BlockBox, tag: str) -> BlockBox:
    stack = [root]
    while stack:
        box = stack.pop()
        if box.element is not None and box.element.local_name == tag:
            assert isinstance(box, BlockBox)
            return box
        stack.extend(reversed(box.children))
    raise AssertionError(f"Missing <{tag}>")


def test_box_tree_flex_and_inline_flex_containers():
    root = _build_tree(
        '<div id="f" style="display:flex"><span id="a">A</span></div>'
        '<span id="inf" style="display:inline-flex"><b>B</b></span>'
    )
    body = _find_first(root, "body")
    f_box = body.children[0]
    assert isinstance(f_box, BlockBox)
    assert f_box.is_flex is True
    assert f_box.is_inline_block is False
    assert len(f_box.flex_items) == 1
    assert f_box.flex_items[0].is_flex_item is True

    # inline-flex inside block is wrapped in an anonymous block and is_inline_block=True.
    anon = body.children[1]
    assert isinstance(anon, BlockBox)
    inf_box = anon.children[0]
    assert isinstance(inf_box, BlockBox)
    assert inf_box.is_flex is True
    assert inf_box.is_inline_block is True
    assert len(inf_box.flex_items) == 1
    assert inf_box.flex_items[0].is_flex_item is True


def test_box_tree_anonymous_text_items_and_whitespace_discarded():
    root = _build_tree(
        '<div id="f" style="display:flex">\n  hello \n  <div>item</div>\n  world\n</div>'
    )
    f_box = _find_first(root, "div")
    assert len(f_box.flex_items) == 3
    assert all(item.is_flex_item for item in f_box.flex_items)
    assert isinstance(f_box.flex_items[0], BlockBox)
    assert f_box.flex_items[0].is_anonymous is True
    assert isinstance(f_box.flex_items[0].children[0], TextBox)
    assert "hello" in f_box.flex_items[0].children[0].text
    assert f_box.flex_items[1].is_anonymous is False
    assert f_box.flex_items[2].is_anonymous is True


def test_box_tree_pseudo_elements_contents_float_ignored_and_abspos_excluded():
    root = _build_tree(
        '<div id="f" style="display:flex">'
        '<div id="fl" style="float:left">fl</div>'
        '<div id="abs" style="position:absolute">abs</div>'
        '<div id="cnt" style="display:contents"><span>c1</span><span>c2</span></div>'
        "</div>",
        "#f::before { content: 'pre'; } #f::after { content: 'post'; }",
    )
    f_box = _find_first(root, "div")
    # flex_items: ::before, #fl, c1, c2, ::after (abs is excluded).
    assert len(f_box.flex_items) == 5
    assert f_box.flex_items[0].pseudo_element == "::before"
    fl = f_box.flex_items[1]
    assert fl.is_float is False
    assert fl.is_flex_item is True
    assert all(not item.is_abs_pos for item in f_box.flex_items)
    abs_boxes = [c for c in f_box.children if c.is_abs_pos]
    assert len(abs_boxes) == 1
    assert abs_boxes[0].is_flex_item is False
    assert f_box.flex_items[-1].pseudo_element == "::after"


def test_box_tree_img_replaced_and_alt_flex_items():
    img = Image(10, 10, b"\x00" * (10 * 10 * 4))
    root = _build_tree(
        '<div id="f" style="display:flex">'
        '<img src="ok.png">'
        '<img src="missing.png" alt="fallback">'
        "</div>",
        image_loader=lambda src: img if src == "ok.png" else None,
    )
    f_box = _find_first(root, "div")
    assert len(f_box.flex_items) == 2
    assert isinstance(f_box.flex_items[0], ReplacedBox)
    assert f_box.flex_items[0].is_flex_item is True
    assert f_box.flex_items[0].is_block is True
    assert isinstance(f_box.flex_items[1], BlockBox)
    assert f_box.flex_items[1].is_flex_item is True


def test_box_tree_order_sorting_stable_and_z_index_stacking():
    root = _build_tree(
        '<div id="f" style="display:flex">'
        '<div id="a" style="order: 2">a</div>'
        '<div id="b" style="order: -1; z-index: 3">b</div>'
        '<div id="c" style="order: 2">c</div>'
        '<div id="d">d</div>'
        "</div>"
    )
    f_box = _find_first(root, "div")
    ids = [item.element.get_attribute("id") for item in f_box.flex_items]
    assert ids == ["b", "d", "a", "c"]
    assert f_box.flex_items[0].has_stacking is True
    assert f_box.has_stacking is True


# --- Phase 2 & 3: Single-line and multi-line flex layout ----------------------

from fastenough.renderer.fonts.metrics import TextMetrics
from fastenough.renderer.layout.block import layout_block_tree
from fastenough.renderer.page import Page


class _FixedMeasurer:
    """Deterministic 8x16 px measurer for exact CSS px tests."""

    def measure_width(self, text: str, style) -> float:
        return len(text) * 8.0

    def space_width(self, style) -> float:
        return 8.0

    def line_height(self, style) -> float:
        return 16.0

    def font_metrics(self, style) -> TextMetrics:
        return TextMetrics(width=8.0, height=16.0, ascent=12.0, descent=4.0)

    def snap_inline(self, value: float) -> float:
        return value

    def snap_block(self, value: float) -> float:
        return value


_MEASURER = _FixedMeasurer()


def _layout(
    html: str, css_text: str = "", *, width: float = 400.0, height: float = 300.0
):
    full_css = "body { margin: 0; } " + css_text
    doc = dom.parse(
        f"<!DOCTYPE html><html><head><style>{full_css}</style></head><body>{html}</body></html>"
    )
    sheets = css.document_stylesheets(doc)
    resolver = css.StyleResolver(author=sheets)
    root = build_box_tree(doc, resolver)
    layout_block_tree(root, width, _MEASURER, viewport_height=height)
    return root


def _by_id(root: BlockBox, el_id: str):
    stack = [root]
    while stack:
        b = stack.pop()
        if (
            b.element is not None
            and hasattr(b.element, "get_attribute")
            and b.element.get_attribute("id") == el_id
        ):
            return b
        stack.extend(reversed(b.children))
    raise AssertionError(f"Missing #{el_id}")


def test_flex_directions_and_rtl():
    for fdir, wdir, xs in [
        ("row", "ltr", (0.0, 50.0)),
        ("row-reverse", "ltr", (350.0, 300.0)),
        ("row", "rtl", (350.0, 300.0)),
        ("row-reverse", "rtl", (0.0, 50.0)),
    ]:
        root = _layout(
            f'<div style="display:flex;width:400px;flex-direction:{fdir};direction:{wdir}">'
            '<div id="a" style="width:50px;height:20px"></div>'
            '<div id="b" style="width:50px;height:20px"></div>'
            "</div>"
        )
        assert _by_id(root, "a").border_box.x == xs[0]
        assert _by_id(root, "b").border_box.x == xs[1]

    root_col = _layout(
        '<div style="display:flex;width:200px;height:100px;flex-direction:column">'
        '<div id="a" style="height:20px"></div>'
        '<div id="b" style="height:30px"></div>'
        "</div>"
    )
    assert _by_id(root_col, "a").border_box.y == 0.0
    assert _by_id(root_col, "b").border_box.y == 20.0
    assert _by_id(root_col, "a").border_box.width == 200.0

    root_col_rev = _layout(
        '<div style="display:flex;width:200px;height:100px;flex-direction:column-reverse">'
        '<div id="a" style="height:20px"></div>'
        '<div id="b" style="height:30px"></div>'
        "</div>"
    )
    assert _by_id(root_col_rev, "a").border_box.y == 80.0
    assert _by_id(root_col_rev, "b").border_box.y == 50.0


def test_flex_grow_shrink_freeze_and_factor_below_one():
    # Grow with max-width clamping: free=300, a caps at 100 (+50), b gets remaining 250 -> 300.
    root = _layout(
        '<div style="display:flex;width:400px">'
        '<div id="a" style="flex:1 0 50px;max-width:100px;height:20px"></div>'
        '<div id="b" style="flex:1 0 50px;height:20px"></div>'
        "</div>"
    )
    assert _by_id(root, "a").border_box.width == 100.0
    assert _by_id(root, "b").border_box.width == 300.0

    # Shrink scaled by base size: 200 and 400 in 300px (overflow 300).
    # Scaled weights: 1*200=200, 1*400=400 (1:2) -> shrink 100 and 200 -> 100 and 200.
    root_sh = _layout(
        '<div style="display:flex;width:300px">'
        '<div id="a" style="flex:0 1 200px;height:20px"></div>'
        '<div id="b" style="flex:0 1 400px;height:20px"></div>'
        "</div>"
    )
    assert _by_id(root_sh, "a").border_box.width == 100.0
    assert _by_id(root_sh, "b").border_box.width == 200.0

    # Sum of flex factors < 1: free=200, flex-grow=0.25 -> grows by 50 (total 250).
    root_lt1 = _layout(
        '<div style="display:flex;width:400px">'
        '<div id="a" style="flex-grow:0.25;flex-basis:200px;height:20px"></div>'
        "</div>"
    )
    assert _by_id(root_lt1, "a").border_box.width == 250.0


def test_flex_basis_content_pct_border_box_and_auto_min_size():
    # Long word in row item: automatic minimum size prevents shrinking below word width (80px),
    # whereas overflow: hidden sets automatic minimum size to 0.
    root = _layout(
        '<div style="display:flex;width:100px">'
        '<div id="a" style="flex:0 1 80px">abcdefghij</div>'
        '<div id="b" style="flex:0 1 80px">x</div>'
        "</div>"
    )
    assert _by_id(root, "a").border_box.width == 80.0
    assert _by_id(root, "b").border_box.width == 20.0

    root_ov = _layout(
        '<div style="display:flex;width:100px">'
        '<div id="a" style="flex:0 1 80px;overflow:hidden">abcdefghij</div>'
        '<div id="b" style="flex:0 1 80px">x</div>'
        "</div>"
    )
    assert _by_id(root_ov, "a").border_box.width == 50.0
    assert _by_id(root_ov, "b").border_box.width == 50.0

    # box-sizing: border-box with flex-basis: 100px and padding 10px -> border_box 100px.
    root_bb = _layout(
        '<div style="display:flex;width:200px">'
        '<div id="a" style="box-sizing:border-box;flex:0 0 100px;padding:10px;height:40px"></div>'
        "</div>"
    )
    assert _by_id(root_bb, "a").border_box.width == 100.0
    assert _by_id(root_bb, "a").content_box.width == 80.0


def test_justify_content_and_auto_margins():
    for jc, expected_xs in [
        ("flex-start", (0.0, 50.0)),
        ("flex-end", (300.0, 350.0)),
        ("center", (150.0, 200.0)),
        ("space-between", (0.0, 350.0)),
        ("space-around", (75.0, 275.0)),
        ("space-evenly", (100.0, 250.0)),
    ]:
        root = _layout(
            f'<div style="display:flex;width:400px;justify-content:{jc}">'
            '<div id="a" style="width:50px;height:20px"></div>'
            '<div id="b" style="width:50px;height:20px"></div>'
            "</div>"
        )
        assert (
            _by_id(root, "a").border_box.x,
            _by_id(root, "b").border_box.x,
        ) == expected_xs

    # Auto margin absorbs free space before justify-content.
    root_am = _layout(
        '<div style="display:flex;width:400px;justify-content:center">'
        '<div id="a" style="width:50px;height:20px"></div>'
        '<div id="b" style="width:50px;height:20px;margin-left:auto"></div>'
        "</div>"
    )
    assert _by_id(root_am, "a").border_box.x == 0.0
    assert _by_id(root_am, "b").border_box.x == 350.0


def test_align_items_self_baseline_and_safe_overflow():
    root = _layout(
        '<div style="display:flex;width:400px;height:100px;align-items:center">'
        '<div id="st" style="width:40px;align-self:stretch"></div>'
        '<div id="fs" style="width:40px;height:20px;align-self:flex-start"></div>'
        '<div id="fe" style="width:40px;height:20px;align-self:flex-end"></div>'
        '<div id="ce" style="width:40px;height:20px"></div>'
        "</div>"
    )
    assert _by_id(root, "st").border_box.height == 100.0
    assert _by_id(root, "fs").border_box.y == 0.0
    assert _by_id(root, "fe").border_box.y == 80.0
    assert _by_id(root, "ce").border_box.y == 40.0

    # Safe center prevents negative overflow on start side.
    root_safe = _layout(
        '<div style="display:flex;width:100px;height:40px;align-items:safe center">'
        '<div id="a" style="width:40px;height:80px"></div>'
        "</div>"
    )
    assert _by_id(root_safe, "a").border_box.y == 0.0

    # Baseline alignment in a row.
    root_bl = _layout(
        '<div style="display:flex;width:300px;align-items:baseline">'
        '<div id="a" style="width:50px;padding-top:10px">a</div>'
        '<div id="b" style="width:50px">b</div>'
        "</div>"
    )
    assert _by_id(root_bl, "a").border_box.y == 0.0
    assert _by_id(root_bl, "b").border_box.y == 10.0


def test_definite_sizes_and_ifc_isolation():
    # §9.8: stretched item in fixed-height row and flex:1 item in column resolve %-height children.
    root = _layout(
        '<div style="display:flex;width:200px;height:100px">'
        '<div id="item" style="width:100px"><div id="pct" style="height:50%"></div></div>'
        "</div>"
    )
    assert _by_id(root, "item").border_box.height == 100.0
    assert _by_id(root, "pct").border_box.height == 50.0

    # Independent formatting context: margins do not collapse and float stays inside item.
    root_ifc = _layout(
        '<div style="display:flex;flex-direction:column;width:200px;margin-top:10px">'
        '<div id="a" style="margin-top:20px;margin-bottom:20px">'
        '<div style="float:left;width:50px;height:40px"></div>'
        "</div>"
        '<div id="b" style="margin-top:15px;height:10px"></div>'
        "</div>"
    )
    assert _by_id(root_ifc, "a").border_box.y == 30.0
    assert _by_id(root_ifc, "a").border_box.height == 40.0
    assert _by_id(root_ifc, "b").border_box.y == 105.0


def test_multiline_wrap_wrap_reverse_gaps_and_align_content():
    root = _layout(
        '<div style="display:flex;flex-wrap:wrap;width:220px;height:150px;'
        'column-gap:20px;row-gap:10px;align-content:space-between">'
        '<div id="a" style="width:100px;height:30px"></div>'
        '<div id="b" style="width:100px;height:30px"></div>'
        '<div id="c" style="width:100px;height:30px"></div>'
        "</div>"
    )
    # a + 20 + b = 220 -> fits on line 1; c wraps to line 2.
    assert _by_id(root, "a").border_box.x == 0.0
    assert _by_id(root, "b").border_box.x == 120.0
    assert _by_id(root, "c").border_box.x == 0.0
    assert _by_id(root, "a").border_box.y == 0.0
    assert _by_id(root, "c").border_box.y == 120.0

    # wrap-reverse flips cross axis.
    root_wr = _layout(
        '<div style="display:flex;flex-wrap:wrap-reverse;width:150px;height:100px;'
        'align-content:flex-start">'
        '<div id="a" style="width:100px;height:30px"></div>'
        '<div id="b" style="width:100px;height:30px"></div>'
        "</div>"
    )
    assert _by_id(root_wr, "a").border_box.y == 70.0
    assert _by_id(root_wr, "b").border_box.y == 40.0


# --- Phase 4: Intrinsic sizes, baselines, abspos children, painting, text ---

import base64
import subprocess
import sys

from fastenough.renderer.backends.raster import RasterBackend
from fastenough.renderer.backends.text import TextBackend
from fastenough.renderer.display_list import DrawText
from fastenough.renderer.fonts.metrics import CellMeasurer
from fastenough.renderer.images import encode_png
from fastenough.renderer.layout.intrinsic import compute_intrinsic_sizes


def test_flex_intrinsic_sizes_in_shrink_to_fit_contexts():
    # inline-flex shrink-to-fit width = sum of items' max-content + column-gap.
    root = _layout(
        '<div style="width:400px">'
        '<div id="inf" style="display:inline-flex;column-gap:10px">'
        '<div style="width:30px;height:10px"></div>'
        '<div style="width:50px;height:10px"></div>'
        "</div></div>"
    )
    inf = _by_id(root, "inf")
    assert inf.border_box.width == 90.0

    # Column flex intrinsic size = max of children.
    root_col = _layout(
        '<div style="width:400px">'
        '<div id="infc" style="display:inline-flex;flex-direction:column">'
        '<div style="width:30px;height:10px"></div>'
        '<div style="width:70px;height:10px"></div>'
        "</div></div>"
    )
    assert _by_id(root_col, "infc").border_box.width == 70.0

    # Wrapped row min-content is largest item; nowrap min-content is sum.
    wrap_tree = _build_tree(
        '<div id="w" style="display:flex;flex-wrap:wrap">'
        '<div style="flex:0 0 40px"></div>'
        '<div style="flex:0 0 60px"></div>'
        "</div>"
        '<div id="nw" style="display:flex;flex-wrap:nowrap">'
        '<div style="flex:0 0 40px"></div>'
        '<div style="flex:0 0 60px"></div>'
        "</div>"
    )
    intr_w = compute_intrinsic_sizes(_by_id(wrap_tree, "w"), _MEASURER)
    intr_nw = compute_intrinsic_sizes(_by_id(wrap_tree, "nw"), _MEASURER)
    assert intr_w.min_content == 60.0
    assert intr_w.max_content == 100.0
    assert intr_nw.min_content == 100.0
    assert intr_nw.max_content == 100.0


def test_inline_flex_baseline_alignment():
    root = _layout(
        '<div style="width:300px">'
        "<span>text</span>"
        '<span id="inf" style="display:inline-flex;padding-top:10px">'
        "<div>hi</div>"
        "</span></div>"
    )
    inf = _by_id(root, "inf")
    # Text line baseline is 12; inline-flex first baseline is 10 + 12 = 22,
    # so inline-flex shifts up / text shifts down to align baselines.
    assert inf.border_box.y == 0.0


def test_abspos_child_static_position_in_flex_container():
    root = _layout(
        '<div style="display:flex;position:relative;width:200px;height:100px;'
        'justify-content:center;align-items:center">'
        '<div id="ab" style="position:absolute;width:40px;height:20px"></div>'
        "</div>"
    )
    ab = _by_id(root, "ab")
    assert ab.border_box.x == 80.0
    assert ab.border_box.y == 40.0


def test_flex_paint_order_and_z_index_stacking():
    doc = dom.parse(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex;width:200px'>"
        "<div style='width:50px;height:20px;order:2;z-index:1'>two</div>"
        "<div style='width:50px;height:20px;order:1;z-index:5'>one</div>"
        "<div style='width:50px;height:20px;order:3'>three</div>"
        "</div></body></html>"
    )
    page = Page(doc, viewport_width=200.0, viewport_height=100.0)
    dl = page.display_list(width=200.0, measurer=_MEASURER)
    texts = [cmd.text for cmd in dl if isinstance(cmd, DrawText)]
    # Paint order: three (z:auto, step 6), two (z:1, step 8), one (z:5, step 8).
    assert texts == ["three", "two", "one"]


def test_text_mode_cumulative_snapping_and_navbar():
    # 3 flex:1 items in 79 columns -> widths 26 + 27 + 26 = 79 without drift.
    doc = dom.parse(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex;width:79ch'>"
        "<div style='flex:1'>A</div>"
        "<div style='flex:1'>B</div>"
        "<div style='flex:1'>C</div>"
        "</div></body></html>"
    )
    page = Page(doc, viewport_width=79.0 * 8.0, viewport_height=24.0 * 16.0)
    root = page.layout(width=79.0 * 8.0, measurer=CellMeasurer())
    items = root.children[0].children[0].flex_items
    widths = [it.border_box.width / 8.0 for it in items]
    assert sum(widths) == 79.0
    assert widths == [26.0, 27.0, 26.0]

    nav_doc = dom.parse(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<nav style='display:flex;gap:1em'>"
        "<a href='#a'>Home</a><a href='#b'>Docs</a><a href='#c'>About</a>"
        "</nav></body></html>"
    )
    grid = TextBackend(columns=40).render(Page(nav_doc, viewport_width=40.0))
    assert grid.to_string().splitlines()[0].rstrip() == "Home  Docs  About"


# --- Complete-page golden tests for common flex patterns --------------------


def _render_both(
    html: str, width: float = 400.0, height: float = 300.0, cols: int = 60
):
    doc = dom.parse(html)
    page = Page(doc, viewport_width=width, viewport_height=height)
    root = page.layout(width=width, measurer=_MEASURER)
    dl = page.display_list(width=width, measurer=_MEASURER)
    rb = RasterBackend(width=int(width), height=int(height))
    rb.draw(dl)
    img = rb.to_image()
    text = TextBackend(columns=cols).render(page).to_string()
    return root, img, text


def test_golden_navbar_logo_left_links_right():
    root, img, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<nav style='display:flex;align-items:center;height:40px;background:#222;color:#fff'>"
        "<div id='logo' style='width:60px;height:20px'>LOGO</div>"
        "<a id='l1' href='#1' style='margin-left:auto;width:40px;height:20px'>Docs</a>"
        "<a id='l2' href='#2' style='width:40px;height:20px'>Blog</a>"
        "</nav></body></html>"
    )
    assert _by_id(root, "logo").border_box.x == 0.0
    assert _by_id(root, "logo").border_box.y == 10.0
    assert _by_id(root, "l1").border_box.x == 320.0
    assert _by_id(root, "l2").border_box.x == 360.0
    assert img.width == 400
    assert "LOGO" in text
    assert "Docs" in text
    assert "Blog" in text
    assert len(text.strip().splitlines()) == 1


def test_golden_centered_box():
    root, img, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex;justify-content:center;align-items:center;height:100vh'>"
        "<div id='box' style='width:100px;height:60px;background:#08c'>Hi</div>"
        "</div></body></html>"
    )
    bb = _by_id(root, "box").border_box
    assert (bb.x, bb.y, bb.width, bb.height) == (150.0, 120.0, 100.0, 60.0)
    assert img.height == 300
    assert "Hi" in text


def test_golden_sticky_footer():
    root, _, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex;flex-direction:column;min-height:100vh'>"
        "<header style='height:40px'>Header</header>"
        "<main id='m' style='flex:1'>Main</main>"
        "<footer id='f' style='height:30px'>Footer</footer>"
        "</div></body></html>"
    )
    assert _by_id(root, "m").border_box.height == 230.0
    assert _by_id(root, "f").border_box.y == 270.0
    assert "Footer" in text


def test_golden_holy_grail_layout():
    root, _, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex;flex-direction:column;min-height:100vh'>"
        "<header id='h' style='height:30px'>Top</header>"
        "<div style='display:flex;flex:1'>"
        "<nav id='n' style='width:80px'>Nav</nav>"
        "<main id='m' style='flex:1'>Content</main>"
        "<aside id='a' style='width:60px'>Side</aside>"
        "</div>"
        "<footer id='f' style='height:20px'>Bot</footer>"
        "</div></body></html>"
    )
    assert _by_id(root, "n").border_box.x == 0.0
    assert _by_id(root, "m").border_box.x == 80.0
    assert _by_id(root, "m").border_box.width == 260.0
    assert _by_id(root, "a").border_box.x == 340.0
    assert _by_id(root, "m").border_box.height == 250.0
    assert _by_id(root, "f").border_box.y == 280.0
    assert "Nav" in text
    assert "Content" in text
    assert "Side" in text


def test_golden_card_grid_wrap_gap():
    root, _, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex;flex-wrap:wrap;gap:10px;width:430px'>"
        "<div id='c1' style='flex:1 1 200px;height:40px'>Card1</div>"
        "<div id='c2' style='flex:1 1 200px;height:40px'>Card2</div>"
        "<div id='c3' style='flex:1 1 200px;height:40px'>Card3</div>"
        "</div></body></html>",
        width=430.0,
    )
    assert _by_id(root, "c1").border_box.width == 210.0
    assert _by_id(root, "c2").border_box.x == 220.0
    assert _by_id(root, "c3").border_box.y == 50.0
    assert _by_id(root, "c3").border_box.width == 430.0
    assert "Card1" in text
    assert "Card2" in text
    assert "Card3" in text


def test_golden_media_object():
    png = encode_png(32, 32, b"\x00\x80\xff\xff" * (32 * 32))
    url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    root, _, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex;gap:12px;align-items:flex-start'>"
        f"<img id='pic' src='{url}' width='32' height='32'>"
        "<div id='body' style='flex:1'>Media text</div>"
        "</div></body></html>"
    )
    assert _by_id(root, "pic").border_box.width == 32.0
    assert _by_id(root, "body").border_box.x == 44.0
    assert _by_id(root, "body").border_box.width == 356.0
    assert "Media text" in text


def test_golden_equal_height_columns():
    root, _, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex'>"
        "<div id='c1' style='flex:1;height:auto'>a</div>"
        "<div id='c2' style='flex:1;height:80px'>b</div>"
        "</div></body></html>"
    )
    assert _by_id(root, "c1").border_box.height == 80.0
    assert _by_id(root, "c2").border_box.height == 80.0
    assert "a" in text
    assert "b" in text


def test_golden_inline_flex_button_group():
    root, _, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<p style='margin:0'>Actions: "
        "<span id='bg' style='display:inline-flex;gap:8px'>"
        "<span id='b1' style='padding:4px'>OK</span>"
        "<span id='b2' style='padding:4px'>Cancel</span>"
        "</span></p></body></html>"
    )
    bg = _by_id(root, "bg")
    assert bg.is_inline_block is True
    assert _by_id(root, "b2").border_box.x > _by_id(root, "b1").border_box.right
    assert "Actions:" in text
    assert "OK" in text
    assert "Cancel" in text


def test_golden_space_between_and_order():
    root, _, text = _render_both(
        "<!DOCTYPE html><html><body style='margin:0'>"
        "<div style='display:flex;justify-content:space-between;width:300px'>"
        "<div id='a' style='order:3;width:40px;height:20px'>3rd</div>"
        "<div id='b' style='order:1;width:40px;height:20px'>1st</div>"
        "<div id='c' style='order:2;width:40px;height:20px'>2nd</div>"
        "</div></body></html>"
    )
    assert _by_id(root, "b").border_box.x == 0.0
    assert _by_id(root, "c").border_box.x == 130.0
    assert _by_id(root, "a").border_box.x == 260.0
    assert "1st" in text
    assert "2nd" in text
    assert "3rd" in text


@pytest.mark.slow
def test_random_flex_pages_terminate_in_subprocess() -> None:
    script = """
import random
from fastenough import dom, renderer
from fastenough.renderer.backends.raster import RasterBackend
from fastenough.renderer.backends.text import TextBackend
from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer

rng = random.Random(20261211)
dirs = ["row", "row-reverse", "column", "column-reverse"]
wraps = ["nowrap", "wrap", "wrap-reverse"]
jcs = ["flex-start", "flex-end", "center", "space-between", "space-around", "space-evenly"]
als = ["stretch", "flex-start", "flex-end", "center", "baseline"]
bm = BitmapFontMeasurer()

for _ in range(60):
    parts = ['<body style="margin:0">']
    for i in range(4):
        fd = rng.choice(dirs)
        fw = rng.choice(wraps)
        jc = rng.choice(jcs)
        ai = rng.choice(als)
        h = rng.choice(["auto", "80px", "50%"])
        parts.append(
            f'<div style="display:flex;flex-direction:{fd};flex-wrap:{fw};'
            f'justify-content:{jc};align-items:{ai};height:{h};gap:4px;'
            f'position:{rng.choice(["static", "relative"])};'
            f'overflow:{rng.choice(["visible", "hidden"])}">'
        )
        for j in range(4):
            fl = rng.choice(["0 1 auto", "1 1 0px", "0 0 40px", "2 1 30px"])
            ord_v = rng.choice([-1, 0, 1, 2])
            parts.append(
                f'<div style="flex:{fl};order:{ord_v};z-index:{rng.choice(["auto", "1"])};'
                f'margin-left:{rng.choice(["0px", "auto"])}">item{i}{j}'
                f'<span style="float:left">f</span></div>'
            )
        parts.append('<b style="position:absolute;width:10px;height:10px">x</b></div>')
    parts.append("</body>")
    page = renderer.Page(dom.parse("".join(parts)), viewport_width=320.0, viewport_height=240.0)
    for w in (80.0, 320.0):
        dl = page.display_list(width=w, measurer=bm)
        rb = RasterBackend(width=int(w), height=240)
        rb.draw(dl)
        rb.to_image()
        TextBackend(columns=40).render(page)
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
