"""A page drawn at a scale is drawn at the device size (scroll 1)."""

from __future__ import annotations

import pytest

from fastenough import dom, renderer
from fastenough.renderer.backends import _transform
from fastenough.renderer.backends._page_scale import scale_commands
from fastenough.renderer.display_list import (
    DrawLine,
    DrawText,
    DrawTextClip,
    FontSpec,
    PushTransform,
    TextShadow,
)
from fastenough.renderer.geometry import Point
from fastenough.renderer.vector import Transform

PAGE = """<!doctype html><style>
body { margin: 8px; font-size: 16px }
p { text-shadow: 1px 1px 2px red; letter-spacing: 1px }
.c { background: linear-gradient(red, blue); -webkit-background-clip: text;
     color: transparent }
.m { transform: translate(1px, 3px) }
</style><p>Some <u>underlined</u> and <b>bold</b> <i>words</i> \u4e2d</p>
<p class=c>clipped</p><p class=m>moved</p>
"""


def _paint(html: str, scale: float, width: int = 200, height: int = 120):
    page = renderer.Page(dom.parse(html), viewport_width=width)
    target = renderer.RasterBackend(round(width * scale), round(height * scale))
    page.paint(target, scale=scale)
    return target


def _pixels(target) -> list[bytes]:
    data, w = bytes(target.rgba), target.width * 4
    return [data[y * w : (y + 1) * w] for y in range(target.height)]


@pytest.mark.parametrize("scale", [1.25, 1.5, 1.75, 2.0, 3.0])
def test_nothing_is_resampled(scale, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("a page without transforms was resampled")

    monkeypatch.setattr(_transform, "resample", fail)
    _paint(PAGE, scale)


@pytest.mark.parametrize(
    ("size", "key", "scale", "drawn", "zoom"),
    [
        (16, "spleen-8x16@1", 2.0, "spleen-16x32@1", 1.0),
        (16, "spleen-8x16@1", 1.5, "spleen-12x24@1", 1.0),
        (12, "spleen-6x12@1", 2.0, "spleen-12x24@1", 1.0),
        (48, "spleen-12x24@2", 2.0, "spleen-16x32@3", 1.0),
        (16, "spleen-8x16@1", 1.25, "spleen-8x16@1", 1.25),
        (16, "spleen-8x16@1", 1.75, "spleen-8x16@1", 1.75),
    ],
)
def test_bitmap_font_at_the_device_size(size, key, scale, drawn, zoom):
    cmd = DrawText(Point(3.0, 20.0), "x", FontSpec(size, 400, "normal", key), (0,) * 4)
    scaled = scale_commands([cmd], scale)[0]
    assert (scaled.font.key, scaled.font.zoom) == (drawn, zoom)
    assert scaled.font.size == size * scale
    assert scaled.origin == Point(3.0 * scale, 20.0 * scale)


def test_every_length_of_text_and_lines_scales():
    font = FontSpec(10.0, 400, "normal", "a-font")
    shadow = (TextShadow(Point(1.0, 2.0), 3.0, (0, 0, 0, 255)),)
    text = DrawText(Point(1.0, 2.0), "a", font, (0, 0, 0, 255), 1.0, shadow)
    line = DrawLine(Point(1.0, 2.0), Point(5.0, 2.0), 1.0, (0, 0, 0, 255), "solid")
    clip = DrawTextClip((), (text,))
    t, li, c = scale_commands([text, line, clip], 2.0)
    assert (t.font.size, t.letter_spacing, t.shadows[0].blur) == (20.0, 2.0, 6.0)
    assert t.shadows[0].offset == Point(2.0, 4.0)
    assert (li.start, li.end, li.thickness) == (Point(2, 4), Point(10, 4), 2.0)
    assert c.mask[0] == t


def test_a_css_move_stays_on_whole_device_pixels():
    moved = scale_commands([PushTransform(Transform.translate(1.0, 3.0))], 1.5)[0]
    assert (moved.matrix.e, moved.matrix.f) == (2.0, 4.0)
    turned = scale_commands([PushTransform(Transform(0, 1, -1, 0, 3, 0))], 1.5)[0]
    assert turned.matrix == Transform(0, 1, -1, 0, 4.5, 0)


def test_bitmap_text_at_a_fraction_keeps_hard_edges_and_the_layout():
    html = "<body style='margin:0'><p style='margin:0'>HHHHHHHHHH</p>"
    one = _paint(html, 1.0, 100, 20)
    other = _paint(html, 1.25, 100, 20)
    colors = {bytes(other.rgba[i : i + 4]) for i in range(0, len(other.rgba), 4)}
    assert colors == {b"\xff\xff\xff\xff", b"\x00\x00\x00\xff"}

    def right_edge(target):
        return max(
            x for row in _pixels(target) for x in range(target.width) if row[x * 4] == 0
        )

    assert abs(right_edge(other) - right_edge(one) * 1.25) <= 2


@pytest.mark.parametrize("scale", [0.5, 0.67, 0.8])
def test_bitmap_strokes_stay_below_scale_one(scale):
    # Each stroke of an H is at least a device pixel, so the two stems and the
    # bar are all there.
    page = renderer.Page(dom.parse("<body style='margin:0'>H"))
    target = renderer.RasterBackend(40, 40)
    page.paint(target, scale=scale)
    image = target.to_image()
    dark = {
        (i % image.width, i // image.width)
        for i in range(image.width * image.height)
        if image.rgba[i * 4] < 128
    }
    columns = sorted({x for x, _ in dark})
    heights = [sum(x == column for x, _ in dark) for column in columns]
    assert max(heights) >= 3  # a stem
    assert len(columns) >= 3  # both stems and the bar between them
