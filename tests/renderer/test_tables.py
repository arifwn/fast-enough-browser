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
    span_html = """
    <table style="border-collapse:collapse">
      <tr><td colspan="2" style="border:1px solid">AB</td></tr>
      <tr><td rowspan="2" style="border:1px solid">L</td><td style="border:1px solid">R1</td></tr>
      <tr><td style="border:1px solid">R2</td></tr>
    </table>
    """
    assert _render_text(span_html, columns=40) == (
        "┌────┐\n│AB  │\n├─┬──┤\n│ │R1│\n│L├──┤\n│ │R2│\n└─┴──┘"
    )
    assert _render_text(span_html, columns=40, ascii_mode=True) == (
        "+----+\n|AB  |\n+-+--+\n| |R1|\n|L+--+\n| |R2|\n+-+--+"
    )

    partial_html = """
    <table style="border-collapse:collapse">
      <tr>
        <td style="border-top:1px solid; border-bottom:1px solid">A</td>
        <td style="border-right:1px solid">B</td>
      </tr>
    </table>
    """
    assert _render_text(partial_html, columns=40) == "─  │\nA B│\n─  │"

    dbl_html = """
    <table style="border-collapse:collapse">
      <tr><td style="border:2px double">A</td><td style="border:2px double">B</td></tr>
    </table>
    """
    assert _render_text(dbl_html, columns=40) == "╔═╦═╗\n║A║B║\n╚═╩═╝"

    mixed_html = """
    <table style="border-collapse:collapse">
      <tr><td style="border:2px double">A</td><td style="border:1px solid">B</td></tr>
    </table>
    """
    assert _render_text(mixed_html, columns=40) == "╔═╥─┐\n║A║B│\n╚═╨─┘"


def test_text_mode_default_table_columns_never_touch() -> None:
    assert (
        _render_text("<table><tr><td>foo</td><td>bar</td></tr></table>", columns=40)
        == "foo bar"
    )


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
# Phase 7: Complete-page golden tests (7 patterns, both backends)
# ---------------------------------------------------------------------------

import pytest

_SEVEN_PATTERNS: list[tuple[str, str, str]] = [
    (
        "data_table",
        """
        <table id="t" style="border-collapse:collapse; width:320px">
          <thead><tr style="background:#dddddd"><th id="h1" style="border:1px solid #333">Item</th><th id="h2" style="border:1px solid #333; text-align:right">Qty</th></tr></thead>
          <tbody>
            <tr style="background:#ffffff"><td style="border:1px solid #333">Apples</td><td id="n1" style="border:1px solid #333; text-align:right">12</td></tr>
            <tr style="background:#f2f2f2"><td style="border:1px solid #333">Pears</td><td style="border:1px solid #333; text-align:right">5</td></tr>
          </tbody>
        </table>
        """,
        (
            "\n ┌─────────────────────────┬────────────┐\n"
            " │           Item          │         Qty│\n"
            " ├─────────────────────────┼────────────┤\n"
            " │Apples                   │          12│\n"
            " ├─────────────────────────┼────────────┤\n"
            " │Pears                    │           5│\n"
            " └─────────────────────────┴────────────┘"
        ),
    ),
    (
        "hn_layout",
        """
        <center>
          <table id="t" width="85%" border="0" cellspacing="0" cellpadding="0">
            <tr style="background:#ff6600"><td><b>News</b> | <a href="/new">new</a></td></tr>
            <tr style="background:#f6f6ef"><td>
              <table id="nt" border="0" cellspacing="0" cellpadding="0">
                <tr><td nowrap>1.</td><td><a href="/1">Fast Enough Browser</a></td></tr>
              </table>
            </td></tr>
          </table>
        </center>
        """,
        (
            # The alignment of <center> ends at the table.
            "\n       News | new\n       1. Fast Enough Browser"
        ),
    ),
    (
        "border_1_spans_caption",
        """
        <table id="t" border="1">
          <caption id="cap">Schedule</caption>
          <tr><th id="h" colspan="2">Morning</th></tr>
          <tr><td rowspan="2">Mon</td><td id="c2">9:00</td></tr>
          <tr><td>10:00</td></tr>
        </table>
        """,
        "\n   Schedule\n ┌─────────┐\n │ Morning │\n ├───┬─────┤\n │   │9:00 │\n │Mon├─────┤\n │   │10:00│\n └───┴─────┘",
    ),
    (
        "form_layout",
        """
        <table id="t">
          <tr><td>Name:</td><td id="v1">[Alice]</td></tr>
          <tr><td>Role:</td><td>[Engineer]</td></tr>
        </table>
        """,
        "\n Name: [Alice]\n Role: [Engineer]",
    ),
    (
        "css_div_tables",
        """
        <div id="t1" style="display:table; width:200px; height:80px">
          <div id="c1" style="display:table-cell; vertical-align:middle; text-align:center">Centered</div>
        </div>
        <div id="t2" style="display:table; width:300px">
          <div id="c2" style="display:table-cell; width:100px">Left</div>
          <div style="display:table-cell">Right</div>
        </div>
        """,
        "\n\n\n          Centered\n\n\n Left          Right",
    ),
    (
        "flex_and_table",
        """
        <div style="display:flex">
          <div style="flex:1">
            <table id="t"><tr><td>
              <div style="display:flex"><span>F1</span><span>F2</span></div>
            </td></tr></table>
          </div>
        </div>
        """,
        "\n F1F2",
    ),
    (
        "wide_table",
        '<table id="t"><tr>'
        + "".join(f"<td>Col{i}</td>" for i in range(25))
        + "</tr></table>",
        "\n Col0 Col1 Col2 Col3 Col4 Col5 Col6 Col7 Col8 Col9 Col10 Col11 Col12 Col13 Col14 Col15 Col16 Col17 Col18 Col19 Col20 Col21 Col22 Col23 Col24",
    ),
]


@pytest.mark.parametrize(("name", "html", "expected_text"), _SEVEN_PATTERNS)
def test_complete_pages_seven_patterns_text_golden(
    name: str, html: str, expected_text: str
) -> None:
    doc = dom.parse(f"<!doctype html><html><body>{html}</body></html>")
    page = renderer.Page(doc)
    grid = renderer.TextBackend(columns=80).render(page)
    assert grid.to_string() == expected_text


def test_complete_pages_seven_patterns_raster() -> None:
    for name, html, _ in _SEVEN_PATTERNS:
        doc = dom.parse(f"<!doctype html><html><body>{html}</body></html>")
        page = renderer.Page(doc)
        root = page.layout(width=640.0)
        rb = renderer.RasterBackend(640, 240)
        page.paint(rb)
        img = rb.to_image()
        assert img.width == 640
        assert img.height == 240

        if name == "data_table":
            t = _find_by_id(root, "t")
            h1 = _find_by_id(root, "h1")
            n1 = _find_by_id(root, "n1")
            assert t is not None
            assert h1 is not None
            assert n1 is not None
            assert t.border_box == renderer.Rect(8.0, 8.0, 320.0, 58.0)
            assert h1.border_box.x == 8.5
            assert h1.border_box.y == 8.5
            assert n1.border_box.x == h1.border_box.right
            assert n1.border_box.y == 27.5
        elif name == "hn_layout":
            t = _find_by_id(root, "t")
            nt = _find_by_id(root, "nt")
            assert t is not None
            assert nt is not None
            assert t.border_box.width == pytest.approx(530.4)
            assert t.border_box.x == pytest.approx(54.8)
            assert nt.border_box.y == 24.0
        elif name == "border_1_spans_caption":
            cap = _find_by_id(root, "cap")
            t = _find_by_id(root, "t")
            h = _find_by_id(root, "h")
            c2 = _find_by_id(root, "c2")
            assert cap is not None
            assert t is not None
            assert h is not None
            assert c2 is not None
            assert cap.border_box == renderer.Rect(8.0, 8.0, 80.0, 16.0)
            assert t.border_box == renderer.Rect(8.0, 24.0, 80.0, 70.0)
            assert h.border_box == renderer.Rect(11.0, 27.0, 74.0, 20.0)
            assert c2.border_box == renderer.Rect(41.0, 49.0, 44.0, 20.0)
        elif name == "css_div_tables":
            t1 = _find_by_id(root, "t1")
            t2 = _find_by_id(root, "t2")
            c2 = _find_by_id(root, "c2")
            assert t1 is not None
            assert t2 is not None
            assert c2 is not None
            assert t1.border_box == renderer.Rect(8.0, 8.0, 200.0, 80.0)
            assert t2.border_box.width == 300.0
            assert c2.border_box.width == 100.0


# ---------------------------------------------------------------------------
# Seeded random-page subprocess test (extended for review fixes)
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_random_table_pages_terminate_in_subprocess() -> None:
    import subprocess
    import sys

    script = """
import random
from fastenough import dom, renderer

rng = random.Random(42)
displays = ["table", "table-row-group", "table-row", "table-cell", "table-caption", "block", "flex", "inline"]
borders = ["none", "1px solid #123", "3px solid #789", "2px double #456", "2px hidden"]
for i in range(60):
    parts = ["<!doctype html><html><body>"]
    for _ in range(rng.randint(1, 3)):
        bc = rng.choice(["separate", "collapse"])
        tl = rng.choice(["auto", "fixed"])
        align_attr = rng.choice(["", ' align="center"'])
        margin_css = rng.choice(["", "margin:0 auto;", "margin-left:auto;"])
        parts.append(f'<table{align_attr} style="{margin_css}border-collapse:{bc}; table-layout:{tl}; width:{rng.choice(["auto", "300px", "80%"])}">')
        if rng.random() < 0.4:
            parts.append(f'<caption style="caption-side:{rng.choice(["top", "bottom"])}">Cap</caption>')
        if rng.random() < 0.25:
            # Table with no cells (empty rows / empty row group)
            parts.append('<thead><tr></tr></thead><tbody><tr><td style="display:none">X</td></tr></tbody>')
        else:
            for r in range(rng.randint(1, 5)):
                vis = rng.choice(["visible", "visible", "collapse"])
                if rng.random() < 0.2:
                    parts.append(f'<tr style="visibility:{vis}; height:12px"></tr>')
                    continue
                parts.append(f'<tr style="visibility:{vis}">')
                for c in range(rng.randint(1, 4)):
                    cs = rng.choice([1, 1, 2])
                    rs = rng.choice([1, 1, 2, 0])
                    va = rng.choice(["top", "middle", "bottom", "baseline"])
                    bd = rng.choice(borders)
                    inner = (
                        '<span style="display:inline-block;width:8px;height:8px"></span>'
                        if rng.random() < 0.3
                        else f"X{r}{c}"
                    )
                    parts.append(f'<td colspan="{cs}" rowspan="{rs}" style="border:{bd}; vertical-align:{va}">{inner}</td>')
                parts.append("</tr>")
        parts.append("</table>")
    # Misparented CSS table parts and empty table-row
    parts.append(f'<div style="display:{rng.choice(displays)}"><div style="display:table-cell">M</div></div>')
    parts.append('<div style="display:table-row"></div>')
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


# ---------------------------------------------------------------------------
# Review fixes regression tests (Phases 1-6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "html",
    [
        "<table><tr></tr></table>",
        "<table><tr></table>",
        '<div style="display:table-row"></div>',
        '<table><tr><td style="display:none">x</td></tr></table>',
        "<table><thead><tr></tr></thead><tbody><tr></tr></tbody></table>",
        "<table><caption>Only caption</caption></table>",
        '<span style="display:inline-table"></span>',
    ],
)
def test_phase1_zero_column_and_empty_row_tables_do_not_crash(html: str) -> None:
    doc = dom.parse(f"<!doctype html><html><body style='margin:0'>{html}</body></html>")
    page = renderer.Page(doc)
    page.layout(width=400.0)
    dl = page.display_list()
    assert isinstance(dl, renderer.DisplayList)
    rb = renderer.RasterBackend(400, 100)
    page.paint(rb)
    grid = renderer.TextBackend(columns=40).render(page)
    assert len(grid.rows) >= 1


def test_phase1_zero_column_spacer_row_height() -> None:
    _, root = _layout_px(
        '<table id="t" style="border-spacing:0"><tr id="r" style="height:30px"></tr></table>'
    )
    t = _find_by_id(root, "t")
    r = _find_by_id(root, "r")
    assert t is not None
    assert r is not None
    assert r.border_box.height == 30.0
    assert t.border_box.height == 30.0


def test_phase2_centered_and_margin_auto_tables() -> None:
    for html, expected_x in [
        (
            '<table id="t" style="margin:0 auto;width:100px"><tr><td>x</td></tr></table>',
            150.0,
        ),
        ('<table id="t" align="center" width="100"><tr><td>x</td></tr></table>', 150.0),
        (
            '<table id="t" style="margin-left:auto;width:100px"><tr><td>x</td></tr></table>',
            300.0,
        ),
        (
            '<table id="t" align="center" style="border-spacing:0"><tr><td style="padding:0"><div style="width:60px;height:10px"></div></td></tr></table>',
            170.0,
        ),
        (
            '<table id="t" style="margin-left:25%;margin-right:auto;width:100px"><tr><td>x</td></tr></table>',
            100.0,
        ),
        (
            '<table id="t" style="direction:rtl;margin-left:0;margin-right:0;width:100px"><tr><td>x</td></tr></table>',
            300.0,
        ),
    ]:
        _, root = _layout_px(html, width=400.0)
        t = _find_by_id(root, "t")
        assert t is not None
        assert t.border_box.x == expected_x

    # Centred table inside a cell of another table
    _, root = _layout_px(
        '<table style="border-spacing:0"><tr><td style="width:200px;padding:0">'
        '<table id="inner" align="center" width="100"><tr><td>x</td></tr></table>'
        "</td></tr></table>",
        width=400.0,
    )
    inner = _find_by_id(root, "inner")
    assert inner is not None
    assert inner.border_box.x == 50.0

    # Text mode centering at columns=40 (width=320px): 80px table -> x=120px = col 15
    out = _render_text(
        '<table align="center" style="width:80px;border-spacing:0"><tr><td style="padding:0">Hi</td></tr></table>',
        columns=40,
    )
    assert out == "               Hi"


def test_phase3_collapsed_borders_included_in_column_widths_and_intrinsic() -> None:
    _, root = _layout_px(
        """
        <table id="t" style="border-collapse:collapse;border:4px solid">
          <tr>
            <td id="a" style="border:2px solid;padding:0"><div id="da" style="width:50px;height:10px"></div></td>
            <td id="b" style="border:2px solid;padding:0"><div id="db" style="width:50px;height:10px"></div></td>
          </tr>
        </table>
        """
    )
    t = _find_by_id(root, "t")
    a = _find_by_id(root, "a")
    da = _find_by_id(root, "da")
    b = _find_by_id(root, "b")
    db = _find_by_id(root, "db")
    assert all(x is not None for x in (t, a, da, b, db))
    assert t.border_box == renderer.Rect(0.0, 0.0, 110.0, 18.0)
    assert a.border_box == renderer.Rect(2.0, 2.0, 53.0, 14.0)
    assert da.border_box.x == 4.0
    assert b.border_box == renderer.Rect(55.0, 2.0, 53.0, 14.0)
    assert db.border_box.x == 56.0

    # Collapsed table inside a float must match standalone width
    _, fl_root = _layout_px(
        """
        <div id="fl" style="float:left">
          <table id="ft" style="border-collapse:collapse;border:4px solid">
            <tr>
              <td style="border:2px solid;padding:0"><div style="width:50px;height:10px"></div></td>
              <td style="border:2px solid;padding:0"><div style="width:50px;height:10px"></div></td>
            </tr>
          </table>
        </div>
        """
    )
    fl = _find_by_id(fl_root, "fl")
    assert fl is not None
    assert fl.border_box.width == 110.0

    # Wider cell border beating thinner table border, hidden on one side, spans, and fixed layout
    _, sp_root = _layout_px(
        """
        <table id="t1" border="1" style="border-collapse:collapse">
          <tr><td colspan="2" style="padding:0"><div style="width:60px;height:10px"></div></td></tr>
          <tr>
            <td id="w" style="border:6px solid;padding:0"><div style="width:20px;height:10px"></div></td>
            <td id="h" style="border-right:4px hidden;padding:0"><div style="width:20px;height:10px"></div></td>
          </tr>
        </table>
        <table id="t2" style="table-layout:fixed;border-collapse:collapse;width:100px;border:4px solid">
          <tr>
            <td id="f1" style="width:40px;border:2px solid;padding:0">A</td>
            <td id="f2" style="border:2px solid;padding:0">B</td>
          </tr>
        </table>
        """
    )
    w_cell = _find_by_id(sp_root, "w")
    h_cell = _find_by_id(sp_root, "h")
    f1 = _find_by_id(sp_root, "f1")
    assert w_cell is not None
    assert h_cell is not None
    assert f1 is not None
    # Left border 6px -> half=3px, right border 1px -> half=0.5px, content 20px => 23.5px
    assert w_cell.border_box.width >= 23.5
    # Right border hidden -> 0 half width on right
    assert h_cell.border.right == 0.0
    # Fixed layout with box-sizing: content-box on td: 40 + 2 + 1 = 43px
    assert f1.border_box.width == 43.0


def test_phase4_aligned_cells_shift_inline_blocks_once() -> None:
    # Bottom-aligned cell with inline-block
    _, root_b = _layout_px(
        '<table cellspacing="0" cellpadding="0" style="border-spacing:0"><tr>'
        '<td valign="bottom" height="100" style="padding:0">'
        '<span id="x" style="display:inline-block;width:10px;height:10px;background:red"></span>'
        "</td></tr></table>"
    )
    x_b = _find_by_id(root_b, "x")
    assert x_b is not None
    # Note: inline-block sits in a 16px line box (bottom of 100px cell -> line y=84, 10px box at 90 or 86 depending on font ascent)
    assert 84.0 <= x_b.border_box.y <= 90.0

    # Middle-aligned relative cell with top:10px
    _, root_m = _layout_px(
        '<table cellspacing="0" cellpadding="0" style="border-spacing:0"><tr>'
        '<td valign="middle" height="100" style="position:relative;top:10px;padding:0">'
        '<span id="x" style="display:inline-block;width:10px;height:10px;background:red"></span>'
        "</td></tr></table>"
    )
    x_m = _find_by_id(root_m, "x")
    assert x_m is not None
    assert 50.0 <= x_m.border_box.y <= 58.0

    # inline-table, inline-flex, and inline-block with abspos child in bottom-aligned cell
    _, root_c = _layout_px(
        '<table cellspacing="0" cellpadding="0" style="border-spacing:0"><tr>'
        '<td style="height:100px;padding:0;vertical-align:top"><div style="height:100px">T</div></td>'
        '<td valign="bottom" style="padding:0">'
        '<span id="it" style="display:inline-table;border-spacing:0"><div style="display:table-row"><div style="display:table-cell;padding:0;height:10px">I</div></div></span>'
        '<span id="ifx" style="display:inline-flex;width:10px;height:10px"></span>'
        '<span id="ib" style="display:inline-block;position:relative;width:10px;height:10px">'
        '<div id="abs" style="position:absolute;top:0;left:0;width:4px;height:4px"></div>'
        "</span>"
        "</td></tr></table>"
    )
    it = _find_by_id(root_c, "it")
    ifx = _find_by_id(root_c, "ifx")
    ib = _find_by_id(root_c, "ib")
    abs_box = _find_by_id(root_c, "abs")
    assert all(x is not None for x in (it, ifx, ib, abs_box))
    assert it.border_box.y == pytest.approx(ifx.border_box.y, abs=6.0)
    assert abs_box.border_box.y == ib.border_box.y

    # Text mode bottom-aligned inline-block sits on bottom row (row 2 of 3-row 48px cell)
    txt = _render_text(
        '<table cellspacing="0" cellpadding="0" style="border-spacing:0"><tr>'
        '<td valign="bottom" height="48" style="padding:0">'
        '<span style="display:inline-block">B</span>'
        "</td></tr></table>",
        columns=20,
    )
    assert txt == "\n\nB"


def test_phase5_proportional_table_height_distribution() -> None:
    _, root = _layout_px(
        '<table height="100" cellspacing="0" cellpadding="0" style="border-spacing:0">'
        '<tr id="r1"><td style="padding:0"><div style="width:10px;height:10px"></div></td></tr>'
        '<tr id="r2"><td style="padding:0"><div style="width:10px;height:30px"></div></td></tr>'
        "</table>"
    )
    r1 = _find_by_id(root, "r1")
    r2 = _find_by_id(root, "r2")
    assert r1 is not None
    assert r2 is not None
    assert r1.border_box.height == 25.0
    assert r2.border_box.height == 75.0

    # Collapsed row gets 0 height
    _, root_col = _layout_px(
        '<table height="100" cellspacing="0" cellpadding="0" style="border-spacing:0">'
        '<tr id="r1"><td style="padding:0"><div style="width:10px;height:10px"></div></td></tr>'
        '<tr id="rc" style="visibility:collapse"><td style="padding:0"><div style="width:10px;height:20px"></div></td></tr>'
        "</table>"
    )
    r1c = _find_by_id(root_col, "r1")
    rc = _find_by_id(root_col, "rc")
    assert r1c is not None
    assert rc is not None
    assert r1c.border_box.height == 100.0
    assert rc.border_box.height == 0.0

    # All-empty rows split equally
    _, root_emp = _layout_px(
        '<table height="100" cellspacing="0" cellpadding="0" style="border-spacing:0">'
        '<tr id="e1"><td style="padding:0"></td></tr>'
        '<tr id="e2"><td style="padding:0"></td></tr>'
        "</table>"
    )
    e1 = _find_by_id(root_emp, "e1")
    e2 = _find_by_id(root_emp, "e2")
    assert e1 is not None
    assert e2 is not None
    assert e1.border_box.height == 50.0
    assert e2.border_box.height == 50.0


def test_phase6_text_mode_adjacent_columns_always_get_gap() -> None:
    assert (
        _render_text(
            '<table cellspacing="0" cellpadding="0"><tr><td>alpha</td><td>beta</td></tr></table>',
            columns=40,
        )
        == "alpha beta"
    )
    assert (
        _render_text(
            '<div style="display:table"><div style="display:table-cell">one</div><div style="display:table-cell">two</div></div>',
            columns=40,
        )
        == "one two"
    )
    # Zero-width spacer column adds no extra gap between A and B
    assert (
        _render_text(
            '<table cellspacing="0" cellpadding="0"><tr><td>A</td><td style="width:0"></td><td>B</td></tr></table>',
            columns=40,
        )
        == "A B"
    )
    # Spanning cell aligns with columns below
    assert (
        _render_text(
            '<table cellspacing="0" cellpadding="0"><tr><td colspan="2">AB_CD</td></tr><tr><td>L</td><td>R</td></tr></table>',
            columns=40,
        )
        == "AB_CD\nL   R"
    )


_TH_TABLE = (
    "<table><tr><th>Name</th><th>Age</th></tr>"
    "<tr><td>Alexander</td><td>3</td></tr></table>"
)


def test_th_text_is_centred_in_text_mode() -> None:
    grid = renderer.TextBackend(columns=40).render(renderer.Page(dom.parse(_TH_TABLE)))

    assert grid.to_string() == "\n    Name   Age\n Alexander 3"


def test_th_text_is_centred_in_pixels() -> None:
    def text_x(html: str, word: str) -> float:
        page = renderer.Page(dom.parse(html))
        return next(
            cmd.origin.x
            for cmd in page.display_list()
            if isinstance(cmd, renderer.DrawText) and word in cmd.text
        )

    wide = text_x(_TH_TABLE, "Alexander")
    centred = text_x(_TH_TABLE, "Name")
    left = text_x(_TH_TABLE.replace("<tr><th>Name", "<tr align=left><th>Name"), "Name")
    # The header sits in the first column, whose content box is as wide as
    # "Alexander", so left-aligned it starts where "Alexander" does.
    assert left == wide
    assert centred > left


@pytest.mark.parametrize(
    ("table", "row", "cell", "box"),
    [
        # (y, height) of a height: 100% child with 13px of content, in a row
        # that is 60px high because of its other cell. All as in Chrome 158.
        ("", "", "", (23.5, 13.0)),
        ("", "", "height:100%", (23.5, 13.0)),
        ("", "height:90px", "", (38.5, 13.0)),
        ("", "", "height:30px", (0.0, 60.0)),
        ("", "", "height:1px", (0.0, 60.0)),
        ("height:100px", "", "", (0.0, 100.0)),
    ],
)
def test_percentage_height_in_a_cell(table, row, cell, box) -> None:
    """It needs a length on the cell or a height on the table, and a stretched
    child is not also moved down by vertical-align."""
    _, root = _layout_px(
        f"""
        <table cellspacing=0 cellpadding=0 style="{table}"><tr style="{row}">
        <td style="{cell}"><div id="inner" style="height:100%"><div
        style="height:13px"></div></div></td>
        <td><div style="height:60px"></div></td></tr></table>
        """
    )
    inner = _find_by_id(root, "inner")
    assert inner is not None
    assert (inner.border_box.y, inner.border_box.height) == box


def test_percentage_table_width_ignores_its_margins() -> None:
    _, root = _layout_px(
        """
        <div style="width:400px">
        <table id="t" style="width:50%;margin:5px 50px"><tr><td>x</table></div>
        """
    )
    table = _find_by_id(root, "t")
    assert table is not None
    assert table.border_box.width == 200.0


def test_collapsed_cell_borders_look_only_at_their_own_stretch_of_a_line() -> None:
    """One look per cell and side, not one per row of the table (linear time)."""
    from fastenough.renderer.layout.table import _NO_BORDER, _widest_border

    class Line(list):
        reads = 0

        def __getitem__(self, index):
            Line.reads += 1
            return super().__getitem__(index)

    def border(width):
        return (_NO_BORDER[0], float(width), *_NO_BORDER[2:])

    # Row 3 has no border, so its interval is missing.
    line = Line((r, r + 1, border(r % 7)) for r in range(10_000) if r != 3)
    assert _widest_border(line, 3, 4) == 0.0
    assert _widest_border(line, 2, 5) == 4.0
    assert _widest_border(line, 9_998, 10_000) == 3.0
    assert _widest_border(line, 10_000, 10_001) == 0.0
    assert _widest_border([], 0, 1) == 0.0
    assert Line.reads < 100
