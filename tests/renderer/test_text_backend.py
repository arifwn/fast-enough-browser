"""Golden and cell-attribute tests for ``TextBackend`` and ``TextGrid``."""

from __future__ import annotations

from collections.abc import Callable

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
    html = "<style>body { margin: 0; }</style><p>中文e\u0301</p>"
    doc = dom.parse(html)
    grid = renderer.TextBackend(columns=10).render(renderer.Page(doc))
    row = grid.rows[1]
    assert row[0].char == "中"
    assert row[1].char == ""  # continuation cell
    assert row[2].char == "文"
    assert row[3].char == ""
    assert row[4].char == "e\u0301"
    assert grid.to_string() == "\n中文e\u0301"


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
