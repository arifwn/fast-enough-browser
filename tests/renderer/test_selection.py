"""``Page.text_map``: the text of a layout as something to select."""

from fastenough import dom
from fastenough.renderer import CellMeasurer, Page, Rect


def text_map(html, width=320.0):
    page = Page(dom.parse("<style>body,p,pre{margin:0}</style>" + html))
    measurer = CellMeasurer()
    return page.text_map(width, measurer=measurer)


def test_order_is_the_documents_not_the_layouts():
    text = text_map("<p>one <span style=float:right>two</span> three</p>")
    assert text.text(*text.everything()) == "one\ntwo\nthree"


def test_a_point_gives_the_nearest_boundary():
    text = text_map("<p>abc def</p>")
    _, (node, offset), character = text.at(1.0, 8.0)
    assert (node.data, offset, character) == ("abc def", 0, 0)
    assert text.at(7.0, 8.0)[1][1] == 1
    assert text.at(1000.0, 8.0)[1][1] == 7
    assert text.at(12.0, 500.0)[1][1] == 7  # far below every line
    assert text.at(12.0, -500.0)[1][1] == 0


def test_an_empty_page():
    text = text_map("")
    assert not text
    assert text.at(0.0, 0.0) is None
    assert text.everything() is None


def test_preserved_tabs_and_new_lines():
    text = text_map("<pre>a\tb\n\n\nc</pre>")
    assert text.text(*text.everything()) == "a\tb\n\n\nc"


def test_rects_cover_part_of_a_line_and_stay_in_the_view():
    text = text_map("<p>abcdef</p>" + "<p>more</p>" * 100)
    _, (node, _), _ = text.at(0.0, 8.0)
    view = Rect(0.0, 0.0, 320.0, 32.0)
    assert [r for r, *_ in text.rects((node, 2), (node, 4), view)] == [
        Rect(16.0, 0.0, 16.0, 16.0)
    ]
    assert len(text.rects(*text.everything(), view)) == 2


def test_the_highlight_does_not_bring_covered_text_out():
    page = Page(
        dom.parse(
            "<body style='margin:0;font:16px/20px monospace'>"
            "<div style='position:absolute;top:6px;z-index:-1'>covered</div>"
            "<div style='background:white'>shown</div>"
        )
    )
    text = page.text_map(400)
    display = page.display_list(400)
    node = page.document.query_selector_all("div")[1].child_nodes[0]
    rects = text.rects((node, 0), (node, 5), Rect(0, 0, 400, 100))
    drawn = [c.text for c in text.overlay(rects, display) if hasattr(c, "text")]
    assert drawn == ["shown"]
