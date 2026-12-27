"""Fixed and sticky boxes and fixed backgrounds at a scroll position (ADR 0050)."""

from __future__ import annotations

import pytest

from fastenough import dom, renderer
from fastenough.driver.page import PageSession

RED, GREEN, BLUE = (200, 0, 0), (0, 200, 0), (0, 0, 200)
WHITE = (255, 255, 255)
STYLE = (
    "<style>body{margin:0}p{margin:0;height:200px}"
    ".head{position:fixed;top:0;left:0;width:200px;height:20px;background:rgb(200,0,0)}"
    "h2{position:sticky;top:20px;height:20px;margin:0;background:rgb(0,200,0)}"
    "section{height:300px}table{border-spacing:0}td{height:30px;padding:0}"
    "th{position:sticky;top:0;width:100px;height:20px;padding:0;"
    "background:rgb(0,0,200)}</style>"
)
BODY = (
    "<a href=/next class=head></a><section><h2 id=t>S</h2><p></p></section>"
    "<table><thead><tr><th>a</thead>" + "<tr><td>x</td></tr>" * 10 + "</table>"
    "<p></p><p></p><p></p><p></p><p></p>"
)


def session(body: str, style: str = STYLE) -> PageSession:
    html = f"<!doctype html><title>t</title>{style}{body}".encode()
    return PageSession(
        "about:t",
        200,
        [("Content-Type", "text/html; charset=utf-8")],
        [html],
    )


def column(page: PageSession, x: int, y: float) -> list[tuple[int, int, int]]:
    frame = page.frame_pixels(240, 160, 0, y)
    data, width = frame["rgba"], frame["width"]
    return [tuple(data[i : i + 3]) for i in range(x * 4, len(data), width * 4)]


def top_of(colors: list, color: tuple) -> int | None:
    return colors.index(color) if color in colors else None


@pytest.mark.parametrize("y", [0, 50, 200, 700, 1100])
def test_a_fixed_box_stays(y):
    colors = column(session(BODY), 150, y)
    assert colors[:19] == [RED] * 19


@pytest.mark.parametrize(
    ("y", "top"),
    [(0, 20), (100, 20), (260, 20), (270, 10), (279, 1), (300, None)],
)
def test_a_sticky_heading_stays_until_its_section_ends(y, top):
    colors = column(session(BODY), 220, y)  # beside the fixed box
    assert top_of(colors, GREEN) == top


@pytest.mark.parametrize(("y", "top"), [(0, None), (270, 30), (300, 0), (500, 0)])
def test_a_table_head_is_held_by_the_table(y, top):
    colors = column(session(BODY), 50, y)
    assert top_of(colors, BLUE) == top


def test_a_table_head_leaves_with_the_table():
    colors = column(session(BODY), 50, 700)
    assert BLUE not in colors


def test_sticky_to_the_bottom():
    style = (
        "<style>body{margin:0}p{margin:0;height:500px}footer{position:sticky;"
        "bottom:5px;height:20px;background:rgb(0,200,0)}</style>"
    )
    body = "<div><p></p><footer></footer></div><p></p>"
    assert top_of(column(session(body, style), 9, 0), GREEN) == 135
    assert top_of(column(session(body, style), 9, 400), GREEN) == 100


def test_sticky_inside_a_scroller_does_not_move():
    style = (
        "<style>body{margin:0}div{overflow:hidden;height:300px}"
        "h2{position:sticky;top:0;margin:0;height:20px;background:rgb(0,200,0)}"
        "p{margin:0;height:900px}</style>"
    )
    page = session("<div><h2></h2></div><p></p>", style)
    assert GREEN not in column(page, 9, 40)


def test_hit_testing_follows():
    page = session(BODY)
    page.scroll_to(0, 700)
    assert page._index().hit_test(150, 705).element.local_name == "a"
    page.scroll_to(0, 400)
    assert page._index().hit_test(50, 405).element.local_name == "th"
    # A click at the pointer: the fixed link is followed.
    page.scroll_to(0, 700)
    page.pointer_down(150, 705)
    assert page.pointer_up(150, 705)["navigate"]["url"].endswith("/next")


def test_find_in_what_stays_does_not_scroll():
    style = (
        "<style>body{margin:0}header{position:fixed;top:0}p{margin:0;height:400px}"
        "</style>"
    )
    page = session("<header>needle</header><p></p><p></p>", style)
    page.frame_pixels(240, 160)
    page.scroll_to(0, 300)
    reaction = page.find("needle")
    assert reaction["matches"] == 1
    assert reaction["scroll_y"] == 300
    (match,) = page._found()
    assert match.rects[0].y == pytest.approx(300, abs=4)


def test_a_field_in_a_fixed_box():
    style = (
        "<style>body{margin:0}header{position:fixed;top:0}p{margin:0;height:400px}"
        "input{width:100px}</style>"
    )
    page = session("<header><input></header><p></p><p></p>", style)
    page.frame_pixels(240, 160)
    page.scroll_to(0, 300)
    page.pointer_down(10, 308)
    page.pointer_up(10, 308)
    page.text("abc")
    frame = page.frame_pixels(240, 160)
    assert frame["scroll_y"] == 300
    assert 0 <= frame["caret"][1] < 30


@pytest.mark.parametrize("attachment", ["fixed", "scroll"])
def test_a_fixed_background(attachment):
    style = (
        "<style>body{margin:0}p{margin:0;height:100px}div{height:100px;"
        "background:linear-gradient(rgb(200,0,0) 50px,rgb(0,0,200) 50px) "
        f"0 0/100% 100px no-repeat {attachment}}}</style>"
    )
    page = session("<p></p><div></div><p></p><p></p>", style)
    colors = column(page, 9, 60)  # the box is at 40 to 140
    if attachment == "fixed":
        assert colors[39:52] == [WHITE] + [RED] * 10 + [BLUE] * 2
        assert colors[99] == BLUE
        assert colors[100] == WHITE
    else:
        assert colors[40] == colors[89] == RED
        assert colors[90] == BLUE


def test_under_a_transform_it_is_the_box_that_holds():
    style = (
        "<style>body{margin:0}div{transform:translate(0,0);height:300px}"
        "b{position:fixed;top:0;width:50px;height:20px;background:rgb(200,0,0)}"
        "p{margin:0;height:900px}</style>"
    )
    page = session("<div><b></b></div><p></p>", style)
    assert RED not in column(page, 9, 40)


def test_the_display_list_marks_what_stays():
    html = f"<!doctype html>{STYLE}{BODY}"
    page = renderer.Page(dom.parse(html), viewport_width=240, viewport_height=160)
    commands = page.display_list(240)
    pushes = [c for c in commands if isinstance(c, renderer.PushScrolling)]
    pops = [c for c in commands if isinstance(c, renderer.PopScrolling)]
    assert len(pushes) == len(pops) == 3
    assert "PushScrolling" in commands.dump()
    plain = renderer.Page(dom.parse("<p>text"))
    assert not any(
        isinstance(c, renderer.PushScrolling) for c in plain.display_list(240)
    )


def test_text_mode_draws_them_where_they_stay():
    page = session(
        "<header>HEAD</header>" + "<p>line</p>" * 40,
        "<style>header{position:fixed;top:0;left:0;background:#000;color:#fff}"
        "p{margin:0}</style>",
    )
    for row in (0, 7, 20):
        frame = page.frame_cells(30, 8, row)
        lines = ["".join(cell[0] for cell in cells) for cells in frame["rows"]]
        assert lines[0].startswith("HEAD"), row
        assert lines[1].strip() == "line"
    whole = page.frame_cells(30)
    assert "".join(c[0] for c in whole["rows"][0]).startswith("HEAD")
