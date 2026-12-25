"""The window browser against the fake compositor, with real engine processes."""

from __future__ import annotations

import mmap
import os
import socket
import struct
import sys
import time
from pathlib import Path

import pytest

from fastenough.ui.dump import _refuse
from fastenough.ui.loop import EventLoop
from fastenough.ui.shells.wayland import _factories
from fastenough.ui.wayland import BTN_LEFT, Connection, Display
from fastenough.ui.wayland.browser import BAR_HEIGHT, MARGIN, WaylandBrowser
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
        self.serial = 100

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
            self.send_event(callback, "done", 0)
            self.objects.pop(callback, None)
            self.send_event(1, "delete_id", callback)
        self.attached = 0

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
        pages, controls = _factories(False, "light")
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

    def key(self, name: str, mods: int = 0) -> None:
        screen = self.screen
        screen.send_event(screen.keyboard, "modifiers", 1, mods, 0, 0, 0)
        screen.send_event(screen.keyboard, "key", 2, 1, KEYS[name], 1)
        screen.send_event(screen.keyboard, "key", 3, 2, KEYS[name], 0)
        screen.send_event(screen.keyboard, "modifiers", 4, 0, 0, 0, 0)
        self.run(0.05)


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
    assert len(set(engines()) - before) == 2  # the page and the controls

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
