"""The room a page leaves for the caller's scroll bars (ADR 0050)."""

from __future__ import annotations

import pytest

from fastenough.driver.page import PageSession

VIEW = 400, 300


def session(body: str) -> PageSession:
    html = (
        "<!doctype html><style>body{margin:0}#m{display:none;height:7px}"
        "@media (min-width:400px){#m{display:block}}</style>"
        f"<div id=m></div>{body}"
    ).encode()
    return PageSession(
        "about:t", 200, [("Content-Type", "text/html; charset=utf-8")], [html]
    )


# The numbers are Chrome 158's for a 400x300 window, with a bar of 12 for its 15.
@pytest.mark.parametrize(
    ("body", "bars", "size"),
    [
        ("<p>x</p>", [0, 0], (400, 300)),
        ("<div style='height:900px'></div>", [12, 0], (388, 300)),
        ("<div style='width:900px;height:20px'></div>", [0, 12], (400, 288)),
        ("<div style='width:900px;height:900px'></div>", [12, 12], (388, 288)),
        ("<div style='width:900px;height:290px'></div>", [12, 12], (388, 288)),
        ("<div style='width:100vw;height:900px'></div>", [12, 12], (388, 288)),
        # It fits beside the bar but not without one: the bar stays.
        ("<div style='aspect-ratio:400/298;width:100%'></div>", [12, 0], (388, 300)),
        (
            "<style>html{overflow:hidden}</style><div style='height:900px'></div>",
            [0, 0],
            (400, 300),
        ),
        ("<style>html{overflow-y:scroll}</style>x", [12, 0], (388, 300)),
    ],
)
def test_the_bars_a_page_gets(body, bars, size):
    page = session(body)
    for _ in range(2):
        frame = page.frame_pixels(*VIEW, scrollbar=12)
        assert frame["bars"] == bars
        assert (frame["width"], frame["height"]) == size


def test_media_queries_see_the_bar_and_layout_does_not():
    page = session(
        "<div id=f style='position:fixed;right:0;top:100px;width:10px;height:10px;"
        "background:#c00'></div><div style='height:900px'></div>"
    )
    frame = page.frame_pixels(*VIEW, scrollbar=12)
    assert frame["content_width"] == 388
    assert frame["content_height"] == 907  # the 400px media query matched
    at = 105 * frame["width"] * 4 + 380 * 4
    assert frame["rgba"][at : at + 3] == bytes((204, 0, 0))


def test_the_bar_goes_when_the_page_gets_shorter_or_the_view_taller():
    page = session("<div style='height:500px'></div>")
    assert page.frame_pixels(400, 300, scrollbar=12)["bars"] == [12, 0]
    assert page.frame_pixels(400, 600, scrollbar=12)["bars"] == [0, 0]
    assert page.frame_pixels(400, 300, scrollbar=12)["bars"] == [12, 0]
    # Without being asked for, as ever.
    assert "bars" not in page.frame_pixels(400, 300)


def test_the_caret_is_that_of_the_layout_the_bars_leave():
    page = session(
        "<style>body{text-align:center}</style><input><div style='height:400px'></div>"
    )
    page.frame_pixels(400, 600, scrollbar=12)
    page.pointer_down(194, 15)
    page.pointer_up(194, 15)
    page.text("ab")
    for height in (300, 600, 300):
        first = page.frame_pixels(400, height, scrollbar=12)
        again = page.frame_pixels(400, height, scrollbar=12)
        assert first["caret"] is not None
        assert first["caret"] == again["caret"]
