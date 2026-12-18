"""Tests for floats, ``clear``, paint order, intrinsic sizes, and text mode (step 2b)."""

from __future__ import annotations

import base64
import random
import time

import pytest

from fastenough import dom, renderer
from fastenough.renderer.display_list import DrawText, FillRect
from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer
from fastenough.renderer.fonts.metrics import CellMeasurer
from fastenough.renderer.images import encode_png


def _find_by_id(root: renderer.BlockBox, target_id: str) -> renderer.Box:
    stack: list[renderer.Box] = [root]
    while stack:
        box = stack.pop()
        if (
            box.element is not None
            and hasattr(box.element, "get_attribute")
            and box.element.get_attribute("id") == target_id
            and getattr(box, "pseudo_element", None) is None
        ):
            return box
        if isinstance(box, renderer.BlockBox):
            for line in box.lines:
                for frag in line.fragments:
                    if isinstance(frag.box, (renderer.BlockBox, renderer.ReplacedBox)):
                        stack.append(frag.box)
        stack.extend(box.children)
    raise AssertionError(f"Element #{target_id} not found")


def _png_data_url(width: int, height: int, rgba: tuple[int, int, int, int]) -> str:
    raw = encode_png(width, height, bytes(rgba) * (width * height))
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _layout(html: str, width: float = 400.0) -> tuple[renderer.Page, renderer.BlockBox]:
    doc = dom.parse(html)
    page = renderer.Page(doc)
    root = page.layout(width=width, measurer=BitmapFontMeasurer())
    return page, root


# ---------------------------------------------------------------------------
# CSS 2.2 §9.5.1 rules 1-9
# ---------------------------------------------------------------------------


def test_float_rules_1_to_4_left_and_right_edges() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div id="cb" style="margin: 10px; padding: 5px; width: 200px;">
          <div id="l1" style="float: left; width: 50px; height: 20px;"></div>
          <div id="l2" style="float: left; width: 60px; height: 30px;"></div>
          <div id="r1" style="float: right; width: 40px; height: 25px;"></div>
          <div id="r2" style="float: right; width: 30px; height: 15px;"></div>
        </div>
        """,
        width=400.0,
    )
    cb = _find_by_id(root, "cb")
    l1 = _find_by_id(root, "l1")
    l2 = _find_by_id(root, "l2")
    r1 = _find_by_id(root, "r1")
    r2 = _find_by_id(root, "r2")

    # Content box of #cb starts at (15, 15) and has width 200 (right=215).
    assert cb.content_box.x == 15.0
    assert cb.content_box.y == 15.0
    assert l1.border_box.x == 15.0
    assert l1.border_box.y == 15.0
    assert l2.border_box.x == 65.0
    assert l2.border_box.y == 15.0
    assert r1.border_box.x == 175.0
    assert r1.border_box.y == 15.0
    assert r2.border_box.x == 145.0
    assert r2.border_box.y == 15.0


def test_float_rule_3_and_7_wraps_down_when_no_room() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div style="width: 100px;">
          <div id="l1" style="float: left; width: 60px; height: 30px;"></div>
          <div id="r1" style="float: right; width: 60px; height: 20px;"></div>
        </div>
        """,
        width=200.0,
    )
    l1 = _find_by_id(root, "l1")
    r1 = _find_by_id(root, "r1")
    assert (l1.border_box.x, l1.border_box.y) == (0.0, 0.0)
    # 60 + 60 > 100, so r1 cannot fit beside l1 and moves below l1 (y=30).
    assert (r1.border_box.x, r1.border_box.y) == (40.0, 30.0)


def test_float_wider_than_containing_block_goes_to_edge() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div style="width: 100px; margin-left: 20px;">
          <div id="lw" style="float: left; width: 150px; height: 20px;"></div>
          <div id="rw" style="float: right; width: 150px; height: 20px;"></div>
        </div>
        """,
        width=300.0,
    )
    lw = _find_by_id(root, "lw")
    rw = _find_by_id(root, "rw")
    assert lw.border_box.x == 20.0
    assert lw.border_box.y == 0.0
    # rw doesn't fit beside lw, drops to y=20, still goes to right edge (120 - 150 = -30).
    assert rw.border_box.x == -30.0
    assert rw.border_box.y == 20.0


def test_float_rule_5_not_higher_than_earlier_float_top() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div style="width: 150px;">
          <div id="f1" style="float: left; width: 100px; height: 40px;"></div>
          <div id="f2" style="float: left; width: 100px; height: 20px;"></div>
          <div id="f3" style="float: right; width: 30px; height: 10px;"></div>
        </div>
        """,
        width=200.0,
    )
    f2 = _find_by_id(root, "f2")
    f3 = _find_by_id(root, "f3")
    assert f2.border_box.y == 40.0
    # f3 fits at y=0 next to f1, but rule 5 forbids it from being higher than f2's top.
    assert f3.border_box.y == 40.0
    assert f3.border_box.x == 120.0


# ---------------------------------------------------------------------------
# Floats inside lines, line re-placement, and left+right bands
# ---------------------------------------------------------------------------


def test_float_inside_inline_content_stays_one_ifc() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <p id="p" style="margin: 0; width: 200px;">aa<span id="f" style="float: left; width: 40px; height: 20px;">x</span>bb</p>
        """,
        width=200.0,
    )
    p = _find_by_id(root, "p")
    f = _find_by_id(root, "f")
    assert isinstance(p, renderer.BlockBox)
    assert len(p.lines) == 1
    assert "".join(frag.text for frag in p.lines[0].fragments) == "aabb"
    assert f.border_box.x == 0.0
    assert p.lines[0].rect.x == 40.0


def test_float_deferred_below_current_line_when_it_does_not_fit() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; font-size: 16px; }</style>
        <p id="p" style="margin: 0; width: 100px;">hello world <span id="f" style="float: left; width: 80px; height: 20px;"></span>next</p>
        """,
        width=100.0,
    )
    p = _find_by_id(root, "p")
    f = _find_by_id(root, "f")
    assert isinstance(p, renderer.BlockBox)
    # "hello world " is ~96px wide, so 80px float cannot fit on line 0; deferred to line 1's top.
    assert len(p.lines) >= 2
    assert f.border_box.y == p.lines[1].rect.y
    assert p.lines[1].rect.x == 80.0


def test_left_and_right_floats_share_band_with_text_between() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div style="float: left; width: 80px; height: 40px;"></div>
        <div style="float: right; width: 80px; height: 20px;"></div>
        <p id="p" style="margin: 0;">one two three four five six seven eight nine ten eleven twelve</p>
        """,
        width=300.0,
    )
    p = _find_by_id(root, "p")
    assert isinstance(p, renderer.BlockBox)
    assert len(p.lines) >= 3
    # First line is between left (80) and right (220), so x=80 and width <= 140.
    assert p.lines[0].rect.x == 80.0
    assert p.lines[0].rect.width <= 140.0
    # After y=40 (both floats ended), line starts at x=0.
    last_line = p.lines[-1]
    if last_line.rect.y >= 40.0:
        assert last_line.rect.x == 0.0


def test_taller_line_replaces_into_lower_float_band() -> None:
    _, root2 = _layout(
        """
        <style>body { margin: 0; font-size: 16px; }</style>
        <div style="float: left; width: 10px; height: 8px;"></div>
        <div style="float: left; clear: left; width: 120px; height: 20px;"></div>
        <p id="p" style="margin: 0;"><span style="display: inline-block; width: 30px; height: 30px;"></span>x</p>
        """,
        width=200.0,
    )
    p = _find_by_id(root2, "p")
    assert isinstance(p, renderer.BlockBox)
    # The line's height is 30px, which overlaps the 120px float at y=8;
    # line fits in 200-120=80px so it shifts right to x=120.
    assert p.lines[0].rect.x == 120.0


# ---------------------------------------------------------------------------
# Logical float/clear in direction: rtl
# ---------------------------------------------------------------------------


def test_logical_float_and_clear_in_rtl() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; direction: rtl; }</style>
        <div id="f1" style="float: inline-start; width: 50px; height: 30px;"></div>
        <div id="f2" style="float: inline-end; width: 40px; height: 20px;"></div>
        <div id="c" style="clear: inline-start; height: 10px;"></div>
        """,
        width=200.0,
    )
    f1 = _find_by_id(root, "f1")
    f2 = _find_by_id(root, "f2")
    c = _find_by_id(root, "c")
    # In RTL, inline-start is right (x=150) and inline-end is left (x=0).
    assert f1.border_box.x == 150.0
    assert f2.border_box.x == 0.0
    # clear: inline-start clears right float (height 30), not just left (height 20).
    assert c.border_box.y == 30.0


# ---------------------------------------------------------------------------
# Shrink-to-fit floats, auto margins = 0, ::before float
# ---------------------------------------------------------------------------


def test_shrink_to_fit_float_and_auto_margins() -> None:
    _, root = _layout(
        """
        <style>
          body { margin: 0; }
          #f {
            float: left;
            margin: 0 auto;
            padding: 0 8px;
            border: 4px solid black;
            min-width: 50px;
            max-width: 120px;
          }
        </style>
        <div id="f">hi</div>
        """,
        width=400.0,
    )
    f = _find_by_id(root, "f")
    # "hi" is 16px, clamped up to min-width 50px; auto margins resolve to 0.
    assert f.content_box.width == 50.0
    assert f.margin.left == 0.0
    assert f.margin.right == 0.0
    assert f.border_box.x == 0.0


def test_floated_before_pseudo_element() -> None:
    _, root = _layout(
        """
        <style>
          body { margin: 0; }
          p::before { content: "TAG"; float: left; width: 40px; height: 20px; }
        </style>
        <p id="p" style="margin: 0;">body</p>
        """,
        width=200.0,
    )
    p = _find_by_id(root, "p")
    assert isinstance(p, renderer.BlockBox)
    assert p.lines[0].rect.x == 40.0


# ---------------------------------------------------------------------------
# BFC roots beside floats
# ---------------------------------------------------------------------------


def test_bfc_root_beside_float_shrinks_or_moves_down() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div style="float: left; width: 100px; height: 50px;"></div>
        <div id="shrink" style="overflow: hidden; height: 20px;"></div>
        <div id="fixed_fits" style="display: flow-root; width: 80px; height: 20px;"></div>
        <div id="fixed_drops" style="display: flow-root; width: 150px; height: 20px;"></div>
        """,
        width=200.0,
    )
    shrink = _find_by_id(root, "shrink")
    fixed_fits = _find_by_id(root, "fixed_fits")
    fixed_drops = _find_by_id(root, "fixed_drops")
    assert shrink.border_box.x == 100.0
    assert shrink.border_box.width == 100.0
    assert fixed_fits.border_box.x == 100.0
    assert fixed_fits.border_box.y == 20.0
    # 150px > remaining 100px beside the float, so it drops to y=50.
    assert fixed_drops.border_box.x == 0.0
    assert fixed_drops.border_box.y == 50.0


# ---------------------------------------------------------------------------
# Clearance, margin collapsing, <br clear>, and BFC auto height
# ---------------------------------------------------------------------------


def test_clear_and_margin_collapsing() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div id="wrap" style="margin-top: 20px;">
          <div style="float: left; width: 50px; height: 40px;"></div>
          <div id="cleared" style="clear: left; margin-top: 30px; height: 10px;"></div>
        </div>
        """,
        width=200.0,
    )
    wrap = _find_by_id(root, "wrap")
    cleared = _find_by_id(root, "cleared")
    # #cleared has clearance, so its 30px margin does NOT collapse with #wrap's 20px.
    assert wrap.border_box.y == 20.0
    assert cleared.border_box.y == 60.0


def test_br_clear_all() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; font-size: 16px; }</style>
        <div style="float: left; width: 60px; height: 40px;"></div>
        <p id="p" style="margin: 0;">first<br clear="all">second</p>
        """,
        width=200.0,
    )
    p = _find_by_id(root, "p")
    assert isinstance(p, renderer.BlockBox)
    assert len(p.lines) == 2
    assert p.lines[0].rect.x == 60.0
    assert p.lines[1].rect.y >= 40.0
    assert p.lines[1].rect.x == 0.0


def test_flow_root_contains_floats_while_normal_block_does_not() -> None:
    page, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div id="normal"><div style="float: left; width: 50px; height: 60px;"></div></div>
        <div id="after_normal" style="height: 10px;"></div>
        <div id="fr_beside" style="display: flow-root; width: 80px; height: 20px;"></div>
        <div id="fr" style="display: flow-root; clear: left;"><div style="float: left; width: 50px; height: 60px;"></div></div>
        <div id="after_fr" style="height: 10px;"></div>
        """,
        width=200.0,
    )
    normal = _find_by_id(root, "normal")
    fr_beside = _find_by_id(root, "fr_beside")
    fr = _find_by_id(root, "fr")
    after_normal = _find_by_id(root, "after_normal")
    after_fr = _find_by_id(root, "after_fr")

    assert normal.border_box.height == 0.0
    assert after_normal.border_box.y == 0.0
    # A flow-root that fits beside #normal's 50px float sits at x=50, y=10.
    assert fr_beside.border_box.x == 50.0
    assert fr_beside.border_box.y == 10.0
    assert fr.border_box.y == 60.0
    assert fr.border_box.height == 60.0
    assert after_fr.border_box.y == 120.0
    assert page.content_size(width=200.0).height >= 130.0


def test_nested_float_inside_float() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div id="outer" style="float: left; width: 120px; padding: 10px;">
          <div id="inner" style="float: right; width: 40px; height: 50px;"></div>
        </div>
        """,
        width=300.0,
    )
    outer = _find_by_id(root, "outer")
    inner = _find_by_id(root, "inner")
    assert outer.border_box.x == 0.0
    assert outer.border_box.height == 70.0
    assert inner.border_box.x == 90.0
    assert inner.border_box.y == 10.0


# ---------------------------------------------------------------------------
# Intrinsic sizes with floats
# ---------------------------------------------------------------------------


def test_fit_content_and_inline_block_size_around_floats() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div id="fc" style="width: fit-content;">
          <div style="float: left; width: 50px; height: 20px;"></div>
          <div style="float: left; width: 70px; height: 20px;"></div>
          text
        </div>
        <span id="ib" style="display: inline-block;">
          <div style="float: left; width: 40px; height: 20px;"></div>
          <div style="float: left; clear: left; width: 60px; height: 20px;"></div>
        </span>
        """,
        width=400.0,
    )
    fc = _find_by_id(root, "fc")
    ib = _find_by_id(root, "ib")
    # max-content of #fc = 50 + 70 + width("text") = 120 + 32 = 152.
    assert fc.content_box.width == 152.0
    # clear: left resets the float accumulator, so max(40, 60) = 60.
    assert ib.content_box.width == 60.0


# ---------------------------------------------------------------------------
# <img align=left> + Paint order + Text mode + HN-like page
# ---------------------------------------------------------------------------


def test_img_align_left_wraps_text_and_crops_in_text_mode() -> None:
    img_url = _png_data_url(32, 32, (255, 0, 0, 255))
    html = f"""<!DOCTYPE html>
    <style>body {{ margin: 0; }}</style>
    <p id="p" style="margin: 0;"><img id="im" align="left" src="{img_url}">hello world wrapped text</p>
    """
    _, root = _layout(html, width=120.0)
    im = _find_by_id(root, "im")
    p = _find_by_id(root, "p")
    assert isinstance(im, renderer.ReplacedBox)
    assert im.is_float
    assert im.border_box.x == 0.0
    assert im.border_box.width == 32.0
    assert isinstance(p, renderer.BlockBox)
    assert p.lines[0].rect.x == 32.0

    # TextBackend also places the image on the left and wraps text beside it.
    grid = renderer.TextBackend(columns=20, images="halfblocks").render(
        renderer.Page(dom.parse(html))
    )
    assert len(grid.images) == 1
    assert grid.images[0].column == 0
    assert grid.images[0].columns == 4
    assert "hello" in grid.to_string()


def test_paint_order_appendix_e_display_list() -> None:
    html = """
    <style>body { margin: 0; background: white; }</style>
    <div style="background: #112233; width: 200px;">
      <div style="float: left; width: 60px; height: 20px; background: #445566;">f</div>
      <div style="background: #778899;">text</div>
    </div>
    """
    dl = renderer.Page(dom.parse(html)).display_list(width=200.0)
    cmds = [cmd for cmd in dl if isinstance(cmd, (FillRect, DrawText))]
    # Step 4: outer block (#112233) and in-flow child (#778899) backgrounds first,
    # then step 5: float background (#445566) + float text "f",
    # then step 7: in-flow text "text".
    texts = [(i, cmd.text) for i, cmd in enumerate(cmds) if isinstance(cmd, DrawText)]
    assert [t for _, t in texts] == ["f", "text"]
    fill_indices = [i for i, cmd in enumerate(cmds) if isinstance(cmd, FillRect)]
    assert (
        fill_indices[0] < fill_indices[1] < fill_indices[2] < texts[0][0] < texts[1][0]
    )


def test_text_mode_float_background_and_extent(render_text) -> None:
    html = """
    <style>body { margin: 0; }</style>
    <div style="background: #222222; color: white; width: 160px;">
      <div style="float: left; width: 48px; height: 32px; background: #aa0000;">FL</div>
      <p style="margin: 0;">alpha beta</p>
    </div>
    """
    grid = renderer.TextBackend(columns=20).render(renderer.Page(dom.parse(html)))
    out = grid.to_string()
    lines = out.splitlines()
    assert lines[0].startswith("FL")
    assert "alpha" in lines[0]
    # Float background (170, 0, 0) covers in-flow block background (34, 34, 34).
    assert grid.rows[0][0].bg == (170, 0, 0)
    assert grid.rows[1][0].bg == (170, 0, 0)
    assert grid.rows[0][6].bg == (34, 34, 34)


def test_text_mode_clipped_float_img_crops_source() -> None:
    img_url = _png_data_url(32, 32, (0, 128, 255, 255))
    html = f"""
    <style>body {{ margin: 0; }}</style>
    <div style="overflow: hidden; width: 16px; height: 16px;">
      <img align="left" src="{img_url}">
    </div>
    """
    grid = renderer.TextBackend(columns=10, images="halfblocks").render(
        renderer.Page(dom.parse(html))
    )
    assert len(grid.images) == 1
    p = grid.images[0]
    assert p.columns == 2
    assert p.rows == 1
    assert p.source.width == 16.0
    assert p.source.height == 16.0


def test_hn_like_complete_page_golden() -> None:
    logo_url = _png_data_url(16, 16, (255, 102, 0, 255))
    html = f"""
    <!doctype html>
    <html>
    <head><style>
      body {{ margin: 0; font-size: 16px; }}
      .top {{ background: #ff6600; padding: 8px; }}
      .main {{ background: #f6f6ef; padding: 8px; }}
    </style></head>
    <body>
      <center>
        <table id="hn" width="85%" cellspacing="0" cellpadding="0">
          <tr><td class="top">
            <img id="logo" align="left" src="{logo_url}" width="16" height="16">
            <b>Hacker News</b> | <a href="/newest">new</a>
          </td></tr>
          <tr><td class="main">
            <p id="story" style="margin: 0;">1. <a href="/item/1">Show HN: Pure Python browser</a></p>
          </td></tr>
        </table>
      </center>
    </body>
    </html>
    """
    page = renderer.Page(dom.parse(html))
    root = page.layout(width=640.0, measurer=CellMeasurer())
    tbl = _find_by_id(root, "hn")
    logo = _find_by_id(root, "logo")
    assert tbl.border_box.width == 544.0
    assert tbl.border_box.x == 48.0
    assert logo.border_box.x == tbl.border_box.x + 8.0

    grid = renderer.TextBackend(columns=80, images="ascii").render(page)
    out = grid.to_string(references=True)
    assert "Hacker News" in out
    assert "new[1]" in out
    assert "Show HN: Pure Python browser" in out
    assert "1. /newest" in out
    assert len(grid.images) == 1


# ---------------------------------------------------------------------------
# Step 2b review regression tests (phases 1-4)
# ---------------------------------------------------------------------------


def test_fractional_float_step_down_does_not_hang() -> None:
    _, root1 = _layout(
        '<body style="margin:0">'
        '<div style="float:left;width:390px;height:0.9px"></div>'
        '<div id="d" style="padding-top:0.2px">longword</div>',
        width=400.0,
    )
    d1 = _find_by_id(root1, "d")
    assert isinstance(d1, renderer.BlockBox)
    assert d1.lines[0].rect.y >= 0.9 - 1e-6

    _, root2 = _layout(
        '<body style="margin:0;font-size:13px">'
        '<div style="float:left;width:95%;height:5.3em"></div>'
        '<div id="d" style="padding-top:0.15em;margin-top:1.3em">'
        "averyveryverylongunbreakableword</div>",
        width=400.0,
    )
    d2 = _find_by_id(root2, "d")
    assert isinstance(d2, renderer.BlockBox)
    assert d2.lines[0].rect.y >= 5.3 * 13.0 - 1e-6


def test_fractional_br_clear_and_tall_line_replace_do_not_hang() -> None:
    _, root1 = _layout(
        '<body style="margin:0">'
        '<div style="float:left;width:100px;height:0.9px"></div>'
        '<div id="d" style="padding-top:0.2px">a<br clear="all">b</div>',
        width=400.0,
    )
    d1 = _find_by_id(root1, "d")
    assert isinstance(d1, renderer.BlockBox)
    assert len(d1.lines) == 2
    assert d1.lines[1].rect.y >= 0.9 - 1e-6
    assert d1.lines[1].rect.x == 0.0

    # Tall line in _flush_current hits a lower float whose end is fractional.
    _, root2 = _layout(
        '<body style="margin:0">'
        '<div style="float:left;width:100px;height:1.1px"></div>'
        '<div style="float:left;clear:left;width:390px;height:1.9px"></div>'
        '<div id="d" style="padding-top:0.2px">'
        'longunbreakableword <span style="font-size:32px">tall</span>'
        "</div>",
        width=400.0,
    )
    d2 = _find_by_id(root2, "d")
    assert isinstance(d2, renderer.BlockBox)
    assert d2.lines


def test_negative_text_indent_beside_wide_float_moves_below() -> None:
    html = (
        '<body style="margin:0">'
        '<div style="width:100px">'
        '<div id="f" style="float:left;width:150px;height:20px"></div>'
        '<p id="p" style="margin:0;text-indent:-9999px">Logo</p>'
        "</div>"
    )
    _, root = _layout(html, width=800.0)
    f = _find_by_id(root, "f")
    p = _find_by_id(root, "p")
    assert isinstance(p, renderer.BlockBox)
    assert p.lines[0].rect.y >= f.border_box.bottom - 1e-6

    for cols in (80, 10):
        page = renderer.Page(dom.parse(html))
        grid = renderer.TextBackend(columns=cols).render(page)
        # text-indent: -9999px places "Logo" off-screen to the left, so
        # TextBackend clips it out while still finishing and placing the line
        # below the float.
        assert grid.to_string() == ""
        p_txt = _find_by_id(
            page.layout(width=float(cols * 8), measurer=CellMeasurer()), "p"
        )
        assert isinstance(p_txt, renderer.BlockBox)
        assert p_txt.lines[0].rect.y >= 16.0 - 1e-6


def test_negative_text_indent_beside_fitting_float_stays_beside() -> None:
    _, root = _layout(
        '<body style="margin:0">'
        '<div style="width:200px">'
        '<div style="float:left;width:80px;height:40px"></div>'
        '<p id="p" style="margin:0;text-indent:-20px">Logo</p>'
        "</div>",
        width=400.0,
    )
    p = _find_by_id(root, "p")
    assert isinstance(p, renderer.BlockBox)
    assert p.lines[0].rect.y == 0.0
    assert p.lines[0].rect.x == 60.0


def test_negative_text_indent_tall_line_hitting_wider_lower_float_moves_below() -> None:
    _, root = _layout(
        '<body style="margin:0">'
        '<div style="width:100px">'
        '<div style="float:left;width:20px;height:5px"></div>'
        '<div id="f2" style="float:left;clear:left;width:150px;height:20px"></div>'
        '<p id="p" style="margin:0;text-indent:-9999px">'
        '<span style="font-size:32px">Logo</span></p>'
        "</div>",
        width=400.0,
    )
    f2 = _find_by_id(root, "f2")
    p = _find_by_id(root, "p")
    assert isinstance(p, renderer.BlockBox)
    assert p.lines[0].rect.y >= f2.border_box.bottom - 1e-6


def test_floated_img_alt_text_floats() -> None:
    _, root = _layout(
        '<body style="margin:0">'
        '<img id="im" style="float:left" alt="hello">'
        '<p id="p" style="margin:0">text</p>',
        width=400.0,
    )
    im = _find_by_id(root, "im")
    p = _find_by_id(root, "p")
    assert isinstance(im, renderer.BlockBox)
    assert im.is_float
    assert im.border_box.width > 0.0
    assert isinstance(p, renderer.BlockBox)
    assert p.lines[0].rect.y == 0.0
    assert p.lines[0].rect.x >= im.border_box.right - 1e-6


def test_img_align_left_alt_text_floats() -> None:
    _, root = _layout(
        '<body style="margin:0">'
        '<img id="im" align="left" alt="hello">'
        '<p id="p" style="margin:0">text</p>',
        width=400.0,
    )
    im = _find_by_id(root, "im")
    p = _find_by_id(root, "p")
    assert isinstance(im, renderer.BlockBox)
    assert im.is_float
    assert isinstance(p, renderer.BlockBox)
    assert p.lines[0].rect.y == 0.0
    assert p.lines[0].rect.x >= im.border_box.right - 1e-6


def test_floated_img_empty_alt_generates_nothing() -> None:
    _, root = _layout(
        '<body style="margin:0">'
        '<img style="float:left" alt="">'
        '<p id="p" style="margin:0">text</p>',
        width=400.0,
    )
    p = _find_by_id(root, "p")
    assert isinstance(p, renderer.BlockBox)
    assert p.lines[0].rect.x == 0.0
    assert p.lines[0].rect.y == 0.0


@pytest.mark.slow
def test_random_float_pages_terminate_fast() -> None:
    rng = random.Random(20260410)
    float_sides = ["left", "right", "inline-start", "inline-end"]
    clears = ["none", "left", "right", "both", "inline-start", "inline-end"]
    dirs = ["ltr", "rtl"]
    lengths = ["0.1px", "0.9px", "1.3px", "0.15em", "1.3em", "5.3em", "20px", "95%"]
    neg_lengths = ["0px", "-0.2px", "-1.3em", "-20px", "-9999px"]
    words = [
        "hi",
        "word",
        "averyveryverylongunbreakableword",
        '<span style="font-size:28px">tall</span>',
        '<br clear="all">',
        '<img style="float:left" alt="alt">',
    ]

    bm = BitmapFontMeasurer()
    cm = CellMeasurer()
    widths = (0.0, 40.0, 400.0, 1024.0)

    for idx in range(150):
        bdir = rng.choice(dirs)
        cw = rng.choice(["40px", "100px", "300px", "auto"])
        parts: list[str] = [
            f'<body style="margin:0;direction:{bdir};font-size:{rng.choice(["12px", "13px", "16px"])}">',
            f'<div style="width:{cw};padding-top:{rng.choice(lengths)};margin-top:{rng.choice(neg_lengths)}">',
        ]
        for _ in range(rng.randint(1, 4)):
            fs = rng.choice(float_sides)
            fc = rng.choice(clears)
            fw = rng.choice(["0.5px", "20px", "95%", "150px", "390px"])
            fh = rng.choice(lengths)
            parts.append(
                f'<div style="float:{fs};clear:{fc};width:{fw};height:{fh};'
                f'margin:{rng.choice(neg_lengths)}"></div>'
            )
        for _ in range(rng.randint(1, 3)):
            pt = rng.choice(lengths)
            mt = rng.choice(neg_lengths)
            ti = rng.choice(neg_lengths)
            clr = rng.choice(clears)
            txt = " ".join(rng.choices(words, k=rng.randint(1, 3)))
            parts.append(
                f'<p style="margin-top:{mt};padding-top:{pt};text-indent:{ti};clear:{clr}">'
                f"{txt}</p>"
            )
        parts.append("</div></body>")
        html = "".join(parts)
        doc = dom.parse(html)

        t0 = time.perf_counter()
        page = renderer.Page(doc)
        for w in widths:
            page.layout(width=w, measurer=bm)
            page.layout(width=w, measurer=cm)
        if idx % 3 == 0:
            renderer.TextBackend(columns=40).render(page)
        dt = time.perf_counter() - t0
        assert dt < 1.0, f"Page {idx} took {dt:.3f}s:\n{html}"
