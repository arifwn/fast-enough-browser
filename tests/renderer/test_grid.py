"""Tests for CSS Grid Layout Module Level 2."""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.renderer.boxes import BlockBox, ReplacedBox, TextBox, build_box_tree
from fastenough.renderer.images import Image


def _build(html: str, *, image_loader=None) -> BlockBox:
    doc = dom.parse(html)
    sheets = css.document_stylesheets(doc)
    resolver = css.StyleResolver(author=sheets)
    return build_box_tree(doc, resolver, image_loader=image_loader)


def _find_by_id(box: BlockBox, el_id: str) -> BlockBox | None:
    stack: list[object] = [box]
    while stack:
        cur = stack.pop()
        if isinstance(cur, BlockBox) and getattr(cur.element, "id", None) == el_id:
            return cur
        children = getattr(cur, "children", None)
        if children:
            stack.extend(reversed(children))
    return None


def test_grid_box_tree_containers_and_items() -> None:
    root = _build(
        """
        <div id="g" style="display:grid">
            hello
            <span id="s" style="float:left">world</span>
            <!-- whitespace-only text run below should vanish -->
            
            <div id="c" style="display:contents">
                <div id="ci">in-contents</div>
            </div>
            <div id="abs" style="position:absolute">abs</div>
            <div id="o2" style="order:2">two</div>
            <div id="o1" style="order:-1">one</div>
        </div>
        <span id="ig" style="display:inline-grid">x</span>
        """
    )
    g = _find_by_id(root, "g")
    assert g is not None
    assert g.is_grid is True
    assert g.is_inline_block is False

    ig = _find_by_id(root, "ig")
    assert ig is not None
    assert ig.is_grid is True
    assert ig.is_inline_block is True

    # Whitespace-only run vanished; abspos excluded from grid_items but kept in children.
    abs_box = _find_by_id(g, "abs")
    assert abs_box is not None
    assert abs_box.is_abs_pos is True
    assert abs_box in g.children
    assert abs_box not in g.grid_items

    # Float is ignored on grid items and inline span is blockified.
    s = _find_by_id(g, "s")
    assert s is not None
    assert s.is_float is False
    assert s.is_grid_item is True

    # display: contents child is promoted as a grid item.
    ci = _find_by_id(g, "ci")
    assert ci is not None
    assert ci.is_grid_item is True
    assert ci in g.grid_items

    # Order-modified document order: o1 (-1), anonymous "hello" (0), s (0), ci (0), o2 (2).
    assert len(g.grid_items) == 5
    assert getattr(g.grid_items[0].element, "id", None) == "o1"
    assert isinstance(g.grid_items[1], BlockBox)
    assert g.grid_items[1].is_anonymous
    assert isinstance(g.grid_items[1].children[0], TextBox)
    assert getattr(g.grid_items[2].element, "id", None) == "s"
    assert getattr(g.grid_items[3].element, "id", None) == "ci"
    assert getattr(g.grid_items[4].element, "id", None) == "o2"


def test_grid_box_tree_pseudo_and_replaced_items() -> None:
    img = Image(20, 10, b"\x00\x00\x00\xff" * 200)
    root = _build(
        """
        <style>
            #g::before { content: "B"; z-index: 1; }
            #g::after { content: "A"; }
        </style>
        <div id="g" style="display:grid">
            <img src="pic.png" alt="pic">
        </div>
        """,
        image_loader=lambda _url: img,
    )
    g = _find_by_id(root, "g")
    assert g is not None
    assert len(g.grid_items) == 3
    assert g.grid_items[0].pseudo_element == "::before"
    assert g.grid_items[0].is_grid_item is True
    assert g.grid_items[0].has_stacking is True
    assert isinstance(g.grid_items[1], ReplacedBox)
    assert g.grid_items[1].is_grid_item is True
    assert g.grid_items[2].pseudo_element == "::after"
    assert g.grid_items[2].is_grid_item is True


def _place(
    html: str,
    *,
    avail_w: float | None = 300.0,
    avail_h: float | None = None,
):
    from fastenough.renderer.fonts.metrics import CellMeasurer
    from fastenough.renderer.layout.grid import (
        _auto_place_items,
        _build_full_track_list,
        _build_line_name_index,
        _expand_track_list,
        _parse_grid_areas,
    )

    root = _build(html)
    g = _find_by_id(root, "g")
    assert g is not None
    st = g.style
    measurer = CellMeasurer()
    areas, area_rows, area_cols = _parse_grid_areas(st["grid-template-areas"])
    col_tracks, col_names = _expand_track_list(
        st["grid-template-columns"],
        area_cols,
        areas,
        is_row=False,
        avail_for_repeat=avail_w,
        gap=0.0,
        measurer=measurer,
    )
    row_tracks, row_names = _expand_track_list(
        st["grid-template-rows"],
        area_rows,
        areas,
        is_row=True,
        avail_for_repeat=avail_h,
        gap=0.0,
        measurer=measurer,
    )
    placed, min_r, max_r, min_c, max_c = _auto_place_items(
        g.grid_items,
        len(row_tracks),
        len(col_tracks),
        _build_line_name_index(row_names),
        _build_line_name_index(col_names),
        st["grid-auto-flow"],
    )
    full_cols = _build_full_track_list(
        col_tracks, st["grid-auto-columns"], min_c, max_c, placed, is_row=False
    )
    full_rows = _build_full_track_list(
        row_tracks, st["grid-auto-rows"], min_r, max_r, placed, is_row=True
    )
    return placed, full_rows, full_cols


def test_grid_placement_lines_names_areas_span_swap() -> None:
    placed, rows, cols = _place(
        """
        <div id="g" style="
            display:grid;
            grid-template-columns: [a] 50px [b] 50px [c] 50px [d];
            grid-template-areas: 'hdr hdr .' 'nav main main';
        ">
            <div id="i1" style="grid-area: hdr">1</div>
            <div id="i2" style="grid-column: b / -1; grid-row: 2">2</div>
            <div id="i3" style="grid-column: 3 / 1; grid-row: 3">3</div>
            <div id="i4" style="grid-column: 2 / span 2; grid-row: 4">4</div>
            <div id="i5" style="grid-column: missing 2; grid-row: 4">5</div>
        </div>
        """
    )
    by_id = {p.item.element.id: p for p in placed}
    assert (
        by_id["i1"].row_start,
        by_id["i1"].row_end,
        by_id["i1"].col_start,
        by_id["i1"].col_end,
    ) == (0, 1, 0, 2)
    assert (
        by_id["i2"].row_start,
        by_id["i2"].row_end,
        by_id["i2"].col_start,
        by_id["i2"].col_end,
    ) == (1, 2, 1, 3)
    # Swapped 3 / 1 -> 1 / 3 (0-based 0..2).
    assert (by_id["i3"].col_start, by_id["i3"].col_end) == (0, 2)
    # span 2 from line 2 (0-based 1) -> 1..3.
    assert (by_id["i4"].col_start, by_id["i4"].col_end) == (1, 3)
    # missing named line 2 -> implicit line past explicit end (line 6, 0-based 5..6).
    assert (by_id["i5"].col_start, by_id["i5"].col_end) == (5, 6)
    assert len(cols) == 6
    assert len(rows) == 4


def test_grid_placement_implicit_both_sides_and_auto_cycling() -> None:
    placed, _rows, cols = _place(
        """
        <div id="g" style="
            display:grid;
            grid-template-columns: 100px;
            grid-auto-columns: 10px 20px;
        ">
            <div id="neg" style="grid-column: -4">neg</div>
            <div id="pos" style="grid-column: 4">pos</div>
        </div>
        """
    )
    # Explicit col 1..2 is 0..1; -4 is line -2 -> col -2..-1 (2 leading implicit cols).
    # Trailing col 4 is col 3..4 (2 trailing implicit cols: 1..2, 2..3, 3..4 -> 3 trailing).
    by_id = {p.item.element.id: p for p in placed}
    assert (by_id["neg"].col_start, by_id["neg"].col_end) == (0, 1)
    assert (by_id["pos"].col_start, by_id["pos"].col_end) == (5, 6)
    # Leading implicit cycles backwards from (10, 20): 10, 20; explicit: 100; trailing: 10, 20, 10.
    assert [c.size for c in cols] == [10.0, 20.0, 100.0, 10.0, 20.0, 10.0]


def test_grid_placement_sparse_vs_dense_and_column_flow() -> None:
    placed_sparse, _, _ = _place(
        """
        <div id="g" style="display:grid; grid-template-columns: 10px 10px 10px;">
            <div id="a" style="grid-column: span 2">a</div>
            <div id="b" style="grid-column: span 2">b</div>
            <div id="c">c</div>
        </div>
        """
    )
    s = {p.item.element.id: (p.row_start, p.col_start) for p in placed_sparse}
    assert s == {"a": (0, 0), "b": (1, 0), "c": (1, 2)}

    placed_dense, _, _ = _place(
        """
        <div id="g" style="display:grid; grid-template-columns: 10px 10px 10px; grid-auto-flow: row dense;">
            <div id="a" style="grid-column: span 2">a</div>
            <div id="b" style="grid-column: span 2">b</div>
            <div id="c">c</div>
        </div>
        """
    )
    d = {p.item.element.id: (p.row_start, p.col_start) for p in placed_dense}
    assert d == {"a": (0, 0), "b": (1, 0), "c": (0, 2)}

    placed_col, _, _ = _place(
        """
        <div id="g" style="display:grid; grid-template-rows: 10px 10px; grid-auto-flow: column;">
            <div id="a">a</div>
            <div id="b">b</div>
            <div id="c">c</div>
        </div>
        """
    )
    cf = {p.item.element.id: (p.row_start, p.col_start) for p in placed_col}
    assert cf == {"a": (0, 0), "b": (1, 0), "c": (0, 1)}


def test_grid_auto_fill_vs_auto_fit() -> None:
    _, _, cols_fill = _place(
        '<div id="g" style="display:grid; grid-template-columns: repeat(auto-fill, 100px)"><div id="a">a</div></div>',
        avail_w=350.0,
    )
    assert len(cols_fill) == 3
    assert [c.size for c in cols_fill] == [100.0, 100.0, 100.0]

    _, _, cols_fit = _place(
        '<div id="g" style="display:grid; grid-template-columns: repeat(auto-fit, 100px)"><div id="a">a</div></div>',
        avail_w=350.0,
    )
    assert len(cols_fit) == 3
    assert [c.size for c in cols_fit] == [100.0, "__collapsed__", "__collapsed__"]


def test_grid_placement_limits_clamped() -> None:
    placed, rows, cols = _place(
        """
        <div id="g" style="display:grid; grid-template-columns: repeat(100000, 1px);">
            <div id="huge" style="grid-column: -100000 / 100000; grid-row: 100000">x</div>
        </div>
        """
    )
    assert len(cols) <= 10_000
    assert len(rows) <= 10_000
    assert placed[0].col_end - placed[0].col_start <= 10_000


def _layout_raster(
    html: str, *, width: float = 400.0, height: float = 300.0
) -> BlockBox:
    from fastenough import renderer
    from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer

    doc = dom.parse(f"<!DOCTYPE html><html><body style='margin:0'>{html}</body></html>")
    page = renderer.Page(
        doc,
        viewport_width=width,
        viewport_height=height,
        measurer=BitmapFontMeasurer(),
    )
    return page.layout()


def test_grid_track_sizing_functions_and_fr_min_content() -> None:
    root = _layout_raster(
        """
        <div id="g" style="
            display:grid;
            width:400px;
            grid-template-columns: 50px 10% calc(10% + 10px) 1fr minmax(20px, 2fr) fit-content(60px);
            column-gap: 10px;
        ">
            <div id="c1">a</div>
            <div id="c2">b</div>
            <div id="c3">c</div>
            <div id="c4">supercalifragilistic</div>
            <div id="c5">e</div>
            <div id="c6">f</div>
        </div>
        """,
        width=500.0,
    )
    g = _find_by_id(root, "g")
    c1 = _find_by_id(g, "c1")
    c2 = _find_by_id(g, "c2")
    c3 = _find_by_id(g, "c3")
    c4 = _find_by_id(g, "c4")
    c5 = _find_by_id(g, "c5")
    c6 = _find_by_id(g, "c6")
    assert c1.border_box.width == 50.0
    assert c2.border_box.width == 40.0
    assert c3.border_box.width == 50.0
    # c4 has a long unbreakable word so 1fr widens to at least its min-content width.
    assert c4.border_box.width >= 100.0
    assert c5.border_box.x == c4.border_box.right + 10.0
    assert c6.border_box.width <= 60.0


def test_grid_spanning_distribution_and_auto_height() -> None:
    root = _layout_raster(
        """
        <div id="g" style="display:grid; width:200px; grid-template-columns: auto auto; gap: 10px 20px;">
            <div id="s" style="grid-column: 1 / 3; height: 30px">
                <div style="display:inline-block; width:120px; height:10px"></div>
            </div>
            <div id="a">a</div>
            <div id="b" style="height:40px">b</div>
        </div>
        """
    )
    g = _find_by_id(root, "g")
    s = _find_by_id(g, "s")
    a = _find_by_id(g, "a")
    b = _find_by_id(g, "b")
    assert s.border_box.width == 200.0
    assert s.border_box.height == 30.0
    assert a.border_box.y == 40.0
    assert b.border_box.y == 40.0
    # b's row is 40px, and a (height: auto) stretches to 40px by default.
    assert a.border_box.height == 40.0
    assert g.border_box.height == 80.0


def test_grid_alignment_and_auto_margins() -> None:
    root = _layout_raster(
        """
        <div id="g" style="
            display:grid;
            width:300px;
            height:200px;
            grid-template-columns: 80px 80px;
            grid-template-rows: 60px 60px;
            justify-content: space-between;
            align-content: center;
            justify-items: end;
            align-items: center;
        ">
            <div id="i1" style="width:20px; height:20px">1</div>
            <div id="i2" style="width:20px; height:20px; justify-self: start; align-self: end">2</div>
            <div id="i3" style="width:20px; height:20px; margin: auto">3</div>
            <div id="i4" style="justify-self: stretch; align-self: stretch">
                <div id="i4_pct" style="height:50%"></div>
            </div>
        </div>
        """
    )
    g = _find_by_id(root, "g")
    i1 = _find_by_id(g, "i1")
    i2 = _find_by_id(g, "i2")
    i3 = _find_by_id(g, "i3")
    i4 = _find_by_id(g, "i4")
    i4_pct = _find_by_id(i4, "i4_pct")
    # Row tracks: 60 + 60 = 120 in 200px -> align-content: center starts at y = 40.
    # Col tracks: 80 + 80 = 160 in 300px -> space-between puts col0 at x=0, col1 at x=220.
    assert i1.border_box.x == 60.0
    assert i1.border_box.y == 60.0
    assert i2.border_box.x == 220.0
    assert i2.border_box.y == 80.0
    assert i3.border_box.x == 30.0
    assert i3.border_box.y == 120.0
    assert i4.border_box.width == 80.0
    assert i4.border_box.height == 60.0
    # Stretched grid item has definite height for percentage children.
    assert i4_pct.border_box.height == 30.0


def test_grid_nested_and_relative_and_no_margin_collapse() -> None:
    root = _layout_raster(
        """
        <div id="g" style="display:grid; width:200px; margin-top:10px; grid-template-columns: 1fr;">
            <div id="child" style="margin-top:20px; position:relative; top:5px; left:10px;">
                <div id="inner" style="display:grid; grid-template-columns: 1fr;">
                    <div id="leaf" style="height:25px">x</div>
                </div>
            </div>
        </div>
        """
    )
    g = _find_by_id(root, "g")
    child = _find_by_id(g, "child")
    leaf = _find_by_id(g, "leaf")
    assert g.border_box.y == 10.0
    # child margin-top: 20px does not collapse with container; relative top: 5px, left: 10px.
    assert child.border_box.y == 35.0
    assert child.border_box.x == 10.0
    assert leaf.border_box.width == 200.0
    assert leaf.border_box.height == 25.0


def test_grid_intrinsic_sizes_in_shrink_to_fit() -> None:
    root = _layout_raster(
        """
        <div style="width:400px">
            <span id="ig" style="display:inline-grid; grid-template-columns: auto auto; column-gap: 10px;">
                <div style="width:40px; height:10px"></div>
                <div style="width:60px; height:10px"></div>
            </span>
        </div>
        <div id="flt" style="float:left; display:grid; grid-template-columns: 30px 50px; column-gap: 8px;">
            <div style="height:10px"></div>
            <div style="height:10px"></div>
        </div>
        """
    )
    ig = _find_by_id(root, "ig")
    flt = _find_by_id(root, "flt")
    assert ig.border_box.width == 110.0
    assert flt.border_box.width == 88.0


def test_grid_baselines_and_inline_grid_baseline() -> None:
    root = _layout_raster(
        """
        <div id="g" style="display:grid; width:200px; grid-template-columns: 100px 100px; align-items: baseline;">
            <div id="a" style="font-size:16px; padding-top:20px">A</div>
            <div id="b" style="font-size:16px; padding-top:4px">B</div>
        </div>
        <div style="width:300px">
            text
            <span id="ig" style="display:inline-grid; grid-template-columns: 50px;">
                <div id="igc" style="padding-top:10px">G</div>
            </span>
        </div>
        """
    )
    g = _find_by_id(root, "g")
    a = _find_by_id(g, "a")
    b = _find_by_id(g, "b")
    # b has smaller padding-top so it shifts down to align baselines with a.
    assert b.border_box.y > a.border_box.y
    assert b.border_box.y == 16.0
    ig = _find_by_id(root, "ig")
    assert ig.border_box.height > 10.0


def test_grid_abspos_children_with_and_without_placement() -> None:
    root = _layout_raster(
        """
        <div id="g" style="
            display:grid;
            position:relative;
            padding:10px;
            width:200px;
            height:120px;
            grid-template-columns: 50px 100px 50px;
            grid-template-rows: 40px 80px;
        ">
            <div id="placed" style="position:absolute; grid-column: 2 / 3; grid-row: 2 / 3; inset: 0;">p</div>
            <div id="auto_pos" style="position:absolute; width:30px; height:20px;">a</div>
            <div id="oob" style="position:absolute; grid-column: 10 / 20; grid-row: 1 / 2; inset: 0;">o</div>
        </div>
        """
    )
    g = _find_by_id(root, "g")
    placed = _find_by_id(g, "placed")
    auto_pos = _find_by_id(g, "auto_pos")
    oob = _find_by_id(g, "oob")
    # placed is in col 2 (x=10+50=60, w=100), row 2 (y=10+40=50, h=80).
    assert (
        placed.border_box.x,
        placed.border_box.y,
        placed.border_box.width,
        placed.border_box.height,
    ) == (60.0, 50.0, 100.0, 80.0)
    # auto_pos static position is content-box start corner (10, 10).
    assert (auto_pos.border_box.x, auto_pos.border_box.y) == (10.0, 10.0)
    # oob clamps to padding-box right edge (x = 10+200+10 = 220 -> width 0).
    assert oob.border_box.x == 220.0
    assert oob.border_box.width == 0.0


def test_grid_painting_order_and_z_index() -> None:
    from fastenough import renderer
    from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer

    doc = dom.parse(
        """
        <!DOCTYPE html><html><body style="margin:0">
        <div style="display:grid; width:100px; grid-template-columns: 100px; grid-template-rows: 40px;">
            <div style="grid-area:1/1; background:#ff0000; order:2">A</div>
            <div style="grid-area:1/1; background:#00ff00; order:1; z-index:5">B</div>
            <div style="grid-area:1/1; background:#0000ff; order:3">C</div>
        </div>
        </body></html>
        """
    )
    page = renderer.Page(doc, viewport_width=200.0, viewport_height=200.0)
    dl = page.display_list(width=200.0, measurer=BitmapFontMeasurer())
    dump = dl.dump()
    # Order-modified document order without z-index: B (#00ff00, order 1), A (#ff0000, order 2), C (#0000ff, order 3),
    # EXCEPT B has z-index:5 > 0, so B paints LAST (after A and C)!
    idx_a = dump.index("255, 0, 0")
    idx_c = dump.index("0, 0, 255")
    idx_b = dump.index("0, 255, 0")
    assert idx_a < idx_c < idx_b


def test_grid_text_mode_cumulative_snapping_and_gap() -> None:
    from fastenough import renderer

    doc = dom.parse(
        """
        <!DOCTYPE html><html><body style="margin:0">
        <div id="g" style="display:grid; grid-template-columns: 1fr 1fr 1fr;">
            <div id="c1">A</div><div id="c2">B</div><div id="c3">C</div>
        </div>
        <div id="gapg" style="display:grid; grid-template-columns: 1fr 1fr; column-gap: 1px;">
            <div>XX</div><div>YY</div>
        </div>
        </body></html>
        """
    )
    page = renderer.Page(doc, viewport_width=79 * 8.0, viewport_height=240.0)
    grid = renderer.TextBackend(columns=79).render(page)
    lines = grid.to_string().splitlines()
    # In 79 columns, 1fr 1fr 1fr sums to 79 columns without drift; 1px column-gap stays >= 1 column.
    assert "XX" in lines[1]
    assert "YY" in lines[1]
    assert "XXYY" not in lines[1]


def test_grid_complete_page_goldens() -> None:
    from fastenough import renderer

    def _check(html: str, cols: int, expected_str: str) -> BlockBox:
        doc = dom.parse(f"<!DOCTYPE html><html>{html}</html>")
        page = renderer.Page(doc, viewport_width=cols * 8.0, viewport_height=240.0)
        tb = renderer.TextBackend(columns=cols).render(page)
        assert tb.to_string() == expected_str
        return page.layout()

    # 1. Holy grail with grid-template-areas
    r1 = _check(
        "<body style='margin:0'><div id='g' style='display:grid;grid-template-columns:120px 1fr 120px;grid-template-rows:32px 1fr 32px;grid-template-areas:\"hdr hdr hdr\" \"nav main aside\" \"ftr ftr ftr\";gap:8px;min-height:128px'><header id='h' style='grid-area:hdr'>Header</header><nav id='n' style='grid-area:nav'>Nav</nav><main id='m' style='grid-area:main'>Main</main><aside id='a' style='grid-area:aside'>Aside</aside><footer id='f' style='grid-area:ftr'>Footer</footer></div></body>",
        60,
        "Header\n\n\nNav             Main                         Aside\n\n\nFooter",
    )
    assert _find_by_id(r1, "h").border_box.width == 480.0
    assert _find_by_id(r1, "m").border_box.x == 128.0

    # 2. Responsive card grid at two widths
    cards_html = "<body style='margin:0'><div style='display:grid;grid-template-columns:repeat(auto-fill, minmax(200px, 1fr));gap:16px'><div id='c1'>C1</div><div>C2</div><div>C3</div><div id='c4'>C4</div></div></body>"
    r2_wide = _check(
        cards_html,
        80,
        "C1                         C2                          C3\n\nC4",
    )
    assert (
        _find_by_id(r2_wide, "c4").border_box.y
        > _find_by_id(r2_wide, "c1").border_box.y
    )
    _check(cards_html, 50, "C1\n\nC2\n\nC3\n\nC4")

    # 3. 12-column layout (8 + 4)
    r3 = _check(
        "<body style='margin:0'><div style='display:grid;grid-template-columns:repeat(12, 1fr);gap:8px'><div id='e' style='grid-column:span 8'>Eight</div><div id='f' style='grid-column:span 4'>Four</div></div></body>",
        60,
        "Eight                                    Four",
    )
    assert _find_by_id(r3, "e").border_box.width > _find_by_id(r3, "f").border_box.width

    # 4. Centred box with place-items: center
    r4 = _check(
        "<body style='margin:0'><div style='display:grid;place-items:center;height:80px'><div id='c' style='width:80px;height:32px'>Hi</div></div></body>",
        40,
        "\n\n               Hi",
    )
    assert _find_by_id(r4, "c").border_box.x == 120.0
    assert _find_by_id(r4, "c").border_box.y == 24.0

    # 5. Form with auto + 1fr
    _check(
        "<body style='margin:0'><div style='display:grid;grid-template-columns:auto 1fr;gap:8px'><div>Name:</div><div>Alice</div><div>Email:</div><div>a@b.c</div></div></body>",
        40,
        "Name:  Alice\n\nEmail: a@b.c",
    )

    # 6. Sidebar layout with 250px 1fr and min-height: 100vh
    r6 = _check(
        "<body style='margin:0'><div id='g' style='display:grid;grid-template-columns:250px 1fr;min-height:100vh'><div id='sb'>Sidebar</div><div>Content</div></div></body>",
        60,
        "Sidebar                        Content",
    )
    assert _find_by_id(r6, "g").border_box.height == 240.0

    # 7. Image gallery with dense 2-row spans
    _check(
        "<body style='margin:0'><div style='display:grid;grid-template-columns:repeat(3, 1fr);grid-auto-flow:row dense;gap:8px'><div style='grid-row:span 2;height:32px'>Tall</div><div>A</div><div>B</div><div>C</div><div>D</div></div></body>",
        40,
        "Tall          A            B\n\n              C            D",
    )

    # 8. Grid inside flex and flex inside grid
    _check(
        "<body style='margin:0'><div style='display:flex'><div style='display:grid;grid-template-columns:1fr 1fr;gap:8px;flex:1'><div>G1</div><div>G2</div></div></div><div style='display:grid;grid-template-columns:1fr;margin-top:16px'><div style='display:flex;justify-content:space-between'><span>L</span><span>R</span></div></div></body>",
        60,
        "G1                             G2\n\nL                                                          R",
    )


def _geo(html: str, ids: str, *, width: float = 400.0, height: float = 300.0):
    """Border boxes ``(x, y, w, h)`` of the elements whose ids are the letters of ``ids``."""
    root = _layout_raster(html, width=width, height=height)
    out = {}
    for ch in ids:
        box = _find_by_id(root, ch)
        assert box is not None, ch
        bb = box.border_box
        out[ch] = (bb.x, bb.y, bb.width, bb.height)
    return out


def _d(w: int, h: int) -> str:
    return f"<div style='width:{w}px;height:{h}px'></div>"


def test_auto_track_growth_limit_is_max_content() -> None:
    # 1. Sidebar: auto column is max-content wide, 1fr takes the rest.
    g = _geo(
        "<div style='display:grid;grid-template-columns:auto 1fr'>"
        "<div id=a>hello world</div><div id=b></div></div>",
        "ab",
    )
    assert g["a"][2] == 88.0
    assert g["b"][2] == 312.0
    # 2. auto auto with justify-content:start keeps max-content widths.
    g = _geo(
        "<div style='display:grid;grid-template-columns:auto auto;justify-content:start'>"
        "<div id=a>hello world</div><div id=b>x</div></div>",
        "ab",
    )
    assert (g["a"][2], g["b"][2]) == (88.0, 8.0)
    # 3. Normal alignment: maximize, then stretch the rest equally.
    g = _geo(
        "<div style='display:grid;grid-template-columns:auto auto'>"
        "<div id=a>hello world</div><div id=b>x</div></div>",
        "ab",
    )
    assert (g["a"][2], g["b"][2]) == (240.0, 160.0)
    # 4. Scroll container in an auto row: the row is as high as its content.
    g = _geo(
        "<div style='display:grid;grid-template-columns:1fr 1fr'>"
        "<div id=a style='overflow:hidden'>line one<br>line two</div><div id=b>x</div></div>",
        "ab",
    )
    assert g["a"][3] == 32.0
    g = _geo(
        "<div style='display:grid;grid-template-columns:1fr 1fr'>"
        "<div id=a style='min-height:0'>line one<br>line two</div><div id=b>x</div></div>",
        "ab",
    )
    assert g["a"][3] == 32.0
    # 5. A scroll container alone in an auto column is not squashed to 0.
    g = _geo(
        "<div style='display:grid;grid-template-columns:auto 1fr'>"
        "<nav id=n style='overflow:hidden'>Navigation</nav><main id=m>Main</main></div>",
        "nm",
    )
    assert g["n"][2] == 80.0
    assert g["m"][0] == 80.0
    # 6. Spanning item over auto columns: the column holding B freezes at 50.
    g = _geo(
        "<div style='display:grid;grid-template-columns:auto auto;justify-content:start'>"
        f"<div id=A style='grid-column:span 2'>{_d(200, 10)}</div>"
        f"<div id=B style='grid-column:1'>{_d(50, 10)}</div></div>",
        "AB",
    )
    assert g["A"][2] == 200.0
    assert g["B"][2] == 50.0
    # 7. Same with rows.
    g = _geo(
        "<div style='display:grid;grid-template-columns:100px 100px'>"
        f"<div id=A style='grid-row:span 2'>{_d(1, 100)}</div>"
        f"<div id=B>{_d(1, 10)}</div></div>",
        "AB",
    )
    assert g["A"][3] == 100.0
    assert g["B"][3] == 10.0


def test_auto_track_growth_limit_text_and_raster() -> None:
    from fastenough import renderer

    html = (
        "<!DOCTYPE html><body style='margin:0'>"
        "<div style='display:grid;grid-template-columns:auto auto;justify-content:start'>"
        "<div>hello world</div><div>x</div></div></body>"
    )
    page = renderer.Page(dom.parse(html), viewport_width=640.0, viewport_height=240.0)
    assert renderer.TextBackend(columns=80).render(page).to_string() == "hello worldx"

    html = (
        "<!DOCTYPE html><body style='margin:0'>"
        "<div style='display:grid;grid-template-columns:auto 1fr'>"
        "<nav style='overflow:hidden'>Navigation</nav><main>Main</main></div></body>"
    )
    page = renderer.Page(dom.parse(html), viewport_width=640.0, viewport_height=240.0)
    assert renderer.TextBackend(columns=80).render(page).to_string() == "NavigationMain"
    buf = renderer.RasterBackend(400, 40)
    page.paint(buf)
    img = buf.to_image()
    row = img.rgba[: 80 * 4 * 1]
    # Text of the nav is painted in its 80px box (the page is white elsewhere).
    inked = any(
        img.rgba[(y * img.width + x) * 4 : (y * img.width + x) * 4 + 3]
        != b"\xff\xff\xff"
        for y in range(16)
        for x in range(80)
    )
    assert row
    assert inked


def test_min_height_in_track_sizing() -> None:
    # 1. Sticky footer: the 1fr row takes the free space of the min-height.
    g = _geo(
        "<div id=g style='display:grid;min-height:200px;grid-template-rows:20px 1fr 20px'>"
        "<div id=a></div><div id=b></div><div id=c></div></div>",
        "gabc",
    )
    assert g["g"][3] == 200.0
    assert g["b"][3] == 160.0
    assert g["c"][1] == 180.0
    # 2. Auto rows stretch to share the min-height.
    g = _geo(
        "<div style='display:grid;min-height:200px'>"
        f"<div id=a>{_d(1, 10)}</div><div id=b>{_d(1, 10)}</div></div>",
        "ab",
    )
    assert (g["a"][3], g["b"][3]) == (100.0, 100.0)
    assert g["b"][1] == 100.0
    # 3. Page shell: footer at the bottom of the viewport.
    g = _geo(
        "<div id=g style='display:grid;min-height:100vh;grid-template-rows:auto 1fr auto'>"
        "<div id=a>h</div><div id=b>m</div><div id=c>f</div></div>",
        "gabc",
        height=240.0,
    )
    assert g["g"][3] == 240.0
    assert g["c"][1] + g["c"][3] == 240.0
    assert g["b"][3] == 208.0
    # 4. max-height redoes the fr step with the max as the definite size.
    g = _geo(
        "<div id=g style='display:grid;max-height:100px;"
        "grid-template-rows:minmax(0,1fr) minmax(0,1fr)'>"
        f"<div id=a style='overflow:hidden'>{_d(1, 80)}</div>"
        f"<div id=b style='overflow:hidden'>{_d(1, 80)}</div></div>",
        "gab",
    )
    assert g["g"][3] == 100.0
    assert (g["a"][3], g["b"][3]) == (50.0, 50.0)
    # 5. inline-grid with min-width and 1fr columns.
    g = _geo(
        "<div id=g style='display:inline-grid;min-width:300px;grid-template-columns:1fr 1fr'>"
        "<div id=a>x</div><div id=b>y</div></div>",
        "gab",
    )
    assert g["g"][2] == 300.0
    assert (g["a"][2], g["b"][2]) == (150.0, 150.0)


def test_maximize_tracks_redone_at_max_height() -> None:
    # §11.6: growing the auto rows of an auto-height grid to their growth
    # limits (100 each) would pass the max-height, so the free space is
    # redone at 50 and shared equally.
    g = _geo(
        "<div id=g style='display:grid;max-height:50px'>"
        f"<div id=a style='overflow:hidden'>{_d(1, 100)}</div>"
        f"<div id=b style='overflow:hidden'>{_d(1, 100)}</div></div>",
        "gab",
    )
    assert g["g"][3] == 50.0
    assert (g["a"][1], g["a"][3]) == (0.0, 25.0)
    assert (g["b"][1], g["b"][3]) == (25.0, 25.0)
    # Under the max-height, every row still reaches its growth limit.
    g = _geo(
        "<div id=g style='display:grid;max-height:500px'>"
        f"<div id=a style='overflow:hidden'>{_d(1, 100)}</div>"
        f"<div id=b style='overflow:hidden'>{_d(1, 100)}</div></div>",
        "gab",
    )
    assert (g["g"][3], g["a"][3], g["b"][3]) == (200.0, 100.0, 100.0)
    # A min-height above the max-height wins (CSS 2.2 §10.7).
    g = _geo(
        "<div id=g style='display:grid;min-height:120px;max-height:50px'>"
        f"<div id=a style='overflow:hidden'>{_d(1, 100)}</div>"
        f"<div id=b style='overflow:hidden'>{_d(1, 100)}</div></div>",
        "gab",
    )
    assert (g["g"][3], g["a"][3], g["b"][3]) == (120.0, 60.0, 60.0)


@pytest.mark.slow
def test_grid_placement_never_fails_at_the_limit() -> None:
    from fastenough import renderer

    many = "<div style='display:grid'>" + "<div style='grid-row:1'>x</div>" * 10_002
    spans = (
        "<div style='display:grid'>"
        + "<div style='grid-row:1;grid-column:span 10000'>x</div>" * 3
    )
    for flow in ("row", "column", "row dense", "column dense"):
        for body in (many, spans):
            html = body.replace("display:grid", f"display:grid;grid-auto-flow:{flow}")
            if flow.startswith("column"):
                html = html.replace("grid-row:1", "grid-column:1").replace(
                    "grid-column:span", "grid-row:span"
                )
            html = f"<!DOCTYPE html><body style='margin:0'>{html}</div></body>"
            page = renderer.Page(dom.parse(html), viewport_width=400.0)
            root = page.layout(width=400.0)
            assert root.border_box.width == 400.0
            renderer.TextBackend(columns=40, max_rows=50, max_cells=10_000).render(page)
            page.paint(renderer.RasterBackend(100, 100))


def test_grid_placement_clamps_to_last_position() -> None:
    from fastenough.renderer.layout.grid import MAX_GRID_TRACKS, _auto_place_items

    root = _build(
        "<div style='display:grid'>"
        + "<div style='grid-row:1;grid-column:span 10000'>x</div>" * 3
        + "</div>"
    )
    g = root.children[0] if not getattr(root, "is_grid", False) else root
    items = [c for c in _walk(g) if getattr(c, "is_grid_item", False)]
    placed, *_ = _auto_place_items(items, 0, 0, {}, {}, "row")
    assert [(p.col_start, p.col_end) for p in placed] == [
        (0, MAX_GRID_TRACKS),
        (0, MAX_GRID_TRACKS),
        (0, MAX_GRID_TRACKS),
    ]


def _walk(box):
    stack = [box]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(getattr(cur, "children", None) or [])


@pytest.mark.slow
def test_random_grid_pages_terminate_in_subprocess() -> None:
    import subprocess
    import sys

    script = """
import random
from fastenough import dom, renderer
from fastenough.renderer.backends.raster import RasterBackend
from fastenough.renderer.backends.text import TextBackend
from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer

rng = random.Random(20261211)
cols_opts = ["1fr 1fr", "auto 1fr 40px", "repeat(3, 1fr)", "repeat(auto-fill, minmax(80px, 1fr))"]
flows = ["row", "column", "row dense", "column dense"]
jcs = ["start", "end", "center", "space-between", "space-around", "stretch"]
als = ["stretch", "start", "end", "center", "baseline"]
bm = BitmapFontMeasurer()

for _ in range(50):
    parts = ['<body style="margin:0">']
    for i in range(3):
        tc = rng.choice(cols_opts)
        fl = rng.choice(flows)
        jc = rng.choice(jcs)
        ai = rng.choice(als)
        h = rng.choice(["auto", "90px", "50%"])
        parts.append(
            f'<div style="display:grid;grid-template-columns:{tc};grid-auto-flow:{fl};'
            f'justify-content:{jc};align-items:{ai};height:{h};gap:4px 8px;'
            f'position:{rng.choice(["static", "relative"])};'
            f'overflow:{rng.choice(["visible", "hidden"])}">'
        )
        for j in range(5):
            gc = rng.choice(["auto", "span 2", "1 / 3", "-1"])
            gr = rng.choice(["auto", "span 2", "1"])
            ord_v = rng.choice([-1, 0, 1, 2])
            parts.append(
                f'<div style="grid-column:{gc};grid-row:{gr};order:{ord_v};'
                f'z-index:{rng.choice(["auto", "1"])};'
                f'margin-left:{rng.choice(["0px", "auto"])}">item{i}{j}'
                f'<span style="float:left">f</span></div>'
            )
        parts.append('<b style="position:absolute;grid-column:1/2;width:10px;height:10px">x</b></div>')
    parts.append("</body>")
    page = renderer.Page(dom.parse("".join(parts)), viewport_width=320.0, viewport_height=240.0)
    for w in (80.0, 320.0):
        dl = page.display_list(width=w, measurer=bm)
        rb = RasterBackend(width=int(w), height=240)
        rb.draw(dl)
        rb.to_image()
        TextBackend(columns=40).render(page)

# Sizing and placement edge cases: auto tracks with scroll containers, min-height
# containers with fr and auto rows, items locked to a line with huge spans.
rng2 = random.Random(20261212)
rows_opts = ["auto 1fr auto", "20px 1fr 20px", "auto auto", "minmax(0,1fr) auto", "1fr 1fr"]
for _ in range(40):
    parts = ['<body style="margin:0">']
    for i in range(2):
        mh = rng2.choice(["0px", "100px", "100vh", "auto"])
        xh = rng2.choice(["none", "80px", "none"])
        parts.append(
            f'<div style="display:{rng2.choice(["grid", "inline-grid"])};'
            f'grid-template-columns:{rng2.choice(["auto 1fr", "auto auto", "1fr 1fr", "auto"])};'
            f'grid-template-rows:{rng2.choice(rows_opts)};min-height:{mh};max-height:{xh};'
            f'min-width:{rng2.choice(["0px", "200px"])};'
            f'grid-auto-flow:{rng2.choice(flows)}">'
        )
        for j in range(rng2.randint(3, 6)):
            kind = rng2.choice(["scroll", "min0", "plain", "locked", "locked", "span", "bigcol"])
            style = {
                "scroll": "overflow:hidden",
                "min0": "min-height:0;min-width:0",
                "plain": "",
                "locked": f"grid-row:1;grid-column:span {rng2.choice([2, 50, 10000, 10000])}",
                "span": f"grid-row:span {rng2.choice([2, 100, 2500, 10000])}",
                "bigcol": f"grid-column:span {rng2.choice([3, 10000])}",
            }[kind]
            parts.append(f'<div style="{style}">hello world<br>line {i}{j}</div>')
        parts.append("</div>")
    parts.append("</body>")
    page = renderer.Page(dom.parse("".join(parts)), viewport_width=320.0, viewport_height=240.0)
    dl = page.display_list(width=320.0, measurer=bm)
    rb = RasterBackend(width=320, height=240)
    rb.draw(dl)
    rb.to_image()
    TextBackend(columns=40, max_rows=100, max_cells=20000).render(page)
"""
    res = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert res.returncode == 0, res.stderr
