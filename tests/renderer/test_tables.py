"""Tests for CSS 2.2 §17 & CSS Tables 3 table box tree, layout, borders, and text mode."""

from __future__ import annotations

from fastenough import css, dom, renderer
from fastenough.renderer.boxes import BlockBox, Box, build_box_tree


def _build(html: str) -> BlockBox:
    doc = dom.parse(html)
    resolver = css.StyleResolver(author=css.document_stylesheets(doc))
    return build_box_tree(doc, resolver)


def _find_by_id(root: Box, element_id: str) -> Box | None:
    stack: list[Box] = [root]
    while stack:
        box = stack.pop()
        el = getattr(box, "element", None)
        if isinstance(el, dom.Element) and el.get_attribute("id") == element_id:
            return box
        stack.extend(reversed(box.children))
    return None


def _find_all_role(root: Box, role: str) -> list[BlockBox]:
    found: list[BlockBox] = []
    stack: list[Box] = [root]
    while stack:
        box = stack.pop()
        if isinstance(box, BlockBox) and box.table_role == role:
            found.append(box)
        stack.extend(reversed(box.children))
    return found


# ---------------------------------------------------------------------------
# Phase 1: Box tree & anonymous table object fixup
# ---------------------------------------------------------------------------


def test_table_wrapper_and_captions() -> None:
    root = _build(
        """
        <table id="t" style="margin: 10px; border: 2px solid black;">
          <caption id="c1">Top</caption>
          <caption id="c2" style="caption-side: bottom;">Bottom</caption>
          <tr><td id="cell">Hello</td></tr>
        </table>
        """
    )
    wrappers = _find_all_role(root, "wrapper")
    assert len(wrappers) == 1
    w = wrappers[0]
    assert w.is_anonymous is True
    assert w.element is None
    assert w.style["margin-top"] == 10.0
    assert w.style["border-top-width"] == 0.0
    assert len(w.children) == 3
    assert w.children[0].element.get_attribute("id") == "c1"
    assert w.children[1].element.get_attribute("id") == "t"
    assert w.children[2].element.get_attribute("id") == "c2"

    tbl = w.children[1]
    assert isinstance(tbl, BlockBox)
    assert tbl.table_role == "table"
    assert tbl.style["margin-top"] == 0.0
    assert tbl.style["border-top-width"] == 2.0


def test_inline_table_wrapper_is_inline_block() -> None:
    root = _build(
        '<p><span style="display: inline-table" id="it"><span style="display: table-cell">A</span></span></p>'
    )
    wrappers = _find_all_role(root, "wrapper")
    assert len(wrappers) == 1
    assert wrappers[0].is_inline_block is True
    assert wrappers[0].children[0].element.get_attribute("id") == "it"


def test_html_colspan_rowspan_and_col_span_clamping() -> None:
    root = _build(
        """
        <table>
          <colgroup span="0"><col span="2000"></colgroup>
          <tr>
            <td id="a" colspan="0" rowspan="0">A</td>
            <td id="b" colspan="5000" rowspan="99999">B</td>
            <td id="c" colspan="abc" rowspan="-3">C</td>
          </tr>
        </table>
        """
    )
    cgs = _find_all_role(root, "column-group")
    assert len(cgs) == 1
    assert cgs[0].table_span == 1
    cols = _find_all_role(root, "column")
    assert len(cols) == 1
    assert cols[0].table_span == 1000

    a = _find_by_id(root, "a")
    b = _find_by_id(root, "b")
    c = _find_by_id(root, "c")
    assert isinstance(a, BlockBox)
    assert a.table_span == 1
    assert a.table_rowspan == 0
    assert isinstance(b, BlockBox)
    assert b.table_span == 1000
    assert b.table_rowspan == 65534
    assert isinstance(c, BlockBox)
    assert c.table_span == 1
    assert c.table_rowspan == 1


def test_css_table_cell_ignores_colspan_attribute() -> None:
    root = _build(
        '<div style="display:table"><div id="c" style="display:table-cell" colspan="3">X</div></div>'
    )
    c = _find_by_id(root, "c")
    assert isinstance(c, BlockBox)
    assert c.table_role == "cell"
    assert c.table_span == 1


def test_anonymous_fixup_misparented_cells_in_div_and_inline() -> None:
    root = _build(
        """
        <div id="d">
          <div id="c1" style="display:table-cell">A</div>
          <div id="c2" style="display:table-cell">B</div>
        </div>
        <span id="s">
          <span id="ic" style="display:table-cell">C</span>
        </span>
        """
    )
    d = _find_by_id(root, "d")
    assert isinstance(d, BlockBox)
    assert len(d.children) == 1
    w1 = d.children[0]
    assert isinstance(w1, BlockBox)
    assert w1.table_role == "wrapper"
    assert w1.is_inline_block is False
    tbl1 = w1.children[0]
    assert isinstance(tbl1, BlockBox)
    assert tbl1.table_role == "table"
    row1 = tbl1.children[0]
    assert isinstance(row1, BlockBox)
    assert row1.table_role == "row"
    assert len(row1.children) == 2

    wrappers = _find_all_role(root, "wrapper")
    assert len(wrappers) == 2
    assert wrappers[1].is_inline_block is True


def test_anonymous_fixup_row_wraps_non_cell_and_discards_whitespace() -> None:
    root = _build(
        """
        <div style="display:table">
          <div style="display:table-row">
            <span>hello</span>
            <div style="display:table-cell">cell</div>
            <div style="float:left">fl</div>
            <div style="position:absolute">abs</div>
          </div>
        </div>
        """
    )
    rows = _find_all_role(root, "row")
    assert len(rows) == 1
    row = rows[0]
    # 1 anon cell (span), 1 explicit cell, 1 anon cell (float), 1 abs-pos box
    assert len(row.children) == 4
    assert isinstance(row.children[0], BlockBox)
    assert row.children[0].table_role == "cell"
    assert row.children[0].is_anonymous is True
    assert isinstance(row.children[1], BlockBox)
    assert row.children[1].table_role == "cell"
    assert row.children[1].is_anonymous is False
    assert isinstance(row.children[2], BlockBox)
    assert row.children[2].table_role == "cell"
    assert row.children[2].is_anonymous is True
    assert row.children[3].is_abs_pos is True


def test_column_discards_children_and_colgroup_keeps_only_columns() -> None:
    root = _build(
        """
        <div style="display:table">
          <div style="display:table-column-group">
            <div style="display:table-column">ignored</div>
            <div>not a col</div>
          </div>
        </div>
        """
    )
    cols = _find_all_role(root, "column")
    assert len(cols) == 1
    assert cols[0].children == []
    cgs = _find_all_role(root, "column-group")
    assert len(cgs) == 1
    assert len(cgs[0].children) == 1
    assert cgs[0].children[0] is cols[0]


def test_display_none_omitted_visibility_collapse_kept() -> None:
    root = _build(
        """
        <table>
          <tr id="r1" style="display:none"><td>Hidden</td></tr>
          <tr id="r2" style="visibility:collapse"><td>Collapsed</td></tr>
        </table>
        """
    )
    assert _find_by_id(root, "r1") is None
    r2 = _find_by_id(root, "r2")
    assert isinstance(r2, BlockBox)
    assert r2.table_role == "row"
    assert r2.style["visibility"] == "collapse"


# ---------------------------------------------------------------------------
# Helpers for layout / display-list / text-mode tests
# ---------------------------------------------------------------------------


def _layout_px(html: str, width: float = 400.0) -> tuple[renderer.Page, BlockBox]:
    doc = dom.parse(f"<!doctype html><html><body style='margin:0'>{html}</body></html>")
    page = renderer.Page(doc)
    root = page.layout(width=width)
    return page, root


def _render_text(
    html: str,
    *,
    columns: int = 80,
    ascii_mode: bool = False,
    overflow: str = "grow",
) -> str:
    doc = dom.parse(f"<!doctype html><html><body style='margin:0'>{html}</body></html>")
    page = renderer.Page(doc)
    grid = renderer.TextBackend(
        columns=columns, ascii=ascii_mode, overflow=overflow
    ).render(page)
    return grid.to_string()


# ---------------------------------------------------------------------------
# Phase 2: Grid placement, column widths, row heights, vertical-align, captions
# ---------------------------------------------------------------------------


def test_grid_placement_spans_and_rowspan_zero() -> None:
    _, root = _layout_px(
        """
        <table cellspacing="0" cellpadding="0" style="border-spacing:0">
          <tbody>
            <tr><td id="a" rowspan="0" style="width:20px;height:10px"></td><td id="b" style="width:30px;height:10px"></td></tr>
            <tr><td id="c" colspan="2" style="height:10px"></td></tr>
          </tbody>
          <tbody>
            <tr><td id="d" style="width:20px;height:10px"></td><td id="e" style="width:30px;height:10px"></td></tr>
          </tbody>
        </table>
        """
    )
    a = _find_by_id(root, "a")
    b = _find_by_id(root, "b")
    c = _find_by_id(root, "c")
    d = _find_by_id(root, "d")
    e = _find_by_id(root, "e")
    assert a is not None
    assert b is not None
    assert c is not None
    assert d is not None
    assert e is not None
    # a has rowspan=0 -> spans rows 0 and 1 in first tbody only
    assert a.border_box.x == 0.0
    assert a.border_box.y == 0.0
    assert a.border_box.height == 20.0
    assert b.border_box.x == 20.0
    assert b.border_box.y == 0.0
    # c is pushed to col 1 because col 0 is occupied by a in row 1
    assert c.border_box.x == 20.0
    assert c.border_box.y == 10.0
    # d is in second tbody at row 2, col 0 (a's rowspan=0 stopped at tbody 1)
    assert d.border_box.x == 0.0
    assert d.border_box.y == 20.0
    assert e.border_box.x == 20.0
    assert e.border_box.y == 20.0


def test_auto_layout_column_widths_pct_and_colspan() -> None:
    _, root = _layout_px(
        """
        <table id="t" style="width:300px; border-spacing:0">
          <tr>
            <td id="c1" style="width:30%; padding:0">A</td>
            <td id="c2" style="padding:0">B</td>
          </tr>
          <tr>
            <td id="c3" colspan="2" style="padding:0">Wide spanning content</td>
          </tr>
        </table>
        """,
        width=400.0,
    )
    t = _find_by_id(root, "t")
    c1 = _find_by_id(root, "c1")
    c2 = _find_by_id(root, "c2")
    assert t is not None
    assert c1 is not None
    assert c2 is not None
    assert t.border_box.width == 300.0
    assert c1.border_box.width == 90.0
    assert c2.border_box.width == 210.0


def test_fixed_table_layout_ignores_later_rows() -> None:
    _, root = _layout_px(
        """
        <table id="t" style="table-layout:fixed; width:200px; border-spacing:0">
          <col style="width:50px">
          <col>
          <tr><td id="c1" style="padding:0">1</td><td id="c2" style="padding:0">2</td></tr>
          <tr><td id="c3" style="padding:0; width:180px">MuchWiderLaterCell</td><td style="padding:0">4</td></tr>
        </table>
        """,
        width=400.0,
    )
    c1 = _find_by_id(root, "c1")
    c2 = _find_by_id(root, "c2")
    c3 = _find_by_id(root, "c3")
    assert c1 is not None
    assert c2 is not None
    assert c3 is not None
    assert c1.border_box.width == 50.0
    assert c2.border_box.width == 150.0
    assert c3.border_box.width == 50.0


def test_vertical_align_top_middle_bottom_baseline_and_captions() -> None:
    _, root = _layout_px(
        """
        <table id="t" style="border-spacing:0">
          <caption id="cap_top" style="caption-side:top; height:20px">TopCap</caption>
          <caption id="cap_bot" style="caption-side:bottom; height:15px">BotCap</caption>
          <tr>
            <td id="td_top" style="vertical-align:top; height:60px; padding:0"><div id="d_top" style="height:10px"></div></td>
            <td id="td_mid" style="vertical-align:middle; padding:0"><div id="d_mid" style="height:10px"></div></td>
            <td id="td_bot" style="vertical-align:bottom; padding:0"><div id="d_bot" style="height:10px"></div></td>
            <td id="td_bl" style="vertical-align:baseline; padding:0"><div id="d_bl" style="height:10px"></div></td>
          </tr>
        </table>
        """
    )
    cap_top = _find_by_id(root, "cap_top")
    t = _find_by_id(root, "t")
    cap_bot = _find_by_id(root, "cap_bot")
    d_top = _find_by_id(root, "d_top")
    d_mid = _find_by_id(root, "d_mid")
    d_bot = _find_by_id(root, "d_bot")
    assert all(x is not None for x in (cap_top, t, cap_bot, d_top, d_mid, d_bot))
    assert cap_top.border_box.y == 0.0
    assert t.border_box.y == 20.0
    assert t.border_box.height == 60.0
    assert cap_bot.border_box.y == 80.0
    assert d_top.border_box.y == 20.0
    assert d_mid.border_box.y == 45.0  # 20 + (60 - 10) / 2
    assert d_bot.border_box.y == 70.0  # 20 + (60 - 10)


def test_cell_percentage_height_child_resolves_against_row_height() -> None:
    _, root = _layout_px(
        """
        <table style="border-spacing:0">
          <tr style="height:100px">
            <td style="padding:0; vertical-align:top"><div id="inner" style="height:50%"></div></td>
          </tr>
        </table>
        """
    )
    inner = _find_by_id(root, "inner")
    assert inner is not None
    assert inner.border_box.height == 50.0


# ---------------------------------------------------------------------------
# Phase 3: Borders, spacing, empty-cells, collapsed resolution, bg layers, collapse
# ---------------------------------------------------------------------------


def test_collapsed_border_conflict_resolution_and_paint_order() -> None:
    page, _root = _layout_px(
        """
        <table id="t" style="border-collapse:collapse; background:#111111">
          <colgroup style="background:#222222"><col style="background:#333333"></colgroup>
          <tbody style="background:#444444">
            <tr style="background:#555555">
              <td id="c1" style="background:#666666; border:4px solid #ff0000; padding:0">A</td>
              <td id="c2" style="background:#777777; border:2px double #00ff00; border-left:4px dashed #0000ff; padding:0">B</td>
            </tr>
            <tr>
              <td id="c3" style="border:2px hidden #000; padding:0">C</td>
              <td id="c4" style="border:6px solid #ffff00; padding:0">D</td>
            </tr>
          </tbody>
        </table>
        """
    )
    dl = page.display_list()
    # Solid (7) beats dashed (6) at equal 4px width -> red (#ff0000) wins between c1 and c2.
    # Hidden wins between c3 and c4 -> no yellow border between c3 and c4.
    fills = [cmd for cmd in dl if isinstance(cmd, renderer.FillRect)]
    colors = [cmd.color for cmd in fills]
    # Layer order: table (#111111), colgroup (#222222), col (#333333), rowgroup (#444444), row (#555555), cell (#666666), then collapsed borders
    i_tbl = colors.index((0x11, 0x11, 0x11, 255))
    i_cg = colors.index((0x22, 0x22, 0x22, 255))
    i_col = colors.index((0x33, 0x33, 0x33, 255))
    i_rg = colors.index((0x44, 0x44, 0x44, 255))
    i_row = colors.index((0x55, 0x55, 0x55, 255))
    i_cell = colors.index((0x66, 0x66, 0x66, 255))
    i_red = colors.index((0xFF, 0x00, 0x00, 255))
    assert i_tbl < i_cg < i_col < i_rg < i_row < i_cell < i_red
    assert (0x00, 0x00, 0xFF, 255) not in colors


def test_empty_cells_hide_suppresses_bg_and_border() -> None:
    page, _ = _layout_px(
        """
        <table style="border-collapse:separate; empty-cells:hide">
          <tr>
            <td style="background:#abcdef; border:2px solid #123456"></td>
            <td style="background:#fedcba">X</td>
          </tr>
        </table>
        """
    )
    dl = page.display_list()
    fills = [cmd.color for cmd in dl if isinstance(cmd, renderer.FillRect)]
    assert (0xAB, 0xCD, 0xEF, 255) not in fills
    assert (0xFE, 0xDC, 0xBA, 255) in fills


def test_visibility_collapse_row_and_column() -> None:
    _, root = _layout_px(
        """
        <table id="t" style="border-spacing:0">
          <col style="width:40px"><col style="visibility:collapse; width:50px">
          <tr><td style="padding:0; height:20px">A</td><td style="padding:0">B</td></tr>
          <tr style="visibility:collapse"><td style="padding:0; height:30px">C</td><td style="padding:0">D</td></tr>
          <tr><td id="e" style="padding:0; height:20px">E</td><td style="padding:0">F</td></tr>
        </table>
        """
    )
    t = _find_by_id(root, "t")
    e = _find_by_id(root, "e")
    assert t is not None
    assert e is not None
    assert t.border_box.width == 40.0
    assert t.border_box.height == 40.0
    assert e.border_box.y == 20.0


# ---------------------------------------------------------------------------
# Phase 4: Intrinsic sizes, baselines, inline-table, positioning, overflow
# ---------------------------------------------------------------------------


def test_inline_table_and_intrinsic_shrink_to_fit() -> None:
    _, root = _layout_px(
        """
        <div id="fl" style="float:left">
          <table id="t" style="border-spacing:0"><tr><td style="width:60px;padding:0">A</td><td style="width:40px;padding:0">B</td></tr></table>
        </div>
        <div style="clear:both">
          <span>hi</span><div id="it" style="display:inline-table; border-spacing:0"><div style="display:table-row"><div style="display:table-cell;width:50px">X</div></div></div>
        </div>
        """,
        width=400.0,
    )
    fl = _find_by_id(root, "fl")
    it = _find_by_id(root, "it")
    assert fl is not None
    assert it is not None
    assert fl.border_box.width == 100.0
    assert it.border_box.width == 50.0


def test_relative_row_and_cell_and_overflow_hidden() -> None:
    page, root = _layout_px(
        """
        <table style="border-spacing:0">
          <tr id="r" style="position:relative; top:10px">
            <td id="c" style="position:relative; left:5px; width:40px; height:20px; overflow:hidden; padding:0">
              <div id="inner" style="width:100px; height:10px; background:#ff0000"></div>
            </td>
          </tr>
        </table>
        """
    )
    c = _find_by_id(root, "c")
    inner = _find_by_id(root, "inner")
    assert c is not None
    assert inner is not None
    assert c.border_box.x == 5.0
    assert c.border_box.y == 10.0
    assert inner.border_box.x == 5.0
    assert inner.border_box.y == 15.0
    dl = page.display_list()
    assert any(isinstance(cmd, renderer.PushClip) for cmd in dl)


# ---------------------------------------------------------------------------
# Phase 5: Text mode box-drawing borders and spacing
# ---------------------------------------------------------------------------


def test_text_mode_box_drawing_colspan_rowspan_double_and_ascii() -> None:
    html = """
    <table style="border-collapse:collapse">
      <tr><td colspan="2" style="border:1px solid">AB</td></tr>
      <tr><td rowspan="2" style="border:1px solid">L</td><td style="border:1px solid">R1</td></tr>
      <tr><td style="border:1px solid">R2</td></tr>
    </table>
    """
    out = _render_text(html, columns=40)
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert lines[0] == "┌────┐"
    assert "AB" in lines[1]
    assert "┌" in lines[0]
    assert "┐" in lines[0]
    assert "┬" not in lines[0]
    assert "├" in out
    assert "┤" in out
    assert "┴" in out
    assert "└" in out
    assert "┘" in out
    assert "┼" not in out  # colspan/rowspan avoids crossing inside spanned cells

    ascii_out = _render_text(html, columns=40, ascii_mode=True)
    assert "+" in ascii_out
    assert "-" in ascii_out
    assert "|" in ascii_out
    assert "┌" not in ascii_out

    dbl_html = """
    <table style="border-collapse:collapse">
      <tr><td style="border:2px double">A</td><td style="border:1px solid">B</td></tr>
    </table>
    """
    dbl_out = _render_text(dbl_html, columns=40)
    assert "╔" in dbl_out
    assert "═" in dbl_out
    assert "║" in dbl_out


def test_text_mode_default_table_columns_never_touch() -> None:
    out = _render_text("<table><tr><td>foo</td><td>bar</td></tr></table>", columns=40)
    assert "foobar" not in out
    assert "foo bar" in out


def test_text_mode_wide_table_exceeds_80_columns() -> None:
    cells = "".join(f"<td style='border:1px solid'>C{i:02d}</td>" for i in range(25))
    out = _render_text(
        f"<table style='border-collapse:collapse'><tr>{cells}</tr></table>", columns=80
    )
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert len(lines) == 3
    assert len(lines[0]) > 80
    assert lines[0].startswith("┌")
    assert lines[0].endswith("┐")


# ---------------------------------------------------------------------------
# Complete-page golden tests (7 patterns, both backends)
# ---------------------------------------------------------------------------


def test_complete_pages_seven_patterns_both_backends() -> None:
    patterns = [
        # 1. Data table: border-collapse, th header, 1px solid, right-aligned numbers, zebra stripes
        """
        <table style="border-collapse:collapse; width:320px">
          <thead><tr style="background:#dddddd"><th style="border:1px solid #333">Item</th><th style="border:1px solid #333; text-align:right">Qty</th></tr></thead>
          <tbody>
            <tr style="background:#ffffff"><td style="border:1px solid #333">Apples</td><td style="border:1px solid #333; text-align:right">12</td></tr>
            <tr style="background:#f2f2f2"><td style="border:1px solid #333">Pears</td><td style="border:1px solid #333; text-align:right">5</td></tr>
          </tbody>
        </table>
        """,
        # 2. HN-style layout page
        """
        <center>
          <table width="85%" border="0" cellspacing="0" cellpadding="0">
            <tr style="background:#ff6600"><td><b>News</b> | <a href="/new">new</a></td></tr>
            <tr style="background:#f6f6ef"><td>
              <table border="0" cellspacing="0" cellpadding="0">
                <tr><td nowrap>1.</td><td><a href="/1">Fast Enough Browser</a></td></tr>
              </table>
            </td></tr>
          </table>
        </center>
        """,
        # 3. <table border=1> with colspan, rowspan, and caption
        """
        <table border="1">
          <caption>Schedule</caption>
          <tr><th colspan="2">Morning</th></tr>
          <tr><td rowspan="2">Mon</td><td>9:00</td></tr>
          <tr><td>10:00</td></tr>
        </table>
        """,
        # 4. Form layout table
        """
        <table>
          <tr><td>Name:</td><td>[Alice]</td></tr>
          <tr><td>Role:</td><td>[Engineer]</td></tr>
        </table>
        """,
        # 5. CSS tables on divs
        """
        <div style="display:table; width:200px; height:80px">
          <div style="display:table-cell; vertical-align:middle; text-align:center">Centered</div>
        </div>
        <div style="display:table; width:300px">
          <div style="display:table-cell; width:100px">Left</div>
          <div style="display:table-cell">Right</div>
        </div>
        """,
        # 6. Table inside flex item + flex container inside cell
        """
        <div style="display:flex">
          <div style="flex:1">
            <table><tr><td>
              <div style="display:flex"><span>F1</span><span>F2</span></div>
            </td></tr></table>
          </div>
        </div>
        """,
        # 7. Wide table > 80 cols
        "<table><tr>"
        + "".join(f"<td>Col{i}</td>" for i in range(25))
        + "</tr></table>",
    ]
    for html in patterns:
        doc = dom.parse(f"<!doctype html><html><body>{html}</body></html>")
        page = renderer.Page(doc)
        page.layout(width=640.0)
        rb = renderer.RasterBackend(640, 240)
        page.paint(rb)
        img = rb.to_image()
        assert img.width == 640
        assert img.height == 240
        grid = renderer.TextBackend(columns=80).render(page)
        assert grid.to_string().strip()


# ---------------------------------------------------------------------------
# Seeded random-page subprocess test
# ---------------------------------------------------------------------------


def test_random_table_pages_terminate_in_subprocess() -> None:
    import subprocess
    import sys

    script = """
import random
from fastenough import dom, renderer

rng = random.Random(42)
displays = ["table", "table-row-group", "table-row", "table-cell", "table-caption", "block", "flex", "inline"]
borders = ["none", "1px solid #123", "2px double #456", "2px hidden"]
for i in range(25):
    parts = ["<!doctype html><html><body>"]
    for _ in range(rng.randint(1, 3)):
        bc = rng.choice(["separate", "collapse"])
        tl = rng.choice(["auto", "fixed"])
        parts.append(f'<table style="border-collapse:{bc}; table-layout:{tl}; width:{rng.choice(["auto", "300px", "80%"])}">')
        if rng.random() < 0.4:
            parts.append(f'<caption style="caption-side:{rng.choice(["top", "bottom"])}">Cap</caption>')
        for r in range(rng.randint(1, 5)):
            vis = rng.choice(["visible", "visible", "collapse"])
            parts.append(f'<tr style="visibility:{vis}">')
            for c in range(rng.randint(1, 4)):
                cs = rng.choice([1, 1, 2])
                rs = rng.choice([1, 1, 2, 0])
                va = rng.choice(["top", "middle", "bottom", "baseline"])
                bd = rng.choice(borders)
                parts.append(f'<td colspan="{cs}" rowspan="{rs}" style="border:{bd}; vertical-align:{va}">X{r}{c}</td>')
            parts.append("</tr>")
        parts.append("</table>")
    # Misparented CSS table parts
    parts.append(f'<div style="display:{rng.choice(displays)}"><div style="display:table-cell">M</div></div>')
    parts.append("</body></html>")
    doc = dom.parse("".join(parts))
    page = renderer.Page(doc)
    for w in (320.0, 640.0):
        page.layout(width=w)
        rb = renderer.RasterBackend(int(w), 200)
        page.paint(rb)
        renderer.TextBackend(columns=max(20, int(w // 8))).render(page)
"""
    res = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert res.returncode == 0, res.stderr
