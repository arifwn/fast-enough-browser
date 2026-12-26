"""``driver.page``: selecting text with the pointer (ADR 0047)."""

import sys

import pytest

from fastenough.driver.page import PageSession
from fastenough.sandbox import SandboxPages

URL = "http://h/page"

# Cells of 8 by 16 pixels, and pixel frames with lines 20 high.
STYLE = "<style>body,p,pre,h1{margin:0;font:16px/20px monospace}</style>"


@pytest.fixture(scope="module")
def sandbox_pages():
    if sys.platform != "linux":
        pytest.skip("no sandbox on this system")
    pages = SandboxPages()
    try:
        if not pages.report().sufficient:
            pytest.skip("no sufficient lock here")
        yield pages
    finally:
        pages.close()


@pytest.fixture(params=["in-process", pytest.param("sandbox", marks=pytest.mark.slow)])
def make(request):
    pages = []
    factory = (
        request.getfixturevalue("sandbox_pages") if request.param == "sandbox" else None
    )

    def session(html, mode="cells", columns=40):
        headers = [("Content-Type", "text/html; charset=utf-8")]
        body = [(STYLE + html).encode()]
        if factory is None:
            page = PageSession(URL, 200, headers, b"".join(body))
        else:
            page = factory(URL, 200, headers, body, lambda url: None)
            pages.append(page)
        if mode == "cells":
            page.frame_cells(columns, 20)
        else:
            page.frame_pixels(columns * 8, 200)
        return page

    yield session
    for page in pages:
        page.close()


def click(page, column, row, count=1, shift=False):
    page.pointer_down(column, row, cells=True, count=count, shift=shift)
    return page.pointer_up(column, row, cells=True)


def drag(page, start, stop):
    page.pointer_down(*start, cells=True)
    page.pointer_move((start[0] + stop[0]) // 2, stop[1], cells=True)
    page.pointer_move(*stop, cells=True)
    return page.pointer_up(*stop, cells=True)


def reversed_text(page, columns=40):
    rows = page.frame_cells(columns, 20)["rows"]
    return [
        "".join(cell[0] for cell in row if cell[3] & 16)
        for row in rows
        if any(cell[3] & 16 for cell in row)
    ]


TWO = "<p>alpha beta gamma</p><p>delta epsilon</p>"


def test_drag_takes_the_cells_at_both_ends(make):
    page = make(TWO)
    reaction = drag(page, (2, 0), (7, 0))
    assert reaction["selection"]
    assert page.selected_text() == "pha be"
    assert reversed_text(page) == ["pha be"]
    drag(page, (7, 0), (2, 0))
    assert page.selected_text() == "pha be"


def test_drag_over_two_paragraphs(make):
    page = make(TWO)
    drag(page, (6, 0), (4, 1))
    assert page.selected_text() == "beta gamma\n\ndelta"
    assert reversed_text(page) == ["beta gamma", "delta"]


def test_a_press_without_a_drag_selects_nothing(make):
    page = make(TWO)
    drag(page, (0, 0), (5, 0))
    reaction = click(page, 3, 0)
    assert not reaction["selection"]
    assert page.selected_text() == ""
    assert reversed_text(page) == []


@pytest.mark.parametrize(
    ("column", "word"),
    [(1, "it's"), (6, "3.14"), (11, "half"), (14, "-"), (15, "way"), (4, " ")],
)
def test_double_click_takes_a_word(make, column, word):
    page = make("<p>it's 3.14 half-way</p>")
    click(page, column, 0, count=2)
    assert page.selected_text() == word


def test_a_word_runs_across_inline_elements(make):
    page = make("<p>one <b>bo</b>ld two</p>")
    click(page, 4, 0, count=2)
    assert page.selected_text() == "bold"


def test_triple_click_takes_a_block_with_its_new_lines(make):
    page = make(TWO)
    click(page, 3, 0, count=3)
    assert page.selected_text() == "alpha beta gamma\n\n"
    click(page, 3, 1, count=3)
    assert page.selected_text() == "delta epsilon"


def test_triple_click_takes_a_line_of_pre(make):
    page = make("<pre>first line\n  second\n</pre><p>after</p>")
    click(page, 3, 1, count=3)
    assert page.selected_text() == "  second\n"


def test_shift_click_extends(make):
    page = make(TWO)
    click(page, 0, 0)
    reaction = click(page, 4, 0, shift=True)
    assert reaction["selection"]
    assert page.selected_text() == "alpha"
    click(page, 9, 0, shift=True)
    assert page.selected_text() == "alpha beta"


def test_shift_click_after_a_double_click_adds_words(make):
    page = make(TWO)
    click(page, 7, 0, count=2)
    click(page, 13, 0, shift=True)
    assert page.selected_text() == "beta gamma"
    click(page, 1, 0, shift=True)
    assert page.selected_text() == "alpha beta"


def test_text_as_chrome_gives_it(make):
    page = make(
        "<h1>Title  here</h1>"
        "<p>One <b>bold</b>   two<br>after br<br><br>end</p>"
        "<div>div<div>nested</div>tail</div><ul><li>item</li><li>more</li></ul>"
        "<table><tr><th>A</th><th>B</th></tr><tr><td>c</td><td>d</td></tr></table>"
        "<p style=text-transform:uppercase>upper</p>"
        "<p>a<span style=display:none>x</span>b<span style=visibility:hidden>x"
        "</span>c<span style=user-select:none>x</span>d</p>"
        "<p>before <input value=no> after <button>Button</button></p>"
        "<div style=display:flex><div>f1</div><div>f2</div></div>"
    )
    reaction = page.select_all()
    assert reaction["selection"]
    assert page.selected_text() == (
        "Title here\nOne bold two\nafter br\n\nend\n\ndiv\nnested\ntail\n"
        "item\nmore\nA\tB\nc\td\nUPPER\n\nabcd\n\nbefore  after Button\n\n"
        "f1\nf2"
    )


def test_user_select_is_followed_down_and_can_be_taken_back(make):
    page = make(
        "<div style=user-select:none>no<p>none either</p>"
        "<p style=user-select:text>yes</p></div>"
    )
    page.select_all()
    assert page.selected_text() == "yes"
    click(page, 0, 0)
    assert page.selected_text() == ""
    drag(page, (0, 0), (5, 1))
    assert page.selected_text() == ""


def test_a_click_on_a_link_follows_it_and_a_drag_from_it_selects(make):
    page = make("<p><a href=next>a link here</a> and more</p>")
    assert click(page, 2, 0)["navigate"]["url"] == "http://h/next"
    reaction = drag(page, (2, 0), (8, 0))
    assert reaction["navigate"] is None
    assert page.selected_text() == "link he"
    assert click(page, 2, 0, shift=True)["navigate"] is None


def test_a_click_that_shakes_still_follows_the_link(make):
    page = make("<p><a href=next>a link here</a></p>", mode="pixels")
    page.pointer_down(10, 10)
    page.pointer_move(13, 10)
    reaction = page.pointer_up(13, 10)
    assert reaction["navigate"]["url"] == "http://h/next"
    assert not reaction["selection"]


def test_a_button_leaves_the_selection(make):
    page = make("<p>words</p><button type=button>press</button>")
    page.select_all()
    reaction = click(page, 2, 1)
    assert reaction["selection"]
    # A button's text is part of the page's, as in Chrome.
    assert page.selected_text() == "words\n\npress"


def test_a_field_that_takes_the_focus_ends_the_selection(make):
    page = make("<p>words</p><input>")
    page.select_all()
    assert not page.focus_next()["selection"]
    assert page.selected_text() == ""


def test_keys_find_and_scrolling_keep_the_selection(make):
    page = make(TWO + "<p>x</p>" * 60)
    drag(page, (0, 0), (4, 0))
    page.text("z")
    page.key("Escape")
    page.find("delta")
    page.scroll_by(0, 400)
    page.set_color_scheme("dark")
    page.frame_cells(40, 20)
    assert page.selected_text() == "alpha"


def test_clear_selection(make):
    page = make(TWO)
    page.select_all()
    assert page.clear_selection()["changed"]
    assert not page.clear_selection()["changed"]
    assert page.selected_text() == ""


def test_text_replaced_from_outside_drops_the_selection(make):
    page = make("<p id=p>words</p>")
    page.select_all()
    assert not page.update_elements([["p", "#text", "other"]])["selection"]
    assert page.selected_text() == ""


def pixel(frame, x, y):
    start = (y * frame["width"] + x) * 4
    return tuple(frame["rgba"][start : start + 3])


def ink(frame, width, height=20):
    return {pixel(frame, x, y) for x in range(width) for y in range(height)}


def test_a_pixel_frame_draws_the_highlight(make):
    page = make("<p>word</p>", mode="pixels")
    assert ink(page.frame_pixels(320, 200), 32) >= {(255, 255, 255), (0, 0, 0)}
    page.select_all()
    assert ink(page.frame_pixels(320, 200), 32) == {(51, 103, 209), (255, 255, 255)}
    assert pixel(page.frame_pixels(320, 200), 60, 10) == (255, 255, 255)
    page.clear_selection()
    assert (51, 103, 209) not in ink(page.frame_pixels(320, 200), 32)


@pytest.mark.parametrize(
    ("rule", "colors"),
    [
        ("background:#ff0000", {(255, 0, 0), (0, 0, 0)}),
        ("color:#00ff00", {(255, 255, 255), (0, 255, 0)}),
        ("background:#ff0000;color:#00ff00", {(255, 0, 0), (0, 255, 0)}),
    ],
)
def test_authored_highlight_colours(make, rule, colors):
    page = make(f"<style>::selection{{{rule}}}</style><p>word</p>", mode="pixels")
    page.select_all()
    assert ink(page.frame_pixels(320, 200), 32) == colors


@pytest.mark.slow
def test_selecting_a_long_page(make):
    page = make("".join(f"<p>Line {i} of a long page</p>" for i in range(3000)))
    page.select_all()
    text = page.selected_text()
    assert text.startswith("Line 0 of a long page\n\nLine 1 ")
    assert text.endswith("Line 2999 of a long page")
    assert reversed_text(page)[0] == "Line 0 of a long page"


# Fields: the value starts at column 1, after the bracket.

FIELD = "<input value='alpha beta gamma' size=30>"


def focused(make, html=FIELD):
    page = make(html)
    page.focus_next()
    page.key("Home")
    page.frame_cells(40, 20)
    return page


def value(page):
    return page.key("Shift")["focus"]["value"]


def plain_text(page):
    """The cells of the focused field that are not reversed: the selection."""
    row = page.frame_cells(40, 20)["rows"][0]
    return "".join(cell[0] for cell in row[1:31] if not cell[3] & 16)


def press_keys(page, *keys, **kwargs):
    for key in keys:
        reaction = page.key(key, **kwargs)
    page.frame_cells(40, 20)
    return reaction


def test_shift_and_the_arrows_select_in_a_field(make):
    page = focused(make)
    reaction = press_keys(page, "ArrowRight", "ArrowRight", shift=True)
    assert reaction["selection"]
    assert page.selected_text() == "al"
    assert plain_text(page) == "al"
    press_keys(page, "End", shift=True)
    assert page.selected_text() == "alpha beta gamma"
    press_keys(page, "ArrowLeft", shift=True)
    assert page.selected_text() == "alpha beta gamm"


@pytest.mark.parametrize(("key", "caret"), [("ArrowLeft", 2), ("ArrowRight", 4)])
def test_an_arrow_goes_to_an_end_of_the_selection(make, key, caret):
    page = focused(make)
    press_keys(page, "ArrowRight", "ArrowRight")
    press_keys(page, "ArrowRight", "ArrowRight", shift=True)
    reaction = press_keys(page, key)
    assert reaction["focus"]["caret"] == caret
    assert not reaction["selection"]
    assert plain_text(page) == ""


def test_ctrl_and_the_arrows_go_by_words(make):
    page = focused(make)
    assert press_keys(page, "ArrowRight", word=True)["focus"]["caret"] == 5
    press_keys(page, "ArrowRight", shift=True, word=True)
    assert page.selected_text() == " beta"
    press_keys(page, "End")
    press_keys(page, "ArrowLeft", shift=True, word=True)
    assert page.selected_text() == "gamma"
    press_keys(page, "Backspace")
    press_keys(page, "Backspace", word=True)
    assert value(page) == "alpha "


@pytest.mark.parametrize(
    ("action", "result"),
    [
        (lambda p: p.text("X"), "Xha beta gamma"),
        (lambda p: p.text("two\nlines"), "twolinesha beta gamma"),
        (lambda p: p.key("Backspace"), "ha beta gamma"),
        (lambda p: p.key("Delete"), "ha beta gamma"),
        (lambda p: p.delete_selection(), "ha beta gamma"),
    ],
    ids=["type", "paste", "backspace", "delete", "cut"],
)
def test_the_selection_is_replaced_or_removed(make, action, result):
    page = focused(make)
    press_keys(page, "ArrowRight", "ArrowRight", "ArrowRight", shift=True)
    assert not action(page)["selection"]
    assert value(page) == result


def test_maxlength_counts_what_is_replaced(make):
    page = focused(make, "<input value=abcde maxlength=5>")
    press_keys(page, "ArrowRight", "ArrowRight", shift=True)
    page.text("XYZ")
    assert value(page) == "XYcde"


def test_select_all_in_a_field(make):
    page = focused(make, "<p>words</p>" + FIELD)
    page.select_all()
    assert page.selected_text() == "alpha beta gamma"
    assert page.clear_selection()["changed"]
    assert page.selected_text() == ""


def test_leaving_a_field_ends_its_selection(make):
    page = focused(make)
    page.select_all()
    assert not page.key("Escape")["selection"]
    assert page.selected_text() == ""


def test_a_readonly_field_is_selected_but_not_changed(make):
    page = focused(make, "<input value=fixed readonly>")
    page.select_all()
    page.delete_selection()
    page.text("x")
    assert page.selected_text() == "fixed"


def test_a_password_is_never_given(make):
    page = focused(make, "<input type=password value='secret word'>")
    reaction = page.select_all()
    assert reaction["selection"]
    assert page.selected_text() == ""
    click(page, 3, 0, count=2)
    assert page.selected_text() == ""
    page.text("x")
    assert value(page) == "x"


def test_click_and_drag_in_a_field(make):
    page = make(FIELD)
    reaction = click(page, 7, 0)
    assert reaction["focus"]["caret"] == 6
    drag(page, (3, 0), (8, 0))
    assert page.selected_text() == "pha be"
    drag(page, (8, 0), (3, 0))
    assert page.selected_text() == "pha be"
    click(page, 1, 0)
    click(page, 4, 0, shift=True)
    assert page.selected_text() == "alp"


def test_double_and_triple_click_in_a_field(make):
    page = make(FIELD)
    click(page, 9, 0, count=2)
    assert page.selected_text() == "beta"
    click(page, 9, 0, count=3)
    assert page.selected_text() == "alpha beta gamma"
    page.pointer_down(9, 0, cells=True, count=2)
    page.pointer_move(14, 0, cells=True)
    page.pointer_up(14, 0, cells=True)
    assert page.selected_text() == "beta gamma"


def test_a_textarea(make):
    page = make("<textarea rows=4 cols=30>one two\nthree\nfour</textarea>")
    click(page, 2, 1, count=3)
    assert page.selected_text() == "three\n"
    drag(page, (5, 0), (2, 2))
    assert page.selected_text() == "two\nthree\nfo"
    click(page, 5, 0)
    press_keys(page, "ArrowDown", shift=True)
    assert page.selected_text() == "two\nthre"
    press_keys(page, "ArrowDown", "ArrowDown", shift=True)
    assert page.selected_text() == "two\nthree\nfour"


def test_a_scrolled_field_is_selected_where_it_shows(make):
    page = make("<input value='0123456789abcdefghij' size=8>")
    page.focus_next()
    frame = page.frame_cells(40, 20)
    shown = "".join(cell[0] for cell in frame["rows"][0]).strip("[] ")
    assert shown != "0123456789abcdefghij"
    click(page, 2, 0, count=1)
    drag(page, (2, 0), (4, 0))
    assert page.selected_text() == shown[1:4]


def test_a_pixel_frame_draws_a_field_selection(make):
    page = make("<input value=word>", mode="pixels")
    page.focus_next()
    page.select_all()
    frame = page.frame_pixels(320, 200)
    assert (51, 103, 209) in ink(frame, 80, 40)
    page.key("ArrowRight")
    assert (51, 103, 209) not in ink(page.frame_pixels(320, 200), 80, 40)


def test_a_drag_in_pixels_in_a_field(make):
    page = make("<input value='alpha beta' style='border:0;padding:0'>", mode="pixels")
    page.pointer_down(1, 10)
    page.pointer_move(30, 10)
    page.pointer_up(300, 10)
    assert page.selected_text() == "alpha beta"
    page.pointer_down(2, 10, count=2)
    page.pointer_up(2, 10)
    assert page.selected_text() == "alpha"
