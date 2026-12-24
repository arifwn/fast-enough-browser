"""Capability detection, against a pseudo-terminal that answers or does not."""

import os
import threading
import time

import pytest

from fastenough.ui.term.capabilities import color_depth, detect
from fastenough.ui.term.input import KeyEvent

pytestmark = pytest.mark.skipif(os.name != "posix", reason="needs a pseudo-terminal")


@pytest.mark.parametrize(
    ("env", "tty", "expected"),
    [
        ({"TERM": "xterm"}, True, "16"),
        ({"TERM": "xterm-256color"}, True, "256"),
        ({"TERM": "xterm", "COLORTERM": "truecolor"}, True, "truecolor"),
        ({"TERM": "xterm-direct"}, True, "truecolor"),
        ({"TERM": "xterm", "COLORTERM": "24bit", "NO_COLOR": "1"}, True, "none"),
        ({"TERM": "xterm", "NO_COLOR": ""}, True, "16"),
        ({"TERM": "dumb"}, True, "none"),
        ({"TERM": "xterm"}, False, "none"),
        ({}, True, "none"),
    ],
)
def test_color_depth(env, tty, expected):
    assert color_depth(env, tty, platform="linux") == expected


def test_windows_without_term():
    assert color_depth({}, True, platform="win32") == "truecolor"


def answer(pty, *pieces, typed=b""):
    """A thread playing the terminal: after the last query, reply in pieces."""

    def run():
        pty.read_until(b"\x1b[c")
        if typed:
            pty.send(typed)
        for piece in pieces:
            pty.send(piece)
            time.sleep(0.02)

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def run(pty, *pieces, typed=b"", env=None, **options):
    thread = answer(pty, *pieces, typed=typed)
    options.setdefault("timeout", 10)
    try:
        return detect(
            pty.slave,
            pty.slave,
            env={"TERM": "xterm-256color"} if env is None else env,
            **options,
        )
    finally:
        thread.join()


def test_kitty_like_terminal(pty):
    before = pty.attributes()
    result = run(
        pty,
        b"\x1bP>|kitty(0.40.0)\x1b\\\x1b_Gi=31;",  # split in the middle
        b"OK\x1b\\\x1b[?0u\x1b[?2026;2$y\x1b[6;20;10",
        b"t\x1b[?62;4c",
        typed=b"j",
        render="pixels",
    )
    found = result.capabilities
    assert found.name == "kitty(0.40.0)"
    assert found.images == "kitty"
    assert found.render == "pixels"
    assert found.depth == "256"
    assert found.cell_size == (10, 20)
    assert found.synchronized
    assert found.kitty_keyboard
    assert result.events == (KeyEvent("j", "j"),)
    assert pty.attributes() == before
    assert b"\x1b_Gi=31" in pty.data
    pty.read()
    assert pty.data.endswith(b"\r\x1b[2K")


@pytest.mark.parametrize(
    ("replies", "env", "images"),
    [
        (b"\x1b[?62;4;22c", None, "sixel"),
        (b"\x1b[?4;22c", None, "halfblocks"),  # 4 there is the device class
        (b"\x1b[?62;22c", {"TERM": "xterm", "TERM_PROGRAM": "iTerm.app"}, "iterm2"),
        (b"\x1bP>|WezTerm 1\x1b\\\x1b[?62c", None, "iterm2"),
        (b"\x1b_Gi=31;ENOTSUPPORTED\x1b\\\x1b[?62c", None, "halfblocks"),
        (b"\x1b[?62;4c", {"TERM": "xterm", "TMUX": "x"}, "halfblocks"),
        (b"\x1b[?62;4c", {"TERM": "xterm", "NO_COLOR": "1"}, "sixel"),
        (b"\x1b[?62c", {"TERM": "xterm", "NO_COLOR": "1"}, "ascii"),
    ],
)
def test_protocols(pty, replies, env, images):
    assert run(pty, replies, env=env).capabilities.images == images


@pytest.mark.parametrize("term", ["screen-256color", "linux"])
def test_no_graphics_query_where_it_may_be_printed(pty, term):
    run(pty, b"\x1b[?62c", env={"TERM": term})
    assert b"\x1b_G" not in pty.data


def test_overrides(pty):
    result = run(
        pty,
        b"\x1b[?62;4c",
        env={"TERM": "xterm", "NO_COLOR": "1", "TMUX": "x"},
        color="truecolor",
        images="kitty",
        render="pixels",
    )
    found = result.capabilities
    assert (found.depth, found.images, found.render) == (
        "truecolor",
        "kitty",
        "pixels",
    )


def test_pixels_need_a_protocol(pty):
    result = run(pty, b"\x1b[?62c", render="pixels")
    assert result.capabilities.render == "text"
    assert not result.capabilities.synchronized
    assert not result.capabilities.kitty_keyboard


def test_cell_size_from_the_window(pty):
    pty.resize(10, 40, xpixels=360, ypixels=170)
    assert run(pty, b"\x1b[?62c").capabilities.cell_size == (9, 17)


def test_silent_terminal(pty):
    before = pty.attributes()
    start = time.monotonic()
    found = detect(pty.slave, pty.slave, env={"TERM": "xterm"}, timeout=0.2)
    assert 0.2 <= time.monotonic() - start < 2
    assert found.capabilities.images == "halfblocks"
    assert found.capabilities.cell_size == (8, 16)
    assert found.capabilities.depth == "16"
    assert not found.events
    assert pty.attributes() == before


def test_garbage_and_a_flood_end_at_the_timeout(pty):
    stop = threading.Event()

    def flood():
        pty.read_until(b"\x1b[c")
        while not stop.is_set():
            pty.send(b"\x1b]0;" + b"x" * 100)
            time.sleep(0.01)

    thread = threading.Thread(target=flood)
    thread.start()
    try:
        start = time.monotonic()
        detect(pty.slave, pty.slave, env={"TERM": "xterm"}, timeout=0.2)
        assert time.monotonic() - start < 2
    finally:
        stop.set()
        thread.join()


def test_no_queries_without_a_terminal():
    read, write = os.pipe()
    try:
        found = detect(read, write, env={"TERM": "xterm"}).capabilities
        assert (found.depth, found.images) == ("none", "ascii")
        os.set_blocking(read, False)
        with pytest.raises(BlockingIOError):
            os.read(read, 1)
    finally:
        os.close(read)
        os.close(write)


def test_dumb_terminal_is_not_asked(pty):
    found = detect(pty.slave, pty.slave, env={"TERM": "dumb"}).capabilities
    assert found.images == "ascii"
    assert pty.read() == b""


@pytest.mark.parametrize("option", ["color", "images", "render"])
def test_unknown_choice(option):
    with pytest.raises(ValueError, match=option):
        detect(**{option: "nope"})
