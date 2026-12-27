"""The window browser against the fake compositor, with real engine processes."""

from __future__ import annotations

import contextlib
import json
import mmap
import os
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from fastenough.renderer import encode_png
from fastenough.ui.dump import _refuse
from fastenough.ui.loop import EventLoop
from fastenough.ui.shells.wayland import _factories
from fastenough.ui.wayland import BTN_LEFT, Connection, Display, ResizeEdge, _clipboard
from fastenough.ui.wayland import browser as wayland_browser
from fastenough.ui.wayland._protocol import INTERFACES
from fastenough.ui.wayland._scrolling import view_of
from fastenough.ui.wayland._seat import BTN_MIDDLE, BTN_RIGHT
from fastenough.ui.wayland._tabs import TABS_HEIGHT
from fastenough.ui.wayland._window import ToplevelState
from fastenough.ui.wayland._workers import PageWorker
from fastenough.ui.wayland.browser import BAR_HEIGHT, MARGIN, WaylandBrowser
from fastenough.utils.progress import ProgressCancelled, ProgressEvent
from tests.ui.wayland.conftest import DEFAULT_GLOBALS, FakeCompositor

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "linux", reason="needs memfd"),
]

_KEYMAP = Path(__file__).parent / "data" / "gnome-keymap.txt"
# evdev key codes of the US layout.
KEYS = {
    "a": 30,
    "b": 48,
    "j": 36,
    "y": 21,
    "c": 46,
    "h": 35,
    "l": 38,
    "m": 50,
    "q": 16,
    "t": 20,
    ".": 52,
    "return": 28,
    "tab": 15,
    "esc": 1,
    "backspace": 14,
    "space": 57,
    "pageup": 104,
    "pagedown": 109,
    "home": 102,
    "end": 107,
    "down": 108,
    "left": 105,
    "f5": 63,
    "f": 33,
    "r": 19,
    "o": 24,
    "right": 106,
    "up": 103,
    "i": 23,
    "n": 49,
    "e": 18,
    "w": 17,
    "1": 2,
    "2": 3,
    "9": 10,
    "x": 45,
    "v": 47,
    "insert": 110,
    "0": 11,
    "equal": 13,
    "3": 4,
    "4": 5,
    "5": 6,
    "6": 7,
    "7": 8,
    "8": 9,
    ";": 39,
    "s": 31,
    "f10": 68,
    "menu": 127,
}
SHIFT, CONTROL, ALT = 1, 4, 8


class Screen(FakeCompositor):
    """A compositor that configures the window, takes its frames and keeps the
    last one."""

    def __init__(self, sock: socket.socket, **options) -> None:
        super().__init__(sock, globals_list=list(DEFAULT_GLOBALS), **options)
        self.seat_capabilities = 3
        self.on_request = Screen._follow
        self.pools: dict[int, mmap.mmap] = {}
        self.buffers: dict[int, tuple[int, int, int, int]] = {}
        self.attached = 0
        self.callback = 0
        self.frame = b""
        self.size = (0, 0)
        self.commits = 0
        self.damage: list[tuple[int, ...]] = []
        self.pointer = self.keyboard = 0
        self.surface = self.toplevel = self.xdg_surface = 0
        self.titles: list[str] = []
        self.shapes: list[int] = []
        self.pings: list[int] = []
        self.moves = 0
        self.resizes: list[int] = []
        self.maximized = 0
        self.minimized = 0
        self.fraction = 0
        self.serial = 100
        self.withheld = False  # no frame callbacks, as for a hidden window
        self.waiting: list[int] = []

    def _follow(self, request) -> None:
        name, args = request.name, request.args
        if request.interface == "wl_shm" and name == "create_pool":
            self.pools[args[0]] = mmap.mmap(request.fds[0], args[2])
        elif request.interface == "wl_shm_pool" and name == "create_buffer":
            oid, offset, width, height = args[:4]
            self.buffers[oid] = (request.oid, offset, width, height)
        elif request.interface == "wl_seat" and name == "get_pointer":
            self.pointer = args[0]
        elif name == "get_keyboard":
            self.keyboard = args[0]
            self._send_keymap()
        elif name == "create_surface" and not self.surface:
            self.surface = args[0]
        elif name == "get_xdg_surface":
            self.xdg_surface = args[0]
        elif name == "get_toplevel":
            self.toplevel = args[0]
        elif name == "set_title":
            self.titles.append(args[0])
        elif name == "get_fractional_scale":
            self.fraction = args[0]
        elif name == "set_shape":
            self.shapes.append(args[1])
        elif name == "pong":
            self.pings.append(args[0])
        elif request.oid == self.toplevel and name == "move":
            self.moves += 1
        elif request.oid == self.toplevel and name == "resize":
            self.resizes.append(args[2])
        elif request.oid == self.toplevel and name == "set_maximized":
            self.maximized += 1
        elif request.oid == self.toplevel and name == "set_minimized":
            self.minimized += 1
        elif request.oid == self.surface and name == "attach":
            self.attached = args[0]
        elif request.oid == self.surface and name == "damage_buffer":
            self.damage.append(args)
        elif request.oid == self.surface and name == "frame":
            self.callback = args[0]
        elif request.oid == self.surface and name == "commit":
            self._commit()

    def _commit(self) -> None:
        if not self.attached:
            if not self.commits:
                self.configure(0, 0)
            return
        self.commits += 1
        pool, offset, width, height = self.buffers[self.attached]
        self.frame = bytes(self.pools[pool][offset : offset + width * height * 4])
        self.size = (width, height)
        self.send_event(self.attached, "release")
        callback, self.callback = self.callback, 0
        if callback:
            self.waiting.append(callback)
        if not self.withheld:
            self.frame_done()
        self.attached = 0

    def frame_done(self) -> None:
        while self.waiting:
            callback = self.waiting.pop(0)
            self.send_event(callback, "done", 0)
            self.objects.pop(callback, None)
            self.send_event(1, "delete_id", callback)

    def configure(self, width: int, height: int, states: tuple[int, ...] = ()) -> None:
        self.serial += 1
        packed = struct.pack(f"={len(states)}I", *states)
        self.send_event(self.toplevel, "configure", width, height, packed)
        self.send_event(self.xdg_surface, "configure", self.serial)

    def _send_keymap(self) -> None:
        data = _KEYMAP.read_bytes() + b"\0"
        fd = os.memfd_create("test-keymap")
        try:
            os.write(fd, data)
            self.send_event(self.keyboard, "keymap", 1, fd, len(data), fds=(fd,))
        finally:
            os.close(fd)

    def pixel(self, x: int, y: int) -> tuple[int, ...]:
        at = (y * self.size[0] + x) * 4
        return tuple(self.frame[at : at + 4])


class Harness:
    """The browser on a :class:`Screen`; ``wait`` runs its loop."""

    def __init__(self, url: str | None, **options) -> None:
        client, server = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.screen = Screen(server)
        self.serving = self.screen.serving()
        self.serving.__enter__()
        self.display = Display(Connection(client))
        self.loop = EventLoop()
        pages, controls = _factories(False, "light", options.get("fonts", "system"))
        self.browser = WaylandBrowser(
            self.display,
            self.loop,
            options.pop("pages", pages),
            controls,
            _refuse,
            width=600,
            height=400,
            **options,
        )
        self.browser.start(url)

    def close(self) -> None:
        self.browser.close()
        self.loop.close()
        # Stop serving first, so no reply meets a closed socket.
        self.serving.__exit__(None, None, None)
        self.display.close()
        self.screen.close()

    def run(self, seconds: float) -> None:
        self.loop.call_later(seconds, self.loop.stop)
        self.loop.run()

    def wait(self, condition, timeout: float = 30.0) -> None:
        end = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < end, "timed out"
            self.run(0.02)

    def settle(self) -> None:
        """Until nothing is being rendered or due to be drawn."""
        browser = self.browser

        def idle() -> bool:
            return not (
                browser._page_busy
                or browser._bar_busy
                or browser._page_dirty
                or browser._bar_dirty
                or browser._draw_queued
                or browser.tab.moves != browser.tab.drawn
                or browser.loading
            )

        for _ in range(3):
            self.wait(idle)
            self.run(0.1)

    # Input

    def move(self, x: float, y: float) -> None:
        screen = self.screen
        screen.serial += 1
        screen.send_event(
            screen.pointer,
            "enter",
            screen.serial,
            screen.surface,
            x + MARGIN,
            y + MARGIN,
        )
        screen.send_event(screen.pointer, "frame")
        self.run(0.05)

    def button(self, pressed: bool, button: int = BTN_LEFT) -> None:
        screen = self.screen
        screen.serial += 1
        screen.send_event(
            screen.pointer, "button", screen.serial, 1, button, int(pressed)
        )
        screen.send_event(screen.pointer, "frame")
        self.run(0.05)

    def click(self, x: float, y: float) -> None:
        self.move(x, y)
        self.button(True)
        self.button(False)

    def wheel(self, notches: int, axis: int = 0) -> None:
        screen = self.screen
        screen.send_event(screen.pointer, "axis_source", 0)
        screen.send_event(screen.pointer, "axis_value120", axis, 120 * notches)
        screen.send_event(screen.pointer, "axis", 1, axis, 15.0 * notches)
        screen.send_event(screen.pointer, "frame")
        self.run(0.05)

    def keys(self, text: str) -> None:
        for character in text:
            self.key(character)

    def key(self, name: str, mods: int = 0) -> None:
        screen = self.screen
        screen.send_event(screen.keyboard, "modifiers", 1, mods, 0, 0, 0)
        screen.send_event(screen.keyboard, "key", 2, 1, KEYS[name], 1)
        screen.send_event(screen.keyboard, "key", 3, 2, KEYS[name], 0)
        screen.send_event(screen.keyboard, "modifiers", 4, 0, 0, 0, 0)
        self.run(0.05)


def scroll(it: Harness) -> float:
    return it.browser.page_frame["scroll_y"]


def focused(it: Harness) -> dict:
    """The page's focused element, asked of the engine."""
    answer: list = []
    worker = it.browser.page_worker

    def ask() -> None:
        reaction = worker.navigator.page.update_elements([])
        it.loop.call_soon_threadsafe(answer.append, reaction["focus"])

    worker.post(ask)
    it.wait(lambda: answer)
    return answer[0]


class Slow:
    """A page factory whose frames take ``delay`` seconds more."""

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.frames: list[tuple[int, int]] = []

    def __call__(self, progress):
        factory, why = _factories(False, "light")[0](progress)

        def make(*args):
            page = factory(*args)
            draw = page.frame_pixels

            def frame_pixels(width, height, *rest, **options):
                if not options.get("extend"):  # not the margins, when idle
                    self.frames.append((width, height))
                time.sleep(self.delay)
                return draw(width, height, *rest, **options)

            return Page(page, frame_pixels)

        return make, why


class Page:
    def __init__(self, page, frame_pixels) -> None:
        self._page = page
        self.frame_pixels = frame_pixels

    def __getattr__(self, name):
        return getattr(self._page, name)


def engines() -> list[int]:
    """The engine processes that are children of this one."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            command = (entry / "cmdline").read_bytes()
            stat = (entry / "stat").read_text().rsplit(") ", 1)[1].split()
        except OSError:
            continue
        if int(stat[1]) == os.getpid() and b"fastenough.sandbox.engine" in command:
            found.append(int(entry.name))
    return found


@pytest.fixture
def site(tmp_path, monkeypatch):
    (tmp_path / "a.html").write_text(
        "<!doctype html><title>Page A</title><body style='margin:0'>"
        "<a href=b.html style='display:block;height:100px;background:#f00'>to b</a>"
    )
    (tmp_path / "b.html").write_text(
        "<!doctype html><title>Page B</title><body style='margin:0;background:#00f'>"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def harness():
    made: list[Harness] = []

    def make(url: str | None, **options) -> Harness:
        made.append(Harness(url, **options))
        return made[-1]

    yield make
    for one in made:
        one.close()


def test_shows_a_page_follows_a_link_and_an_address_and_quits(harness, site):
    before = set(engines())
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    screen = it.screen
    assert screen.size == (600 + 2 * MARGIN, 400 + 2 * MARGIN)
    # The bar, the page below it, and the see-through corner of the margin.
    assert screen.pixel(MARGIN + 300, MARGIN + 3)[:3] == (0xEB, 0xEB, 0xED)
    assert screen.pixel(MARGIN + 300, MARGIN + BAR_HEIGHT + 50) == (255, 0, 0, 255)
    assert screen.pixel(0, 0)[3] == 0
    assert screen.titles[-1] == "Page A - fastenough"
    # The page, the next page ahead of time, and the controls.
    it.wait(lambda: len(set(engines()) - before) == 3)
    # A window with nothing to say is left alone.
    commits = screen.commits
    it.run(0.3)
    assert screen.commits == commits

    it.click(300, BAR_HEIGHT + 50)
    it.wait(lambda: it.browser.title == "Page B")
    it.settle()
    assert screen.pixel(MARGIN + 300, MARGIN + BAR_HEIGHT + 50) == (0, 0, 255, 255)

    # The back button.
    it.click(23, 23)
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()

    # Type a file name into the address and press Enter.
    it.click(300, 23)
    it.settle()
    for _ in range(200):
        it.key("backspace")
        if not _address(it):
            break
    for character in "b.html":
        it.key(character)
    it.key("return")
    it.wait(lambda: it.browser.title == "Page B")

    screen.send_event(screen.toplevel, "close")
    it.wait(lambda: it.browser.closing)
    it.browser.close()
    assert set(engines()) <= before


def _address(it: Harness) -> str:
    """What the address field holds, asked of the controls' page."""
    answer: list[str] = []
    worker = it.browser.controls_worker

    def ask() -> None:
        focus = worker.page.update_elements([])["focus"]
        it.loop.call_soon_threadsafe(answer.append, focus["value"])

    worker.post(ask)
    it.wait(lambda: answer)
    return answer[0]


@pytest.fixture
def form_site(tmp_path, monkeypatch):
    lines = "".join(f"<p>line {n}" for n in range(100))
    (tmp_path / "form.html").write_text(
        "<!doctype html><title>Form</title><body style='margin:0'>"
        "<form action=done.html style='margin:0'>"
        "<input name=q style='display:block;width:200px;height:30px'>"
        "<select name=s style='display:block;width:200px;height:30px'>"
        "<option value=one>one<option value=two>two<option value=three>three"
        "</select></form>"
        "<a href=done.html style='display:block;height:30px'>a link</a>"
        "<p>needle<p>hay<p>needle" + lines
    )
    (tmp_path / "done.html").write_text("<!doctype html><title>Done</title>ok")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_scrolls_with_the_wheel_and_keys(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    it.move(400, 200)
    it.wheel(2)
    it.settle()
    assert scroll(it) == 106
    it.wheel(-1)
    it.settle()
    assert scroll(it) == 53
    it.key("pagedown")
    it.settle()
    assert scroll(it) == pytest.approx(53 + 354 * 0.9, abs=1)
    it.key("home")
    it.settle()
    assert scroll(it) == 0
    it.key("space")
    it.settle()
    assert scroll(it) == pytest.approx(354 * 0.9, abs=1)
    it.key("space", SHIFT)
    it.settle()
    assert scroll(it) == 0
    it.key("end")
    it.settle()
    bottom = scroll(it)
    assert bottom > 2000
    it.key("up")
    it.settle()
    assert scroll(it) == bottom - 40


def test_types_into_a_form_and_tabs(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    it.click(50, BAR_HEIGHT + 15)
    it.settle()
    it.keys("cat")
    it.settle()
    assert focused(it)["value"] == "cat"
    assert it.browser.page_frame["caret"] is not None
    it.key("backspace")
    it.key("left")
    it.keys("o")
    it.settle()
    assert focused(it)["value"] == "coa"
    assert scroll(it) == 0  # the arrow and the letters went to the field
    it.key("tab")
    it.settle()
    assert focused(it)["tag"] == "select"
    it.key("tab")
    it.settle()
    assert focused(it)["tag"] == "a"
    it.key("tab", SHIFT)
    it.key("tab", SHIFT)
    it.key("return")
    it.wait(lambda: it.browser.title == "Done")
    assert it.browser.url.endswith("done.html?q=coa&s=one")
    # Alt+Left goes back.
    it.key("left", ALT)
    it.wait(lambda: it.browser.title == "Form")


def test_chooses_from_a_select_list(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    it.click(50, BAR_HEIGHT + 45)
    it.wait(lambda: it.browser.popup is not None)
    it.settle()
    popup = it.browser.popup
    assert [o["label"] for o in popup["options"]] == ["one", "two", "three"]
    # The list is drawn over the page, the chosen row highlighted.
    at = MARGIN + popup["x"] + 2, MARGIN + popup["y"] + 13
    assert it.screen.pixel(*at) == (0x35, 0x84, 0xE4, 255)
    it.click(popup["x"] + 20, popup["y"] + 2 * 26 + 10)
    it.wait(lambda: it.browser.popup is None)
    it.settle()
    it.key("tab", SHIFT)
    it.key("return")
    it.wait(lambda: it.browser.title == "Done")
    assert it.browser.url.endswith("s=three")


def test_finds_in_the_page(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    it.key("f", CONTROL)
    it.settle()
    it.keys("line")
    it.wait(lambda: it.browser._sent.get(("count", "#text")) == "1/100")
    it.key("return")
    it.wait(lambda: it.browser._sent.get(("count", "#text")) == "2/100")
    it.key("return", SHIFT)
    it.wait(lambda: it.browser._sent.get(("count", "#text")) == "1/100")
    it.key("esc")
    it.settle()
    assert not it.browser.finding
    assert it.browser.focus == "page"


def test_shows_the_link_under_the_pointer_and_its_cursor(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    shapes = INTERFACES["wp_cursor_shape_device_v1"].enum("shape")
    before = it.screen.pixel(MARGIN + 2, MARGIN + 399 - 10)
    it.move(20, BAR_HEIGHT + 75)
    it.wait(lambda: it.browser.hover_link)
    assert it.browser.hover_link.endswith("done.html")
    it.settle()
    assert it.screen.shapes[-1] == shapes["pointer"]
    assert it.screen.pixel(MARGIN + 2, MARGIN + 399 - 10) != before  # the bubble
    it.move(50, BAR_HEIGHT + 15)
    it.wait(lambda: it.screen.shapes[-1] == shapes["text"])
    it.wait(lambda: it.browser.hover_link is None)
    it.move(400, BAR_HEIGHT + 200)
    it.wait(lambda: it.screen.shapes[-1] == shapes["default"])


def test_moves_resizes_maximizes_and_quits(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    # An empty part of the bar moves the window.
    it.move(155, 23)  # between the buttons and the address
    it.button(True)
    it.wait(lambda: it.screen.moves == 1)
    it.button(False)
    # A double click there maximizes it.
    it.button(True)
    it.button(False)
    it.wait(lambda: it.screen.maximized == 1)
    # The edges resize: bottom right, then the left.
    it.move(601, 401)
    it.button(True)
    it.button(False)
    it.move(-3, 200)
    it.button(True)
    it.button(False)
    assert it.screen.resizes == [ResizeEdge.BOTTOM_RIGHT, ResizeEdge.LEFT]
    it.key("q", CONTROL)
    it.wait(lambda: it.browser.closing)


def test_configures_are_coalesced_and_pings_answered(harness, form_site):
    slow = Slow(0.4)
    it = harness("form.html", pages=slow)
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    count = len(slow.frames)
    commits = it.screen.commits
    it.screen.configure(610, 400)
    it.wait(lambda: it.browser._page_busy)
    it.screen.send_event(it.display.wm_base_oid, "ping", 77)
    it.run(0.1)
    assert it.screen.pings == [77]
    assert it.browser._page_busy  # answered while the page was being drawn
    for width in range(620, 700, 10):
        it.screen.configure(width, 420)
        it.run(0.01)
    it.settle()
    assert it.screen.size == (690 + 2 * MARGIN, 420 + 2 * MARGIN)
    assert it.screen.commits > commits
    # One render was under way; the others became one more.
    assert slow.frames[count:] == [(610, 354), (690, 374)]


def test_paints_at_the_compositors_scale(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    it.screen.send_event(it.screen.fraction, "preferred_scale", 180)
    # 600 logical pixels less the 12 of the scroll bar, one and a half times.
    it.wait(lambda: it.browser.page_frame["width"] == 882)
    it.settle()
    assert it.screen.size == (972, 672)
    assert it.browser.bar_frame["width"] == 900
    # The pointer's place is in surface pixels whatever the scale.
    it.click(20, BAR_HEIGHT + 75)
    it.wait(lambda: it.browser.title == "Done")


def test_a_maximized_window_has_no_margin(harness, site):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    maximized = INTERFACES["xdg_toplevel"].enum("state")["maximized"]
    it.screen.configure(800, 600, (maximized,))
    it.wait(lambda: it.screen.size == (800, 600))
    assert it.screen.pixel(0, 0)[3] == 255


def test_starting_up_is_not_cancelled_by_an_early_address(harness, site):
    it = harness(None)
    # Stop, or another address, while the page's thread is still starting.
    it.browser.page_worker.cancelled.set()
    it.browser.open("a.html")
    it.wait(lambda: it.browser.title == "Page A")


@pytest.mark.parametrize("unsandboxed", [False, True])
def test_says_when_pages_run_unprotected(harness, site, unsandboxed):
    it = harness("a.html", unsandboxed=unsandboxed)
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    assert ("unsandboxed", "hidden") in it.browser._sent or not unsandboxed
    red = [
        (x, y)
        for y in range(MARGIN, MARGIN + BAR_HEIGHT)
        for x in range(MARGIN, 600 + MARGIN)
        if (p := it.screen.pixel(x, y))[0] > 150 and p[1] < 90 and p[2] < 90
    ]
    assert bool(red) == unsandboxed


# Tabs

# Where things are with two tabs in a 600 px window: the strip is 30 px high.
_STRIP = 30
_PAGE = _STRIP + BAR_HEIGHT


@pytest.fixture
def linked(tmp_path, monkeypatch):
    (tmp_path / "a.html").write_text(
        "<!doctype html><title>Page A</title><body style='margin:0'>"
        "<a href=b.html target=_blank style='display:block;height:100px;"
        "background:#f00'>new</a>"
        "<a href=c.html style='display:block;height:100px;background:#0f0'>c</a>"
        "<div style='height:2000px'></div>"
    )
    (tmp_path / "b.html").write_text(
        "<!doctype html><title>Page B</title><body style='margin:0;background:#00f'>"
    )
    (tmp_path / "c.html").write_text(
        "<!doctype html><title>Page C</title><body style='margin:0;background:#ff0'>"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def titles(it: Harness) -> list[str]:
    return [tab.title for tab in it.browser.tabs]


def test_a_target_link_opens_a_tab_that_switches_and_closes(harness, linked):
    before = set(engines())
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser, screen = it.browser, it.screen
    it.move(300, 200)
    it.wheel(1)
    it.settle()
    assert scroll(it) == 53
    it.key("home")
    it.settle()

    it.click(300, BAR_HEIGHT + 50)
    it.wait(lambda: len(browser.tabs) == 2 and browser.title == "Page B")
    it.settle()
    assert browser.active == 1
    assert screen.pixel(MARGIN + 300, MARGIN + _PAGE + 50) == (0, 0, 255, 255)
    assert screen.titles[-1] == "Page B - fastenough"
    # Two pages, one engine ahead of time and the controls.
    it.wait(lambda: len(set(engines()) - before) == 4)

    # Click the first tab: it is shown as it was left.
    it.click(60, 15)
    it.wait(lambda: browser.title == "Page A")
    it.settle()
    assert screen.pixel(MARGIN + 300, MARGIN + _PAGE + 50) == (255, 0, 0, 255)
    assert screen.titles[-1] == "Page A - fastenough"
    it.move(300, 200)
    it.wheel(1)
    it.settle()
    it.key("2", ALT)
    it.settle()
    assert browser.title == "Page B"
    it.key("tab", CONTROL)
    it.settle()
    assert browser.title == "Page A"
    assert scroll(it) == 53
    it.key("pagedown", CONTROL)
    it.settle()
    assert browser.title == "Page B"

    it.key("w", CONTROL)
    it.settle()
    assert titles(it) == ["Page A"]
    assert screen.pixel(MARGIN + 300, MARGIN + 3)[:3] == (0xEB, 0xEB, 0xED)
    it.wait(lambda: len(set(engines()) - before) == 3)
    it.key("w", CONTROL)
    it.wait(lambda: browser.closing)
    browser.close()
    assert set(engines()) <= before


def test_opens_links_in_background_tabs(harness, linked):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser = it.browser

    # Middle click, then Ctrl+click: the page shown is left alone.
    it.move(300, BAR_HEIGHT + 150)
    it.button(True, BTN_MIDDLE)
    it.button(False, BTN_MIDDLE)
    it.wait(lambda: titles(it) == ["Page A", "Page C"])
    it.settle()
    screen = it.screen
    screen.send_event(screen.keyboard, "modifiers", 1, CONTROL, 0, 0, 0)
    it.click(300, _PAGE + 50)
    screen.send_event(screen.keyboard, "modifiers", 4, 0, 0, 0, 0)
    it.wait(lambda: titles(it) == ["Page A", "Page C", "Page B"])
    it.settle()
    assert browser.active == 0
    assert (browser.title, browser.url.rpartition("/")[2]) == ("Page A", "a.html")
    assert screen.titles[-1] == "Page A - fastenough"
    assert screen.pixel(MARGIN + 300, MARGIN + _PAGE + 50) == (255, 0, 0, 255)

    # A middle click on a tab closes it.
    it.move(250, 15)
    it.button(True, BTN_MIDDLE)
    it.button(False, BTN_MIDDLE)
    it.wait(lambda: titles(it) == ["Page A", "Page B"])

    # The + button: an empty tab with the address focused.
    it.key("t", CONTROL)
    it.settle()
    assert (len(browser.tabs), browser.active, browser.focus) == (3, 2, "address")
    for character in "c.html":
        it.key(character)
    it.key("return")
    it.wait(lambda: browser.title == "Page C")


def test_a_tab_keeps_its_address_and_find_bar(harness, linked):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser = it.browser
    it.key("f", CONTROL)
    it.key("c")
    it.wait(lambda: browser.tab.count == "1/1")
    it.key("t", CONTROL)
    it.settle()
    assert not browser.finding
    assert browser.focus == "address"
    it.key("b")
    it.wait(lambda: browser.tab.draft == "b")
    it.key("1", ALT)
    it.settle()
    assert browser.finding
    assert browser.focus == "find"
    assert (browser.tab.query, browser.tab.count) == ("c", "1/1")
    it.key("9", ALT)
    it.settle()
    assert (browser.focus, browser.tab.draft) == ("address", "b")
    assert _address(it) == "b"


def test_closing_a_tab_does_not_wait_for_its_render(harness, linked):
    slow = Slow(0)
    it = harness("a.html", pages=slow)
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser = it.browser
    before = set(engines())
    it.key("t", CONTROL)
    it.settle()
    slow.delay = 2.0
    browser.open("b.html")
    it.wait(lambda: browser.title == "Page B" and browser._page_busy)
    start = time.monotonic()
    it.key("w", CONTROL)
    assert time.monotonic() - start < 1.0
    assert titles(it) == ["Page A"]
    it.wait(lambda: set(engines()) <= before)


def test_a_web_page_may_not_open_a_local_file_in_a_tab(harness, server, linked):
    server.reply(
        "/",
        f"<title>Web</title><body style='margin:0'><a target=_blank "
        f"style='display:block;height:100px' href='{(linked / 'b.html').as_uri()}'>"
        "x</a>".encode(),
        headers=[("Content-Type", "text/html")],
    )
    it = harness(server.url + "/")
    it.wait(lambda: it.browser.title == "Web")
    it.settle()
    it.click(300, BAR_HEIGHT + 50)
    it.wait(lambda: len(it.browser.tabs) == 2)
    it.settle()
    assert "only a local file" in it.browser.message
    assert it.browser.title != "Page B"


def test_the_bitmap_font_choice_reaches_the_tabs_engines(harness, linked):
    it = harness("a.html", fonts="bitmap")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    factory, _, _ = it.browser._shared_pages.get()
    assert factory.fonts == "bitmap"
    assert factory._current()._fonts is None


@pytest.fixture
def clip_site(tmp_path, monkeypatch):
    style = "display:block;width:200px;height:30px"
    (tmp_path / "clip.html").write_text(
        "<!doctype html><title>Clip</title><body style='margin:0'>"
        f"<input name=q value=one style='{style}'>"
        f"<input type=password value=secret style='{style}'>"
        f"<textarea style='{style}'></textarea>"
        f"<a href=done.html style='{style}'>a link</a>"
        f"<input type=checkbox style='{style}'>"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _copied(it: Harness, key: str = "c", mods: int = CONTROL) -> str:
    """Press the keys, and give what the window then made the selection."""
    before = len(it.screen.serials)
    clipboard = it.display.clipboard
    it.key(key, mods)
    it.wait(lambda: len(it.screen.serials) > before)
    source = it.screen.selection_source
    it.wait(lambda: it.screen.offers.get(clipboard._selection) == source)
    assert it.screen.serials[-1] == 2  # that of the key press
    return clipboard._sources[source].decode()


def _offer(it: Harness, text: str) -> None:
    """Another client copies ``text``."""

    def owner(mime_type: str, fd: int) -> None:
        os.write(fd, text.encode())
        os.close(fd)

    offer = it.screen.offer_selection(["text/plain;charset=utf-8"], owner)
    clipboard = it.display.clipboard
    it.wait(lambda: clipboard._selection == offer and clipboard._offers[offer])


def _nothing_copied(it: Harness, key: str = "c") -> None:
    before = len(it.screen.serials)
    it.browser.message = ""
    it.key(key, CONTROL)
    it.wait(lambda: it.browser.message == "Nothing to copy")
    assert len(it.screen.serials) == before


def _value(it: Harness, expected: str) -> None:
    it.settle()
    it.wait(lambda: focused(it)["value"] == expected)


def _open(harness) -> Harness:
    it = harness("clip.html")
    it.wait(lambda: it.browser.title == "Clip")
    it.settle()
    return it


def test_copies_and_pastes_in_the_address(harness, clip_site):
    it = _open(harness)
    url = it.browser.url
    assert _copied(it, "c", CONTROL | SHIFT) == url  # from the page
    assert it.browser.message == "Copied"
    it.key("l", CONTROL)
    it.settle()
    assert _copied(it) == url
    assert _address(it) == url
    _offer(it, "exam\nple.\r\ncom\x07")
    it.key("v", CONTROL)
    it.wait(lambda: _address(it) == "example.com")  # over what was selected
    it.key("insert", SHIFT)
    it.wait(lambda: _address(it) == "example.comexample.com")
    assert _copied(it, "x") == "example.comexample.com"
    it.wait(lambda: _address(it) == "")
    _nothing_copied(it)
    _nothing_copied(it, "x")
    assert _copied(it, "c", CONTROL | SHIFT) == url  # from anywhere


def test_copies_a_link_and_a_field_but_no_password(harness, clip_site):
    it = _open(harness)
    _nothing_copied(it)  # nothing has the focus
    it.key("tab")
    it.settle()
    assert _copied(it) == "one"
    assert _copied(it, "x") == "one"
    _value(it, "")
    _nothing_copied(it, "x")
    it.key("tab")  # the password
    it.settle()
    _nothing_copied(it)
    _nothing_copied(it, "x")
    assert focused(it)["value"] == "secret"
    it.key("tab")
    it.key("tab")  # the link
    it.settle()
    assert _copied(it) == it.browser.url.replace("clip.html", "done.html")
    assert it.browser.message == "Copied link address"
    _nothing_copied(it, "x")


def test_pastes_into_page_fields(harness, clip_site):
    it = _open(harness)
    _offer(it, "a\r\nb\tc\n")
    it.key("tab")
    it.settle()
    it.key("v", CONTROL)
    _value(it, "onea b c")
    it.key("tab")
    it.settle()
    it.key("insert", SHIFT)
    _value(it, "secreta b c")
    it.key("tab")  # the textarea keeps its lines
    it.settle()
    it.key("v", CONTROL)
    _value(it, "a\nb\tc\n")
    assert it.browser.message == ""
    it.key("tab")
    it.key("tab")  # the check box: pasting a space must not press it
    it.settle()
    _offer(it, " ")
    frame = it.screen.frame
    it.key("v", CONTROL)
    it.run(0.3)
    it.settle()
    assert it.screen.frame == frame


def test_pastes_into_the_find_bar(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    _offer(it, "line\n")
    it.key("f", CONTROL)
    it.settle()
    it.key("v", CONTROL)
    it.wait(lambda: it.browser._sent.get(("count", "#text")) == "1/100")
    assert _copied(it) == "line"
    assert _copied(it, "x") == "line"
    it.wait(lambda: it.browser._sent.get(("count", "#text")) == "")


def test_says_when_a_paste_was_cut(harness, clip_site, monkeypatch):
    monkeypatch.setattr(_clipboard, "MAX_CLIPBOARD", 8)
    it = _open(harness)
    _offer(it, "0123456789")
    it.key("tab")
    it.settle()
    it.key("v", CONTROL)
    it.wait(lambda: it.browser.message == "Pasted 8 characters")
    _value(it, "one01234567")


def test_copies_for_the_menu(harness, site):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.click(50, BAR_HEIGHT + 200)
    it.wait(lambda: it.display.seat.input_serial is not None)
    before = len(it.screen.serials)
    it.browser.copy_text("an address")
    it.wait(lambda: len(it.screen.serials) > before)
    assert it.screen.serials[-1] == it.screen.serial  # the button's
    assert it.browser.message == "Copied"


@contextlib.contextmanager
def _held(worker):
    """The engine's thread is busy, so that the keys queue up behind it."""
    gate = threading.Event()
    worker.post(gate.wait, 10.0)
    try:
        yield
    finally:
        gate.set()


def test_what_is_typed_after_a_cut_stays(harness, clip_site):
    it = _open(harness)
    it.key("tab")
    it.settle()
    with _held(it.browser.page_worker):
        it.key("x", CONTROL)
        it.key("a")
    _value(it, "a")
    assert it.display.clipboard._sources[it.screen.selection_source] == b"one"
    it.key("l", CONTROL)
    it.settle()
    with _held(it.browser.controls_worker):
        it.key("x", CONTROL)
        it.key("b")
    it.wait(lambda: _address(it) == "b")


def test_a_cut_empties_the_field_it_copied(harness, clip_site):
    it = _open(harness)
    it.key("tab")
    it.settle()
    with _held(it.browser.page_worker):
        it.key("x", CONTROL)
        it.key("tab")
    it.settle()
    assert focused(it)["value"] == "secret"  # the next field is untouched
    it.key("tab", SHIFT)
    _value(it, "")


def test_a_paste_goes_to_the_field_that_had_the_keys(harness, clip_site):
    it = _open(harness)
    _offer(it, "+")
    it.key("tab")
    it.settle()
    with _held(it.browser.page_worker):
        it.key("v", CONTROL)
        it.wait(lambda: not it.display.clipboard._transfers)
        it.key("tab")
    it.settle()
    assert focused(it)["value"] == "secret"
    it.key("tab", SHIFT)
    _value(it, "one+")


# The menu


def rows(it: Harness) -> list[str]:
    popup = it.browser.popup
    return [] if popup is None else [option["label"] for option in popup["options"]]


def test_the_menu_by_keys(harness, linked):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser = it.browser

    it.key("f10")
    assert rows(it)[:2] == ["New tab", "Close tab"]
    for _ in range(4):
        it.key("down")
    it.key("return")
    assert browser.popup is None
    assert browser.message == "Copied"
    # "Copy address" puts the address on the clipboard.
    clipboard = it.display.clipboard
    it.wait(lambda: it.screen.selection_source in clipboard._sources)
    assert clipboard._sources[it.screen.selection_source].decode() == browser.url

    # Color scheme: into the list, choose dark.
    it.key("f10")
    for _ in range(6):
        it.key("down")
    it.key("right")
    assert rows(it)[1:] == ["Light", "Dark"]
    it.key("left")
    assert rows(it)[0] == "New tab"
    assert browser.popup["current"] == 6
    it.key("right")
    it.key("down")
    it.key("return")
    assert browser.color_scheme == "dark"
    it.settle()
    assert it.screen.pixel(MARGIN + 300, MARGIN + 3)[:3] == (0x2E, 0x2E, 0x32)

    # Escape leaves a list, then the menu.
    it.key("f", ALT)
    for _ in range(5):
        it.key("down")
    it.key("return")
    assert rows(it)[1:] == ["Zoom in", "Zoom out", "Actual size"]
    it.key("return")
    assert browser.tab.zoom == 1.1
    assert rows(it)[1] == "Zoom in"
    it.key("esc")
    it.key("esc")
    assert browser.popup is None
    it.key("0", CONTROL)
    assert browser.tab.zoom == 1.0


def test_zoom_scales_the_page_and_the_pointer(harness, linked):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    for _ in range(3):
        it.key("equal", CONTROL)
    it.settle()
    assert it.browser.tab.zoom == 1.5
    # The first link, 100 CSS px high, is now 150 high: its foot opens a tab.
    assert it.screen.pixel(MARGIN + 300, MARGIN + BAR_HEIGHT + 140)[:3] == (255, 0, 0)
    it.click(300, BAR_HEIGHT + 140)
    it.wait(lambda: len(it.browser.tabs) == 2)


def test_the_menu_by_mouse_and_help(harness, linked):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser = it.browser
    button = (600 - 119, 23)  # before the window's buttons

    it.click(*button)
    it.wait(lambda: browser.popup is not None)
    it.settle()
    # The pointer highlights a row; a press outside closes and does no more.
    it.move(400, BAR_HEIGHT + 26 * 2 + 5)
    assert browser.popup["current"] == 2
    it.click(40, BAR_HEIGHT + 50)
    it.settle()
    assert browser.popup is None
    assert len(browser.tabs) == 1
    # The button closes what it opened.
    it.click(*button)
    it.wait(lambda: browser.popup is not None)
    it.settle()
    it.click(*button)
    it.settle()
    assert browser.popup is None

    it.click(*button)
    it.wait(lambda: browser.popup is not None)
    it.settle()
    it.click(400, BAR_HEIGHT + 26 * 9 + 5)  # Help
    it.wait(lambda: browser.help_open)
    it.settle()
    assert it.screen.pixel(MARGIN + 5, MARGIN + BAR_HEIGHT + 150)[:3] == (
        250,
        250,
        251,
    )
    it.key("esc")
    assert not browser.help_open


def test_fonts_are_for_pages_loaded_from_then_on(harness, linked):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser = it.browser
    browser.set_fonts("bitmap")
    browser.open_menu("fonts")
    assert rows(it)[-1] == "Reload to apply"
    it.key("down")
    it.key("down")
    it.key("return")
    it.wait(lambda: browser.tab.fonts == "bitmap")
    browser.open_menu("fonts")
    assert "Reload to apply" not in rows(it)


def test_a_short_address_in_the_window(harness, server, linked):
    server.reply(
        "/",
        b"<title>Reached</title>",
        headers=[("Content-Type", "text/html")],
    )
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    it.key("l", CONTROL)
    host, _, port = server.url.removeprefix("http://").partition(":")
    for character in host:
        it.key(character)
    it.key(";", SHIFT)
    for character in port:
        it.key(character)
    it.key("return")
    it.wait(lambda: it.browser.title == "Reached")
    assert it.browser.url.startswith(server.url)


def test_the_color_scheme_reaches_hidden_tabs_and_the_strip_overflows(harness, linked):
    (linked / "d.html").write_text(
        "<!doctype html><title>Dark aware</title><body style='margin:0'>"
        "<style>body{height:900px;background:#fff}"
        "@media (prefers-color-scheme:dark){body{background:#000}}</style>"
    )
    it = harness("d.html")
    it.wait(lambda: it.browser.title == "Dark aware")
    it.settle()
    browser, screen = it.browser, it.screen
    inside = (MARGIN + 300, MARGIN + BAR_HEIGHT + 80)
    assert screen.pixel(*inside)[:3] == (255, 255, 255)
    for _ in range(6):
        browser.new_tab()
    it.settle()
    # Seven tabs in 600 px: four are shown, with an arrow to the earlier ones.
    assert browser._sent["earlier", "hidden"] is None
    assert browser._sent["later", "hidden"] == ""
    assert browser._sent["tab3", "hidden"] is None
    assert browser._sent["tab4", "hidden"] == ""
    browser.set_color_scheme("dark")
    it.click(10, 15)  # the arrow: the tab before those shown
    it.settle()
    assert browser.active == 2
    it.key("1", ALT)
    it.settle()
    assert screen.pixel(*inside)[:3] == (0, 0, 0)


@pytest.mark.parametrize("side", ["right", "left"])
@pytest.mark.parametrize("tabs", [1, 2])
def test_the_window_buttons_stay_in_the_top_corner(harness, linked, tabs, side):
    it = harness("a.html", controls_side=side)
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser, screen = it.browser, it.screen
    for _ in range(tabs - 1):
        browser.new_tab()
    it.settle()
    # The same three places whether or not the strip is shown (y = 19 is in
    # both the 30 px strip and the bar).
    if side == "right":
        minimize, maximize, close = 516, 548, 580
    else:  # macOS's order: close, minimize, maximize
        close, minimize, maximize = 20, 52, 84
    it.click(minimize, 19)
    it.wait(lambda: screen.minimized == 1)
    it.click(maximize, 19)
    it.wait(lambda: screen.maximized == 1)
    it.settle()
    # An empty part of the topmost row drags the window and maximizes it.
    if side == "right":
        empty = (155, 23) if tabs == 1 else (490, 15)
    else:
        empty = (220, 23) if tabs == 1 else (585, 15)
    it.run(0.5)  # not a double click with what came before
    it.move(*empty)
    it.button(True)
    it.wait(lambda: screen.moves == 1)
    it.button(False)
    it.button(True)
    it.button(False)
    it.wait(lambda: screen.maximized == 2)
    assert len(browser.tabs) == tabs
    assert not browser.closing
    it.click(close, 19)
    it.wait(lambda: browser.closing)


def test_an_address_left_behind_does_not_come_back(harness, linked):
    it = harness("a.html")
    it.wait(lambda: it.browser.title == "Page A")
    it.settle()
    browser = it.browser
    it.key("l", CONTROL)
    it.key("b")
    it.wait(lambda: browser.tab.draft == "b")
    it.click(300, BAR_HEIGHT + 150)  # into the page, on the link to c.html
    it.wait(lambda: browser.title == "Page C")
    it.settle()
    it.key("t", CONTROL)
    it.settle()
    it.key("1", ALT)
    it.settle()
    assert browser._sent["address", "#value"].endswith("/c.html")


# Animations

_IMAGE = (40, 30)
_COLORS = {(255, 0, 0), (0, 255, 0), (0, 0, 255)}


@pytest.fixture
def animated(tmp_path, monkeypatch, make_gif):
    (tmp_path / "a.gif").write_bytes(make_gif(*_IMAGE, [0, 1, 2], delays=5))
    style = "<!doctype html><body style='margin:0'><title>"
    (tmp_path / "a.html").write_text(
        f"{style}Moving</title><a href=still.html style='display:block'>"
        "<img src=a.gif style='display:block'></a>"
    )
    (tmp_path / "tall.html").write_text(
        f"{style}Tall</title><div style='height:100px'></div>"
        "<img src=a.gif style='display:block'><div style='height:2000px'></div>"
    )
    (tmp_path / "still.html").write_text(f"{style}Still</title><p>nothing moves")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _counted(it: Harness) -> list[list[tuple[int, int]]]:
    """The places of the patches of every step that changed something."""
    steps: list = []
    browser = it.browser
    apply = browser.on_page_patches

    def on_page_patches(tab, patches, *rest):
        steps.append([(p["x"], p["y"]) for p in patches])
        apply(tab, patches, *rest)

    browser.on_page_patches = on_page_patches
    return steps


def _moving(it: Harness, x: int, y: int) -> None:
    """The pixel at ``(x, y)`` of the buffer goes through the image's colours."""
    seen: set = set()
    end = time.monotonic() + 30
    while len(seen & _COLORS) < 3:
        assert time.monotonic() < end, seen
        it.run(0.01)
        seen.add(it.screen.pixel(x, y)[:3])


def _quiet(it: Harness, steps: list) -> None:
    """No step arrives for a while."""
    it.run(0.3)
    before = len(steps)
    it.run(0.5)
    assert len(steps) == before


@pytest.mark.parametrize("scale", [1, 2])
def test_an_animated_image_plays_and_damages_only_itself(harness, animated, scale):
    it = harness("a.html")
    screen = it.screen
    it.wait(lambda: it.browser.title == "Moving")
    if scale != 1:
        screen.send_event(screen.fraction, "preferred_scale", 120 * scale)
    it.settle()
    margin, top = MARGIN * scale, (MARGIN + BAR_HEIGHT) * scale
    width, height = _IMAGE[0] * scale, _IMAGE[1] * scale
    screen.damage.clear()
    _moving(it, margin + 2, top + 2)
    _moving(it, margin + width - 3, top + height - 3)
    assert screen.pixel(margin + width + 3, top + 2)[:3] == (255, 255, 255)
    assert screen.pixel(margin + 2, top + height + 3)[:3] == (255, 255, 255)
    assert screen.damage
    for x, y, w, h in screen.damage:
        assert x >= margin
        assert y >= top
        assert x + w <= margin + width + 1
        assert y + h <= top + height + 1


def test_an_animated_image_plays_where_it_was_scrolled_to(harness, animated):
    it = harness("tall.html")
    it.wait(lambda: it.browser.title == "Tall")
    it.settle()
    it.move(300, BAR_HEIGHT + 200)
    it.wheel(1)
    it.settle()
    moved = scroll(it)
    assert 0 < moved < 100
    top = MARGIN + BAR_HEIGHT + round(100 - moved)
    it.screen.damage.clear()
    _moving(it, MARGIN + 2, top + 2)
    for _x, y, _w, h in it.screen.damage:
        assert y >= top - 1
        assert y + h <= top + _IMAGE[1] + 1
    # Scrolled under the bar, only what shows is drawn.
    it.wheel(1)
    it.settle()
    assert 100 < scroll(it) < 100 + _IMAGE[1]
    it.screen.damage.clear()
    _moving(it, MARGIN + 2, MARGIN + BAR_HEIGHT + 2)
    for _x, y, _w, _h in it.screen.damage:
        assert y >= MARGIN + BAR_HEIGHT


def test_a_still_page_runs_no_clock(harness, animated):
    it = harness("still.html")
    steps = _counted(it)
    it.wait(lambda: it.browser.title == "Still")
    it.settle()
    it.run(0.3)
    assert steps == []
    assert it.browser.page_worker._step_timer is None


def test_a_hidden_tab_stops_and_resumes(harness, animated):
    it = harness("a.html")
    steps = _counted(it)
    it.wait(lambda: len(steps) > 2)
    browser = it.browser
    first = browser.tab
    browser.new_tab()
    it.settle()
    assert not first.playing
    assert first.worker._step_timer is None
    _quiet(it, steps)
    browser.show_tab(0)
    it.settle()
    before = len(steps)
    top = MARGIN + TABS_HEIGHT + BAR_HEIGHT
    _moving(it, MARGIN + 2, top + 2)
    assert len(steps) > before


def test_a_window_that_is_not_shown_stops_the_clock(harness, animated):
    it = harness("a.html")
    steps = _counted(it)
    it.wait(lambda: len(steps) > 2)
    screen = it.screen
    # No frame callback: one step may be under way, then none.
    screen.withheld = True
    _quiet(it, steps)
    screen.withheld = False
    screen.frame_done()
    before = len(steps)
    it.wait(lambda: len(steps) > before + 2)
    # xdg_toplevel says so.
    screen.configure(600, 400, (ToplevelState.SUSPENDED.value,))
    it.wait(lambda: ToplevelState.SUSPENDED in it.browser.window.states)
    it.settle()
    assert not it.browser.tab.playing
    _quiet(it, steps)
    screen.configure(600, 400)
    before = len(steps)
    it.wait(lambda: len(steps) > before + 2)


def test_leaving_the_page_stops_the_clock(harness, animated):
    it = harness("a.html")
    steps = _counted(it)
    it.wait(lambda: len(steps) > 2)
    it.click(10, BAR_HEIGHT + 10)
    it.wait(lambda: it.browser.title == "Still")
    it.settle()
    _quiet(it, steps)
    assert it.browser.page_worker._step_timer is None


def test_a_slow_step_gives_way_to_input(monkeypatch):
    """A step that decodes for long is stopped for a waiting job; a quick one
    and a hover move are not."""
    delivered: list = []
    worker = PageWorker(
        lambda name, *args: delivered.append(name), None, None, session=None
    )
    calls = []

    class Slow:
        def advance_animations(self, elapsed):
            calls.append(elapsed)
            end = time.monotonic() + 5
            while time.monotonic() < end:
                time.sleep(0.01)
                worker.progress(None)
            raise AssertionError("not stopped")

    worker.navigator = type("Navigator", (), {"page": Slow()})()
    worker._playing = True
    with EventLoop() as loop:
        worker._loop = loop
        worker.post(worker.input, "pointer_move", (0, 0), {}, "hover")
        assert worker._urgent == 0
        threading.Timer(0.1, worker.post, (worker.command, "stop")).start()
        started = time.monotonic()
        worker._step()
        assert time.monotonic() - started < 2
        assert delivered == ["on_step_interrupted"]
        assert worker._hold > time.monotonic()
        worker._disarm()


def _choose_animations(it: Harness, value: str) -> None:
    it.key("f10")
    index = rows(it).index("Animations")
    for _ in range(index):
        it.key("down")
    it.key("return")
    assert rows(it) == ["\u2039 Animations", "Play", "Pause"]
    if value == "pause":
        it.key("down")
    it.key("return")


def test_the_menu_pauses_animations_for_every_tab(harness, animated):
    it = harness("a.html")
    steps = _counted(it)
    it.wait(lambda: len(steps) > 2)
    browser = it.browser
    it.key("f10")
    assert rows(it)[-1] == "Quit"
    assert browser._rows() == len(rows(it))  # all of them show
    it.key("esc")
    _choose_animations(it, "pause")
    it.settle()
    assert browser.paused
    assert browser.message == "Animations paused"
    _quiet(it, steps)
    kept = it.screen.pixel(MARGIN + 2, MARGIN + BAR_HEIGHT + 2)
    it.run(0.3)
    assert it.screen.pixel(MARGIN + 2, MARGIN + BAR_HEIGHT + 2) == kept
    # Other tabs too, and one that is opened now.
    browser.new_tab()
    it.settle()
    browser.show_tab(0)
    it.settle()
    _quiet(it, steps)
    _choose_animations(it, "play")
    before = len(steps)
    it.wait(lambda: len(steps) > before + 2)


def _window_buttons(it: Harness, side: str, scale: int) -> list[tuple[int, ...]]:
    """The discs of the three window buttons as drawn: (left, top, right,
    bottom) in the window's device pixels."""
    screen, margin = it.screen, MARGIN * scale
    start = 0 if side == "left" else 500 * scale
    discs = {(220, 220, 223), (205, 205, 209)}  # on the bar and on the strip
    columns: dict[int, list[int]] = {}
    for x in range(start, start + 100 * scale):
        for y in range(BAR_HEIGHT * scale):
            if screen.pixel(margin + x, margin + y)[:3] in discs:
                columns.setdefault(x, []).append(y)
    found: list[list[int]] = []
    for x, ys in sorted(columns.items()):
        if not found or x > found[-1][2] + 1:
            found.append([x, min(ys), x, max(ys)])
        else:
            box = found[-1]
            box[1:] = [min(box[1], *ys), x, max(box[3], *ys)]
    return [tuple(box) for box in found]


@pytest.mark.parametrize("side", ["right", "left"])
@pytest.mark.parametrize("scale", [1, 2])
def test_the_window_buttons_do_not_move_with_the_strip(harness, linked, side, scale):
    it = harness("a.html", controls_side=side)
    it.wait(lambda: it.browser.title == "Page A")
    if scale != 1:
        it.screen.send_event(it.screen.fraction, "preferred_scale", 120 * scale)
    it.settle()
    alone = _window_buttons(it, side, scale)
    assert len(alone) == 3
    it.browser.new_tab()
    it.settle()
    assert _window_buttons(it, side, scale) == alone


def test_composing_only_the_patches_gives_the_same_window(
    harness, tmp_path, monkeypatch, make_gif
):
    """Over the image: the rounded corner, the status bubble and the menu."""
    (tmp_path / "a.gif").write_bytes(make_gif(600, 354, [0, 1, 2], delays=5))
    (tmp_path / "a.html").write_text(
        "<!doctype html><title>Full</title><body style='margin:0'>"
        "<img src=a.gif style='display:block'>"
    )
    monkeypatch.chdir(tmp_path)
    it = harness("a.html")
    steps = _counted(it)
    it.wait(lambda: len(steps) > 2)
    browser = it.browser

    def compare() -> None:
        before = len(steps)
        it.wait(lambda: len(steps) > before + 2)
        it.wait(lambda: not browser._undrawn)
        shown = bytes(browser._canvas.pixels)
        assert shown == bytes(browser.compose().pixels)

    compare()
    browser.say("a message over the image")
    it.settle()
    compare()
    it.key("f10")
    it.settle()
    compare()


def test_patches_that_come_as_the_clock_stops_are_drawn(harness, animated):
    it = harness("a.html")
    steps = _counted(it)
    it.wait(lambda: len(steps) > 2)
    browser = it.browser
    browser.set_animations("pause")
    it.settle()
    at = MARGIN + 2, MARGIN + BAR_HEIGHT + 2
    patch = {"x": 0, "y": 0, "width": 8, "height": 8}
    patch["rgba"] = bytes((9, 8, 7, 255)) * 64
    browser.on_page_patches(browser.tab, [patch])
    it.wait(lambda: it.screen.pixel(*at)[:3] == (9, 8, 7))
    # After an interrupted step the next frame is drawn whole, whatever it
    # says it changed.
    browser.on_step_interrupted(browser.tab)
    it.wait(lambda: it.screen.pixel(*at)[:3] != (9, 8, 7))


def test_a_new_page_starts_without_the_old_hold(harness, animated):
    it = harness("still.html")
    it.wait(lambda: it.browser.title == "Still")
    it.settle()
    worker = it.browser.page_worker
    worker._hold, worker._interruptions = time.monotonic() + 60, 7
    steps = _counted(it)
    it.browser.open("a.html")
    it.wait(lambda: len(steps) > 2, timeout=20)
    assert worker._interruptions == 0


def test_downloads_in_the_window(harness, server, tmp_path):
    folder = tmp_path / "dl"
    html = [("Content-Type", "text/html")]
    server.reply(
        "/",
        b"<title>Files</title><a href=/slow.zip>Slow</a> <a href=/a download>a</a>",
        headers=html,
    )
    server.reply("/a", b"<p>a page", headers=html)
    head = b"HTTP/1.1 200 OK\r\nContent-Type: application/zip\r\n"
    server.raw(
        "/slow.zip", head + b"Content-Length: 4096\r\n\r\n" + b"x" * 1024, hang=True
    )
    pages = _factories(True, "light", "bitmap")[0]
    it = harness(server.url + "/", pages=pages, downloads=folder)
    browser = it.browser
    it.wait(lambda: browser.title == "Files")
    it.settle()
    assert ("downloads", "hidden") not in browser._sent  # as the document has it

    it.key("tab")
    it.key("return")
    it.wait(lambda: (folder / "slow.zip.part").exists())
    it.wait(lambda: browser._sent.get(("dlbar", "style")) == "width: 6px")
    assert browser._sent["downloads", "hidden"] is None
    assert not browser.loading
    it.settle()

    # The first quit only asks.
    it.key("q", CONTROL)
    assert not browser.closing
    assert "quit again" in browser.message

    it.key("y", CONTROL | SHIFT)
    assert rows(it) == ["Downloads", "slow.zip"]
    assert browser.popup["options"][1]["hint"].startswith("25% of 4.0 KiB")
    it.key("return")
    assert rows(it)[1:] == [
        "Cancel",
        "Pause",
        "Retry",
        "Remove from list",
        "Copy path",
    ]
    it.key("down")
    it.key("return")  # pause, and back to the list
    assert browser.popup["options"][1]["hint"].startswith("paused at 25% of 4.0 KiB")
    assert browser.popup["options"][1]["hint"].endswith("will start over")
    it.key("return")
    assert rows(it)[2] == "Resume"
    it.key("down")
    it.key("return")
    it.wait(lambda: browser.popup["options"][1]["hint"].startswith("25%"))
    it.key("return")
    it.key("return")  # cancel, and back to the list
    assert browser.popup["options"][1]["hint"] == "cancelled"
    assert not (folder / "slow.zip.part").exists()
    it.key("return")
    assert browser.popup["current"] == 3  # retry: cancel and pause are disabled
    it.key("return")
    it.wait(lambda: browser.popup["options"][1]["hint"].startswith("25%"))
    it.key("esc")
    assert browser.popup is None

    # A click on the button opens the list, and copy path is in it.
    it.key("tab")  # on from the first link
    it.key("return")
    it.wait(lambda: (folder / "a").exists())
    it.key("j", CONTROL)
    assert rows(it) == ["Downloads", "a", "slow.zip"]
    it.key("return")
    assert browser.popup["current"] == 4  # remove
    it.key("down")
    it.key("return")
    assert browser.message == "Copied"
    clipboard = it.display.clipboard
    it.wait(lambda: it.screen.selection_source in clipboard._sources)
    copied = clipboard._sources[it.screen.selection_source].decode()
    assert copied == str(folder / "a")

    it.key("q", CONTROL)
    it.key("q", CONTROL)
    assert browser.closing


def test_a_download_link_opened_in_a_new_tab_downloads_in_the_window(
    harness, server, tmp_path
):
    folder = tmp_path / "dl"
    html = [("Content-Type", "text/html")]
    other = server.url.replace("localhost", "127.0.0.1")
    block = b"style='display:block;height:100px'"
    server.reply(
        "/",
        b"<title>Files</title><body style='margin:0'>"
        b"<a href=a.html download=one.txt %s>same</a>"
        b"<a href=%s/a.html download=no.txt %s>cross</a>"
        % (block, other.encode(), block),
        headers=html,
    )
    server.reply("/a.html", b"<title>Notes</title>some notes", headers=html)
    it = harness(server.url + "/", downloads=folder)
    browser = it.browser
    it.wait(lambda: browser.title == "Files")
    it.settle()

    it.move(300, BAR_HEIGHT + 50)
    it.button(True, BTN_MIDDLE)
    it.button(False, BTN_MIDDLE)
    it.wait(lambda: (folder / "one.txt").exists())
    screen = it.screen
    screen.send_event(screen.keyboard, "modifiers", 1, CONTROL, 0, 0, 0)
    it.click(300, BAR_HEIGHT + 50)
    screen.send_event(screen.keyboard, "modifiers", 4, 0, 0, 0, 0)
    it.wait(lambda: (folder / "one (1).txt").exists())
    it.settle()
    assert titles(it) == ["Files"]

    it.move(300, BAR_HEIGHT + 150)
    it.button(True, BTN_MIDDLE)
    it.button(False, BTN_MIDDLE)
    it.wait(lambda: titles(it) == ["Files", "Notes"])
    assert browser.active == 0
    assert sorted(path.name for path in folder.iterdir()) == ["one (1).txt", "one.txt"]


def test_downloads_from_the_menu_and_the_last_run(harness, server, tmp_path):
    state = tmp_path / "state.json"
    entry = dict.fromkeys(
        ("directory", "file", "referrer", "suggested", "error", "validator")
    )
    entry |= {"url": server.url + "/a", "name": "a", "method": "GET"}
    entry |= {"state": "done", "received": 1, "total": 1, "partial": False}
    state.write_text(json.dumps({"version": 1, "downloads": [entry]}))
    pages = _factories(True, "light", "bitmap")[0]
    it = harness("about:blank", pages=pages, downloads=tmp_path, state=state)
    browser = it.browser
    it.settle()
    assert browser._sent["downloads", "hidden"] is None  # the button is there
    it.key("f10")
    assert rows(it)[-2:] == ["Downloads", "Quit"]
    for _ in range(rows(it).index("Downloads")):
        it.key("down")
    it.key("return")
    assert rows(it) == ["Downloads", "a"]
    assert browser.popup["options"][1]["hint"] == "done, 1 B"


# A page before its images


def _has_red(it: Harness) -> bool:
    screen = it.screen
    return any(
        screen.pixel(MARGIN + x, MARGIN + BAR_HEIGHT + y)[:3] == (200, 0, 0)
        for x in range(0, 40, 4)
        for y in range(0, 40, 4)
    )


@pytest.mark.slow
def test_draws_again_when_an_image_arrives(harness, server, held):
    server.reply(
        "/a",
        b"<title>Held</title><body style='margin:0'><img src=i.png>",
        headers=[("Content-Type", "text/html")],
    )
    red = encode_png(40, 40, bytes((200, 0, 0, 255)) * 1600)
    image = held("/i.png", red, "image/png")
    it = harness(server.url + "/a")
    it.wait(lambda: it.browser.title == "Held" and it.browser.page_frame)
    it.run(0.3)
    assert not _has_red(it)
    assert it.browser.loading
    assert not it.browser.tab.navigating
    image.set()
    it.wait(lambda: _has_red(it))
    it.settle()
    assert not it.browser.loading


@pytest.mark.slow
def test_an_animation_that_arrives_plays(harness, server, held, monkeypatch):
    server.reply(
        "/a",
        b"<title>Moving</title><img src=a.gif width=40 height=40>",
        headers=[("Content-Type", "text/html")],
    )
    data = Path(__file__).parents[2] / "renderer" / "data" / "gif" / "anim.gif"
    image = held("/a.gif", data.read_bytes(), "image/gif")
    steps = []
    taken = WaylandBrowser.on_page_patches
    monkeypatch.setattr(
        WaylandBrowser,
        "on_page_patches",
        lambda self, tab, patches, *rest: (
            steps.append(1),
            taken(self, tab, patches, *rest),
        ),
    )
    it = harness(server.url + "/a")
    it.wait(lambda: it.browser.title == "Moving" and it.browser.page_frame)
    it.run(0.3)
    assert not steps
    image.set()
    it.wait(lambda: len(steps) >= 2)


@pytest.mark.slow
def test_stays_loading_for_a_background_named_by_a_style_sheet(harness, server, held):
    server.reply(
        "/a",
        b"<title>Held</title><body style='margin:0'><style>div{width:40px;"
        b"height:40px;background:url(bg.png)}</style><div>",
        headers=[("Content-Type", "text/html")],
    )
    red = encode_png(40, 40, bytes((200, 0, 0, 255)) * 1600)
    image = held("/bg.png", red, "image/png")
    it = harness(server.url + "/a")
    it.wait(lambda: it.browser.title == "Held" and it.browser.page_frame)
    it.run(0.5)
    assert it.browser.loading
    assert "bg.png" in it.browser.tab.progress
    image.set()
    it.wait(lambda: _has_red(it))
    it.settle()
    assert not it.browser.loading


# Selecting text


@pytest.fixture
def text_site(tmp_path, monkeypatch):
    style = "display:block;height:30px;font:16px/30px monospace;margin:0"
    (tmp_path / "text.html").write_text(
        "<!doctype html><meta charset=utf-8><title>Text</title>"
        "<body style='margin:0 0 0 10px'>"
        f"<p style='{style}'>alpha beta\xa0gamma</p>"
        f"<p style='{style}'>second line</p>"
        f"<input value='one two three' style='{style};width:300px;border:0;padding:0'>"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _text(harness) -> Harness:
    it = harness("text.html")
    it.wait(lambda: it.browser.title == "Text")
    it.settle()
    return it


_FIRST, _SECOND, _INPUT = BAR_HEIGHT + 15, BAR_HEIGHT + 45, BAR_HEIGHT + 75


def _drag(it: Harness, start: tuple[float, float], end: tuple[float, float]) -> None:
    it.move(*start)
    it.button(True)
    it.move(*end)
    it.button(False)
    it.settle()


def test_drags_to_select_and_copies(harness, text_site):
    it = _text(harness)
    before = it.screen.frame
    _drag(it, (10, _FIRST), (580, _FIRST))
    assert it.screen.frame != before
    # A no-break space is copied as a space.
    assert _copied(it) == "alpha beta gamma"
    assert it.browser.message == "Copied"
    assert _copied(it, "c", CONTROL | SHIFT) == "alpha beta gamma"
    it.click(580, _SECOND)  # elsewhere: the selection is gone
    it.settle()
    assert _copied(it, "c", CONTROL | SHIFT) == it.browser.url


def test_a_drag_let_go_outside_the_page_ends(harness, text_site):
    it = _text(harness)
    _drag(it, (10, _FIRST), (580, 5))  # up into the bar
    it.move(580, _SECOND)  # no longer dragging
    it.settle()
    _nothing_copied(it, "x")
    assert it.browser._pressed is None


def test_double_and_triple_and_shift_click(harness, text_site):
    it = _text(harness)
    for _ in range(2):
        it.click(15, _FIRST)
    it.settle()
    assert _copied(it) == "alpha"
    it.run(0.5)
    for _ in range(3):
        it.click(15, _FIRST)
    it.settle()
    assert _copied(it).strip() == "alpha beta gamma"
    it.run(0.5)
    it.click(10, _FIRST)
    screen = it.screen
    screen.send_event(screen.keyboard, "modifiers", 1, SHIFT, 0, 0, 0)
    it.run(0.5)
    it.click(580, _SECOND)
    screen.send_event(screen.keyboard, "modifiers", 4, 0, 0, 0, 0)
    it.settle()
    assert _copied(it) == "alpha beta gamma\n\nsecond line"


def test_ctrl_a_takes_the_page_or_the_field(harness, text_site):
    it = _text(harness)
    it.key("a", CONTROL)
    it.settle()
    assert "second line" in _copied(it)
    it.click(20, _INPUT)
    it.settle()
    it.key("a", CONTROL)
    it.settle()
    assert _copied(it) == "one two three"
    it.key("a")  # typed over the selection
    _value(it, "a")


def test_selects_part_of_a_field_and_cuts_it(harness, text_site):
    it = _text(harness)
    for _ in range(2):
        it.click(15, _INPUT)
    it.settle()
    assert _copied(it) == "one"
    assert _copied(it, "x") == "one"
    _value(it, " two three")
    it.key("end", SHIFT | CONTROL)
    it.settle()
    assert _copied(it) == " two three"


def test_selects_part_of_the_address(harness, text_site):
    it = _text(harness)
    it.key("l", CONTROL)
    it.settle()
    it.key("end")
    for _ in range(4):
        it.key("left", SHIFT)
    it.settle()
    assert _copied(it) == "html"
    assert _copied(it, "x") == "html"
    it.wait(lambda: _address(it).endswith("text."))
    it.key("a", CONTROL)
    it.settle()
    assert _copied(it) == _address(it)


def test_drags_over_part_of_the_address(harness, text_site):
    it = _text(harness)
    url = it.browser.url
    # The first press marks the whole address; a drag then takes a part.
    _drag(it, (200, BAR_HEIGHT // 2), (260, BAR_HEIGHT // 2))
    copied = _copied(it)
    assert copied
    assert copied != url
    assert copied in url


def _engine_frame(it: Harness) -> bytes:
    """A whole paint of the page as the window shows it, by the same engine."""
    answer: list[bytes] = []
    worker = it.browser.page_worker
    size = it.browser._page_size()
    scale = it.browser.window.scale * it.browser.tab.zoom

    def ask() -> None:
        page = worker.navigator.page
        frame = page.frame_pixels(
            *size, scale=scale, scrollbar=12 / it.browser.tab.zoom
        )
        it.loop.call_soon_threadsafe(answer.append, frame["rgba"])

    worker.post(ask)
    it.wait(lambda: answer)
    return answer[0]


def test_a_scrolled_frame_is_completed_from_the_one_before(
    harness, form_site, monkeypatch
):
    monkeypatch.setattr(wayland_browser, "_MARGIN", 0.0)  # frames of the view
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    moved = []
    apply = it.browser.on_page_frame

    def on_page_frame(tab, frame):
        if frame is not None and "moved" in frame:
            moved.append((frame["moved"], len(frame["rgba"])))
        apply(tab, frame)

    it.browser.on_page_frame = on_page_frame
    it.move(400, 200)
    it.screen.damage.clear()
    it.wheel(1)
    it.settle()
    # Beside the strip of the scroll bar.
    assert moved == [([0, 53], 588 * 53 * 4)]
    # The page's area is damaged, and nothing above it.
    top = MARGIN + it.browser._page_top()
    assert it.screen.damage
    assert min(y for _, y, _, _ in it.screen.damage) >= top
    assert bytes(it.browser.page_frame["rgba"]) == _engine_frame(it)
    # What the screen shows of it, left of the scroll bar.
    held, width = it.browser.page_frame["rgba"], it.browser.page_frame["width"]
    for y in (0, 100, 300):
        shown = it.screen.pixel(MARGIN + 20, top + y)
        assert shown == tuple(held[(y * width + 20) * 4 :][:4])


def test_wheel_events_during_a_render_are_summed(harness, form_site):
    slow = Slow(0.5)
    it = harness("form.html", pages=slow)
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    it.move(400, 200)
    count = len(slow.frames)
    for _ in range(5):
        it.wheel(1)
    it.settle()
    assert scroll(it) == 5 * 53
    assert len(slow.frames) - count == 2


def test_the_scroll_bar_is_drawn_and_dragged(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    top = MARGIN + it.browser._page_top()
    bar_x = MARGIN + 600 - 5
    background = it.screen.pixel(MARGIN + 500, top + 5)
    assert it.screen.pixel(bar_x, top + 5) != background
    assert it.screen.pixel(bar_x, top + 200) == background
    page_top = it.browser._page_top()
    it.move(593, page_top + 5)
    it.button(True)
    it.move(593, page_top + 105)
    it.settle()
    first = scroll(it)
    assert first > 500
    it.move(593, page_top + 55)
    it.settle()
    assert 0 < scroll(it) < first
    it.button(False)
    at = scroll(it)
    it.move(593, page_top + 200)
    it.settle()
    assert scroll(it) == at
    # A press below the thumb brings it there.
    it.button(True)
    it.button(False)
    it.settle()
    assert scroll(it) > first
    it.key("home")
    it.settle()
    assert scroll(it) == 0


def test_the_page_is_laid_out_beside_the_scroll_bar(harness, form_site):
    it = harness("form.html")
    it.wait(lambda: it.browser.title == "Form")
    it.settle()
    frame = it.browser.page_frame
    assert (frame["width"], frame["bars"]) == (588, [12.0, 0.0])
    assert it.browser._strips() == [(588, 0, 12, view_of(frame)[3])]
    page_top = it.browser._page_top()
    # The strip is the bar's, and its outermost pixels are still the edge.
    it.move(590, page_top + 100)
    assert it.browser._region()[0] == "scrollbar"
    it.move(597, page_top + 100)
    assert it.browser._region()[0] == "edge"
    it.move(580, page_top + 100)
    assert it.browser._region()[0] == "page"


def test_a_page_that_fits_has_no_scroll_bar(harness, form_site):
    it = harness("done.html")
    it.wait(lambda: it.browser.title == "Done")
    it.settle()
    assert it.browser._scroll_bars() == []


# The context menu


@pytest.fixture
def context_site(tmp_path, monkeypatch, server):
    png = encode_png(4, 4, bytes((255, 0, 0, 255)) * 16)
    (tmp_path / "secret.png").write_bytes(png)
    (tmp_path / "secret.html").write_text("<title>Secret</title>")
    local = (tmp_path / "secret.png").as_uri()
    page = (tmp_path / "secret.html").as_uri()

    def at(number: int) -> str:
        return (
            f"style='position:absolute;top:{40 * number}px;left:0;width:100px;"
            "height:40px;margin:0;box-sizing:border-box;display:block'"
        )

    body = (
        "<!doctype html><title>Menu</title><body style='margin:0'>"
        f"<a href=next.html {at(0)}>a link</a>"
        f"<img src=pic.png alt=pic {at(1)}>"
        f"<input value=hello {at(2)}>"
        f"<p {at(3)}>words</p>"
        f"<a href='{page}' {at(4)}>local link</a>"
        f"<img src='{local}' alt=local {at(5)}>"
        f"<a href=file.bin download=got.bin {at(6)}>get</a>"
    ).encode()
    html = [("Content-Type", "text/html")]
    server.reply("/", body, headers=html)
    server.reply("/next.html", b"<title>Next</title>", headers=html)
    server.reply("/pic.png", png, headers=[("Content-Type", "image/png")])
    server.reply(
        "/file.bin", b"data", headers=[("Content-Type", "application/octet-stream")]
    )
    monkeypatch.chdir(tmp_path)
    return server.url


def _right(it: Harness, x: float, y: float) -> None:
    it.move(x, y)
    it.button(True, BTN_RIGHT)
    it.button(False, BTN_RIGHT)
    it.wait(lambda: it.browser.popup is not None)


def _pick(it: Harness, label: str) -> None:
    popup = it.browser.popup
    index = rows(it).index(label)
    assert not popup["options"][index]["disabled"], label
    it.click(popup["x"] + 20, popup["y"] + (index - popup["top"]) * 26 + 13)


def _enabled(it: Harness) -> list[str]:
    return [o["label"] for o in it.browser.popup["options"] if not o["disabled"]]


def _clip(it: Harness) -> str:
    clipboard = it.display.clipboard
    it.wait(lambda: it.screen.selection_source in clipboard._sources)
    return clipboard._sources[it.screen.selection_source].decode()


def _row(it: Harness, number: int) -> float:
    """The middle of the ``number``th 40 px block of the context page."""
    return it.browser._page_top() + 40 * number + 20


def _downloaded(it: Harness, folder: Path, name: str) -> bytes:
    it.wait(
        lambda: any(
            d["name"] == name and d["state"] == "done"
            for d in it.browser.downloads.list()
        )
    )
    return (folder / name).read_bytes()


def _context(harness, url: str, folder: Path) -> Harness:
    it = harness(url + "/", downloads=folder)
    it.wait(lambda: it.browser.title == "Menu")
    it.settle()
    return it


def test_the_context_menu_of_a_link_and_an_image(harness, context_site, tmp_path):
    folder = tmp_path / "saved"
    folder.mkdir()
    it = _context(harness, context_site, folder)

    _right(it, 40, _row(it, 0))
    assert rows(it) == [
        "Open link in new tab",
        "Save link as",
        "Copy link address",
        "Copy link text",
    ]
    assert (it.browser.popup["x"], it.browser.popup["y"]) == (40, _row(it, 0))
    _pick(it, "Copy link address")
    assert it.browser.popup is None
    assert _clip(it) == context_site + "/next.html"
    _right(it, 40, _row(it, 0))
    _pick(it, "Open link in new tab")
    it.wait(lambda: titles(it) == ["Menu", "Next"])
    assert it.browser.active == 0  # in the background, as in Chrome

    _right(it, 40, _row(it, 1))
    assert rows(it) == [
        "Open image in new tab",
        "Save image as",
        "Copy image address",
    ]
    _pick(it, "Save image as")
    png = _downloaded(it, folder, "pic.png")
    assert png.startswith(b"\x89PNG")
    _right(it, 40, _row(it, 6))
    _pick(it, "Save link as")
    assert _downloaded(it, folder, "got.bin") == b"data"


def test_the_context_menu_refuses_local_files_from_the_web(
    harness, context_site, tmp_path
):
    folder = tmp_path / "saved"
    folder.mkdir()
    it = _context(harness, context_site, folder)
    for number in (4, 5):
        _right(it, 40, _row(it, number))
        assert not set(_enabled(it)) & {
            "Open link in new tab",
            "Save link as",
            "Copy link address",
            "Open image in new tab",
            "Save image as",
            "Copy image address",
        }
        before = len(it.browser.tabs), len(it.screen.serials)
        for label in rows(it)[:3]:  # choosing one anyway does nothing
            index = rows(it).index(label)
            it.browser._choose(index)
        it.run(0.2)
        assert (len(it.browser.tabs), len(it.screen.serials)) == before
        it.key("esc")
    assert it.browser.downloads.list() == []
    assert list(folder.iterdir()) == []


def test_the_context_menu_of_a_field_a_selection_and_the_page(
    harness, context_site, tmp_path
):
    it = _context(harness, context_site, tmp_path)

    _right(it, 40, _row(it, 2))
    assert rows(it) == ["Cut", "Copy", "Paste", "Select all"]
    assert _enabled(it) == ["Paste", "Select all"]
    _pick(it, "Select all")
    it.settle()
    _right(it, 20, _row(it, 2))
    assert _enabled(it) == ["Cut", "Copy", "Paste", "Select all"]
    _pick(it, "Cut")
    assert _clip(it) == "hello"
    _value(it, "")
    _offer(it, "again")
    _right(it, 40, _row(it, 2))
    _pick(it, "Paste")
    _value(it, "again")

    # A double click on the word: the menu on it copies the selection.
    it.click(10, _row(it, 3) - 12)
    it.click(10, _row(it, 3) - 12)
    it.settle()
    _right(it, 10, _row(it, 3) - 12)
    assert rows(it) == ["Copy"]
    _pick(it, "Copy")
    assert _clip(it) == "words"

    _right(it, 400, 350)
    page_rows = ["Back", "Forward", "Reload", "", "Save page as", "", "Select all"]
    assert rows(it) == page_rows
    assert _enabled(it) == ["Reload", "Save page as", "Select all"]
    _pick(it, "Save page as")
    assert rows(it) == ["Save page as", "HTML only", "Complete"]
    it.key("esc")
    _right(it, 400, 350)
    _pick(it, "Select all")
    it.settle()
    _right(it, 10, _row(it, 3) - 12)
    assert rows(it) == ["Copy"]


def test_the_context_menu_moves_closes_and_stays_in_the_window(
    harness, context_site, tmp_path
):
    it = _context(harness, context_site, tmp_path)
    _right(it, 40, _row(it, 0))
    # A right press elsewhere moves it.
    _right(it, 400, 300)
    it.wait(lambda: rows(it)[0] == "Back")
    popup = it.browser.popup
    assert popup["x"] + 320 <= 600
    assert popup["y"] + len(rows(it)) * 26 <= 400
    it.click(20, 100)  # a click outside only closes it
    assert it.browser.popup is None
    it.run(0.2)
    assert it.browser.title == "Menu"
    _right(it, 40, _row(it, 0))
    it.key("esc")
    assert it.browser.popup is None
    _right(it, 40, _row(it, 0))
    it.move(500, 390)  # over the page, not the menu
    it.wheel(1)
    assert it.browser.popup is None

    # By the keys, for the focused element.
    it.key("tab")
    it.settle()
    for name, mods in (("menu", 0), ("f10", SHIFT)):
        it.key(name, mods)
        it.wait(lambda: it.browser.popup is not None)
        assert rows(it)[0] == "Open link in new tab"
        assert it.browser.popup["current"] == 0
        it.key("esc")
    it.key("f10")
    assert rows(it)[0] == "New tab"


def test_the_arrows_in_a_menu_with_nothing_highlighted(harness, context_site, tmp_path):
    it = _context(harness, context_site, tmp_path)
    _right(it, 400, 300)
    it.key("up")
    assert it.browser.popup["current"] == len(rows(it)) - 1  # Select all
    assert it.browser.popup["top"] == 0
    it.key("esc")
    _right(it, 400, 300)
    it.key("down")
    assert rows(it)[it.browser.popup["current"]] == "Reload"
    it.key("esc")
    # Nothing to choose at all: the list stays as it is.
    _right(it, 40, _row(it, 4))
    for option in it.browser.popup["options"]:
        option["disabled"] = True
    for name in ("down", "up"):
        it.key(name)
        assert (it.browser.popup["current"], it.browser.popup["top"]) == (-1, 0)


def test_saves_the_page_with_ctrl_s_and_the_menu(harness, server, tmp_path):
    folder = tmp_path / "dl"
    html = [("Content-Type", "text/html")]
    body = b"<title>Keep me</title><link rel=stylesheet href=a.css><p>x"
    server.reply("/", body, headers=html)
    server.reply("/a.css", b"p{}", headers=[("Content-Type", "text/css")])
    it = harness(server.url + "/", downloads=folder)
    browser = it.browser
    it.wait(lambda: browser.title == "Keep me")
    it.settle()

    it.key("s", CONTROL)
    assert rows(it) == ["Save page as", "HTML only", "Complete"]
    assert browser.popup["current"] == 2  # Chrome's default
    it.key("esc")
    assert browser.popup is None

    it.key("s", CONTROL)
    it.key("up")
    it.key("return")
    it.wait(lambda: browser.message.startswith("Saved "))
    assert browser.message == f"Saved Keep me.html to {folder}"
    assert (folder / "Keep me.html").read_bytes() == body
    assert not (folder / "Keep me_files").exists()

    # The menu, with the last answer chosen; this time with its files.
    it.key("f10")
    at = rows(it).index("Save page as")
    for _ in range(at):
        it.key("down")
    it.key("right")
    assert browser.popup["current"] == 1
    it.key("down")
    it.key("return")
    it.wait(lambda: (folder / "Keep me (1).html").exists())
    assert (folder / "Keep me (1)_files" / "a.css").exists()
    assert browser.save_choice == "complete"
    entries = browser.downloads.list()
    assert [e["page"] for e in entries] == [True, True]
    it.key("j", CONTROL)
    it.key("down")
    it.key("return")
    offered = {o["label"]: o["disabled"] for o in browser.popup["options"]}
    assert offered["Pause"] is True
    assert offered["Retry"] is True


def test_a_page_that_cannot_be_saved_says_so(harness, tmp_path):
    it = harness("about:blank", downloads=tmp_path / "dl")
    it.wait(lambda: not it.browser.loading)
    it.settle()
    it.key("s", CONTROL)
    it.key("return")
    it.wait(lambda: it.browser.message == "This page cannot be saved")
    assert not (tmp_path / "dl").exists()

    assert it.browser.page_frame["width"] == 600


# Scroll 3: the window shows a scroll before the engine draws it (ADR 0051)


@pytest.fixture
def striped(tmp_path, monkeypatch):
    """A tall page of 20 px stripes, each a grey of its own, under a fixed bar."""
    stripes = "".join(
        f'<div style="height:20px;background:rgb({n},{n},{n})"></div>'
        for n in range(20, 220)
    )
    (tmp_path / "s.html").write_text(
        "<!doctype html><title>S</title><body style='margin:0'>"
        "<div style='position:fixed;top:0;left:0;width:100px;height:30px;"
        "background:rgb(240,240,240)'></div>" + stripes
    )
    (tmp_path / "t.html").write_text(
        "<!doctype html><title>T</title><body style='margin:0;background:#000'>"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _grey(it: Harness, x: int, y: int) -> int:
    """The grey at ``(x, y)`` of the page's area."""
    return it.screen.pixel(MARGIN + x, MARGIN + it.browser._page_top() + y)[0]


def _view_height(it: Harness) -> int:
    return view_of(it.browser.page_frame)[3]


def test_a_scroll_is_shown_before_its_frame(harness, striped):
    it = harness("s.html", pages=Slow(0.5))
    it.settle()
    assert _grey(it, 300, 0) == 20
    assert _grey(it, 10, 0) == 240
    it.move(300, 100)
    it.wheel(1)
    # Committed, and the engine has not answered.
    assert it.browser.tab.busy
    assert it.browser.page_frame["scroll_y"] == 0
    assert _grey(it, 300, 0) == 20 + 53 // 20
    assert _grey(it, 300, 7) == 20 + (53 + 7) // 20
    # The fixed bar stays, and leaves nothing behind where it was moved to.
    assert _grey(it, 10, 0) == 240
    assert _grey(it, 10, 29) == 240
    assert _grey(it, 10, 31) == 20 + (53 + 31) // 20
    # The frame holds more than the view: real pixels at the bottom.
    height = _view_height(it)
    assert _grey(it, 300, height - 1) == 20 + (53 + height - 1) // 20
    assert it.browser.shown_position() == (0.0, 53.0)
    it.settle()
    assert it.browser.page_frame["scroll_y"] == 53
    assert _grey(it, 300, 0) == 22
    assert _grey(it, 300, height - 1) == 20 + (53 + height - 1) // 20


def test_what_is_past_the_margins_is_the_canvas_until_drawn(harness, striped):
    it = harness("s.html", pages=Slow(0.5))
    it.settle()
    it.move(300, 100)
    it.wheel(30)  # further than the margins reach
    assert it.browser.tab.busy
    assert _grey(it, 300, _view_height(it) - 1) == 255
    assert _grey(it, 10, 0) == 240
    it.settle()
    assert _grey(it, 300, 100) == 20 + (30 * 53 + 100) // 20


def test_margins_are_drawn_when_idle(harness, striped):
    it = harness("s.html")
    it.settle()
    frame = it.browser.page_frame
    assert frame["height"] > _view_height(it)
    assert view_of(frame)[1] == 0  # at the top of the page, all below
    it.move(300, 100)
    it.wheel(20)
    it.settle()
    frame = it.browser.page_frame
    assert view_of(frame)[1] > 0


def test_frames_keep_coming_while_the_user_keeps_scrolling(harness, striped):
    it = harness("s.html", pages=Slow(0.3))
    it.settle()
    frames: list[float] = []
    original = it.browser.on_page_frame

    def seen(tab, frame):
        if frame is not None:
            frames.append(it.browser.loop.time())
        original(tab, frame)

    it.browser.on_page_frame = seen
    it.move(300, 100)
    start = it.browser.loop.time()
    while it.browser.loop.time() - start < 2.0:
        it.wheel(1)  # one every 50 ms
    assert len([t for t in frames if t - start < 2.0]) >= 3
    it.settle()
    assert it.browser.page_frame["scroll_y"] == it.browser.shown_position()[1]


def test_nothing_moves_the_next_page_or_another_tab(harness, striped):
    it = harness("s.html", pages=Slow(0.3))
    it.settle()
    it.move(300, 100)
    it.wheel(3)
    it.browser.open("t.html")  # while the frame for the scroll is on its way
    it.settle()
    assert it.browser.page_frame["scroll_y"] == 0
    assert _grey(it, 300, 100) == 0
    it.browser.new_tab()
    it.browser.open("s.html")
    it.settle()
    it.wheel(1)
    it.browser.show_tab(0)
    it.settle()
    assert _grey(it, 300, 100) == 0
    it.browser.show_tab(1)
    it.settle()
    assert it.browser.page_frame["scroll_y"] == 53
    assert _grey(it, 300, 0) == 22


def test_a_press_on_what_is_not_drawn_does_nothing(harness, striped):
    it = harness("s.html", pages=Slow(0.5))
    it.settle()
    it.move(300, 100)
    it.wheel(30)  # past the margins: nothing drawn there
    height = _view_height(it)
    it.move(300, BAR_HEIGHT + height - 5)
    assert not it.browser._page_drawn()
    it.button(True)
    assert it.browser._pressed is None
    it.button(False)
    it.settle()
    assert it.browser._page_drawn()


def test_a_drag_of_the_bar_moves_the_page_at_once(harness, striped):
    it = harness("s.html", pages=Slow(0.5))
    it.settle()
    it.move(it.browser.window.width - 6, BAR_HEIGHT + 3)
    it.button(True)
    it.move(it.browser.window.width - 6, BAR_HEIGHT + 100)
    assert it.browser.tab.busy
    assert it.browser.shown_position()[1] > 500
    assert _grey(it, 300, 0) != 20
    it.button(False)
    it.settle()
    assert it.browser.page_frame["scroll_y"] == it.browser.shown_position()[1]


def test_only_the_painting_of_a_stale_render_is_cut_short(harness, striped):
    it = harness("s.html")
    it.settle()
    worker = it.browser.page_worker
    worker._rendering = 7
    worker.interrupt()
    event = SimpleNamespace(work="layout")
    worker.progress(event)  # what layout made is kept
    with pytest.raises(ProgressCancelled):
        worker.progress(SimpleNamespace(work="paint"))
    worker._rendering = 0
    worker.progress(SimpleNamespace(work="paint"))  # the render is over


def test_a_render_is_stopped_only_when_its_place_is_out_of_view(harness, striped):
    it = harness("s.html", pages=Slow(0.5))
    it.settle()
    it.move(300, 100)
    stopped = []
    it.browser.page_worker.interrupt = lambda: stopped.append(True)
    it.wheel(1)
    it.wheel(1)  # still in view
    assert not stopped
    it.wheel(20)
    assert stopped
    it.settle()


def test_the_view_never_goes_back_while_a_slow_render_is_said(harness, striped):
    # Over half a second the status says the render is slow, which starts
    # renders of its own.
    it = harness("s.html", pages=Slow(0.6))
    it.settle()
    it.move(300, 100)
    seen = [0.0]
    for _ in range(40):
        it.wheel(1)
        seen.append(it.browser.shown_position()[1])
    it.settle()
    assert seen == sorted(seen)
    assert it.browser.page_frame["scroll_y"] == it.browser.shown_position()[1]


class _LongExtension(Slow):
    """Extensions paint for seconds, reporting as they go."""

    def __init__(self) -> None:
        super().__init__(0.0)
        self.cut = self.extending = 0

    def __call__(self, progress):
        factory, why = _factories(False, "light")[0](progress)

        def make(*args):
            page = factory(*args)
            draw = page.frame_pixels

            def frame_pixels(width, height, *rest, **options):
                if options.get("extend"):
                    self.extending += 1
                    end = time.monotonic() + 8.0
                    try:
                        while time.monotonic() < end:
                            progress(ProgressEvent("step", "paint", 1, None, None))
                            time.sleep(0.01)
                    except ProgressCancelled:
                        self.cut += 1
                        raise
                return draw(width, height, *rest, **options)

            return Page(page, frame_pixels)

        return make, why


def test_a_click_does_not_wait_for_an_extension(harness, striped):
    (striped / "l.html").write_text(
        "<!doctype html><title>L</title><body style='margin:0'>"
        "<a href=t.html style='display:block;height:2000px'>on</a>"
    )
    pages = _LongExtension()
    it = harness("l.html", pages=pages)
    it.wait(lambda: pages.extending)
    started = time.monotonic()
    it.click(100, BAR_HEIGHT + 100)
    it.wait(lambda: it.browser.title == "T")
    assert time.monotonic() - started < 4.0
    assert pages.cut == 1
    assert it.browser.tab.lost is False


def test_a_scroll_cuts_an_extension(harness, striped):
    pages = _LongExtension()
    it = harness("s.html", pages=pages)
    it.wait(lambda: pages.extending)
    started = time.monotonic()
    it.move(300, 100)
    it.wheel(30)  # past what is held: needs a frame
    it.wait(lambda: it.browser.page_frame["scroll_y"] > 0)
    assert time.monotonic() - started < 4.0
    assert pages.cut >= 1
