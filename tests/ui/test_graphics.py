"""Images over the screen, and the terminal layer's signal and stall cases."""

import base64
import os
import re
import signal
import subprocess
import sys
import textwrap
import time

import pytest

from fastenough.renderer.geometry import Rect
from fastenough.renderer.images import Image
from fastenough.ui.term.graphics import Picture, pixel_page
from fastenough.ui.term.output import Frame, Screen, write_all

pytest.importorskip("termios")

RED = Image(4, 4, bytes((255, 0, 0, 255)) * 16)
BLUE = Image(4, 4, bytes((0, 0, 255, 255)) * 16)


def picture(row=1, column=2, image=RED, rows=2, columns=4):
    return Picture(row, column, rows, columns, image, Rect(0, 0, 4, 4))


def screen_on(pty, protocol):
    screen = Screen(pty.slave, depth="none", graphics=protocol, cell_size=(2, 4))
    screen.enter()
    pty.read()
    return screen


def drawn(pty, screen, pictures, text="x"):
    frame = Frame(8, 20)
    frame.put(0, 0, text)
    screen.draw(frame, None, pictures)
    return pty.read()


def test_kitty_sends_an_image_once_and_places_it_again(pty):
    screen = screen_on(pty, "kitty")
    data = drawn(pty, screen, [picture()])
    assert data.count(b"\x1b_Ga=t,") == 1
    assert re.search(rb"\x1b\[2;3H\x1b_Ga=p,i=1,c=4,r=2,C=1", data)
    moved = drawn(pty, screen, [picture(row=3)])
    assert b"a=t," not in moved
    assert b"\x1b_Ga=d,d=a" in moved
    assert b"\x1b[4;3H\x1b_Ga=p,i=1" in moved
    assert b"a=p" not in drawn(pty, screen, [picture(row=3)], "y")
    other = drawn(pty, screen, [picture(image=BLUE)])
    assert b"a=d,d=I,i=1," in other
    assert b"i=2" in other
    assert b"a=d,d=a" in drawn(pty, screen, [])
    screen.leave()


def test_kitty_leaving_deletes_the_images(pty):
    screen = screen_on(pty, "kitty")
    drawn(pty, screen, [picture()])
    screen.leave()
    data = pty.read()
    assert data.index(b"a=d,d=A") < data.index(b"\x1b[?1049l")


@pytest.mark.parametrize(
    ("protocol", "start"),
    [("sixel", b"\x1bP"), ("iterm2", b"\x1b]1337;File=inline=1")],
)
def test_pixels_are_drawn_again_and_cleared_when_they_move(pty, protocol, start):
    screen = screen_on(pty, protocol)
    assert b"\x1b[2;3H" + start in drawn(pty, screen, [picture()])
    # A row that the image does not cover: nothing to redraw.
    assert start not in drawn(pty, screen, [picture()], "y")
    frame = Frame(8, 20)
    frame.put(0, 0, "y")
    frame.put(2, 10, "z")
    screen.draw(frame, None, [picture()])
    data = pty.read()
    assert b"\x1b[2J" not in data
    assert data.index(b"z") < data.index(start)
    moved = drawn(pty, screen, [picture(row=4)])
    assert moved.index(b"\x1b[2J") < moved.index(b"\x1b[5;3H" + start)
    assert b"\x1b[2J" in drawn(pty, screen, [])
    screen.leave()


def test_pictures_are_cut_at_the_frame_edges(pty):
    screen = screen_on(pty, "iterm2")
    data = drawn(pty, screen, [picture(row=6, column=18, rows=4, columns=4)])
    assert b"\x1b[7;19H\x1b]1337;File=inline=1;" in data
    assert b"width=2;height=2;" in data
    png = base64.b64decode(data.split(b"preserveAspectRatio=0:")[1].split(b"\x07")[0])
    assert png[16:24] == (2).to_bytes(4) + (2).to_bytes(4)
    assert b"1337" not in drawn(pty, screen, [picture(row=9)])
    screen.leave()


def test_sixel_stays_off_the_last_line(pty):
    screen = screen_on(pty, "sixel")
    drawn(pty, screen, [picture(row=6, rows=4)])
    assert screen.graphics.shown[0].rows == 1
    screen.leave()


def test_a_terminal_that_stops_reading_is_given_up_on():
    read, write = os.pipe()
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            write_all(write, b"x" * (1 << 22), timeout=0.2)
        assert time.monotonic() - started < 3
        assert os.get_blocking(write)
    finally:
        os.close(read)
        os.close(write)


def test_drawing_gives_up_and_restores(pty):
    before = pty.attributes()
    screen = Screen(pty.slave, depth="none", write_timeout=0.2)
    stopped = []
    screen.on_stall = lambda: stopped.append(True)
    screen.enter()
    frame = Frame(1000, 2000)
    for row in range(frame.rows):
        frame.put(row, 0, "é" * frame.columns)
    screen.draw(frame)
    assert stopped == [True]
    assert not screen.active
    assert pty.attributes() == before


_DETECT = """
    import sys
    from fastenough.ui.term import capabilities
    print("ready", file=sys.stderr, flush=True)
    found = capabilities.detect(0, 1, timeout=30)
"""


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT"])
def test_a_signal_during_detection_restores_the_terminal(pty, name):
    before = pty.attributes()
    child = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(_DETECT)],
        stdin=pty.slave,
        stdout=pty.slave,
        stderr=subprocess.PIPE,
    )
    try:
        pty.read_until(b"\x1b[c")
        assert pty.attributes() != before
        child.send_signal(getattr(signal, name))
        child.wait(10)
    finally:
        child.kill()
        child.stderr.close()
    assert child.returncode != 0
    assert pty.attributes() == before


def test_enter_typed_before_detection_is_enter(pty):
    pty.send(b"a\r")
    code = textwrap.dedent(
        """
        import sys
        from fastenough.ui.term import capabilities
        found = capabilities.detect(0, 1, timeout=0.3)
        print([e.name for e in found.events], file=sys.stderr)
        """
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        stdin=pty.slave,
        stdout=pty.slave,
        stderr=subprocess.PIPE,
        timeout=20,
        check=True,
    )
    assert done.stderr.decode().strip() == "['a', 'enter']"


def test_a_page_as_pixels_carries_its_caret():
    white = bytes((255, 255, 255, 255)) * (8 * 8)
    top, bottom = pixel_page(white, (8, 8), 1, 0, (2, 4), [3, 2, 1, 4])
    assert [(p.row, p.rows, p.columns) for p in (top, bottom)] == [
        (1, 1, 4),
        (2, 1, 4),
    ]
    black = [
        (row, i // 4 % 8, i // 4 // 8)
        for row, part in enumerate((top, bottom))
        for i in range(0, len(part.image.rgba), 4)
        if part.image.rgba[i] == 0
    ]
    assert black == [(0, 3, 2), (0, 3, 3), (1, 3, 0), (1, 3, 1)]


def test_a_page_as_pixels_is_not_stretched_over_its_cells():
    data = bytes(range(3 * 3 * 4))
    _, bottom = pixel_page(data, (3, 3), 0, 0, (2, 2))
    assert (bottom.image.width, bottom.image.height) == (4, 2)
    last = data[24:36] + data[32:36]
    assert bottom.image.rgba == last * 2


def _rows_of(values):
    """A page one cell wide, with a row of cells of each colour."""
    return b"".join(bytes((value, value, value, 255)) * (8 * 16) for value in values)


def _page(values, held):
    rgba = _rows_of(values)
    return pixel_page(rgba, (8, 16 * len(values)), 0, 0, (8, 16), held=held)


def test_a_scrolled_row_is_placed_again_in_kitty_without_its_pixels(pty):
    screen = screen_on(pty, "kitty")
    held = {}
    first = drawn(pty, screen, _page([10, 20, 30, 40], held))
    assert first.count(b"a=t,") == 4
    assert re.findall(rb",p=(\d+),", first) == [b"1", b"2", b"3", b"4"]
    second = drawn(pty, screen, _page([20, 30, 40, 50], held))
    assert second.count(b"a=t,") == 1  # the row that came into view
    assert second.count(b"a=p,") == 4
    assert second.count(b"a=d,d=I") == 1  # the row that left


@pytest.mark.parametrize("protocol", ["sixel", "iterm2"])
def test_only_rows_that_changed_are_drawn_again(pty, protocol):
    screen = screen_on(pty, protocol)
    start = b"\x1bPq" if protocol == "sixel" else b"\x1b]1337"
    start = b"\x1bP0;1;0q" if protocol == "sixel" else start
    held = {}
    assert drawn(pty, screen, _page([10, 10, 30, 40], held)).count(start) == 4
    again = drawn(pty, screen, _page([10, 30, 40, 50], held))
    assert b"\x1b[2J" not in again
    assert again.count(start) == 3  # the first row looks the same


def frame_of(image, *, erase=False, **place):
    return Picture(
        image=image,
        source=Rect(0, 0, 4, 4),
        animated=True,
        erase=erase,
        **{"row": 1, "column": 2, "rows": 2, "columns": 4, **place},
    )


@pytest.mark.parametrize("protocol", ["sixel", "iterm2"])
def test_a_new_frame_is_drawn_over_the_old_without_clearing(pty, protocol):
    screen = screen_on(pty, protocol)
    base = picture(row=0, column=0, rows=6, columns=20)
    drawn(pty, screen, [base])
    first = drawn(pty, screen, [base, frame_of(RED)])
    second = drawn(pty, screen, [base, frame_of(BLUE)])
    for output in (first, second):
        assert b"\x1b[2J" not in output
        # The frame's picture only: not the one under it.
        assert b"\x1b[1;1H" not in output
        assert b"\x1b[2;3H" in output
    # Without the frames the screen is cleared and drawn again.
    assert b"\x1b[2J" in drawn(pty, screen, [picture(row=2)])
    screen.leave()


def test_a_picture_over_a_redrawn_one_goes_on_top_again(pty):
    screen = screen_on(pty, "sixel")
    base = picture(row=0, column=0, rows=6, columns=20)
    over = frame_of(RED, row=4, column=8)
    drawn(pty, screen, [base, over])
    # A row under the lower picture only is written.
    output = drawn(pty, screen, [base, over], text="y")
    assert output.index(b"\x1b[1;1H") < output.rindex(b"\x1b[5;9H")
    screen.leave()


def test_a_transparent_frame_erases_the_last_one(pty):
    screen = screen_on(pty, "sixel")
    drawn(pty, screen, [frame_of(RED)])
    output = drawn(pty, screen, [frame_of(BLUE, erase=True)], text="x")
    # The rows under it are written again, which wipes their pixels.
    assert b"\x1b[2;1H" in output
    assert b"\x1b[1;1H" not in output
    screen.leave()


def test_kitty_places_the_new_frame_before_deleting_the_old(pty):
    under = Image(4, 4, bytes((0, 255, 0, 255)) * 16)
    screen = screen_on(pty, "kitty")
    base = picture(row=0, column=0, rows=6, columns=20, image=under)
    drawn(pty, screen, [base])
    drawn(pty, screen, [base, frame_of(RED)])
    output = drawn(pty, screen, [base, frame_of(BLUE)])
    assert output.index(b"a=p,i=3") < output.index(b"a=d,d=I,i=2")
    assert b"a=d,d=a," not in output
    assert b"i=1," not in output
    screen.leave()
