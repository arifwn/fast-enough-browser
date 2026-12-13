"""Golden and cell-attribute tests for ``TextBackend`` and ``TextGrid``."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from fastenough import dom, renderer


def test_golden_article_unicode_and_ascii(render_text: Callable[..., str]) -> None:
    html = """
    <h1>Heading</h1>
    <p>First paragraph.</p>
    <ul><li>Item 1</li><li>Item 2</li></ul>
    <hr>
    <p><img src="logo.png" alt="logo"> end</p>
    """
    expected_unicode = """
 Heading

 First paragraph.

    • Item 1
    • Item 2

 ──────────────────

 [logo] end"""
    expected_ascii = """
 Heading

 First paragraph.

    * Item 1
    * Item 2

 ------------------

 [logo] end"""
    assert render_text(html, columns=20, ascii=False) == expected_unicode
    assert render_text(html, columns=20, ascii=True) == expected_ascii


def test_cjk_wide_and_combining_marks() -> None:
    html = "<!DOCTYPE html><style>body { margin: 0; }</style><p>中文e\u0301</p>"
    doc = dom.parse(html)
    grid = renderer.TextBackend(columns=10).render(renderer.Page(doc))
    row = grid.rows[1]
    assert row[0].char == "中"
    assert row[1].char == ""  # continuation cell
    assert row[2].char == "文"
    assert row[3].char == ""
    assert row[4].char == "e\u0301"
    assert grid.to_string() == "\n中文e\u0301"


@pytest.mark.parametrize(
    ("text", "left", "width", "expected"),
    [
        ("ae\u0301b", 0, 2, "  b"),
        ("ae\u0301b", 1, 1, "a b"),
        # Covering one half of a wide character clears the other half too.
        ("中\u0301b", 0, 1, "  b"),
        ("中\u0301b", 1, 1, "  b"),
    ],
)
def test_background_edge_on_a_combining_mark(
    text: str, left: int, width: int, expected: str
) -> None:
    html = (
        f"<style>body {{ margin: 0; }}</style><div>{text}</div>"
        f"<div style='position:absolute;top:0;left:{left * 8}px;"
        f"width:{width * 8}px;height:16px;background:red'></div>"
    )
    grid = renderer.TextBackend(columns=10).render(renderer.Page(dom.parse(html)))
    assert grid.to_string() == expected


def test_styled_cells_and_default_color_suppression() -> None:
    html = """
    <style>
      body { margin: 0; }
      .box { background-color: #112233; color: #ffffff; }
      .oklch { color: oklch(0.6 0.2 30); }
      .dec { text-decoration: underline line-through; font-weight: 700; font-style: italic; }
    </style>
    <div class="box"><span class="dec">hi</span></div>
    <p class="oklch">c</p>
    <p>plain</p>
    """
    doc = dom.parse(html)
    grid = renderer.TextBackend(columns=20).render(renderer.Page(doc))

    # .box row 0
    cell_h = grid.rows[0][0]
    assert cell_h.char == "h"
    assert cell_h.fg == (255, 255, 255)
    assert cell_h.bg == (17, 34, 51)
    assert cell_h.bold is True
    assert cell_h.italic is True
    assert cell_h.underline is True
    assert cell_h.strike is True
    # Background fills rest of border box
    assert grid.rows[0][10].bg == (17, 34, 51)

    # .oklch row 2 (after 16px p margin-top)
    cell_ok = grid.rows[2][0]
    assert cell_ok.char == "c"
    assert cell_ok.fg is not None
    assert all(0 <= ch <= 255 for ch in cell_ok.fg)

    # plain <p> row 4: default black fg and transparent/white bg suppressed to None
    cell_plain = grid.rows[4][0]
    assert cell_plain.char == "p"
    assert cell_plain.fg is None
    assert cell_plain.bg is None


def test_references_with_base_url_and_multiline_links(
    render_text: Callable[..., str],
) -> None:
    html = """
    <base href="https://example.com/docs/">
    <p>See <a href="guide.html">the user guide</a> and <a href="/home">homepage</a>.</p>
    """
    out = render_text(
        html,
        columns=16,
        references=True,
        url="https://example.com/index.html",
    )
    expected = """
 See the user
 guide[1] and
 homepage[2].

References

1. https://example.com/docs/guide.html
2. https://example.com/home"""
    assert out == expected


def test_overflow_grow_and_wrap_modes() -> None:
    import pytest

    long_html = "<p>averyveryverylongwordthatoverflowsthelinewidthforsure end</p>"
    cjk_html = (
        f"<style>body{{margin:0}}p{{word-break:keep-all}}</style><p>{'漢' * 15}</p>"
    )
    nowrap_html = (
        "<p><span style='white-space:nowrap'>one two three four five six</span></p>"
    )
    pre_html = "<pre>01234567890123456789012345</pre>"

    for html in (long_html, cjk_html, nowrap_html, pre_html):
        doc = dom.parse(html)
        page = renderer.Page(doc)
        g_grow = renderer.TextBackend(columns=20, overflow="grow").render(page)
        assert g_grow.columns == 20
        assert g_grow.width > 20
        assert all(len(row) >= 20 for row in g_grow.rows)
        assert max(len(row) for row in g_grow.rows) == g_grow.width

        g_wrap = renderer.TextBackend(columns=20, overflow="wrap").render(page)
        assert g_wrap.columns == 20
        assert g_wrap.width == 20
        assert all(len(row) == 20 for row in g_wrap.rows)
        for line in g_wrap.to_string().splitlines():
            assert len(line.encode("utf-8")) >= 0  # sanity

    assert (
        renderer.TextBackend(columns=20)
        .render(renderer.Page(dom.parse(long_html)))
        .to_string()
        == "\n averyveryverylongwordthatoverflowsthelinewidthforsure\n end"
    )
    assert (
        renderer.TextBackend(columns=20, overflow="wrap")
        .render(renderer.Page(dom.parse(long_html)))
        .to_string()
        == "\n averyveryverylongw\n ordthatoverflowsth\n elinewidthforsure\n end"
    )

    with pytest.raises(ValueError, match="overflow"):
        renderer.TextBackend(columns=20, overflow="clip")


def test_overflow_wrap_wide_box_and_grow_references_ansi() -> None:
    # A box explicitly wider than columns still widens the grid even in wrap mode.
    doc_wide = dom.parse(
        "<!DOCTYPE html><style>body{margin:0}</style>"
        "<div style='width:240px;background:#112233;color:#ffffff'>hi</div>"
    )
    g_wide = renderer.TextBackend(columns=10, overflow="wrap").render(
        renderer.Page(doc_wide)
    )
    assert g_wide.columns == 10
    assert g_wide.width == 30
    assert len(g_wide.rows[0]) == 30
    assert g_wide.rows[0][29].bg == (17, 34, 51)

    # Negative margin left of column 0 is clipped.
    doc_neg = dom.parse(
        "<!DOCTYPE html><style>body{margin:0}</style><p style='margin-left:-16px'>abcd</p>"
    )
    g_neg = renderer.TextBackend(columns=10).render(renderer.Page(doc_neg))
    assert g_neg.to_string() == "\ncd"

    # References and to_ansi work on a widened grid.
    doc_ref = dom.parse(
        "<!DOCTYPE html><p><a href='https://example.com'>averyveryverylonglinktext</a></p>"
    )
    g_ref = renderer.TextBackend(columns=10).render(renderer.Page(doc_ref))
    assert g_ref.width > 10
    assert "averyveryverylonglinktext[1]" in g_ref.to_string(references=True)
    assert "averyveryverylonglinktext" in g_ref.to_ansi("truecolor")


def test_page_layout_force_wrap_cache() -> None:
    doc = dom.parse("<style>body{margin:0}</style><p>abcdefghijkl</p>")
    page = renderer.Page(doc)
    r_grow = page.layout(width=40.0, force_wrap=False)
    r_wrap = page.layout(width=40.0, force_wrap=True)
    assert r_grow is not r_wrap
    assert page.layout(width=40.0, force_wrap=True) is r_wrap
    assert len(r_grow.children[0].children[0].lines) == 1
    assert len(r_wrap.children[0].children[0].lines) == 3


def test_inside_markers_drawn_once(render_text: Callable[..., str]) -> None:
    assert render_text("<ol><li style='list-style-position:inside'>c</li></ol>") == (
        "\n      1. c"
    )
    assert render_text("<ul style='list-style-position:inside'><li>c</li></ul>") == (
        "\n      • c"
    )
    assert (
        render_text(
            "<ul style='list-style-position:inside'><li>c</li></ul>", ascii=True
        )
        == "\n      * c"
    )


def test_references_after_trailing_spaces_and_img_alt(
    render_text: Callable[..., str],
) -> None:
    out = render_text(
        "<p>trailing <a href='#x'>  spaced link  </a> end</p>",
        references=True,
    )
    assert out.splitlines()[1] == " trailing spaced link[1] end"

    out_wrap = render_text(
        "<p>see <a href='#y'>one two   </a> end</p>",
        columns=12,
        references=True,
    )
    assert " see one\n two[1] end" in out_wrap

    out_img = render_text(
        "<p>go <a href='#z'><img src='a.png' alt='logo'></a> now</p>",
        references=True,
    )
    assert "go [logo][1] now" in out_img


def test_default_fg_preserved_on_background() -> None:
    doc = dom.parse(
        "<!DOCTYPE html><style>body{margin:0}.bg{background:#eeeeee}</style>"
        "<p class='bg'>black</p><p>plain</p>"
    )
    grid = renderer.TextBackend(columns=20).render(renderer.Page(doc))
    assert grid.rows[1][0].char == "b"
    assert grid.rows[1][0].bg == (238, 238, 238)
    assert grid.rows[1][0].fg == (0, 0, 0)
    assert grid.rows[3][0].char == "p"
    assert grid.rows[3][0].bg is None
    assert grid.rows[3][0].fg is None


def test_canvas_background_from_body_and_html() -> None:
    doc = dom.parse("<body style='background:black;color:white'><p>hi</p></body>")
    grid = renderer.TextBackend(columns=10).render(renderer.Page(doc))
    assert len(grid.rows) >= 3
    for row in grid.rows:
        for cell in row:
            assert cell.bg == (0, 0, 0)
    # Text cell is white on black
    assert grid.rows[1][1].char == "h"
    assert grid.rows[1][1].fg == (255, 255, 255)
    assert grid.rows[1][1].bg == (0, 0, 0)

    # Root html background overrides body background on canvas
    doc_html = dom.parse(
        "<html style='background:#001122'><body style='background:#334455'><p>hi</p></body></html>"
    )
    grid_html = renderer.TextBackend(columns=10).render(renderer.Page(doc_html))
    assert grid_html.rows[0][0].bg == (0, 17, 34)


def test_quotes_auto_unicode_and_ascii(render_text: Callable[..., str]) -> None:
    html = (
        "<!DOCTYPE html><style>body{margin:0}</style><p><q>outer <q>inner</q></q></p>"
    )
    assert render_text(html) == "\n\u201couter \u2018inner\u2019\u201d"
    assert render_text(html, ascii=True) == "\n\"outer 'inner'\""


def test_only_overflowing_rows_grow() -> None:
    # One wide line must not widen every row: memory follows the content,
    # not rows x widest line (a long word on a long page was quadratic).
    html = "<p>" + "a" * 200 + "</p>" + "<p>x</p>" * 50
    grid = renderer.TextBackend(columns=20).render(renderer.Page(dom.parse(html)))
    lengths = [len(row) for row in grid.rows]
    assert grid.width == max(lengths) > 200
    assert sum(1 for n in lengths if n > 20) == 1
    assert all(
        len(keys) == len(row)
        for keys, row in zip(grid._cell_link_keys, grid.rows, strict=True)
    )
    assert "a" * 200 in grid.to_string()


def test_background_of_a_wide_box_grows_its_rows() -> None:
    html = (
        "<body style='margin:0'><p>x</p>"
        "<div style='width:400px;background:red'>wide</div>"
    )
    grid = renderer.TextBackend(columns=20).render(renderer.Page(dom.parse(html)))
    wide = [row for row in grid.rows if len(row) > 20]
    assert len(wide) == 1
    assert len(wide[0]) == 50
    assert wide[0][49].bg == (255, 0, 0)


def test_hanging_pre_wrap_spaces_do_not_widen_the_grid() -> None:
    html = "<p style='white-space:pre-wrap'>a    b    c    d    e    f</p>"
    grid = renderer.TextBackend(columns=10).render(renderer.Page(dom.parse(html)))
    assert grid.width == 10
    assert grid.to_string() == "\n a    b\n c    d\n e    f"


def test_text_grid_normal_page_not_truncated() -> None:
    doc = dom.parse("<p>hello</p><p>world</p>")
    grid = renderer.TextBackend(columns=20).render(renderer.Page(doc))
    assert grid.truncated is False


def test_text_grid_max_rows_truncates() -> None:
    html = "<body style='margin:0'>" + "".join(
        f"<p style='margin:0'>line {i}</p>" for i in range(10)
    )
    grid = renderer.TextBackend(columns=20, max_rows=3).render(
        renderer.Page(dom.parse(html))
    )
    assert grid.truncated is True
    assert len(grid.rows) == 3
    out = grid.to_string()
    assert "line 0" in out
    assert "line 2" in out
    assert "line 3" not in out


def test_text_grid_max_width_truncates() -> None:
    html = "<body style='margin:0'><p style='margin:0'>" + "x" * 50 + "</p>"
    grid = renderer.TextBackend(columns=20, max_width=25).render(
        renderer.Page(dom.parse(html))
    )
    assert grid.truncated is True
    assert grid.width == 25
    assert grid.to_string() == "x" * 25


def test_text_grid_none_limits_allow_unbounded() -> None:
    html = "<body style='margin:0'><p style='margin:0'>" + "y" * 30 + "</p>"
    grid = renderer.TextBackend(columns=10, max_rows=None, max_width=None).render(
        renderer.Page(dom.parse(html))
    )
    assert grid.truncated is False
    assert grid.width == 30
    assert grid.to_string() == "y" * 30


def test_total_cell_budget_bounds_a_huge_box() -> None:
    # The row and width limits multiply; a box huge in both directions must
    # stay within the total cell budget and finish quickly.
    html = "<div style='width:1e9px;height:1e9px;background:red'>x</div>"
    page = renderer.Page(dom.parse(html))
    grid = renderer.TextBackend(columns=80, max_cells=200_000).render(page)
    assert grid.truncated
    assert sum(len(row) for row in grid.rows) <= 200_000
    default = renderer.TextBackend(columns=80).render(page)
    assert default.truncated
    assert sum(len(row) for row in default.rows) <= 10_000_000


def test_cell_budget_is_not_hit_by_normal_pages() -> None:
    html = "<p>" + "word " * 2000 + "</p>" + "<p>x</p>" * 500
    grid = renderer.TextBackend(columns=80).render(renderer.Page(dom.parse(html)))
    assert not grid.truncated
    assert renderer.TextBackend(max_cells=None).max_cells is None
    with pytest.raises(ValueError, match="max_cells"):
        renderer.TextBackend(max_cells=0)


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ("<ol start=5><li>a<li>b</ol>", ["5. a", "6. b"]),
        ("<ol reversed><li>a<li>b<li>c</ol>", ["3. a", "2. b", "1. c"]),
        ("<ol reversed start=10><li>a<li>b</ol>", ["10. a", "9. b"]),
        ("<ol><li>a<li value=7>b<li>c</ol>", ["1. a", "7. b", "8. c"]),
        ("<ol type=A start=3><li>a</ol>", ["C. a"]),
        ("<ol type=i start=-1><li>a<li>b<li>c</ol>", ["-1. a", "0. b", "i. c"]),
        (
            "<style>ol { counter-reset: list-item 9 }</style><ol><li>a</ol>",
            ["10. a"],
        ),
    ],
)
def test_list_numbering_follows_list_item_counter(render_text, html, expected):
    lines = [line.strip() for line in render_text(html).splitlines() if line.strip()]
    assert lines == expected
