"""The navigation bar, the tab strip and the menu, drawn on frames."""

# ruff: noqa: RUF001 - the angle quotes are the buttons

import unicodedata

import pytest

from fastenough.renderer.cellwidth import text_cell_width
from fastenough.ui.term.capabilities import utf8_locale
from fastenough.ui.term.input import KeyEvent, MouseEvent
from fastenough.ui.term.navbar import ASCII_GLYPHS, DISABLED, GLYPHS, nav_bar
from fastenough.ui.term.output import Frame, sgr
from fastenough.ui.term.tabs import tab_strip
from fastenough.ui.term.widgets import BAR, LineEditor, Menu


def bar(columns, **options):
    frame = Frame(3, columns)
    state = {"back": True, "forward": True, "reload": True, "loading": False}
    return frame, nav_bar(frame, **{**state, **options})


def test_the_glyphs_are_one_cell_everywhere():
    for glyph in [*GLYPHS.values(), "«", "»"]:
        assert unicodedata.east_asian_width(glyph) == "N", glyph
        assert text_cell_width(glyph) == 1
    assert "".join(ASCII_GLYPHS.values()).isascii()


@pytest.mark.parametrize(
    ("columns", "text", "start"),
    [
        (20, "‹↻" + " " * 17 + "⋮", 3),
        (40, " ‹ › ↻                                ⋮", 8),
        (80, " ‹ › ↻" + " " * 72 + "⋮", 8),
        (200, " ‹ › ↻" + " " * 192 + "⋮", 8),
    ],
)
def test_the_bar_at_several_widths(columns, text, start):
    frame, drawn = bar(columns)
    shown = frame.text(0)
    assert shown.rstrip() == text.rstrip()
    assert drawn.start == start
    assert drawn.width >= 10
    assert drawn.start + drawn.width < shown.index("⋮")
    assert drawn.at(shown.index("‹")) == "back"
    assert drawn.at(shown.index("↻")) == "reload"
    assert drawn.at(shown.index("⋮")) == "menu"
    assert drawn.at(columns - 1) == "menu"
    assert drawn.at(drawn.start) == "address"
    if columns >= 24:
        assert drawn.at(shown.index("›")) == "forward"
    else:
        assert "›" not in shown


def test_narrow_bars_lose_the_padding_first():
    assert bar(39)[0].text(0).startswith("‹›↻ ")
    assert bar(23)[0].text(0).startswith("‹↻ ")


@pytest.mark.parametrize("columns", [20, 40, 80, 200])
def test_the_unsandboxed_marker_stays(columns):
    frame, drawn = bar(columns, unsafe=True)
    marker = "unsandboxed" if columns >= 40 else " ! "
    assert marker in frame.text(0)
    assert drawn.width >= 10


def test_stop_disabled_and_hovered_buttons():
    frame, _ = bar(80, loading=True, back=False, hover="forward")
    cells = frame.cells[0]
    assert cells[5][0] == "✕"
    assert cells[1][1] == DISABLED
    assert cells[3][1] != BAR
    assert not cells[3][1].reverse
    # Without colours they still differ: faint, and not reversed.
    assert sgr(DISABLED, "none") == "\x1b[0;2;7m"
    assert sgr(cells[3][1], "none") == "\x1b[0;1m"
    # A button that cannot act does not light up.
    assert bar(80, back=False, hover="back")[0].cells[0][1][1] == DISABLED


def test_ascii_bar():
    frame, _ = bar(80, unicode=False)
    assert frame.text(0).isascii()
    assert frame.text(0).startswith(" < > R ")
    assert frame.text(0).rstrip().endswith("=")


@pytest.mark.parametrize(
    ("env", "able"),
    [
        ({"LANG": "en_US.UTF-8"}, True),
        ({"LANG": "en_US.utf8"}, True),
        ({"LANG": "sr_RS.UTF-8@latin"}, True),
        ({"LANG": "C"}, False),
        ({"LC_ALL": "C", "LANG": "en_US.UTF-8"}, False),
        ({"LC_CTYPE": "C.UTF-8", "LANG": "C"}, False),  # CPython's coercion
        ({"LC_CTYPE": "en_US.UTF-8", "LANG": "C"}, True),
        ({}, False),
    ],
)
def test_the_locale(env, able):
    assert utf8_locale(env, "linux") is able
    assert utf8_locale(env, "win32")


def strip(columns, count, active, first=0, **options):
    frame = Frame(2, columns)
    tabs = [(f"Title of page number {n}", n == 2) for n in range(count)]
    first, zones = tab_strip(frame, 1, tabs, active, first, **options)
    return frame.text(1), first, zones


@pytest.mark.parametrize("columns", [20, 40, 80, 200])
@pytest.mark.parametrize("count", [2, 3, 9, 32])
def test_the_strip_keeps_the_active_tab(columns, count):
    for active in (0, count // 2, count - 1):
        text, _, zones = strip(columns, count, active)
        assert any(z.action == "tab" and z.index == active for z in zones), text
        assert any(z.action == "close" and z.index == active for z in zones)
        assert any(z.action == "new" for z in zones)
        assert all(0 <= z.start < z.end <= columns for z in zones), zones


def test_the_strip():
    text, _, zones = strip(80, 3, 0)
    assert text.startswith(" 1 Title of page")
    assert "3 ↻ Title" in text
    assert "…" in text
    assert "«" not in text
    assert "»" not in text
    assert [z.index for z in zones if z.action == "close"] == [0, 1, 2]
    text, first, _ = strip(40, 9, 8)
    assert first > 0
    assert text.startswith("«")
    _, again, _ = strip(40, 9, first, first)
    assert again == first  # it moves only when it must
    text, again, _ = strip(40, 9, 1, first)
    assert again == 1
    assert "»" in text
    text, _, _ = strip(40, 9, 8, unicode=False)
    assert text.replace("…", "").isascii()


def key(name):
    return KeyEvent(name)


def click(row, column, action="press", button="left"):
    return MouseEvent(button, action, column, row)


ITEMS = [
    ("One", "Ctrl+1", "one", True),
    ("Two", "2", "two", False),
    ("Three", "3", "three", True),
]


def test_the_menu_skips_what_cannot_run():
    menu = Menu(ITEMS)
    frame = Frame(24, 80)
    menu.draw(frame)
    assert "One" in frame.text(2)
    assert frame.text(2).rstrip().endswith("Ctrl+1 │")
    assert frame.cells[3][menu.box[1] + 2][1].dim
    assert menu.handle(key("down")) == "move"
    assert menu.action == "three"
    assert menu.handle(key("up")) == "move"
    assert menu.action == "one"
    assert menu.handle(key("end")) == "move"
    assert menu.handle(key("enter")) == "select"
    assert menu.action == "three"
    assert menu.handle(key("escape")) == "cancel"
    row, column, *_ = menu.box
    assert menu.handle(click(row + 2, column + 3)) == "move"  # the disabled one
    assert menu.action == "three"
    assert menu.handle(click(row + 1, column + 3)) == "select"
    assert menu.action == "one"
    assert menu.handle(click(20, 0)) == "cancel"


def test_a_menu_in_a_small_terminal_scrolls():
    menu = Menu([(f"item {n}", "", str(n), True) for n in range(10)])
    frame = Frame(6, 20)
    menu.handle(key("end"))
    menu.draw(frame)
    assert "item 9" in "".join(map(frame.text, range(6)))


def test_placing_the_caret():
    editor = LineEditor("abcdefgh")
    editor.place(2)
    assert editor.cursor == 2
    editor.place(3, from_end=True)
    assert editor.cursor == 5
    editor.place(99, from_end=True)
    assert editor.cursor == 0
