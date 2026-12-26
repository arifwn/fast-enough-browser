"""Typing into a text field: no layout, and the caret."""

import pytest

from fastenough.driver.page import PageSession

URL = "http://h/page"
LONG = "the quick brown fox jumps over the lazy dog and keeps running away"

FIELDS = {
    "input": "<p>Name <input name=q></p><p>after</p>",
    "value": "<input value=abc style='width:200px'> tail",
    "password": "<input type=password> <input type=search placeholder=find>",
    "placeholder": "<input placeholder='type here'>",
    "textarea": "<textarea rows=3 cols=20></textarea><p>after</p>",
    "right": "<input style='text-align:right'>",
    "table": "<table><tr><td><input size=8><td>x</table>",
    "flex": "<div style='display:flex'><input><button>Go</button></div>",
    "clipped": "<div style='overflow:hidden;width:120px'><input size=40></div>",
    "block": "<input style='display:block;width:100%;box-shadow:0 0 4px red'>",
    "opacity": "<div style='opacity:.5'><input></div>",
    "moved": "<div style='transform:translate(16px,16px)'><input></div>",
}


def session(html, **kwargs):
    return PageSession(
        URL, 200, [("Content-Type", "text/html")], html.encode(), **kwargs
    )


def pair(html):
    """Two sessions of one page with the first field focused and drawn."""
    pages = session(html), session(html)
    for page in pages:
        page.frame_cells(60)
        page.key("Tab")
    return pages


def type_into(page, text, frame):
    for ch in text:
        page.key("Enter") if ch == "\n" else page.text(ch)
        frame(page)


def cells(page):
    return page.frame_cells(60, 20)


def pixels(page):
    return page.frame_pixels(400, 200)


@pytest.mark.parametrize("name", FIELDS)
@pytest.mark.parametrize("frame", [cells, pixels])
def test_typing_draws_what_a_rebuild_draws(name, frame):
    quick, full = pair(FIELDS[name])
    text = "hello w" if name != "textarea" else "one\ntwo three four five six\n\nx"

    def rebuild(page):
        page._dirty()
        frame(page)

    for page, draw in ((quick, frame), (full, rebuild)):
        draw(page)
        type_into(page, text, draw)
        page.key("Backspace")
        page.key("ArrowLeft")
        type_into(page, "Q", draw)
    full._dirty()
    one, two = frame(quick), frame(full)
    assert one["caret"] == two["caret"] is not None
    if frame is cells:
        assert one["rows"] == two["rows"]
    else:
        assert one["rgba"] == two["rgba"]


def test_typing_does_not_lay_out_again():
    page = session("<input><p>text</p>")
    page.frame_cells(40)
    page.key("Tab")
    page.frame_cells(40)
    layout = page._page
    page.text("abc")
    page.key("Backspace")
    page.key("ArrowLeft")
    frame = page.frame_cells(40)
    assert page._page is layout
    assert "ab" in screen(frame)


def test_pixel_typing_repaints_one_rectangle():
    page = session("<input><p>text</p>")
    page.key("Tab")
    first = page.frame_pixels(300, 100)
    assert first["damage"] is None
    page.text("abc")
    second = page.frame_pixels(300, 100)
    ((x, y, width, height),) = second["damage"]
    assert width < 300
    assert height < 100
    assert second["rgba"] != first["rgba"]
    for row in range(100):
        for column in range(300):
            if not (x <= column < x + width and y <= row < y + height):
                at = (row * 300 + column) * 4
                assert first["rgba"][at : at + 4] == second["rgba"][at : at + 4]
    assert page.frame_pixels(300, 100)["damage"] == []


def screen(frame):
    return "\n".join(row_of(frame, n) for n in range(len(frame["rows"])))


def row_of(frame, number):
    return "".join(cell[0] for cell in frame["rows"][number])


def test_caret_follows_the_keys():
    page = session("<input size=10>")
    page.frame_cells(40)
    page.key("Tab")
    start = page.frame_cells(40)["caret"]
    page.text("abc")
    assert page.frame_cells(40)["caret"] == [start[0], start[1] + 3]
    page.key("Home")
    assert page.frame_cells(40)["caret"] == start
    page.key("End")
    assert page.frame_cells(40)["caret"] == [start[0], start[1] + 3]


def test_a_long_value_scrolls_inside_its_field():
    page = session("<input size=10> after")
    page.frame_cells(40)
    page.key("Tab")
    page.text(LONG)
    frame = page.frame_cells(40)
    line = row_of(frame, frame["caret"][0])
    assert "away" in line
    assert "quick" not in line
    assert "after" in line
    column = frame["caret"][1]
    assert line[column - 1] == "y"
    assert line[column] in " _"
    page.key("Home")
    line = screen(page.frame_cells(40))
    assert "the quick" in line
    assert "away" not in line
    # A field that is left shows its beginning again.
    page.key("End")
    page.key("Escape")
    frame = page.frame_cells(40)
    assert "the quick" in screen(frame)
    assert frame["caret"] is None


def test_a_textarea_scrolls_to_the_caret():
    page = session("<textarea rows=2 cols=10></textarea><p>after</p>")
    page.frame_cells(40)
    page.key("Tab")
    for word in ("one", "two", "three"):
        page.text(word)
        page.key("Enter")
    page.text("four")
    frame = page.frame_cells(40)
    shown = screen(frame)
    assert "three" in shown
    assert "four" in shown
    assert "one" not in shown
    assert row_of(frame, frame["caret"][0]).find("four") == frame["caret"][1] - 4


def test_typing_off_screen_scrolls_to_the_field():
    page = session("<input>" + "<p>x</p>" * 50 + "<input>")
    page.frame_cells(40, 5)
    page.key("Tab")
    page.key("Tab")
    page.scroll_to(0, 0)
    page.text("z")
    frame = page.frame_cells(40, 5)
    assert frame["scroll_row"] > 0
    assert frame["caret"] is not None


def test_the_caret_after_a_change_of_height_only():
    html = "<input style='width:80px'><p>x"
    page = session(html)
    page.focus_next()
    page.text("a value much longer than its field")
    page.frame_pixels(300, 200)
    resized = page.frame_pixels(300, 120)
    fresh = session(html)
    fresh.focus_next()
    fresh.text("a value much longer than its field")
    expected = fresh.frame_pixels(300, 120)
    assert resized["caret"] == expected["caret"]
    assert resized["rgba"] == expected["rgba"]
