"""Frames and the screen, checked through a pseudo-terminal."""

import base64
import os
import re
import signal
import subprocess
import sys
import textwrap
import threading

import pytest

from fastenough.ui.term.output import (
    MAX_COPY,
    PLAIN,
    Frame,
    PosixMode,
    Screen,
    Style,
    graphemes,
    sgr,
)


def test_graphemes():
    assert graphemes("ab") == ["a", "b"]
    assert graphemes("e\u0301x") == ["e\u0301", "x"]
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    assert graphemes(family + "!") == [family, "!"]
    flags = "\U0001f1ee\U0001f1e9\U0001f1ef\U0001f1f5"
    assert graphemes(flags) == [flags[:2], flags[2:]]
    assert graphemes("\U0001f44d\U0001f3fd") == ["\U0001f44d\U0001f3fd"]
    assert max(map(len, graphemes("a" + "\u0301" * 1000))) <= 32


def test_frame_wide_characters_and_clipping():
    frame = Frame(2, 6)
    assert frame.put(0, 0, "a\u4e2db") == 4
    assert frame.text(0) == "a\u4e2db  "
    frame.put(0, 2, "x")  # cuts the wide character's right half
    assert frame.text(0) == "a xb  "
    frame.put(1, 0, "\u4e2d\u4e2d")
    frame.put(1, 1, "y")
    assert frame.text(1) == " y\u4e2d  "
    assert frame.put(0, 4, "\u4e2d\u4e2d") == 6
    assert frame.put(0, 5, "\u4e2d") == 5  # does not fit
    frame.put(0, 0, "abcdef", width=2)
    assert frame.text(0).startswith("abx")
    frame.put(0, -2, "12345")
    assert frame.text(0).startswith("345")
    frame.put(5, 0, "outside")
    frame.fill(0, 0, 9, 99, PLAIN, ".")
    assert frame.text(0) == "......"


def test_frame_replaces_controls():
    frame = Frame(1, 20)
    frame.put(0, 0, "a\x1b]52;c\x07\u202eb\x9bc\n")
    text = frame.text(0)
    assert not any(c in text for c in "\x1b\x07\x9b\n\u202e")
    assert text.startswith("a\ufffd]52;c\ufffdb\ufffdc")


@pytest.mark.parametrize(
    ("depth", "expected"),
    [
        ("truecolor", "\x1b[0;1;7;38;2;255;0;0;48;2;0;0;0m"),
        ("256", "\x1b[0;1;7;38;5;196;48;5;16m"),
        ("16", "\x1b[0;1;7;91;40m"),
        ("none", "\x1b[0;1;7m"),
    ],
)
def test_sgr_depths(depth, expected):
    style = Style(fg=(255, 0, 0), bg=(0, 0, 0), bold=True, reverse=True)
    assert sgr(style, depth) == expected


def test_enter_and_leave_restore_the_terminal(pty):
    before = pty.attributes()
    with Screen(pty.slave, mouse_motion=True, kitty_keyboard=True):
        raw = pty.attributes()
        assert raw != before
        pty.read()
        entered = pty.data
    pty.read()
    left = pty.data[len(entered) :]
    for sequence in (b"?1049h", b"?25l", b">1u", b"?1003h", b"?1006h", b"?2004h"):
        assert b"\x1b[" + sequence in entered
    assert b"\x1b[?1004h" in entered
    for sequence in (b"?1049l", b"?25h", b"<u", b"?1003l", b"?1006l", b"?2004l"):
        assert b"\x1b[" + sequence in left
    assert b"\x1b[?1004l" in left
    assert b"\x1b[?7h" in left
    assert pty.attributes() == before


def test_exception_restores_the_terminal(pty):
    before = pty.attributes()
    with pytest.raises(KeyError), Screen(pty.slave):
        raise KeyError("boom")
    pty.read()
    assert b"\x1b[?1049l" in pty.data
    assert pty.attributes() == before


def test_only_changed_lines_are_written(pty):
    with Screen(pty.slave, synchronized=True) as screen:
        assert screen.size() == (10, 40)
        frame = Frame(*screen.size())
        frame.put(0, 0, "first")
        frame.put(1, 0, "second", Style(bold=True))
        pty.read()
        screen.draw(frame)
        out = pty.read()
        assert out.startswith(b"\x1b[?2026h")
        assert out.endswith(b"\x1b[?2026l")
        assert b"first" in out
        assert b"\x1b[0;1msecond" in out

        screen.draw(frame)
        assert pty.read() == b""

        frame.put(1, 0, "SECOND")
        screen.draw(frame, cursor=(2, 3))
        out = pty.read()
        assert b"SECOND" in out
        assert b"first" not in out
        assert b"\x1b[3;4H\x1b[?25h" in out

        screen.draw(frame)  # only the cursor changed: it is hidden
        assert b"\x1b[?25l" in pty.read()

        screen.invalidate()
        screen.draw(frame)
        assert b"first" in pty.read()


def test_the_cursor_colour_follows_the_cell_under_it(pty):
    with Screen(pty.slave, cursor_color=True) as screen:
        frame = Frame(*screen.size())
        frame.fill(1, 0, 1, 10, Style(bg=(255, 255, 255)))
        frame.fill(2, 0, 1, 10, Style(bg=(20, 20, 40)))
        frame.fill(3, 0, 1, 10, Style(fg=(250, 250, 250), reverse=True))
        pty.read()
        screen.draw(frame, cursor=(1, 2))
        assert b"\x1b]12;#000000\x1b\\" in pty.read()
        screen.draw(frame, cursor=(1, 3))  # the same colour is not sent again
        assert b"\x1b]12;" not in pty.read()
        screen.draw(frame, cursor=(2, 2))
        assert b"\x1b]12;#ffffff\x1b\\" in pty.read()
        screen.draw(frame, cursor=(3, 2))  # reversed: the text colour is behind
        assert b"\x1b]12;#000000\x1b\\" in pty.read()
        screen.draw(frame, cursor=(5, 2))  # the terminal's own background
        assert b"\x1b]112\x1b\\" in pty.read()
        screen.draw(frame, cursor=(1, 2))
        pty.read()
    pty.read()
    assert b"\x1b]112\x1b\\" in pty.data.rpartition(b"\x1b]12;")[2]


def test_the_cell_under_the_cursor_in_a_plain_reversed_bar_is_unreversed(pty):
    # Reversed in the terminal's own colours, the cell's background is the
    # terminal's text colour, on which its cursor colour would vanish.
    with Screen(pty.slave) as screen:
        frame = Frame(*screen.size())
        frame.put(0, 0, "URL: abc", Style(reverse=True))
        frame.fill(1, 0, 1, 10, Style(bg=(0, 0, 0), reverse=True))
        pty.read()
        screen.draw(frame, cursor=(0, 6))
        out = pty.read()
        assert b"\x1b[0;7mURL: a\x1b[0mb\x1b[0;7mc" in out
        assert b"\x1b]112" not in out
        screen.draw(frame, cursor=(0, 7))  # the caret moves: both cells change
        out = pty.read()
        assert b"b" in out
        assert b"c" in out
        screen.draw(frame, cursor=(1, 2))  # coloured: its row is left as it is
        assert b"\x1b[2;1H" not in pty.read()


def test_no_cursor_colour_without_colours(pty):
    with Screen(pty.slave, depth="none") as screen:
        frame = Frame(*screen.size())
        frame.fill(1, 0, 1, 10, Style(bg=(255, 255, 255)))
        screen.draw(frame, cursor=(1, 2))
    pty.read()
    assert b"\x1b]12" not in pty.data
    assert b"\x1b]112" not in pty.data


def test_a_new_depth_writes_the_frame_whole_and_resets_the_cursor(pty):
    with Screen(pty.slave) as screen:
        frame = Frame(*screen.size())
        frame.fill(1, 0, 1, 10, Style(bg=(255, 255, 255)))
        screen.draw(frame, cursor=(1, 2))
        pty.read()
        screen.set_depth("none")
        assert b"\x1b]112\x1b\\" in pty.read()
        screen.draw(frame, cursor=(1, 2))
        written = pty.read()
        assert b"\x1b[2J" in written
        assert b"48;2;" not in written
        assert b"\x1b]12;" not in written
        screen.set_depth("truecolor")
        screen.draw(frame, cursor=(1, 2))
        assert b"\x1b]12;#000000" in pty.read()
        with pytest.raises(ValueError, match="depth"):
            screen.set_depth("24")


def test_wide_characters_are_placed_by_column(pty):
    with Screen(pty.slave) as screen:
        frame = Frame(*screen.size())
        frame.put(0, 0, "\u4e2dx")
        screen.draw(frame)
        assert "\u4e2d\x1b[3Gx".encode() in pty.read()


def test_bad_depth():
    with pytest.raises(ValueError, match="depth"):
        Screen(1, depth="24")


CHILD = """
    import sys
    from fastenough.ui.loop import EventLoop
    from fastenough.ui.term.output import Frame, Screen

    with EventLoop() as loop, Screen(1, 0) as screen:
        def paint(*size):
            frame = Frame(*screen.size())
            frame.put(0, 0, "size %dx%d" % (frame.rows, frame.columns))
            screen.draw(frame)

        screen.attach(loop, on_resize=paint, on_repaint=paint)
        loop.call_later(30, loop.stop)
        paint()
        loop.run()
"""


@pytest.fixture
def child(pty):
    """The script above on the pseudo-terminal, in its own process group."""
    process = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(CHILD)],
        stdin=pty.slave,
        stdout=pty.slave,
        process_group=0,
    )
    yield process
    if process.poll() is None:
        process.kill()
    process.wait()


@pytest.mark.skipif(not hasattr(signal, "SIGTSTP"), reason="POSIX job control")
def test_signals(pty, child):
    before = pty.attributes()
    end = pty.read_until(b"size 10x40")
    raw = pty.attributes()

    pty.resize(12, 50)
    child.send_signal(signal.SIGWINCH)
    end = pty.read_until(b"size 12x50", start=end)

    child.send_signal(signal.SIGTSTP)
    end = pty.read_until(b"\x1b[?1049l", start=end)
    _, status = os.waitpid(child.pid, os.WUNTRACED)
    assert os.WIFSTOPPED(status)
    assert pty.attributes() == before
    child.send_signal(signal.SIGCONT)
    end = pty.read_until(b"\x1b[?1049h", start=end)
    end = pty.read_until(b"size 12x50", start=end)
    assert pty.attributes() == raw

    child.send_signal(signal.SIGTERM)
    pty.read_until(b"\x1b[?1049l", start=end)
    assert child.wait(timeout=10) == 0
    assert pty.attributes() == before


def _copied(data):
    payloads = re.findall(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x1b\\", data)
    return [base64.b64decode(p).decode() for p in payloads]


def test_copy_writes_osc_52_of_cleaned_text(pty, monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("TMUX", raising=False)
    with Screen(pty.slave) as screen:
        pty.read()
        assert screen.copy("a\r\nb\tc\x1b]0;x\x07\x9b\udcff d")
        out = pty.read()
        assert _copied(out) == ["a\nb\tc]0;x d"]
        assert out.startswith(b"\x1b]52;c;")
        assert b"Ptmux" not in out
        mark = len(pty.data)
        assert not screen.copy("\x00\x1b")
        pty.read()
        assert len(pty.data) == mark


def test_copy_is_limited_to_whole_characters(pty, monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("TMUX", raising=False)
    with Screen(pty.slave) as screen:
        pty.read()
        start = len(pty.data)
        # More than the terminal's buffer holds: it has to be read meanwhile.
        reader = threading.Thread(target=pty.read_until, args=(b"\x1b\\", 10, start))
        reader.start()
        assert screen.copy("x" + "é" * MAX_COPY)
        reader.join()
        (text,) = _copied(pty.data[start:])
        assert text == "x" + "é" * ((MAX_COPY - 1) // 2)


def test_copy_behind_tmux_is_also_wrapped(pty, monkeypatch):
    monkeypatch.setenv("TERM", "screen")
    monkeypatch.setenv("TMUX", "/tmp/sock,1,0")
    with Screen(pty.slave) as screen:
        pty.read()
        assert screen.copy("hi")
        assert pty.read() == (
            b"\x1b]52;c;aGk=\x1b\\\x1bPtmux;\x1b\x1b]52;c;aGk=\x1b\x1b\\\x1b\\"
        )


@pytest.mark.parametrize("term", ["linux", "dumb"])
def test_no_copy_without_a_clipboard(pty, monkeypatch, term):
    monkeypatch.setenv("TERM", term)
    with Screen(pty.slave) as screen:
        pty.read()
        assert not screen.copy("hi")
    pty.read()
    assert b"\x1b]52" not in pty.data


def test_no_copy_outside_a_terminal(monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    read, write = os.pipe()
    try:
        screen = Screen(write, mode=PosixMode(write))
        assert not screen.copy("hi")  # not entered
        screen.active = True
        assert not screen.copy("hi")  # not a terminal
        os.set_blocking(read, False)
        with pytest.raises(BlockingIOError):
            os.read(read, 1)
    finally:
        os.close(read)
        os.close(write)
