"""Tests for container queries in layout and size/style containment (step 11c-2)."""

from __future__ import annotations

import random

import pytest

from fastenough import css, dom
from fastenough.renderer import (
    CellMeasurer,
    Page,
    RasterBackend,
    TextBackend,
    encode_png,
)
from fastenough.renderer.boxes import BlockBox, ReplacedBox, build_box_tree

SVG_40_30 = b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="30"></svg>'
PNG_2_2 = encode_png(2, 2, bytes([200, 0, 0, 255]) * 4)


def _by_id(root: BlockBox) -> dict[str, BlockBox | ReplacedBox]:
    """Collect laid-out principal boxes keyed by DOM element id."""
    out: dict[str, BlockBox | ReplacedBox] = {}
    stack: list[object] = [root]
    while stack:
        box = stack.pop()
        el = getattr(box, "element", None)
        eid = el.get_attribute("id") if hasattr(el, "get_attribute") else None
        if (
            eid
            and isinstance(box, (BlockBox, ReplacedBox))
            and getattr(box, "pseudo_element", None) is None
            and eid not in out
        ):
            out[eid] = box
        children = getattr(box, "children", ())
        stack.extend(reversed(children))
    return out


def _texts(root: BlockBox) -> list[str]:
    """Collect all rendered line fragment and marker strings in tree order."""
    out: list[str] = []
    stack: list[object] = [root]
    while stack:
        box = stack.pop()
        marker = getattr(box, "marker", None)
        if marker is not None and marker.text:
            out.append(marker.text)
        for line in getattr(box, "lines", ()):
            for frag in line.fragments:
                if frag.text:
                    out.append(frag.text)
        stack.extend(reversed(getattr(box, "children", ())))
    return out


def _layout_ids(
    html: str,
    *,
    width: int = 600,
    height: int = 800,
    loader=None,
) -> tuple[BlockBox, dict[str, BlockBox | ReplacedBox]]:
    page = Page(
        dom.parse(html),
        viewport_width=width,
        viewport_height=height,
        url="https://ex.test/",
        loader=loader,
    )
    root = page.layout()
    return root, _by_id(root)


# -- Chrome containment table (11 rows + replaced variants) ------------------


def test_chrome_containment_table():
    def svg_loader(_u: str) -> bytes:
        return SVG_40_30

    html = """<!doctype html><style>
    body { width: 600px; margin: 0; }
    .s { container-type: size; }
    .i { container-type: inline-size; }
    p { margin: 0; width: 300px; height: 20px; }
    .q { width: 10px; height: 10px; }
    @container (width > 0px) { .q { width: 77px; } }
    .xx { width: 50cqw; height: 20px; }
    </style>
    <div id="r1" class="s"><p></p></div>
    <div id="r2" class="i"><p></p><p></p></div>
    <div id="r3f" class="i" style="float:left"><p></p></div>
    <div style="clear:both"></div>
    <div id="r3ib" class="i" style="display:inline-block"><p></p></div>
    <div style="display:flex"><div id="r3rf" class="i"><p></p></div></div>
    <div style="position:relative"><div id="r3abs" class="i" style="position:absolute"><p></p></div></div>
    <div style="display:grid;grid-template-columns:auto 1fr"><div id="r3grid" class="i"><p></p></div></div>
    <div style="display:flex"><div id="r4s" class="s" style="flex-grow:1"><p></p></div><div style="width:0;height:20px"></div></div>
    <div style="display:flex;flex-direction:column;width:200px"><div id="r5col" class="i"><div id="r5child" class="xx"></div></div></div>
    <div id="r6min" class="s" style="height:50px;min-height:80px"><p></p></div>
    <div id="r7ar" class="s" style="aspect-ratio:2"><p></p></div>
    <div id="r8par" class="i" style="margin-top:30px"><div id="r8kid" style="margin-top:40px;height:10px"></div></div>
    <div style="width:200px"><span id="r9span" class="i"><div id="r9q" class="q"></div></span></div>
    <table><tr><td id="r10td" class="i" style="padding:0;border:0"><div class="q" style="width:123px;height:20px"></div></td></tr></table>
    <img id="r11img_s" class="s" src="a.svg">
    <img id="r11img_i" class="i" src="a.svg">
    <img id="r11img_s_war" class="s" style="width:100px;aspect-ratio:2" src="a.svg">
    <img id="r11img_s_h" class="s" style="height:60px" src="a.svg">
    <img id="r11img_i_w" class="i" style="width:100px" src="a.svg">
    <img id="r11img_i_ar" class="i" style="aspect-ratio:2" src="a.svg">
    """
    _, by_id = _layout_ids(html, loader=svg_loader)
    assert by_id["r1"].border_box.width == 600.0
    assert by_id["r1"].border_box.height == 0.0
    assert by_id["r2"].border_box.width == 600.0
    assert by_id["r2"].border_box.height == 40.0
    for rid in ("r3f", "r3ib", "r3rf", "r3abs", "r3grid"):
        assert by_id[rid].border_box.width == 0.0, rid
        assert by_id[rid].border_box.height == 20.0, rid
    assert by_id["r4s"].border_box.width == 600.0
    assert by_id["r4s"].border_box.height == 20.0
    assert by_id["r5col"].border_box.width == 200.0
    assert by_id["r5col"].border_box.height == 20.0
    assert by_id["r5child"].border_box.width == 100.0
    assert by_id["r6min"].border_box.width == 600.0
    assert by_id["r6min"].border_box.height == 80.0
    assert by_id["r7ar"].border_box.width == 600.0
    assert by_id["r7ar"].border_box.height == 300.0
    assert by_id["r8kid"].border_box.y - by_id["r8par"].border_box.y == 40.0
    assert by_id["r9q"].border_box.width == 10.0
    assert by_id["r10td"].border_box.width == 123.0
    assert (
        by_id["r11img_s"].border_box.width,
        by_id["r11img_s"].border_box.height,
    ) == (
        0.0,
        0.0,
    )
    assert (
        by_id["r11img_i"].border_box.width,
        by_id["r11img_i"].border_box.height,
    ) == (
        0.0,
        30.0,
    )
    assert (
        by_id["r11img_s_war"].border_box.width,
        by_id["r11img_s_war"].border_box.height,
    ) == (100.0, 50.0)
    assert (
        by_id["r11img_s_h"].border_box.width,
        by_id["r11img_s_h"].border_box.height,
    ) == (0.0, 60.0)
    assert (
        by_id["r11img_i_w"].border_box.width,
        by_id["r11img_i_w"].border_box.height,
    ) == (100.0, 30.0)
    assert (
        by_id["r11img_i_ar"].border_box.width,
        by_id["r11img_i_ar"].border_box.height,
    ) == (0.0, 0.0)


# -- Layout modes, queries, units, and nesting -------------------------------


def test_queries_and_units_in_block_flex_grid_pos_and_table():
    html = """<!doctype html><style>
    body { margin: 0; width: 600px; }
    .box { height: 10px; width: 10px; }
    @container (width >= 200px) { .q { width: 80px; } }
    @container (width >= 250px) and (height >= 40px) { .qh { width: 95px; height: 25cqb; } }
    </style>
    <div style="width:220px;container-type:inline-size"><div id="blk" class="box q"></div></div>
    <div style="display:flex;width:400px">
      <div style="container-type:size;flex-grow:1"><div id="flex_s" class="box qh"></div></div>
      <div style="width:100px;height:60px"></div>
    </div>
    <div style="display:flex;flex-direction:column;width:150px">
      <div style="width:150px;height:10px"></div>
      <div style="container-type:inline-size"><div id="col_i" class="box" style="width:50cqi"></div></div>
    </div>
    <div style="display:grid;grid-template-columns:260px;grid-template-rows:50px">
      <div style="container-type:size"><div id="grid_s" class="box qh"></div></div>
    </div>
    <div style="position:relative;width:300px;height:80px">
      <div style="position:absolute;inset:0;container-type:size"><div id="abs_s" class="box qh"></div></div>
    </div>
    <table>
      <caption style="container-type:inline-size;width:240px"><div id="cap_q" class="box q"></div></caption>
      <tr><td style="container-type:inline-size;width:240px"><div id="td_q" class="box q"></div></td></tr>
    </table>
    """
    _, by_id = _layout_ids(html)
    assert by_id["blk"].border_box.width == 80.0
    assert by_id["flex_s"].border_box.width == 95.0
    assert by_id["flex_s"].border_box.height == 15.0  # 25% of 60px line height
    assert by_id["col_i"].border_box.width == 75.0  # 50cqi of 150px column flex width
    assert by_id["grid_s"].border_box.width == 95.0
    assert by_id["grid_s"].border_box.height == 12.5  # 25% of 50px row track
    assert by_id["abs_s"].border_box.width == 95.0
    assert by_id["abs_s"].border_box.height == 20.0  # 25% of 80px cb
    assert by_id["cap_q"].border_box.width == 80.0
    assert by_id["td_q"].border_box.width == 10.0  # td is not a container


def test_column_flex_relayout_matches_direct_width():
    item_css = """
    .card { container-type: inline-size; }
    .inner { width: 20px; height: 12px; }
    @container (width >= 180px) { .inner { width: 90cqi; } }
    """
    flex_html = f"""<!doctype html><style>body{{margin:0}}{item_css}</style>
    <div style="display:flex;flex-direction:column;width:200px">
      <div class="card"><div id="f" class="inner"></div></div>
    </div>"""
    direct_html = f"""<!doctype html><style>body{{margin:0}}{item_css}</style>
    <div style="width:200px"><div class="card"><div id="d" class="inner"></div></div></div>"""
    _, f_ids = _layout_ids(flex_html)
    _, d_ids = _layout_ids(direct_html)
    assert f_ids["f"].border_box.width == 180.0
    assert f_ids["f"].border_box.width == d_ids["d"].border_box.width
    assert f_ids["f"].border_box.height == d_ids["d"].border_box.height


def test_nested_containers_and_display_none_contents():
    html = """<!doctype html><style>
    body { margin: 0; }
    .outer { container-type: inline-size; width: 400px; }
    .mid { container-type: inline-size; width: 100px; }
    @container (width >= 350px) { .mid { width: 240px; } }
    .leaf { width: 10px; height: 10px; }
    @container (width >= 200px) { .leaf { width: 50cqi; } }
    .off { container-type: size; width: 300px; height: 100px; }
    .c { container-type: size; display: contents; }
    </style>
    <div class="outer">
      <div id="mid" class="mid"><div id="leaf" class="leaf"></div></div>
    </div>
    <div class="outer" style="width:120px">
      <div class="off" style="display:none"><div id="hidden_leaf" class="leaf"></div></div>
      <div class="c"><div id="contents_leaf" class="leaf" style="width:25cqi"></div></div>
    </div>
    """
    _, by_id = _layout_ids(html)
    assert by_id["mid"].border_box.width == 240.0
    assert by_id["leaf"].border_box.width == 120.0
    assert "hidden_leaf" not in by_id
    # display: contents is not a query container, so cqi skips it to outer (120px).
    assert by_id["contents_leaf"].border_box.width == 30.0


# -- Style containment: counters and quotes ----------------------------------


def test_style_containment_counters_and_quotes():
    html = """<!doctype html><style>
    body { margin: 0; quotes: "[" "]" "(" ")"; }
    .i { container-type: inline-size; }
    .inc { counter-increment: c 1; }
    .out::before { content: counter(c); }
    .all::before { content: counters(c, "."); }
    .qo::before { content: open-quote; }
    .qc::before { content: close-quote; }
    </style>
    <div style="counter-reset: c 10">
      <div class="i"><div class="inc"></div><span id="c_in" class="all"></span></div>
      <div id="c_out"><span class="out"></span></div>
    </div>
    <ol><li class="i">a<li class="i">b<li>c</ol>
    <span class="qo"></span>
    <span class="i"><span class="qo"></span><span id="q_span_in" class="qo"></span></span>
    <span id="q_after" class="qc"></span>
    """
    doc = dom.parse(html)
    page = Page(doc, viewport_width=400)
    root = page.layout()
    text = " ".join(_texts(root))
    assert "10.1" in text
    assert "1." in text
    assert "2." in text
    assert "3." in text
    by_id = _by_id(root)
    assert [f.text for ln in by_id["c_out"].lines for f in ln.fragments] == ["10"]
    grid = TextBackend(columns=40, ascii=True).render(page).to_string()
    assert "(" in grid
    assert "]" in grid


# -- Text mode ---------------------------------------------------------------


def test_text_mode_container_queries_and_same_page_across_measurers():
    html = """<!doctype html><style>
    body { margin: 0; }
    .box { container-type: inline-size; width: 320px; }
    .msg::before { content: "narrow"; }
    @container (width >= 200px) { .msg::before { content: "wide"; } }
    .fill { width: 50cqw; height: 32px; }
    </style>
    <div class="box"><div class="msg"></div><div id="f" class="fill"></div></div>
    """
    page = Page(dom.parse(html), viewport_width=640)
    pixel_root = page.layout()
    assert _by_id(pixel_root)["f"].border_box.width == 160.0

    grid = TextBackend(columns=80).render(page)
    assert "wide" in grid.to_string()
    text_root = page.layout(width=640.0, measurer=CellMeasurer())
    assert _by_id(text_root)["f"].border_box.width == 160.0

    narrow = TextBackend(columns=20).render(
        Page(dom.parse(html.replace("320px", "120px")))
    )
    assert "narrow" in narrow.to_string()


# -- Deferred subtree feature parity -----------------------------------------


def test_deferred_subtree_features():
    fetched: list[str] = []

    def loader(url: str):
        fetched.append(url)
        return PNG_2_2

    html = """<!doctype html><style>
    body { margin: 0; width: 400px; }
    .c { container-type: inline-size; width: 250px; }
    .c::before { content: "pre"; }
    .c::after { content: "post"; }
    @container (width >= 200px) {
      .c::before { content: "WIDE"; }
      fieldset.c > legend { color: rgb(255, 0, 0); }
      .a { position: absolute; left: 10px; top: 5px; width: 40px; height: 20px; }
    }
    </style>
    <div class="c">
      <div style="display:contents"><span>hello</span><br><span>world</span></div>
      <input id="inp" type="text" value="v">
      <button class="c" id="btn" style="width:120px"><span id="btn_s" style="width:50cqi;display:inline-block">k</span></button>
      <img id="lazy" src="https://ex.test/pic.png">
      <div>inline-before<div>anon-block</div></div>
      <table><tr><td>td-wrap</td></tr></table>
    </div>
    <fieldset class="c" id="fs" style="width:220px"><legend id="leg">L</legend><div>body</div></fieldset>
    <div id="rel" style="position:relative;width:300px;height:100px">
      <div class="c" style="width:240px"><div id="abs_kid" class="a"></div><div id="flt_kid" style="float:left;width:20px;height:15px"></div></div>
    </div>
    """
    root, by_id = _layout_ids(html, loader=loader)
    txt = " ".join(_texts(root))
    assert "WIDE" in txt
    assert "post" in txt
    assert "hello" in txt
    assert "world" in txt
    assert "https://ex.test/pic.png" in fetched
    assert (by_id["lazy"].border_box.width, by_id["lazy"].border_box.height) == (
        2.0,
        2.0,
    )
    assert by_id["btn_s"].border_box.width > 0.0
    assert by_id["leg"].border_box.height > 0.0
    rel_box = by_id["rel"].padding_box
    abs_box = by_id["abs_kid"].border_box
    assert (abs_box.x, abs_box.y, abs_box.width, abs_box.height) == (
        rel_box.x + 10.0,
        rel_box.y + 5.0,
        40.0,
        20.0,
    )
    assert by_id["flt_kid"].border_box.height == 15.0
    assert by_id["rel"].has_abs_pos
    assert by_id["rel"].has_stacking


def test_caller_resolver_left_untouched_and_unchanged_non_container_path():
    html = """<!doctype html><style>
    .c { container-type: inline-size; width: 300px; }
    .q { width: 10px; height: 10px; }
    @container (width > 100px) { .q { width: 88px; } }
    </style><div class="c"><div id="q" class="q"></div></div>"""
    doc = dom.parse(html)
    sheet = css.parse_stylesheet(
        ".c{container-type:inline-size;width:300px}.q{width:10px;height:10px}@container (width > 100px){.q{width:88px}}"
    )
    caller_resolver = css.StyleResolver(author=sheet, viewport=(600, 400))
    page = Page(doc, resolver=caller_resolver)
    root = page.layout()
    assert _by_id(root)["q"].border_box.width == 10.0

    # Plain page without containers builds identically with or without deferred dict.
    plain_html = "<style>body{margin:0}p{width:50%;height:12px}</style><p>hi</p><div><span>a</span><div>b</div></div>"
    plain_doc = dom.parse(plain_html)
    plain_res = css.StyleResolver(user_agent=css.default_stylesheet())
    plain_a = build_box_tree(plain_doc, plain_res)
    deferred: dict = {}
    plain_b = build_box_tree(plain_doc, plain_res, deferred=deferred)
    assert deferred == {}
    assert [type(c).__name__ for c in plain_a.children] == [
        type(c).__name__ for c in plain_b.children
    ]
    assert (
        Page(plain_doc, viewport_width=400).display_list()
        == Page(dom.parse(plain_html), viewport_width=400).display_list()
    )


def test_paint_and_display_list_with_deferred_container():
    html = """<!doctype html><style>
    body { margin: 0; }
    .card { container-type: inline-size; width: 40px; padding: 2px; background: #eee; }
    .bar { height: 10px; width: 50cqi; background: red; }
    </style><div class="card"><div class="bar"></div></div>"""
    page = Page(dom.parse(html), viewport_width=100, viewport_height=40)
    target = RasterBackend(100, 40)
    page.paint(target)
    rgba = target.to_image().rgba
    off = (5 * 100 + 5) * 4
    assert tuple(rgba[off : off + 4]) == (255, 0, 0, 255)
    off2 = (5 * 100 + 25) * 4
    assert tuple(rgba[off2 : off2 + 4]) == (238, 238, 238, 255)


# -- Phase 1: column-wrap flex and inline-size containers (11c-3) ------------


def test_column_wrap_flex_inline_size_container_geometry():
    html = """<!doctype html><style>
    #f{display:flex;flex-direction:column;flex-wrap:wrap;width:300px;margin-top:100px;margin-left:50px}
    #c{container-type:inline-size;border:1px solid black}
    #k{height:20px;border:1px solid black;margin:1px 2cqw}
    #k2{height:10px}
    </style>
    <div id="f"><div id="c"><div id="k"></div><div id="k2"></div></div></div>"""
    page = Page(dom.parse(html), viewport_width=1000, viewport_height=613)
    root = page.layout()
    by_id = _by_id(root)
    assert (
        by_id["f"].border_box.x,
        by_id["f"].border_box.y,
        by_id["f"].border_box.width,
        by_id["f"].border_box.height,
    ) == pytest.approx((58.0, 100.0, 300.0, 36.0))
    assert (
        by_id["c"].border_box.x,
        by_id["c"].border_box.y,
        by_id["c"].border_box.width,
        by_id["c"].border_box.height,
    ) == pytest.approx((58.0, 100.0, 300.0, 36.0))
    assert (
        by_id["k"].border_box.x,
        by_id["k"].border_box.y,
        by_id["k"].border_box.width,
        by_id["k"].border_box.height,
    ) == pytest.approx((64.96, 102.0, 286.08, 22.0))
    assert (
        by_id["k2"].border_box.x,
        by_id["k2"].border_box.y,
        by_id["k2"].border_box.width,
        by_id["k2"].border_box.height,
    ) == pytest.approx((59.0, 125.0, 298.0, 10.0))

    # Raster backend paints #k inside #c at the stretched position (not at x=1).
    raster_html = html.replace(
        "#k{height:20px;border:1px solid black;margin:1px 2cqw}",
        "#k{height:20px;border:1px solid black;margin:1px 2cqw;background:rgb(255,0,0)}",
    )
    buf = RasterBackend(400, 200)
    Page(dom.parse(raster_html), viewport_width=1000, viewport_height=613).paint(buf)
    rgba = buf.to_image().rgba
    # (100, 110) is well inside #k's 286.08px stretched box, while (10, 10) is white.
    inside = (110 * 400 + 100) * 4
    assert tuple(rgba[inside : inside + 4]) == (255, 0, 0, 255)
    outside = (10 * 400 + 10) * 4
    assert tuple(rgba[outside : outside + 4]) == (255, 255, 255, 255)

    # Text mode renders the stretched child inside the container.
    text_html = """<!doctype html><style>
    body{margin:0}
    #f{display:flex;flex-direction:column;flex-wrap:wrap;width:320px}
    #c{container-type:inline-size;border:8px solid black}
    #k{height:16px;margin:0 10cqw}
    </style><div id="f"><div id="c"><div id="k">hello</div></div></div>"""
    text_page = Page(dom.parse(text_html), viewport_width=640, viewport_height=480)
    grid = TextBackend(columns=80).render(text_page)
    text_root = text_page.layout(width=640.0, measurer=CellMeasurer())
    t_ids = _by_id(text_root)
    assert t_ids["k"].border_box.width > 200.0
    assert "hello" in grid.to_string()


def test_column_wrap_flex_nested_and_stretch_and_outer_dep():
    nested_html = """<!doctype html><style>
    body{margin:0}
    .f{display:flex;flex-direction:column;flex-wrap:wrap;width:400px;height:300px}
    .c{container-type:inline-size}
    .k{height:10px;width:50cqi}
    </style>
    <div class="f"><div id="c1" class="c"><div id="k1" class="k"></div>
      <div class="f" style="width:auto;height:200px"><div id="c2" class="c"><div id="k2" class="k"></div></div></div>
    </div></div>"""
    _, by_id = _layout_ids(nested_html, width=800, height=600)
    assert by_id["c1"].border_box.width == 400.0
    assert by_id["k1"].border_box.width == 200.0
    assert by_id["c2"].border_box.width == 400.0
    assert by_id["k2"].border_box.width == 200.0

    stretch_html = """<!doctype html><style>
    body{margin:0}
    #f{display:flex;flex-direction:column;flex-wrap:wrap;align-items:stretch;width:300px}
    #c{container-type:inline-size;border:1px solid black}
    #k{height:20px;margin:1px 2cqw}
    </style><div id="f"><div id="c"><div id="k"></div></div></div>"""
    _, s_ids = _layout_ids(stretch_html, width=800, height=600)
    assert s_ids["c"].border_box.width == 300.0
    assert s_ids["k"].border_box.x == pytest.approx(1.0 + 5.96)
    assert s_ids["k"].border_box.width == pytest.approx(298.0 - 2 * 5.96)

    # Outer named container size changes must invalidate inner subtree cache hits.
    outer_dep_html = """<!doctype html><style>
    body{margin:0}
    #f{display:flex;flex-direction:column;flex-wrap:wrap;width:300px;height:400px}
    #c1{container-type:inline-size;container-name:outer}
    #c2{container-type:inline-size}
    #k{height:10px;width:10px}
    @container outer (width > 100px){#k{width:77px}}
    </style><div id="f"><div id="c1"><div id="c2"><div id="k"></div></div></div></div>"""
    _, o_ids = _layout_ids(outer_dep_html, width=800, height=600)
    assert o_ids["k"].border_box.width == 77.0


# -- Phase 2: auto-height size container block size (11c-3) ------------------


@pytest.mark.parametrize(
    ("body_html", "expected_c_h", "expected_k_w", "expected_k_h"),
    [
        (
            (
                '<div id="c" class="s" style="display:grid;grid-template-rows:40px 30px">'
                '<div id="k" class="k"></div></div>'
            ),
            70.0,
            10.0,
            0.0,
        ),
        (
            (
                '<div id="c" class="s" style="display:grid;grid-template-rows:40px;min-height:100px">'
                '<div id="k" class="k"></div></div>'
            ),
            100.0,
            10.0,
            0.0,
        ),
        (
            (
                '<div id="c" class="s" style="display:grid;grid-template-rows:40px;max-height:20px">'
                '<div id="k" class="k"></div></div>'
            ),
            20.0,
            10.0,
            0.0,
        ),
        (
            (
                '<div id="c" class="s" style="display:grid;grid-template-rows:40px">'
                '<div id="k" class="k q"></div></div>'
            ),
            40.0,
            10.0,
            0.0,
        ),
        (
            (
                '<div id="c" class="s" style="display:flex;min-height:80px">'
                '<div id="k" class="k"></div></div>'
            ),
            80.0,
            10.0,
            0.0,
        ),
        (
            (
                '<div id="c" class="s" style="min-height:80px">'
                '<div id="k" class="k"></div></div>'
            ),
            80.0,
            10.0,
            0.0,
        ),
        (
            (
                '<div><div id="c" class="s" style="height:50%;min-height:30px">'
                '<div id="k" class="k"></div></div></div>'
            ),
            30.0,
            10.0,
            0.0,
        ),
        (
            (
                '<div id="c" class="s" style="height:50px;min-height:80px">'
                '<div id="k" class="k"></div></div>'
            ),
            80.0,
            10.0,
            40.0,
        ),
        (
            (
                '<div id="c" class="s" style="height:200px;max-height:20px">'
                '<div id="k" class="k"></div></div>'
            ),
            20.0,
            10.0,
            10.0,
        ),
        (
            (
                '<div id="c" class="s" style="display:grid;height:60px">'
                '<div id="k" class="k"></div></div>'
            ),
            60.0,
            10.0,
            30.0,
        ),
        (
            (
                '<div id="c" class="s" style="aspect-ratio:2;width:200px">'
                '<div id="k" class="k"></div></div>'
            ),
            100.0,
            10.0,
            50.0,
        ),
        (
            (
                '<div id="c" class="s" style="display:grid;aspect-ratio:2;width:200px">'
                '<div id="k" class="k"></div></div>'
            ),
            100.0,
            10.0,
            50.0,
        ),
        (
            (
                '<div style="display:flex;height:120px">'
                '<div id="c" class="s" style="display:grid">'
                '<div id="k" class="k"></div></div></div>'
            ),
            120.0,
            10.0,
            60.0,
        ),
        (
            (
                '<div style="display:grid;grid-template-rows:90px">'
                '<div id="c" class="s">'
                '<div id="k" class="k"></div></div></div>'
            ),
            90.0,
            10.0,
            45.0,
        ),
        (
            (
                '<div id="c" class="s" style="position:absolute;top:300px;bottom:100px">'
                '<div id="k" class="k"></div></div>'
            ),
            213.0,
            10.0,
            106.5,
        ),
        (
            (
                '<div style="display:flex;flex-direction:column;height:200px">'
                '<div id="c" class="s" style="flex:1">'
                '<div id="k" class="k"></div></div></div>'
            ),
            200.0,
            10.0,
            100.0,
        ),
        (
            (
                '<div style="display:flex;flex-direction:column;height:200px">'
                '<div id="c" class="s" style="min-height:60px">'
                '<div id="k" class="k"></div></div></div>'
            ),
            60.0,
            10.0,
            30.0,
        ),
    ],
)
def test_size_container_query_block_size_chrome_table(
    body_html: str,
    expected_c_h: float,
    expected_k_w: float,
    expected_k_h: float,
):
    html = f"""<!doctype html><style>
    body{{margin:8px}}
    .s{{container-type:size}}
    .k{{height:50cqh;width:10px}}
    @container (min-height: 30px) {{ .q {{ width: 77px; }} }}
    </style>{body_html}"""
    _, by_id = _layout_ids(html, width=1000, height=613)
    assert by_id["c"].border_box.height == pytest.approx(expected_c_h)
    assert by_id["k"].border_box.width == pytest.approx(expected_k_w)
    assert by_id["k"].border_box.height == pytest.approx(expected_k_h)


# -- Phase 3: size-contained grid automatic minimum size in flex (11c-3) -----


def test_size_contained_grid_flex_min_width_and_intrinsic():
    html = """<!doctype html><style>
    body{margin:0}
    .row{display:flex;width:60px}
    .it{flex:1;width:178px}
    </style>
    <div class="row"><div id="g_size" class="it" style="display:grid;container-type:size;grid-template-columns:100px;height:10px"></div></div>
    <div class="row"><div id="g_none" class="it" style="display:grid;grid-template-columns:100px;height:10px"></div></div>
    <div class="row"><div id="g_inline_pad" class="it" style="display:grid;container-type:inline-size;grid-template-columns:100px;height:10px;padding:0 7px"></div></div>
    <div class="row"><div id="g_inline_auto" class="it" style="display:grid;container-type:inline-size;grid-template-columns:100px auto"></div></div>
    <div class="row"><div id="blk_inline" class="it" style="container-type:inline-size;height:10px"></div></div>
    <div id="flt_size" style="float:left;display:grid;container-type:size;grid-template-columns:100px;height:10px"><div style="width:40px"></div></div>
    <div style="clear:both"></div>
    <div id="igrid_size" style="display:inline-grid;container-type:size;grid-template-columns:100px;height:10px"><div style="width:40px"></div></div>
    <div id="ib_wrap" style="display:inline-block"><div style="display:grid;container-type:size;grid-template-columns:100px;height:10px"><div style="width:40px"></div></div></div>
    """
    _, by_id = _layout_ids(html, width=600, height=400)
    assert by_id["g_size"].border_box.width == 60.0
    assert by_id["g_none"].border_box.width == 100.0
    assert by_id["g_inline_pad"].border_box.width == 114.0
    assert by_id["g_inline_auto"].border_box.width == 100.0
    assert by_id["blk_inline"].border_box.width == 60.0
    assert by_id["flt_size"].border_box.width == 100.0
    assert by_id["igrid_size"].border_box.width == 100.0
    assert by_id["ib_wrap"].border_box.width == 100.0


# -- Phase 4: empty flex and grid min-height / max-height (11c-3) ------------


@pytest.mark.parametrize(
    ("style", "expected_h"),
    [
        ("display:flex;height:10px;min-height:50px", 50.0),
        ("display:flex;flex-direction:column;height:10px;min-height:50px", 50.0),
        ("display:inline-flex;width:30px;height:10px;min-height:50px", 50.0),
        ("display:grid;height:10px;min-height:50px", 50.0),
        ("display:flex;height:100px;max-height:30px", 30.0),
        ("display:grid;height:100px;max-height:30px", 30.0),
        ("display:flex;height:100px;max-height:30px;min-height:40px", 40.0),
        (
            "display:flex;box-sizing:border-box;height:3.6px;min-height:37px;border:3px solid",
            37.0,
        ),
        ("display:block;height:10px;min-height:50px", 50.0),
        ("display:block;height:100px;max-height:30px", 30.0),
        ("display:block;height:100px;max-height:30px;min-height:40px", 40.0),
        (
            "display:block;box-sizing:border-box;height:3.6px;min-height:37px;border:3px solid",
            37.0,
        ),
    ],
)
def test_empty_flex_grid_and_block_min_max_height(style: str, expected_h: float):
    html = f'<!doctype html><style>body{{margin:0}}</style><div id="t" style="{style}"></div>'
    _, by_id = _layout_ids(html, width=400, height=400)
    assert by_id["t"].border_box.height == pytest.approx(expected_h)


# -- Step 11c-3b: stale container/flex frame caches inside column-wrap flex --


def test_column_wrap_flex_descendant_container_and_block_repro():
    # Smallest reproduction (Chrome 158 at 1000px viewport, body margin 8px).
    html = """<!doctype html><style>
    #f{display:flex;flex-direction:column;flex-wrap:wrap}
    #a{width:200px;height:20px}
    #i{padding:8px 2cqw}
    #c{container-type:size;padding:6px 0;border:1px solid}
    </style>
    <div id="f"><div id="a"></div><div id="i"><div id="c"></div></div></div>"""
    _, by_id = _layout_ids(html, width=1000, height=700)
    assert (
        by_id["f"].border_box.x,
        by_id["f"].border_box.y,
        by_id["f"].border_box.width,
        by_id["f"].border_box.height,
    ) == pytest.approx((8.0, 8.0, 984.0, 50.0))
    assert (
        by_id["a"].border_box.x,
        by_id["a"].border_box.y,
        by_id["a"].border_box.width,
        by_id["a"].border_box.height,
    ) == pytest.approx((8.0, 8.0, 200.0, 20.0))
    assert (
        by_id["i"].border_box.x,
        by_id["i"].border_box.y,
        by_id["i"].border_box.width,
        by_id["i"].border_box.height,
    ) == pytest.approx((8.0, 28.0, 984.0, 30.0))
    assert (
        by_id["c"].border_box.x,
        by_id["c"].border_box.y,
        by_id["c"].border_box.width,
        by_id["c"].border_box.height,
    ) == pytest.approx((28.0, 36.0, 944.0, 14.0))

    # Shape 2: inline-size container with % width and cqh height inside a grid item
    # of a column-wrap flex inside an outer inline-size container.
    grid_html = """<!doctype html><style>
    body{margin:0}
    #outer{container-type:inline-size;width:400px}
    #f{display:flex;flex-direction:column;flex-wrap:wrap}
    #a{width:100px;height:20px}
    #g{display:grid}
    #c{container-type:inline-size;width:70%;height:11cqh}
    </style>
    <div id="outer"><div id="f"><div id="a"></div><div id="g"><div id="c"></div></div></div></div>"""
    _, g_ids = _layout_ids(grid_html, width=1000, height=768)
    assert g_ids["c"].border_box.width == pytest.approx(280.0)
    assert g_ids["c"].border_box.height == pytest.approx(84.48)

    # Shape 3: percentage-width block with cqb height two levels inside column-wrap flex.
    block_html = """<!doctype html><style>
    #outer{container-type:size;height:400px}
    #f{display:flex;flex-direction:column;flex-wrap:wrap}
    #a{width:420px;height:20px}
    #s{width:420px;height:10px}
    #b{width:48%;height:10cqb}
    </style>
    <div id="outer"><div id="f"><div id="a"></div><div id="i"><div id="s"></div><div id="w"><div id="b"></div></div></div></div></div>"""
    _, b_ids = _layout_ids(block_html, width=1000, height=700)
    assert b_ids["b"].border_box.width == pytest.approx(472.32)
    assert b_ids["b"].border_box.height == pytest.approx(40.0)


def test_column_wrap_flex_container_lines_and_outer_deps_preserved():
    # Reusing a cached container frame must restore its line boxes too.
    text_html = """<!doctype html><style>
    body{margin:0}
    #f{display:flex;flex-direction:column;flex-wrap:wrap}
    #a{width:200px;height:20px}
    #c{container-type:inline-size;border:1px solid}
    </style>
    <div id="f"><div id="a"></div><div id="c">hello world hello world</div></div>"""
    _, t_ids = _layout_ids(text_html, width=400, height=600)
    c_box = t_ids["c"]
    assert isinstance(c_box, BlockBox)
    assert c_box.border_box.width == pytest.approx(400.0)
    assert len(c_box.lines) == 1

    # Second build of an inner container hitting StyleResolver caches must still
    # retain outer container dependencies when an outer container later changes size.
    dep_html = """<!doctype html><style>
    body{margin:8px}
    .c1{display:grid;grid-template-columns:80px 1fr;container-type:size;height:11cqh;padding:2cqi 1cqh;margin:4px;border:1px solid}
    .c9{display:flex;flex-direction:column;container-type:size;width:70%;padding:2cqi 1cqh;margin:0 3cqi;position:relative}
    .c15{container-type:inline-size;width:200px;height:20px;margin:4px}
    .c16{display:table;width:25cqi;height:60px;margin:2cqw 0;border:1px solid}
    .c17{display:flex;flex-direction:row;container-type:size;width:70%;height:60px;padding:2cqi 1cqh;margin:4px}
    </style>
    <div class="c1"><div class="c9"><div id="t15" class="c15"><div class="c16"><div id="t17" class="c17"></div></div></div></div></div>"""
    _, d_ids = _layout_ids(dep_html, width=1000, height=700)
    assert d_ids["t17"].border_box.width == pytest.approx(35.772)


class _NoHitDict(dict):
    def get(self, *args, **kwargs):
        return None

    def __contains__(self, key):
        return False

    def __getitem__(self, key):
        raise KeyError(key)

    def __setitem__(self, key, value):
        pass

    def setdefault(self, key, default=None):
        return default


def _principal_boxes(root: BlockBox) -> list[tuple[str | None, object]]:
    out: list[tuple[str | None, object]] = []
    stack: list[object] = [root]
    while stack:
        box = stack.pop()
        if isinstance(box, (BlockBox, ReplacedBox)):
            el = getattr(box, "element", None)
            cls = el.get_attribute("class") if hasattr(el, "get_attribute") else None
            out.append((cls, box.border_box))
        stack.extend(reversed(getattr(box, "children", ())))
    return out


def _generate_container_page(rng: random.Random) -> str:
    rules = ["body{margin:8px}"]
    cls_idx = 0

    def next_cls() -> str:
        nonlocal cls_idx
        cls_idx += 1
        return f"c{cls_idx}"

    def make_node(depth: int) -> str:
        c = next_cls()
        decls: list[str] = []
        mode = rng.choice(
            ["block", "block", "flex-row", "flex-col", "flex-col-wrap", "grid"]
        )
        if mode == "flex-row":
            decls.append("display:flex;flex-direction:row")
            if rng.random() < 0.5:
                decls.append("flex-wrap:wrap")
        elif mode == "flex-col":
            decls.append("display:flex;flex-direction:column")
        elif mode == "flex-col-wrap":
            decls.append("display:flex;flex-direction:column;flex-wrap:wrap")
        elif mode == "grid":
            decls.append("display:grid")
            if rng.random() < 0.5:
                decls.append(
                    "grid-template-columns:"
                    + rng.choice(["1fr 1fr", "auto 50%", "80px 1fr"])
                )
        ct = rng.choice(["none", "none", "inline-size", "size"])
        if ct != "none":
            decls.append(f"container-type:{ct}")
        w = rng.choice(
            ["auto", "auto", "200px", "80px", "70%", "48%", "30cqw", "25cqi"]
        )
        if w != "auto":
            decls.append(f"width:{w}")
        h = rng.choice(["auto", "auto", "20px", "60px", "11cqh", "15cqb"])
        if h != "auto":
            decls.append(f"height:{h}")
        pad = rng.choice(["0", "6px 0", "8px 2cqw", "2cqi 1cqh"])
        if pad != "0":
            decls.append(f"padding:{pad}")
        mar = rng.choice(["0", "4px", "2cqw 0", "0 3cqi"])
        if mar != "0":
            decls.append(f"margin:{mar}")
        if rng.random() < 0.3:
            decls.append("border:1px solid")
        rules.append(f".{c}{{{';'.join(decls)}}}")
        if rng.random() < 0.25:
            rules.append(f"@container (width > 120px){{.{c}{{padding-left:10px}}}}")
        if depth >= 4 or (depth >= 2 and rng.random() < 0.3):
            text = "hi" if rng.random() < 0.3 else ""
            return f'<div class="{c}">{text}</div>'
        kids = "".join(make_node(depth + 1) for _ in range(rng.randint(1, 3)))
        return f'<div class="{c}">{kids}</div>'

    body = make_node(0)
    return "<!doctype html><style>" + "".join(rules) + "</style>" + body


@pytest.mark.slow
def test_generated_container_pages_match_with_caches_disabled(
    monkeypatch: pytest.MonkeyPatch,
):
    from fastenough.renderer.layout import block as block_mod

    orig_init = block_mod._Ctx.__init__
    rng = random.Random(42)

    for idx in range(200):
        html = _generate_container_page(rng)
        doc = dom.parse(html)
        cached_root = Page(doc, viewport_width=1000, viewport_height=700).layout()
        cached_boxes = _principal_boxes(cached_root)

        def _init_no_caches(self, *args, **kwargs):
            orig_init(self, *args, **kwargs)
            self.subtree_cache = _NoHitDict()
            self.container_frame_cache = _NoHitDict()
            self.flex_measure_cache = _NoHitDict()

        with monkeypatch.context() as mp:
            mp.setattr(block_mod._Ctx, "__init__", _init_no_caches)
            uncached_root = Page(
                dom.parse(html), viewport_width=1000, viewport_height=700
            ).layout()
        uncached_boxes = _principal_boxes(uncached_root)
        assert cached_boxes == uncached_boxes, f"page {idx} mismatch"
