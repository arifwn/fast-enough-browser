"""Tests for positioning, stacking contexts, z-index, and text-mode overlap (step 2c)."""

from __future__ import annotations

import base64
import subprocess
import sys

import pytest

from fastenough import dom, renderer
from fastenough.renderer.display_list import DrawText
from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer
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


def _layout(
    html: str,
    width: float = 400.0,
    height: float = 300.0,
) -> tuple[renderer.Page, renderer.BlockBox]:
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=width, viewport_height=height)
    root = page.layout(width=width, measurer=BitmapFontMeasurer())
    return page, root


def _png_data_url(width: int, height: int, rgba: tuple[int, int, int, int]) -> str:
    raw = encode_png(width, height, bytes(rgba) * (width * height))
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


# ---------------------------------------------------------------------------
# CSS 2.2 §10.3.7 and §10.6.4 cases
# ---------------------------------------------------------------------------


def test_abs_horizontal_10_3_7_cases() -> None:
    _, root = _layout(
        """
        <style>
          body { margin: 0; }
          .cb { position: relative; width: 200px; height: 100px; padding: 10px; }
          .cb > div { position: absolute; top: 0; height: 10px; }
        </style>
        <div class="cb">
          <div id="c1" style="left:10px;right:10px;width:100px;margin:0 auto">a</div>
          <div id="c2" style="left:10px;right:10px;width:100px;margin:0">b</div>
          <div id="c3" style="left:10px;right:20px">c</div>
          <div id="c4" style="left:30px">wide</div>
          <div id="c5" style="right:30px">wide</div>
          <div id="c6" style="right:20px;width:50px">f</div>
          <div id="c7" style="left:20px;width:50px;margin-left:auto">g</div>
          <div id="c8" style="left:10px;right:10px;width:50px;margin:0;direction:rtl">h</div>
        </div>
        """,
        width=400.0,
    )
    # CB padding box width is 220 (200 + 10 + 10) at x=0.
    c1 = _find_by_id(root, "c1")
    assert c1.border_box.width == 100.0
    assert c1.border_box.x == 60.0  # (220 - 10 - 10 - 100) / 2 + 10 = 60

    c2 = _find_by_id(root, "c2")
    assert c2.border_box.x == 10.0  # over-constrained LTR ignores right

    c3 = _find_by_id(root, "c3")
    assert c3.border_box.x == 10.0
    assert c3.border_box.width == 190.0  # 220 - 10 - 20

    c4 = _find_by_id(root, "c4")
    assert c4.border_box.x == 30.0
    assert c4.border_box.width == 32.0  # shrink-to-fit ("wide")

    c5 = _find_by_id(root, "c5")
    assert c5.border_box.right == 190.0  # 220 - 30
    assert c5.border_box.width == c4.border_box.width

    c6 = _find_by_id(root, "c6")
    assert c6.border_box.width == 50.0
    assert c6.border_box.x == 150.0  # 220 - 20 - 50

    c7 = _find_by_id(root, "c7")
    assert c7.border_box.x == 20.0

    # RTL over-constrained ignores left -> right: 10 => x = 220 - 10 - 50 = 160
    _, root_rtl = _layout(
        '<body style="margin:0">'
        '<div style="position:relative;direction:rtl;width:200px;height:50px">'
        '<div id="r" style="position:absolute;left:10px;right:20px;width:50px;margin:0">x</div>'
        "</div>"
    )
    r = _find_by_id(root_rtl, "r")
    assert r.border_box.x == 130.0  # CB is x=0..200 -> 200 - 20 - 50


def test_abs_vertical_10_6_4_and_min_max_box_sizing() -> None:
    _, root = _layout(
        """
        <style>
          body { margin: 0; }
          .cb { position: relative; width: 200px; height: 200px; }
        </style>
        <div class="cb">
          <div id="v1" style="position:absolute;inset:0;width:40px;height:40px;margin:auto"></div>
          <div id="v2" style="position:absolute;top:20px;bottom:30px;left:0;width:40px"></div>
          <div id="v3" style="position:absolute;bottom:15px;left:0;width:40px;height:30px"></div>
          <div id="v4" style="position:absolute;top:0;left:0;width:100px;max-width:60px;height:10px;min-height:40px;padding:5px;box-sizing:border-box"></div>
        </div>
        """
    )
    v1 = _find_by_id(root, "v1")
    assert v1.border_box.x == 80.0
    assert v1.border_box.y == 80.0

    v2 = _find_by_id(root, "v2")
    assert v2.border_box.y == 20.0
    assert v2.border_box.height == 150.0

    v3 = _find_by_id(root, "v3")
    assert v3.border_box.y == 155.0

    v4 = _find_by_id(root, "v4")
    assert v4.border_box.width == 60.0
    assert v4.border_box.height == 40.0


def test_abs_replaced_img_alt_and_pseudo() -> None:
    img_url = _png_data_url(20, 10, (255, 0, 0, 255))
    _, root = _layout(
        f"""
        <style>
          body {{ margin: 0; }}
          .cb {{ position: relative; width: 200px; height: 100px; }}
          .cb::after {{ content: "end"; position: absolute; right: 5px; bottom: 5px; }}
        </style>
        <div id="cb" class="cb">
          <img id="im" src="{img_url}" style="position:absolute;inset:0;margin:auto">
          <img id="altim" alt="hi" style="position:absolute;left:10px;top:10px">
        </div>
        """
    )
    im = _find_by_id(root, "im")
    assert im.border_box.width == 20.0
    assert im.border_box.height == 10.0
    assert im.border_box.x == 90.0
    assert im.border_box.y == 45.0

    altim = _find_by_id(root, "altim")
    assert isinstance(altim, renderer.BlockBox)
    assert altim.is_abs_pos
    assert altim.border_box.x == 10.0
    assert altim.border_box.y == 10.0
    assert altim.border_box.width == 32.0

    cb = _find_by_id(root, "cb")
    after_boxes = [
        c for c in cb.children if getattr(c, "pseudo_element", None) == "::after"
    ]
    assert len(after_boxes) == 1
    assert after_boxes[0].border_box.right == 195.0
    assert after_boxes[0].border_box.bottom == 95.0


# ---------------------------------------------------------------------------
# Static positions, inline CBs, relative, sticky, fixed
# ---------------------------------------------------------------------------


def test_static_positions_inline_block_and_float() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div style="width:200px">
          abc<span id="inl" style="position:absolute">x</span>
        </div>
        <div style="width:200px">
          abc<div id="blk" style="position:absolute">y</div>
        </div>
        <div style="width:200px">
          <div style="height:20px;margin-bottom:10px"></div>
          <div id="betw" style="position:absolute">z</div>
          <div style="height:20px;margin-top:5px"></div>
        </div>
        <div style="width:200px">
          <div style="float:left;width:50px;height:30px"></div>
          <span id="beside" style="position:absolute">w</span>
        </div>
        """
    )
    inl = _find_by_id(root, "inl")
    assert inl.border_box.y == 0.0
    assert inl.border_box.x == 24.0

    blk = _find_by_id(root, "blk")
    assert blk.border_box.x == 0.0
    assert blk.border_box.y == 32.0

    betw = _find_by_id(root, "betw")
    assert betw.border_box.y == 62.0  # 16 + 16 + 20 + 10

    beside = _find_by_id(root, "beside")
    assert beside.border_box.x == 50.0


def test_inline_containing_block_and_relative_offsets() -> None:
    _, root = _layout(
        """<!DOCTYPE html>
        <style>body { margin: 0; }</style>
        <div style="width:200px">
          <span style="position:relative;left:10px;top:5px">hello <span id="a" style="position:absolute;right:0;bottom:0">x</span>world</span>
        </div>
        <div style="position:relative;width:100px;height:auto">
          <div id="rel" style="position:relative;left:20%;top:50%;height:10px"></div>
        </div>
        """
    )
    a = _find_by_id(root, "a")
    assert a.border_box.right == 98.0
    assert a.border_box.bottom == 21.0

    rel = _find_by_id(root, "rel")
    assert rel.border_box.x == 20.0
    # Vertical % against auto-height CB is treated as auto (0).
    assert rel.border_box.y == 16.0


def test_sticky_at_scroll_zero_and_fixed_transform_cb() -> None:
    _, root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div style="margin-top:-30px;height:100px">
          <div id="st" style="position:sticky;top:10px;height:20px">sticky</div>
        </div>
        <div style="transform:translateX(0);margin-left:50px;width:120px;height:80px">
          <div id="fx" style="position:fixed;right:10px;top:5px;width:20px;height:20px"></div>
        </div>
        """,
        width=400.0,
        height=300.0,
    )
    st = _find_by_id(root, "st")
    # Container starts at y=-30, viewport top is 0, sticky top:10 -> sticks at y=10.
    assert st.border_box.y == 10.0

    fx = _find_by_id(root, "fx")
    # Fixed box inside transformed ancestor uses transformed padding box (x=50..170, y=70..150).
    assert fx.border_box.right == 160.0
    assert fx.border_box.y == 75.0


# ---------------------------------------------------------------------------
# Clip-escape, Appendix E stacking order, and text-mode overlap
# ---------------------------------------------------------------------------


def test_clip_follows_containing_block() -> None:
    # Abs escapes overflow:hidden outside its CB; fixed escapes all except transform+overflow.
    page, _ = _layout(
        """
        <style>body { margin: 0; }</style>
        <div style="position:relative;width:200px;height:100px">
          <div style="overflow:hidden;width:50px;height:20px">
            <div id="esc" style="position:absolute;left:80px;top:0;width:40px;height:20px;background:#f00">esc</div>
          </div>
        </div>
        <div style="overflow:hidden;width:50px;height:20px">
          <div style="position:fixed;left:100px;top:50px;width:40px;height:20px;background:#0f0">fx</div>
        </div>
        """
    )
    grid = renderer.TextBackend(columns=40).render(page)
    out = grid.to_string()
    assert "esc" in out
    assert "fx" in out
    assert page.content_size().width == 400.0
    assert page.content_size(width=100.0).width == 200.0

    # When overflow:hidden IS on the CB, abs is clipped.
    page2, _ = _layout(
        '<body style="margin:0">'
        '<div style="position:relative;overflow:hidden;width:40px;height:20px">'
        '<div style="position:absolute;left:80px;top:0;width:40px;height:20px">clipped</div>'
        "</div>"
    )
    assert "clipped" not in renderer.TextBackend(columns=40).render(page2).to_string()
    assert page2.content_size(width=40.0).width == 40.0


def test_appendix_e_stacking_order_and_opacity_sc() -> None:
    html = """
    <style>
      body { margin: 0; }
      .card { position: absolute; left: 0; top: 0; width: 80px; height: 32px; }
    </style>
    <div id="p" style="position:relative;width:80px;height:32px;background:#fff">
      <div class="card" style="z-index:2;background:#222">TWO</div>
      <div class="card" style="z-index:-1;background:#111">NEG</div>
      <div style="opacity:0.5;background:#444">OPAC
        <div class="card" style="z-index:99">TRAP</div>
      </div>
      <div class="card" style="z-index:auto;background:#333">AUTO
        <div class="card" style="z-index:5;background:#555">FIVE</div>
      </div>
    </div>
    """
    page, _ = _layout(html)
    dl = page.display_list()
    texts = [c.text for c in dl if isinstance(c, DrawText)]
    # Order: NEG (z=-1), OPAC + trapped TRAP (opacity SC, z=0), AUTO (z=auto), TWO (z=2), FIVE (z=5, escapes z=auto!)
    assert texts == ["NEG", "OPAC", "TRAP", "AUTO", "TWO", "FIVE"]

    # Text mode: opaque FIVE paints last and overwrites earlier text.
    grid = renderer.TextBackend(columns=20).render(page)
    assert "FIVE" in grid.to_string()
    assert "TWO" not in grid.to_string()
    assert "NEG" not in grid.to_string()


def test_text_mode_overlap_opaque_transparent_and_wide_chars() -> None:
    html = """
    <style>body { margin: 0; }</style>
    <div style="position:relative;width:160px;height:32px">
      <div style="position:absolute;left:0;top:0;width:80px;height:16px">漢字漢字</div>
      <div style="position:absolute;left:8px;top:0;width:24px;height:16px;background:#fff">X</div>
      <div style="position:absolute;left:0;top:16px;width:80px;height:16px">underneath</div>
      <div style="position:absolute;left:0;top:16px;width:40px;height:16px;background:transparent"></div>
    </div>
    """
    page = renderer.Page(dom.parse(html))
    grid = renderer.TextBackend(columns=20).render(page)
    lines = grid.to_string().splitlines()
    # Row 0: opaque white overlay at col 1..4 clears both halves of the split wide chars.
    assert lines[0].startswith(" X  ")
    # Row 1: transparent overlay preserves underlying text.
    assert "underneath" in lines[1]


# ---------------------------------------------------------------------------
# Complete-page golden patterns
# ---------------------------------------------------------------------------


def test_complete_page_golden_patterns() -> None:
    # 1. Modal overlay (fixed inset:0 translucent) + 2. centered box + 3. dropdown escaping overflow:hidden
    # + 4. top-right card badge + 5. sticky header + 6. three z-indexed cards + 7. hidden skip link.
    html = """
    <!doctype html>
    <html>
    <head><style>
      body { margin: 0; font-size: 16px; }
      .skip { position: absolute; left: -9999px; top: 0; width: 100px; height: 16px; }
      .hdr { position: sticky; top: 0; height: 16px; background: #eee; z-index: 10; }
      .menu-wrap { position: relative; width: 240px; height: 32px; }
      .clip-bar { overflow: hidden; width: 120px; height: 16px; }
      .dropdown { position: absolute; left: 0; top: 16px; width: 160px; height: 16px; background: #ddd; z-index: 5; }
      .card { position: relative; width: 160px; height: 48px; background: #fafafa; }
      .badge { position: absolute; top: 0; right: 0; width: 32px; height: 16px; background: #c00; color: #fff; }
      .z1 { position: absolute; left: 0; top: 112px; width: 80px; height: 16px; z-index: 1; background: #aaa; }
      .z3 { position: absolute; left: 0; top: 112px; width: 80px; height: 16px; z-index: 3; background: #bbb; }
      .z2 { position: absolute; left: 0; top: 112px; width: 80px; height: 16px; z-index: 2; background: #ccc; }
      .modal { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.5); z-index: 50; }
      .dialog { position: fixed; inset: 0; margin: auto; width: 128px; height: 32px; background: #fff; z-index: 51; }
    </style></head>
    <body>
      <a class="skip" href="#main">Skip to content</a>
      <header class="hdr">StickyHeader</header>
      <div class="menu-wrap">
        <div class="clip-bar">Menu<div class="dropdown">DropItem</div></div>
      </div>
      <div class="card">CardBody<span class="badge">NEW</span></div>
      <div class="z1">Card1</div>
      <div class="z3">Card3</div>
      <div class="z2">Card2</div>
      <div class="modal"></div>
      <div id="dlg" class="dialog">CenteredDialog</div>
    </body>
    </html>
    """
    page = renderer.Page(dom.parse(html), viewport_width=320.0, viewport_height=240.0)
    root = page.layout(width=320.0, measurer=BitmapFontMeasurer())
    dlg = _find_by_id(root, "dlg")
    assert dlg.border_box.x == 96.0  # (320 - 128) / 2
    assert dlg.border_box.y == 104.0  # (240 - 32) / 2

    # Skip link at left:-9999px must not widen content_size or appear in text output.
    cs = page.content_size(width=320.0)
    assert cs.width <= 320.0

    grid = renderer.TextBackend(columns=40).render(page)
    out = grid.to_string()
    assert "Skip to content" not in out
    assert "StickyHeader" in out
    assert "DropItem" in out
    assert "NEW" in out
    assert "Card3" in out
    assert "Card1" not in out
    assert "CenteredDialog" in out


# ---------------------------------------------------------------------------
# Step 2c review fixes: atomic inlines, abspos shrink-to-fit, relative inlines
# ---------------------------------------------------------------------------


def test_atomic_inlines_shifted_once_under_relative_blocks() -> None:
    img_url = _png_data_url(2, 2, (255, 0, 0, 255))
    prefix = "<style>body{margin:0}p{margin:0}</style>"

    # Inline <img> in relative block (8px "a" + 30px left = 38px)
    p_img, r_img = _layout(
        prefix
        + f'<div style="position:relative;left:30px">a<img id="a" src="{img_url}" width="10" height="10"></div>'
    )
    img_box = _find_by_id(r_img, "a")
    assert img_box.border_box == renderer.Rect(38.0, 2.0, 10.0, 10.0)
    img_text = renderer.TextBackend(columns=20).render(p_img)
    assert len(img_text.images) == 1
    assert img_text.images[0].column == 5

    # Inline <img> inside a <span> inside a relative block
    _, r_span_img = _layout(
        prefix
        + f'<div style="position:relative;left:30px"><span>a<img id="a" src="{img_url}" width="10" height="10"></span></div>'
    )
    assert _find_by_id(r_span_img, "a").border_box == renderer.Rect(
        38.0, 2.0, 10.0, 10.0
    )

    # Block <img style="display:block"> in relative block
    _, r_blk_img = _layout(
        prefix
        + f'<div style="position:relative;left:30px"><img id="a" src="{img_url}" style="display:block" width="10" height="10"></div>'
    )
    assert _find_by_id(r_blk_img, "a").border_box == renderer.Rect(
        30.0, 0.0, 10.0, 10.0
    )

    # Inline-block in relative block (both horizontal and vertical)
    p_ib1, r_ib1 = _layout(
        prefix
        + '<div style="position:relative;left:30px"><span id="a" style="display:inline-block">q</span></div>'
    )
    assert _find_by_id(r_ib1, "a").border_box == renderer.Rect(30.0, 0.0, 8.0, 16.0)
    out_ib1 = renderer.TextBackend(columns=40).render(p_ib1).to_string()
    assert out_ib1.splitlines()[0] == "    q"

    _, r_ib2 = _layout(
        prefix
        + '<div style="position:relative;top:30px">x<span id="a" style="display:inline-block;width:20px;height:20px"></span></div>'
    )
    assert _find_by_id(r_ib2, "a").border_box == renderer.Rect(8.0, 30.0, 20.0, 20.0)

    # Relative inline-block itself
    _, r_ib3 = _layout(
        prefix
        + '<span id="a" style="display:inline-block;position:relative;left:10px">q</span>'
    )
    assert _find_by_id(r_ib3, "a").border_box == renderer.Rect(10.0, 0.0, 8.0, 16.0)

    # Abspos child inside relative inline-block
    _, r_abs_ib = _layout(
        prefix
        + '<div style="padding-left:40px"><span style="display:inline-block;position:relative;left:10px">q<b id="a" style="position:absolute;left:0;top:0">X</b></span></div>'
    )
    assert _find_by_id(r_abs_ib, "a").border_box == renderer.Rect(50.0, 0.0, 8.0, 16.0)

    # Nested relative blocks
    _, r_nested = _layout(
        prefix
        + '<div style="position:relative;left:10px;top:5px"><div style="position:relative;left:20px;top:15px">a<span id="a" style="display:inline-block">q</span></div></div>'
    )
    assert _find_by_id(r_nested, "a").border_box == renderer.Rect(38.0, 20.0, 8.0, 16.0)

    # Inline-block inside inline-block inside relative block
    _, r_ib_in_ib = _layout(
        prefix
        + '<div style="position:relative;left:30px;top:10px"><span style="display:inline-block">a<span id="a" style="display:inline-block">q</span></span></div>'
    )
    assert _find_by_id(r_ib_in_ib, "a").border_box == renderer.Rect(
        38.0, 10.0, 8.0, 16.0
    )


def test_abspos_shrink_to_fit_and_keyword_widths_with_chrome() -> None:
    prefix = "<!DOCTYPE html><style>body{margin:0}p{margin:0}</style>"

    # Exact repro: border:1px solid -> 64px text + 2px border = 66x18 (one line)
    _, r1 = _layout(
        prefix
        + '<!DOCTYPE html><div style="position:relative;width:200px;margin:10px"><div id="a" style="position:absolute;top:24px;left:0;border:1px solid">Item one</div></div>'
    )
    assert _find_by_id(r1, "a").border_box == renderer.Rect(10.0, 34.0, 66.0, 18.0)

    # padding:10px with content-box vs border-box (shrink-to-fit width:auto)
    _, r2 = _layout(
        prefix
        + '<!DOCTYPE html><div style="position:relative;width:200px;height:100px">'
        + '<!DOCTYPE html><div id="cb" style="position:absolute;top:0;left:0;padding:10px;box-sizing:content-box">Item one</div>'
        + '<!DOCTYPE html><div id="bb" style="position:absolute;top:50px;left:0;padding:10px;box-sizing:border-box">Item one</div>'
        + "</div>"
    )
    assert _find_by_id(r2, "cb").border_box == renderer.Rect(0.0, 0.0, 84.0, 36.0)
    assert _find_by_id(r2, "bb").border_box == renderer.Rect(0.0, 50.0, 84.0, 36.0)

    # width: max-content and fit-content with padding
    _, r3 = _layout(
        prefix
        + '<!DOCTYPE html><div style="position:relative;width:200px;height:100px">'
        + '<!DOCTYPE html><div id="mc" style="position:absolute;top:0;left:0;width:max-content;padding:10px">Item one</div>'
        + '<!DOCTYPE html><div id="fc" style="position:absolute;top:50px;left:0;width:fit-content;padding:10px">Item one</div>'
        + "</div>"
    )
    assert _find_by_id(r3, "mc").border_box == renderer.Rect(0.0, 0.0, 84.0, 36.0)
    assert _find_by_id(r3, "fc").border_box == renderer.Rect(0.0, 50.0, 84.0, 36.0)

    # Available width smaller than max-content: wraps to available width (not narrower)
    _, r4 = _layout(
        prefix
        + '<!DOCTYPE html><div style="position:relative;width:80px;height:100px">'
        + '<!DOCTYPE html><div id="wrap" style="position:absolute;top:0;left:0;padding:10px;border:1px solid">Item one two</div>'
        + "</div>"
    )
    # avail = 80 - 22 = 58 -> border_box width = 58 + 22 = 80; wraps into 2 lines -> 32 + 22 = 54
    assert _find_by_id(r4, "wrap").border_box == renderer.Rect(0.0, 0.0, 80.0, 54.0)


def test_relative_inline_boxes_in_text_mode_and_stacking_order() -> None:
    prefix = "<style>body{margin:0}p{margin:0}</style>"

    # Repro with left:16px
    p1, _ = _layout(
        prefix + '<p>ab<span style="position:relative;left:16px">cd</span>ef</p>'
    )
    assert [c.text for c in p1.display_list() if isinstance(c, DrawText)] == [
        "ab",
        "ef",
        "cd",
    ]
    assert renderer.TextBackend(columns=20).render(p1).to_string() == "ab  cd"

    # Repro with top:16px
    p2, _ = _layout(
        prefix + '<p>ab<span style="position:relative;top:16px">cd</span>ef</p>'
    )
    assert renderer.TextBackend(columns=20).render(p2).to_string() == "ab  ef\n  cd"

    # Relative <a href> preserves link reference
    p3, _ = _layout(
        prefix
        + '<p>ab<a href="https://example.com" style="position:relative;left:16px">cd</a>ef</p>'
    )
    g3 = renderer.TextBackend(columns=20).render(p3)
    assert (
        g3.to_string(references=True)
        == "ab  cd[1]\n\nReferences\n\n1. https://example.com"
    )

    # Relative span holding <b> and an inline-block
    p4, _ = _layout(
        prefix
        + '<p>a<span style="position:relative;left:16px"><b>b</b><span style="display:inline-block">c</span></span>d</p>'
    )
    assert renderer.TextBackend(columns=20).render(p4).to_string() == "a  bc"

    # Static span with opacity < 1 creates a stacking context; text still appears
    p5, _ = _layout(prefix + '<p>ab<span style="opacity:0.5">cd</span>ef</p>')
    assert renderer.TextBackend(columns=20).render(p5).to_string() == "abcdef"

    # Relative span wrapping across two lines
    p6, _ = _layout(
        prefix
        + '<div style="width:48px"><span style="position:relative;left:8px">aaa bbb</span></div>'
    )
    assert renderer.TextBackend(columns=20).render(p6).to_string() == " aaa\n bbb"


def test_static_position_inside_inline_boxes() -> None:
    prefix = "<style>body{margin:0}p{margin:0}</style>"

    # Repro
    _, r1 = _layout(
        prefix
        + '<div style="position:relative;left:30px;top:20px"><p>abc <span>d<b id="a" style="position:absolute">X</b></span></p></div>'
    )
    assert _find_by_id(r1, "a").border_box == renderer.Rect(70.0, 20.0, 8.0, 16.0)

    # Deeper variant
    _, r2 = _layout(
        prefix
        + '<div style="position:relative;left:30px;top:20px"><div><p>abc <span>d<b id="a" style="position:absolute">X</b></span></p></div></div>'
    )
    assert _find_by_id(r2, "a").border_box == renderer.Rect(70.0, 20.0, 8.0, 16.0)

    # Abspos inside relative span inside relative block (both offsets apply once)
    _, r3 = _layout(
        prefix
        + '<div style="position:relative;left:30px;top:20px"><p>abc <span style="position:relative;left:10px;top:5px">d<b id="a" style="position:absolute">X</b></span></p></div>'
    )
    assert _find_by_id(r3, "a").border_box == renderer.Rect(80.0, 25.0, 8.0, 16.0)


def test_content_size_includes_relative_inline_offsets() -> None:
    prefix = "<!DOCTYPE html><style>body{margin:0}p{margin:0}</style>"

    p1, _ = _layout(
        prefix
        + '<!DOCTYPE html><p>ab<span style="position:relative;top:16px">cd</span>ef</p>'
    )
    assert p1.content_size() == renderer.Size(400.0, 32.0)

    # Negative coordinates do not expand extent
    p2, _ = _layout(
        prefix
        + '<!DOCTYPE html><p>ab<span style="position:relative;top:-32px;left:-100px">cd</span>ef</p>'
    )
    assert p2.content_size() == renderer.Size(400.0, 16.0)

    # Overflow hidden clips relative inline extent
    p3, _ = _layout(
        prefix
        + '<!DOCTYPE html><div style="width:40px;height:16px;overflow:hidden"><span style="position:relative;top:16px;left:40px">cd</span></div>'
    )
    assert p3.content_size(width=40.0) == renderer.Size(40.0, 16.0)


@pytest.mark.slow
def test_10000_nested_relative_blocks_with_inline_block_linear() -> None:
    import time

    n = 10_000
    html = (
        '<body style="margin:0">'
        + '<div style="position:relative;left:1px">' * n
        + '<span id="a" style="display:inline-block">q</span>'
        + "</div>" * n
        + "</body>"
    )
    t0 = time.perf_counter()
    _, root = _layout(html, width=400.0)
    dt = time.perf_counter() - t0
    assert dt < 5.0
    # Walk down to the leaf inline-block iteratively
    cur: renderer.Box = root
    while cur.children and not getattr(cur, "is_inline_block", False):
        cur = cur.children[0]
    assert cur.border_box.x == float(n)


# ---------------------------------------------------------------------------
# Seeded random-page hang test in a subprocess
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_random_positioned_pages_terminate_in_subprocess() -> None:
    script = """
import base64
import random
from fastenough import dom, renderer
from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer
from fastenough.renderer.images import encode_png

rng = random.Random(20260411)
positions = ["static", "relative", "absolute", "fixed", "sticky"]
insets = ["auto", "0px", "10px", "-20px", "25%", "calc(10px + 5%)"]
zs = ["auto", "-5", "0", "3"]
overflows = ["visible", "hidden"]
bm = BitmapFontMeasurer()
img_url = "data:image/png;base64," + base64.b64encode(
    encode_png(4, 4, b"\\xff\\x00\\x00\\xff" * 16)
).decode("ascii")

for _ in range(80):
    parts = ['<body style="margin:0">']
    for i in range(6):
        pos = rng.choice(positions)
        top = rng.choice(insets)
        left = rng.choice(insets)
        right = rng.choice(insets)
        z = rng.choice(zs)
        ov = rng.choice(overflows)
        fl = rng.choice(["none", "left", "right"])
        parts.append(
            f'<div style="position:{pos};top:{top};left:{left};right:{right};'
            f'z-index:{z};overflow:{ov};float:{fl};width:60px;height:20px;'
            f'padding:2px;border:1px solid #000;background:#eee">box{i}'
            f'<span style="position:relative;left:{rng.choice(["0px", "8px"])};'
            f'top:{rng.choice(["0px", "4px"])};z-index:{rng.choice(zs)};'
            f'opacity:{rng.choice(["1", "0.5"])}">'
            f'<span style="display:inline-block;padding:1px">ib</span>'
            f'<img src="{img_url}" width="4" height="4">'
            f'<b style="position:absolute;padding:2px;border:1px solid">ab</b>'
            f'</span>'
        )
    parts.append("</div>" * 6 + "</body>")
    html = "".join(parts)
    page = renderer.Page(dom.parse(html), viewport_width=320.0, viewport_height=240.0)
    for w in (40.0, 320.0):
        page.layout(width=w, measurer=bm)
        page.display_list(width=w, measurer=bm)
    renderer.TextBackend(columns=40).render(page)
"""
    res = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert res.returncode == 0, res.stderr
