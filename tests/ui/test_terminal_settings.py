"""The terminal browser's settings, changed while it runs.

The browser is run in this process on a pseudo-terminal, with pages that note
what they are asked for.
"""

from __future__ import annotations

# The angle quotes are the menu's arrows.
# ruff: noqa: RUF001
import os
import unicodedata

import pytest

pytest.importorskip("termios")

from fastenough.driver import InProcessPages
from fastenough.renderer.images import encode_png
from fastenough.ui.loop import EventLoop
from fastenough.ui.term.browser import TerminalBrowser
from fastenough.ui.term.capabilities import Capabilities
from fastenough.ui.term.input import KeyEvent, MouseEvent, ResizeEvent
from fastenough.ui.term.output import Screen
from fastenough.ui.term.widgets import MENU_ASCII_GLYPHS, MENU_GLYPHS


class Page:
    """A page that notes what frames it is asked for."""

    def __init__(self, page, calls):
        self._page, self._calls = page, calls

    def __getattr__(self, name):
        return getattr(self._page, name)

    def frame_cells(self, *args, **kwargs):
        self._calls.append((kwargs["images"], kwargs["graphics"]))
        return self._page.frame_cells(*args, **kwargs)

    def frame_pixels(self, *args, **kwargs):
        self._calls.append(("pixels", True))
        return self._page.frame_pixels(*args, **kwargs)


class Pages:
    def __init__(self):
        self.color_scheme, self.fonts = "light", "system"
        self.calls, self.made = [], []

    def __call__(self, *args):
        self.made.append((self.fonts, self.color_scheme))
        page = InProcessPages(color_scheme=self.color_scheme)(*args)
        return Page(page, self.calls)


class Shell:
    def __init__(self, pty, path, *, abilities, **options):
        self.pty, self.pages = pty, Pages()
        self.loop = EventLoop()
        self.loop.add_reader(pty.master, self._drain)
        self.screen = Screen(
            pty.slave,
            pty.slave,
            depth=abilities.depth,
            graphics=abilities.protocol,
        )
        self.screen.enter()
        self.browser = TerminalBrowser(
            self.screen,
            self.loop,
            abilities,
            lambda progress: (self.pages, None),
            **options,
        )
        self.open(path)

    def _drain(self):
        self.pty.data += os.read(self.pty.master, 65536)

    def open(self, path):
        self.browser.open(str(path))
        tab = self.browser.tab
        self.run(lambda: tab.data is not None and not tab.navigator.loading)
        # A picture that came after the first frame made a second one.
        del self.pages.calls[:-1]

    def run(self, until):
        def check():
            if until():
                self.loop.stop()
            else:
                self.loop.call_later(0.02, check)

        limit = self.loop.call_later(20, self.loop.stop)
        self.loop.call_soon(check)
        self.loop.run()
        limit.cancel()
        assert until()

    def draw(self):
        """The bytes a redraw writes."""
        mark = len(self.pty.data)
        self.browser.draw()
        self.pty.read(0)
        return self.pty.data[mark:]

    def set(self, name, value):
        self.pages.calls.clear()
        self.browser.set_setting(name, value)
        return self.draw()

    def close(self):
        self.browser.close()
        self.screen.leave()
        self.loop.close()


@pytest.fixture
def picture(tmp_path):
    red = bytes((255, 0, 0, 255)) * (32 * 32)
    (tmp_path / "red.png").write_bytes(encode_png(32, 32, red))
    path = tmp_path / "a.html"
    path.write_text("<p style='color: #c00'>Picture<p><img src=red.png alt=Red>")
    return path


@pytest.fixture
def shell(pty_factory, picture):
    made = []

    def start(
        *, protocol="kitty", images=None, depth="truecolor", unicode=True, **options
    ):
        abilities = Capabilities(
            unicode=unicode,
            depth=depth,
            images=images or protocol or "halfblocks",
            protocol=protocol,
        )
        pty = pty_factory(24, 80)
        made.append(Shell(pty, picture, abilities=abilities, **options))
        return made[-1]

    yield start
    for one in made:
        one.close()


def test_a_cell_method_turns_graphics_off_and_real_turns_it_on(shell):
    one = shell(images="sextants")
    assert one.pages.calls == [("sextants", False)]
    assert b"\x1b_Ga=" not in one.draw()
    written = one.set("images", "real")
    assert one.pages.calls == [("halfblocks", True)]
    assert b"a=p," in written
    written = one.set("images", "braille")
    assert one.pages.calls == [("braille", False)]
    assert b"a=d," in written  # the picture is taken away
    assert one.browser.tab.pictures == []


@pytest.mark.parametrize("method", ["halfblocks", "quadrants", "ascii", "alt", "none"])
def test_every_method_is_asked_for(shell, method):
    one = shell(protocol=None, images="sextants")
    one.set("images", method)
    assert one.pages.calls == [(method, False)]
    assert one.browser.tab.data is not None


def test_real_images_need_a_protocol(shell):
    one = shell(protocol=None)
    one.set("images", "real")
    assert one.browser.images == "halfblocks"
    assert "shows no images" in one.browser.tab.message
    one.set("display", "pixels")
    assert not one.browser.pixels


def test_display_and_the_tabs_shown_later(shell, picture):
    one = shell()
    one.browser.new_tab()
    one.browser.editing = None
    one.open(picture)
    one.set("images", "sextants")
    assert one.pages.calls == [("sextants", False)]
    one.pages.calls.clear()
    one.browser._select_tab(0)
    one.draw()
    assert one.pages.calls == [("sextants", False)]
    one.set("display", "pixels")
    assert one.pages.calls == [("pixels", True)]
    # In pixel mode the image method changes nothing that is drawn.
    one.set("images", "braille")
    assert one.pages.calls == []
    one.set("display", "text")
    assert one.pages.calls == [("braille", False)]


def test_colors_redraw_without_the_engine(shell):
    one = shell(protocol=None)
    white = b"48;2;255;255;255"
    assert white in one.pty.data or white in one.draw()
    written = one.set("colors", "terminal")
    assert one.pages.calls == []
    assert written
    assert white not in written
    written = one.set("colors", "page")
    assert one.pages.calls == []
    assert white in written


def test_color_depth(shell):
    one = shell(protocol=None)
    one.draw()
    written = one.set("depth", "256")
    assert b"38;5;" in written
    assert b"38;2;" not in written
    written = one.set("depth", "none")
    assert b"38;5;" not in written
    written = one.set("depth", "truecolor")
    assert b"38;2;" in written
    assert one.pages.calls == []


def test_depth_changes_the_cells_under_real_pictures(shell):
    one = shell()
    one.set("depth", "none")
    assert one.pages.calls == [("ascii", True)]


def test_color_scheme_choices(shell, picture):
    one = shell(protocol=None)
    one.set("scheme", "dark")
    assert one.browser.color_scheme == one.pages.color_scheme == "dark"
    one.set("scheme", "terminal")  # the background is unknown: light
    assert one.browser.scheme_choice == "terminal"
    assert one.pages.color_scheme == "light"


def test_fonts_apply_to_pages_loaded_afterwards(shell, picture):
    one = shell(protocol=None)
    one.set("fonts", "bitmap")
    assert one.pages.calls == []
    assert one.browser.tab.fonts == "system"
    one.browser._navigate(one.browser.tab, one.browser.navigator.reload)
    one.run(lambda: one.browser.tab.fonts == "bitmap")
    assert one.pages.made[-1][0] == "bitmap"


def test_animations_setting(shell):
    one = shell(protocol=None)
    one.set("animations", "pause")
    assert one.browser.paused
    one.set("animations", "pause")
    assert one.browser.paused
    one.set("animations", "play")
    assert not one.browser.paused


def test_the_page_factory_makes_one_per_font_choice():
    from fastenough.ui._factory import PageFactory

    made, closed = [], []

    class Factory:
        def __init__(self, system, color_scheme):
            self.system, self.color_scheme = system, color_scheme
            made.append(self)

        def __call__(self, url):
            return self.system, self.color_scheme

        def close(self):
            closed.append(self)

    factory = PageFactory(Factory, "system", "light", Factory(True, "light"))
    assert factory("u") == (True, "light")
    factory.fonts, factory.color_scheme = "bitmap", "dark"
    assert factory("u") == (False, "dark")
    factory.fonts = "system"
    assert factory("u") == (True, "dark")
    factory.close()
    assert len(made) == 2
    assert len(closed) == 2


# The menu

IMAGES = (
    "real",
    "halfblocks",
    "quadrants",
    "sextants",
    "braille",
    "ascii",
    "alt",
    "none",
)
CHOICES = {
    "Images": IMAGES,
    "Display": ("text", "pixels"),
    "Fonts": ("system", "bitmap"),
    "Color scheme": ("light", "dark", "terminal"),
    "Colors": ("page", "terminal"),
    "Color depth": ("truecolor", "256", "16", "none"),
    "Animations": ("play", "pause"),
}


def key(one, *names):
    for name in names:
        one.browser.handle(KeyEvent(name))
        one.draw()


def screen(one):
    """The cells of the last frame drawn."""
    one.draw()
    return ["".join(c for c, _ in row) for row in one.browser._frame.cells]


def row_of(one, text):
    return next(n for n, line in enumerate(screen(one)) if text in line)


def click(one, text):
    lines = screen(one)
    row = row_of(one, text)
    column = lines[row].index(text)
    for action in ("press", "release"):
        one.browser.handle(MouseEvent("left", action, column, row))
        one.draw()


def open_setting(one, label):
    """The menu's submenu of a setting, by keys."""
    key(one, "m")
    while one.browser.menu.items[one.browser.menu.selected].label != label:
        key(one, "down")
    key(one, "right")
    assert one.browser.menu.title == label


@pytest.mark.slow
@pytest.mark.parametrize(
    ("label", "value"), [(label, v) for label, vs in CHOICES.items() for v in vs]
)
@pytest.mark.parametrize("how", ["keys", "click"])
def test_every_choice_of_the_menu(shell, label, value, how):
    one = shell()
    chosen = []
    one.browser.set_setting = lambda *args: chosen.append(args)
    if how == "keys":
        open_setting(one, label)
    else:
        click(one, "⋮")
        click(one, label)
    menu = one.browser.menu
    index = next(i for i, x in enumerate(menu.items) if x.action.endswith(f":{value}"))
    if how == "keys":
        key(one, "home")
        while menu.selected != index:
            key(one, "down")
        key(one, "enter")
    else:
        click(one, menu.items[index].label)
    assert one.browser.menu is None
    name = menu.items[index].action.split(":")[1]
    assert chosen == [(name, value)]


def test_the_menu_shows_values_marks_and_goes_back(shell):
    one = shell(images="sextants")
    key(one, "m")
    text = "\n".join(screen(one))
    for wanted in ("New tab", "Quit", "Images", "sextants ›", "truecolor ›"):
        assert wanted in text
    assert row_of(one, "Quit") < row_of(one, "Images")
    open_setting_rows = row_of(one, "Animations")
    assert open_setting_rows < 23
    click(one, "Images")
    assert "✓ Sextants" in "\n".join(screen(one))
    assert "Real images (kitty)" in "\n".join(screen(one))
    assert one.browser.menu.items[one.browser.menu.selected].label == "Sextants"
    key(one, "left")
    assert one.browser.menu.title == ""
    key(one, "right", "escape")
    assert one.browser.menu.title == ""
    key(one, "enter")
    click(one, "‹ Images")
    assert one.browser.menu.title == ""
    assert one.browser.menu.items[one.browser.menu.selected].label == "Images"
    key(one, "escape")
    assert one.browser.menu is None
    key(one, "m", "end", "right", "q")
    assert one.browser.menu is None


def test_what_cannot_work_here_is_dim_and_skipped(shell):
    one = shell(protocol=None)
    open_setting(one, "Images")
    assert "needs image support" in "\n".join(screen(one))
    assert one.browser.menu.items[one.browser.menu.selected].label == "Half blocks"
    key(one, "up", "home")
    assert one.browser.menu.items[one.browser.menu.selected].label == "Half blocks"
    click(one, "Real images")
    assert one.browser.images == "halfblocks"
    assert one.browser.menu is not None
    key(one, "escape")
    click(one, "Display")
    click(one, "Pixels")
    assert not one.browser.pixels


@pytest.mark.slow
def test_reload_to_apply_the_fonts(shell):
    one = shell()
    open_setting(one, "Fonts")
    reload = one.browser.menu.items[-1]
    assert (reload.label, reload.enabled) == ("Reload to apply", False)
    click(one, "Bitmap font")
    open_setting(one, "Fonts")
    click(one, "Reload to apply")
    one.run(lambda: one.browser.tab.fonts == "bitmap")
    assert one.pages.made[-1][0] == "bitmap"


@pytest.mark.slow
@pytest.mark.parametrize(("rows", "columns"), [(24, 80), (15, 40), (6, 20)])
@pytest.mark.parametrize("unicode", [True, False])
def test_the_menu_fits_the_screen(shell, rows, columns, unicode):
    one = shell(unicode=unicode)
    one.browser.handle(ResizeEvent(rows, columns))
    key(one, "m")
    labels = [x.label for x in one.browser.menu.items if x.label]
    for label in CHOICES:
        assert label in labels
        while one.browser.menu.items[one.browser.menu.selected].label != label:
            key(one, "down")
        for _ in range(2):
            top, left, height, width = one.browser.menu.box
            assert top >= 0 and left >= 0  # noqa: PT018
            assert top + height <= rows and left + width <= columns  # noqa: PT018
            lines = screen(one)
            assert len(lines) == rows
            assert all(len(line) <= columns for line in lines)
            if columns >= 40:
                assert label in "\n".join(lines)
            if not unicode:
                box = "\n".join(line[left:] for line in lines[top : top + height])
                assert box.isascii(), box
            key(one, "right")
        key(one, "left")
    key(one, "end")
    assert one.browser.menu.items[one.browser.menu.selected].label == "Animations"


def test_the_menu_adds_no_glyph_of_ambiguous_width(shell):
    one = shell()
    drawn = set()
    for label in (None, *CHOICES):
        if label is None:
            key(one, "m")
        else:
            open_setting(one, label)
        top, left, height, width = one.browser.menu.box
        for line in screen(one)[top : top + height]:
            drawn.update(line[left : left + width])
        key(one, "q")
    # The box and the scroll marks are the pop-up list's, not new.
    new = drawn - set("┌┐└┘─│↑↓")
    assert set(MENU_GLYPHS.values()) <= new
    assert all(unicodedata.east_asian_width(g) in ("N", "Na") for g in new)


def test_the_glyphs_of_the_menu_are_one_cell_everywhere():
    assert all(unicodedata.east_asian_width(g) == "N" for g in MENU_GLYPHS.values())
    assert all(g.isascii() for g in MENU_ASCII_GLYPHS.values())
