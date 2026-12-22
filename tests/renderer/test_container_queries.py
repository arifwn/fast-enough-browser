"""Tests for container queries in layout and size/style containment (step 11c-2)."""

from __future__ import annotations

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
