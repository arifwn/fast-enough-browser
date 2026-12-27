"""The window's scroll bars."""

from __future__ import annotations

import pytest

from fastenough.ui.wayland._compose import Canvas
from fastenough.ui.wayland._scrollbar import bars


def test_bars_only_in_the_strips_the_page_has():
    args = 600, 400, 1.0, (900, 900), (0, 0)
    assert bars(*args, (False, False)) == []
    (down,) = bars(*args, (True, False))
    assert down.vertical
    assert down.view == 400
    # With both, neither runs into the corner.
    down, across = bars(*args, (True, True))
    assert not across.vertical
    assert (down.view, across.view) == (388, 588)


@pytest.mark.parametrize("zoom", [1.0, 1.5])
def test_the_thumb_and_the_scroll_position(zoom):
    (bar,) = bars(600, 400, zoom, (600 / zoom, 4000), (0, 0), (True, False))
    assert bar.start == 0
    assert bar.length == pytest.approx(400 * 400 / zoom / 4000)
    end = bar.scroll_at(10_000)
    assert end == pytest.approx(4000 - 400 / zoom)
    (bar,) = bars(600, 400, zoom, (600 / zoom, 4000), (0, end), (True, False))
    assert bar.start + bar.length == pytest.approx(400)
    assert bar.scroll_at(bar.start) == pytest.approx(end)
    assert bar.scroll_at(-5) == 0
    assert bar.hit(599, 0)
    assert not bar.hit(580, 0)


def test_a_long_page_keeps_a_thumb_that_can_be_taken():
    (bar,) = bars(600, 400, 1.0, (600, 10_000_000), (0, 0), (True, False))
    assert bar.length == 24


def test_shading_keeps_alpha_and_the_clip():
    canvas = Canvas(20, 20, (0, 0, 0, 0), 0, (255, 255, 255))
    canvas.begin()
    canvas.clip = 0, 0, 20, 5
    canvas.shade(10, 0, 4, 10)
    assert canvas.pixels[(2 * 20 + 11) * 4 :][:4] != b"\xff\xff\xff\xff"
    assert canvas.pixels[(2 * 20 + 11) * 4 + 3] == 255
    assert canvas.pixels[(7 * 20 + 11) * 4 :][:4] == b"\xff\xff\xff\xff"
