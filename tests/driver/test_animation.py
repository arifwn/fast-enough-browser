"""Animated images through the page session, here and in an engine process."""

import base64
import sys
from pathlib import Path

import pytest

from fastenough.driver.page import PageSession
from fastenough.renderer import TextGrid
from fastenough.renderer import page as page_module
from fastenough.sandbox import SandboxPages
from fastenough.utils.progress import ProgressCancelled

URL = "http://h/page"
RED, GREEN, BLUE = range(3)


@pytest.fixture(
    params=[
        "in-process",
        pytest.param(
            "sandbox",
            marks=[
                pytest.mark.slow,
                pytest.mark.skipif(
                    sys.platform != "linux", reason="no sandbox on this system"
                ),
            ],
        ),
    ]
)
def session(request):
    pages = None
    if request.param == "sandbox":
        pages = SandboxPages()
        if not pages.report().sufficient:
            pages.close()
            pytest.skip("no sufficient lock here")

    def make(html):
        headers = [("Content-Type", "text/html")]
        body = [html.encode()]
        if pages is None:
            return PageSession(URL, 200, headers, body)
        return pages(URL, 200, headers, body, lambda url: None)

    yield make
    if pages is not None:
        pages.close()


@pytest.fixture
def img(make_gif):
    def tag(colors=(RED, GREEN), delays=10, loops=0, size=64, style=""):
        data = make_gif(8, 8, list(colors), delays=delays, loops=loops)
        source = base64.b64encode(data).decode()
        return (
            f'<img src="data:image/gif;base64,{source}" width={size} '
            f'height={size} style="{style}">'
        )

    return tag


DATA = Path(__file__).parent.parent / "renderer" / "data"


def pixels_of(rgba):
    return {bytes(rgba[at : at + 4]) for at in range(0, len(rgba), 4)}


@pytest.mark.parametrize(
    ("name", "mime"),
    [("webp/anim/rgb.webp", "image/webp"), ("apng/rgb.apng", "image/png")],
    ids=["webp", "apng"],
)
def test_animated_webp_and_apng_play(session, name, mime):
    source = base64.b64encode((DATA / name).read_bytes()).decode()
    page = session(f'<img src="data:{mime};base64,{source}" width=64 height=64>')
    colours = [b"\xff\x00\x00\xff", b"\x00\xff\x00\xff", b"\x00\x00\xff\xff"]
    dumped = page.frame_pixels(100, 100, full_page=True)["rgba"]
    assert [c in pixels_of(dumped) for c in colours] == [True, False, False]
    frame = page.frame_pixels(100, 100)
    page.advance_animations(0)
    for number in (1, 2, 0):
        step = page.advance_animations(100)
        assert step["next_ms"] == 100
        frame["rgba"] = patched(frame, step)
        present = pixels_of(frame["rgba"])
        assert [c in present for c in colours] == [i == number for i in range(3)]


def apply(grid, step, start=0):
    """Write the runs of a step into cell data."""
    for (row, column), cells in zip(step["segments"], step["rows"], strict=True):
        grid["rows"][row][column : column + len(cells)] = cells


def test_no_animation_no_step(session):
    page = session("<p>still")
    page.frame_cells(40, 10)
    assert page.advance_animations(100) == {
        "changed": False,
        "next_ms": None,
        "patches": [],
        "segments": [],
        "images": [],
        "rows": [],
    }


def test_cells_are_patched_and_equal_a_frame(session, img):
    page = session(f"<p><a href=x>{img()}</a><p>under")
    frame = page.frame_cells(40, 10)
    first = page.advance_animations(0)
    assert not first["changed"]
    assert first["next_ms"] == 100
    step = page.advance_animations(100)
    assert step["changed"]
    assert step["next_ms"] == 100
    assert step["rows"]
    apply(frame, step)
    again = page.frame_cells(40, 10)
    # Two frames of the same view have equal cells.
    assert TextGrid.from_data(frame).rows == TextGrid.from_data(again).rows


def test_the_focus_ring_stays_on_the_patched_cells(session, img):
    page = session(f"<a href=x>{img()}</a>")
    page.frame_cells(40, 10)
    page.key("Tab")
    frame = page.frame_cells(40, 10)
    assert any(cell[3] & 16 for row in frame["rows"] for cell in row)
    page.advance_animations(0)
    apply(frame, page.advance_animations(100))
    again = page.frame_cells(40, 10)
    assert TextGrid.from_data(frame).rows == TextGrid.from_data(again).rows


def test_the_pictures_of_the_view_follow(session, img):
    page = session(img())
    frame = page.frame_cells(40, 10, graphics=True)
    page.advance_animations(0)
    step = page.advance_animations(100)
    (picture,) = step["images"]
    assert picture["image"] == 0
    assert picture["rgba"] != frame["images"][0]["rgba"]
    assert page.advance_animations(0)["images"] == []


def patched(frame, step):
    rgba = bytearray(frame["rgba"])
    stride = frame["width"] * 4
    for patch in step["patches"]:
        width = patch["width"] * 4
        for line in range(patch["height"]):
            at = (patch["y"] + line) * stride + patch["x"] * 4
            rgba[at : at + width] = patch["rgba"][line * width : (line + 1) * width]
    return bytes(rgba)


@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_pixels_are_patched_and_equal_a_frame(session, img, scale):
    page = session(f"<p>text<p>{img((RED, GREEN, BLUE))}{img((RED, GREEN, BLUE))}")
    frame = page.frame_pixels(300, 200, scale=scale)
    page.advance_animations(0)
    for _ in range(3):
        step = page.advance_animations(100)
        assert len(step["patches"]) == 2
        assert all(p["width"] < 64 * scale + 4 for p in step["patches"])
        frame["rgba"] = patched(frame, step)
        again = page.frame_pixels(300, 200, scale=scale)
        assert again["damage"] == []
        assert again["rgba"] == frame["rgba"]


def test_an_image_out_of_view_costs_nothing(session, img):
    page = session(f"<div style='height:2000px'></div>{img()}<p>end")
    page.frame_cells(40, 10)
    assert page.advance_animations(100)["next_ms"] is None
    page.frame_pixels(300, 200)
    assert page.advance_animations(100) == page.advance_animations(100)
    # Scrolled to, it starts.
    page.frame_pixels(300, 200, scroll_y=2000.0)
    assert page.advance_animations(0)["next_ms"] == 100
    assert page.advance_animations(100)["patches"]
    # And scrolled away it is not drawn, however long.
    page.frame_pixels(300, 200, scroll_y=0.0)
    step = page.advance_animations(150)
    assert (step["changed"], step["next_ms"]) == (False, None)
    # It went on meanwhile.
    page.frame_pixels(300, 200, scroll_y=2000.0)
    assert page.advance_animations(0)["next_ms"] == 50


def test_a_finished_animation_stops_the_clock(session, img):
    page = session(img(loops=None))
    page.frame_cells(40, 10)
    page.advance_animations(0)
    assert page.advance_animations(100)["next_ms"] == 100
    assert page.advance_animations(100)["next_ms"] is None


def test_a_rebuilt_page_goes_on_where_it_was(session, img):
    page = session(f"<input type=checkbox><p>{img((RED, GREEN, BLUE))}")
    page.frame_pixels(300, 200)
    page.advance_animations(0)
    page.advance_animations(100)
    shown = page.frame_pixels(300, 200)["rgba"]
    wider = page.frame_pixels(320, 200)
    assert page.advance_animations(0)["next_ms"] == 100
    green = b"\x00\xff\x00\xff"
    assert green in shown
    assert green in wider["rgba"]


def test_a_dump_shows_the_first_frame(session, img):
    page = session(img())
    pixels = page.frame_pixels(300, 200, full_page=True)["rgba"]
    assert b"\xff\x00\x00\xff" in pixels
    assert b"\x00\xff\x00\xff" not in pixels


def test_only_a_step_decodes_and_a_stopped_decode_is_not_retried(img, monkeypatch):
    calls = []

    def stopped(*args, **kwargs):
        calls.append(kwargs.get("max_frames"))
        raise ProgressCancelled

    page = PageSession(URL, 200, [("Content-Type", "text/html")], img().encode())
    page.frame_cells(40, 10)
    page.frame_pixels(300, 200)
    page.advance_animations(0)
    monkeypatch.setattr(page_module, "decode_image", stopped)
    with pytest.raises(ProgressCancelled):
        page.advance_animations(100)
    page.frame_pixels(300, 200)
    page.frame_cells(40, 10)
    page.frame_cells(40, 10, scroll_row=1)
    assert len(calls) == 1
