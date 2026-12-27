"""The terminal widgets, drawn into frames."""

import pytest

from fastenough.renderer.backends.text import Cell
from fastenough.ui.term.input import KeyEvent, Modifiers, MouseEvent, PasteEvent
from fastenough.ui.term.output import PLAIN, Frame, Style
from fastenough.ui.term.widgets import (
    HelpScreen,
    LineEditor,
    Menu,
    PopupList,
    ScrollView,
    StatusLine,
    elide_end,
    elide_middle,
    grid_cells,
    text_cells,
)

CTRL, ALT, SHIFT = Modifiers.CTRL, Modifiers.ALT, Modifiers.SHIFT


def press(widget, name, modifiers=Modifiers.NONE):
    text = name if len(name) == 1 and not modifiers else ""
    return widget.handle(KeyEvent(name, text, modifiers))


def lines(frame):
    return [frame.text(row) for row in range(frame.rows)]


def test_elide():
    assert elide_end("abcdef", 6) == "abcdef"
    assert elide_end("abcdef", 4) == "abc…"
    assert elide_end("abc", 0) == ""
    assert elide_middle("https://example.org/a/file", 11) == "https…/file"
    assert elide_middle("short", 9) == "short"
    assert elide_middle("\u4e2d" * 9, 6) == "\u4e2d…\u4e2d"
    assert elide_middle("abc", 1) == "…"
    assert elide_middle("abc", 0) == ""
    assert len(elide_end("x" * 100_000, 10)) == 10


def test_line_editor_movement_and_words():
    editor = LineEditor("https://example.org/path")
    assert editor.cursor == 24
    press(editor, "a", CTRL)
    assert editor.cursor == 0
    press(editor, "right", CTRL)
    assert editor.cursor == 5
    press(editor, "f", ALT)
    assert editor.cursor == 15
    press(editor, "b", ALT)
    assert editor.cursor == 8
    press(editor, "left", CTRL)
    assert editor.cursor == 0
    press(editor, "e", CTRL)
    press(editor, "home")
    press(editor, "right")
    press(editor, "left")
    assert editor.cursor == 0
    press(editor, "end")
    assert press(editor, "w", CTRL) == "edit"
    assert editor.text == "https://example.org/"
    press(editor, "B", ALT | SHIFT)
    press(editor, "k", CTRL)
    assert editor.text == "https://example."
    press(editor, "u", CTRL)
    assert editor.text == ""
    assert press(editor, "tab") is None
    assert press(editor, "f5") is None


def test_line_editor_deletes_by_grapheme():
    family = "\U0001f468\u200d\U0001f467"
    editor = LineEditor(f"ae\u0301{family}")
    press(editor, "backspace")
    assert editor.text == "ae\u0301"
    press(editor, "home")
    press(editor, "right")
    press(editor, "delete")
    assert editor.text == "a"
    editor.handle(PasteEvent("e"))
    editor.handle(KeyEvent("\u0301", "\u0301"))  # joins what it follows
    assert editor.cursor == 2
    press(editor, "backspace")
    assert editor.text == "a"


def test_line_editor_paste_and_typing():
    editor = LineEditor()
    for char in "ab":
        press(editor, char)
    editor.handle(KeyEvent("space", " "))
    editor.handle(PasteEvent("one\ntwo\x1b\tthree\x07"))
    assert editor.text == "ab onetwo three"
    editor.handle(PasteEvent("x" * 100_000))
    assert len(editor.text) == LineEditor.MAX_LENGTH


def test_line_editor_history_and_results():
    history: list[str] = []
    editor = LineEditor("one", history)
    assert press(editor, "enter") == "submit"
    assert press(editor, "enter") == "submit"
    editor.set_text("two")
    press(editor, "enter")
    assert history == ["one", "two"]
    editor.set_text("draft")
    press(editor, "up")
    assert editor.text == "two"
    press(editor, "up")
    press(editor, "up")
    assert editor.text == "one"
    press(editor, "down")
    press(editor, "down")
    assert editor.text == "draft"
    press(editor, "down")
    assert editor.text == "draft"
    assert press(editor, "escape") == "cancel"
    assert press(editor, "g", CTRL) == "cancel"


def test_line_editor_scrolls_with_wide_characters():
    editor = LineEditor("\u4e2d" * 6 + "ab")
    frame = Frame(1, 12)
    assert editor.draw(frame, 0, 2, 8) == (0, 8)
    assert frame.text(0).strip() == "\u4e2d\u4e2dab"
    press(editor, "home")
    assert editor.draw(frame, 0, 2, 8) == (0, 2)
    assert frame.text(0).strip() == "\u4e2d" * 4
    editor.click(3)
    assert editor.cursor == 1
    editor.click(99)
    assert editor.cursor == 8


def test_status_line():
    status = StatusLine()
    status.progress = "Loading 3"
    status.url = "https://example.org/a/very/long/path/file.html"
    status.message = "Saved"
    frame = Frame(1, 40)
    status.draw(frame, 0, 0, 40)
    text = frame.text(0)
    assert text.startswith("Loading 3 https://")
    assert "…" in text
    assert text.endswith("file.html Saved")
    status.url = "http://a/\x1b]52"
    status.draw(frame, 0, 0, 40)
    assert "http://a/%1B]52" in frame.text(0)
    narrow = Frame(1, 5)
    status.draw(narrow, 0, 0, 5)
    assert len(narrow.cells[0]) == 5


def numbered(count, width=3):
    return [text_cells(f"{i:0{width}}") for i in range(count)]


def test_scroll_view_keys_and_bar():
    view = ScrollView(numbered(40))
    frame = Frame(10, 8)
    view.draw(frame, 0, 0, 10, 8)
    assert lines(frame)[0] == "000    █"
    assert lines(frame)[9] == "009    │"
    for name, top in (
        ("down", 1),
        ("j", 2),
        ("up", 1),
        ("k", 0),
        ("k", 0),
        ("pagedown", 9),
        ("space", 18),
        ("pageup", 9),
        ("end", 30),
        ("down", 30),
        ("home", 0),
    ):
        assert press(view, name) == "scroll"
        assert view.top == top, name
    press(view, "d", CTRL)
    assert view.top == 5
    press(view, "u", CTRL)
    press(view, "space", SHIFT)
    assert view.top == 0
    assert press(view, "x") is None
    assert press(view, "j", CTRL) is None
    press(view, "end")
    view.draw(frame, 0, 0, 10, 8)
    assert lines(frame)[9] == "039    █"
    view.set_rows(numbered(3))
    assert view.top == 0
    view.draw(frame, 0, 0, 10, 8)
    assert lines(frame)[0] == "000    │"


def test_scroll_view_mouse():
    view = ScrollView(numbered(100))
    view.draw(Frame(12, 20), 1, 0, 10, 20)

    def mouse(button, action, column, row):
        return view.handle(MouseEvent(button, action, column, row))

    assert mouse("wheeldown", "wheel", 3, 3) == "scroll"
    assert view.top == 3
    mouse("wheelup", "wheel", 3, 3)
    assert view.top == 0
    assert mouse("wheeldown", "wheel", 3, 0) is None  # outside
    assert mouse("left", "press", 3, 3) is None
    assert mouse("left", "press", 19, 10) == "scroll"
    assert view.top == 90
    mouse("left", "move", 2, 1)  # dragging goes on outside the bar
    assert view.top == 0
    mouse("left", "release", 2, 1)
    assert mouse("left", "move", 19, 5) is None


def test_scroll_view_sideways_cuts_wide_characters():
    view = ScrollView([text_cells("\u4e2d\u6587abcdefgh")])
    frame = Frame(1, 6)
    view.draw(frame, 0, 0, 1, 6)
    assert frame.text(0) == "\u4e2d\u6587a│"
    view.scroll_to(0, 1)
    view.draw(frame, 0, 0, 1, 6)
    assert frame.text(0) == " \u6587ab│"
    press(view, "right")
    assert view.left == 7
    frame = Frame(1, 4)
    ScrollView([text_cells("ab\u4e2d")]).draw(frame, 0, 0, 1, 4)
    assert frame.text(0) == "ab │"


def test_grid_cells_from_the_renderer():
    row = [Cell("a", fg=(1, 2, 3), bold=True), Cell("\x1b"), Cell(""), Cell("z")]
    cells = grid_cells(row, page_colors=False)
    assert cells[0] == ("a", Style(fg=(1, 2, 3), bold=True))
    frame = Frame(1, 4)
    frame.blit(0, 0, cells, 4)
    assert frame.text(0) == "a\ufffd z"
    assert cells[3] == ("z", PLAIN)


def test_grid_cells_draw_unset_colours_as_a_browser_does():
    # Text mode leaves white backgrounds and black text unset; on a dark
    # terminal they must not become the terminal's colours.
    row = [Cell("a"), Cell("b", fg=(200, 0, 0)), Cell("c", bg=(0, 0, 80))]
    cells = grid_cells(row)
    assert cells[0] == ("a", Style(fg=(0, 0, 0), bg=(255, 255, 255)))
    assert cells[1] == ("b", Style(fg=(200, 0, 0), bg=(255, 255, 255)))
    assert cells[2] == ("c", Style(fg=(0, 0, 0), bg=(0, 0, 80)))


def test_popup_list():
    popup = PopupList([f"item {i}" for i in range(20)], selected=2, anchor=(1, 3))
    frame = Frame(10, 30)
    popup.draw(frame)
    assert lines(frame)[2].startswith("   ┌")
    assert "item 0" in lines(frame)[3]
    assert lines(frame)[9].strip().endswith("↓┘")
    for name, selected in (
        ("down", 3),
        ("j", 4),
        ("up", 3),
        ("pagedown", 8),
        ("end", 19),
        ("home", 0),
        ("pageup", 0),
    ):
        assert press(popup, name) == "move"
        assert popup.selected == selected, name
    press(popup, "end")
    popup.draw(frame)
    assert "item 19" in lines(frame)[8]
    assert "↑" in lines(frame)[2]
    assert press(popup, "enter") == "select"
    assert press(popup, "escape") == "cancel"
    assert press(popup, "x") is None
    click = popup.handle(MouseEvent("left", "press", 5, 3))
    assert click == "select"
    assert popup.selected == 14
    assert popup.handle(MouseEvent("left", "press", 25, 9)) == "cancel"
    assert popup.handle(MouseEvent("wheelup", "wheel", 5, 3)) == "move"
    assert popup.selected == 13


@pytest.mark.parametrize("size", [(0, 0), (1, 1), (2, 3), (3, 8)])
def test_widgets_fit_tiny_frames(size):
    frame = Frame(*size)
    PopupList(["a", "b"], anchor=(9, 9)).draw(frame)
    PopupList([]).draw(frame)
    HelpScreen(["a"]).draw(frame)
    ScrollView(numbered(5)).draw(frame, 0, 0, *size)
    LineEditor("abc").draw(frame, 0, 0, size[1])
    StatusLine().draw(frame, 0, 0, size[1])
    assert all(len(row) == frame.columns for row in frame.cells)


def test_popup_opens_above_near_the_bottom():
    frame = Frame(10, 20)
    PopupList(["a", "b"], anchor=(9, 0)).draw(frame)
    assert lines(frame)[5].startswith("┌")


def test_help_screen():
    help_screen = HelpScreen([f"line {i}" for i in range(30)])
    frame = Frame(6, 30)
    help_screen.draw(frame)
    assert "Help" in lines(frame)[0]
    assert lines(frame)[1].startswith("line 0")
    assert press(help_screen, "down") == "scroll"
    help_screen.draw(frame)
    assert lines(frame)[1].startswith("line 1")
    for name in ("q", "?", "escape"):
        assert press(help_screen, name) == "close"


@pytest.mark.parametrize(
    ("at", "corner"),
    [
        ((3, 4), (3, 4)),
        ((3, 38), (3, 30)),  # moved left to stay on the screen
        ((9, 4), (5, 4)),  # above the row asked on
        ((0, 0), (0, 0)),
    ],
)
def test_a_context_menu_stays_on_the_screen(at, corner):
    menu = Menu([("Back", "", "back", True), ("Reload", "", "reload", True)], at=at)
    menu.draw(Frame(10, 40))
    assert menu.box[:2] == corner
