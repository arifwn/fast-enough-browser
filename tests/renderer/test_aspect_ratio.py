"""``aspect-ratio`` (step 6c-4b, phase 2): the sizes Chrome 158 gives, measured
in a 400px wide block with a monospace font of 20px/30px (the numbers of
DejaVu Sans Mono), through the same measurer ``test_inline_css`` uses.
"""

from __future__ import annotations

import math

import pytest

from fastenough import css, dom, renderer
from fastenough.renderer.backends.text import TextBackend
from fastenough.renderer.fonts.metrics import TextMetrics, text_cell_width

GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
BASE = "<!DOCTYPE html><style>body{margin:0;font:20px/30px monospace}</style>"


class Fixed:
    def measure_width(self, text, style):
        return text_cell_width(text) * style["font-size"] * 1233 / 2048

    def space_width(self, style):
        return style["font-size"] * 1233 / 2048

    def font_metrics(self, style):
        size = style["font-size"]
        ascent = float(int(size * 0.928 + 0.5))
        descent = float(int(size * 0.236 + 0.5))
        x = float(int(size * 0.546 + 0.5))
        return TextMetrics(
            self.space_width(style), ascent + descent, ascent, descent, x
        )

    def line_height(self, style):
        height = style["line-height"]
        if height == "normal":
            metrics = self.font_metrics(style)
            return metrics.ascent + metrics.descent
        if isinstance(height, css.values.Number):
            return height.value * style["font-size"]
        return float(height)

    def snap_inline(self, px):
        return px

    def snap_block(self, px):
        return px


def boxes(root):
    stack = [root]
    while stack:
        box = stack.pop()
        yield box
        stack.extend(reversed(box.children))


def rect(inner, width=400, measurer=None):
    """``(x, y, width, height)`` of the border box of ``#t``."""
    measurer = measurer or Fixed()
    html = BASE + f"<div style='width:{width}px;position:relative' id=w>{inner}</div>"
    page = renderer.Page(dom.parse(html), measurer=measurer)
    root = page.layout(width=float(width), measurer=measurer)
    for box in boxes(root):
        element = box.element
        if (
            element is not None
            and element.get_attribute("id") == "t"
            and getattr(box, "pseudo_element", None) is None
        ):
            r = box.border_box
            return tuple(round(v, 2) for v in (r.x, r.y, r.width, r.height))
    return None


CASES = [
    # From the review of 6c-4b: absolutely positioned boxes take the ratio
    # height from the width they get, also without a content minimum.
    (
        "<div id=t style='position:absolute;width:100px;aspect-ratio:2;overflow:hidden'>ab</div>",
        (0.0, 0.0, 100.0, 50.0),
    ),
    (
        "<div id=t style='position:absolute;aspect-ratio:2;padding:7px 2px;box-sizing:border-box'>abcdefgh ij</div>",
        (0.0, 0.0, 136.45, 68.23),
    ),
    # ``auto && <ratio>`` sizes the content box whatever ``box-sizing`` says.
    (
        "<div id=t style='width:200px;aspect-ratio:auto 2;padding:10px;box-sizing:border-box'></div>",
        (0.0, 0.0, 200.0, 110.0),
    ),
    # ``max-width`` caps a minimum carried over from ``min-height``, and
    # ``min-width`` beats a maximum carried over from ``max-height``.
    (
        "<div id=t style='aspect-ratio:16/9;max-width:20px;min-height:90px;box-sizing:border-box;padding:3px'>ab</div>",
        (0.0, 0.0, 20.0, 90.0),
    ),
    (
        "<div id=t style='display:inline-block;aspect-ratio:2;min-width:90px;max-height:20px'>ab</div>",
        (0.0, 0.0, 90.0, 20.0),
    ),
    # The ratio gives the min-content width when the height is definite.
    (
        "<div id=t style='aspect-ratio:2;width:min-content;height:150px;padding:3px'>ab cd</div>",
        (0.0, 0.0, 306.0, 156.0),
    ),
    ("<div id=t style='width:200px;aspect-ratio:2'></div>", (0.0, 0.0, 200.0, 100.0)),
    ("<div id=t style='aspect-ratio:16/9'></div>", (0.0, 0.0, 400.0, 225.0)),
    (
        "<div id=t style='width:200px;aspect-ratio:2;padding:10px'></div>",
        (0.0, 0.0, 220.0, 120.0),
    ),
    (
        "<div id=t style='width:200px;aspect-ratio:2;padding:10px;box-sizing:border-box'></div>",
        (0.0, 0.0, 200.0, 100.0),
    ),
    (
        "<div id=t style='width:100px;aspect-ratio:1'><div style='height:300px'></div></div>",
        (0.0, 0.0, 100.0, 300.0),
    ),
    (
        "<div id=t style='width:100px;aspect-ratio:1;overflow:hidden'><div style='height:300px'></div></div>",
        (0.0, 0.0, 100.0, 100.0),
    ),
    (
        "<div id=t style='width:100px;aspect-ratio:1;min-height:0'><div style='height:300px'></div></div>",
        (0.0, 0.0, 100.0, 100.0),
    ),
    ("<div id=t style='height:100px;aspect-ratio:2'></div>", (0.0, 0.0, 200.0, 100.0)),
    (
        "<div id=t style='float:left;height:100px;aspect-ratio:2'></div>",
        (0.0, 0.0, 200.0, 100.0),
    ),
    (
        "<div id=t style='display:inline-block;height:50px;aspect-ratio:3'></div>",
        (0.0, 0.0, 150.0, 50.0),
    ),
    (
        "<div id=t style='position:absolute;top:0;left:0;height:40px;aspect-ratio:2'></div>",
        (0.0, 0.0, 80.0, 40.0),
    ),
    (
        "<div id=t style='position:absolute;top:0;left:0;right:0;aspect-ratio:4'></div>",
        (0.0, 0.0, 400.0, 100.0),
    ),
    (
        "<div id=t style='aspect-ratio:1;max-width:100px'></div>",
        (0.0, 0.0, 100.0, 100.0),
    ),
    (
        "<div id=t style='width:200px;aspect-ratio:1;max-height:50px'></div>",
        (0.0, 0.0, 200.0, 50.0),
    ),
    ("<div id=t style='aspect-ratio:1;max-height:50px'></div>", (0.0, 0.0, 50.0, 50.0)),
    (
        "<div id=t style='aspect-ratio:1;min-height:150px;width:100px'></div>",
        (0.0, 0.0, 100.0, 150.0),
    ),
    ("<div id=t style='aspect-ratio:2;height:50%'></div>", (0.0, 0.0, 400.0, 200.0)),
    (
        "<div id=t style='aspect-ratio:auto 2;width:100px'></div>",
        (0.0, 0.0, 100.0, 50.0),
    ),
    ("<div id=t style='aspect-ratio:0/1;width:100px'></div>", (0.0, 0.0, 100.0, 0.0)),
    ("<div id=t style='aspect-ratio:1/0;width:100px'></div>", (0.0, 0.0, 100.0, 0.0)),
    (
        "<div id=t style='width:200px;height:max-content;aspect-ratio:1'></div>",
        (0.0, 0.0, 200.0, 200.0),
    ),
    (
        "<div style='display:flex'><div id=t style='width:50px;aspect-ratio:1'></div><div style='height:120px;width:10px'></div></div>",
        (0.0, 0.0, 50.0, 120.0),
    ),
    (
        "<div style='display:flex;height:100px'><div id=t style='aspect-ratio:2'></div></div>",
        (0.0, 0.0, 200.0, 100.0),
    ),
    (
        "<div style='display:flex'><div id=t style='flex:1;aspect-ratio:4'></div></div>",
        (0.0, 0.0, 400.0, 100.0),
    ),
    (
        "<div style='display:flex;flex-direction:column'><div id=t style='aspect-ratio:3'></div></div>",
        (0.0, 0.0, 400.0, 133.33),
    ),
    (
        "<div style='display:grid;grid-template-columns:100px 200px'><div id=t style='aspect-ratio:1'></div><div style='aspect-ratio:2'></div></div>",
        (0.0, 0.0, 100.0, 100.0),
    ),
    (
        "<div style='display:grid;grid-template-columns:100px 200px'><div style='aspect-ratio:1'></div><div id=t style='aspect-ratio:2'></div></div>",
        (100.0, 0.0, 200.0, 100.0),
    ),
    (
        "<div style='display:grid;grid-template-columns:100px;grid-auto-rows:20px'><div id=t style='aspect-ratio:1'></div></div>",
        (0.0, 0.0, 100.0, 100.0),
    ),
    (
        "<img id=t style='width:100px;aspect-ratio:2' src='{GIF}'>",
        (0.0, 0.0, 100.0, 50.0),
    ),
    (
        "<img id=t style='width:100px;aspect-ratio:auto 3' src='{GIF}'>",
        (0.0, 0.0, 100.0, 100.0),
    ),
    (
        "<img id=t width=200 height=100 style='width:100px;height:auto'>",
        (0.0, 0.0, 100.0, 50.0),
    ),
    ("<img id=t width=200 height=100 style='height:auto'>", (0.0, 0.0, 200.0, 100.0)),
    (
        "<table><tr><td id=t style='width:100px;aspect-ratio:1'>x</td></tr></table>",
        (0.0, 0.0, 102.0, 32.0),
    ),
]


@pytest.mark.parametrize(("markup", "expected"), CASES)
def test_sizes_match_chrome(markup, expected):
    got = rect(markup.replace("{GIF}", GIF))
    assert got is not None
    assert got[2:] == pytest.approx(expected[2:], abs=0.01)
    if "position:absolute" in markup or "<table" not in markup:
        assert got[:2] == pytest.approx(expected[:2], abs=0.01)


def test_intrinsic_sizes_use_the_ratio():
    # A shrink-to-fit parent is as wide as the ratio says its child is.
    got = rect(
        "<div id=t style='display:inline-block'>"
        "<div style='height:50px;aspect-ratio:3'></div></div>"
    )
    assert got is not None
    assert got[2] == pytest.approx(150.0)
    got = rect(
        "<div id=t style='float:left'><div style='aspect-ratio:2;min-height:30px'>"
        "</div></div>"
    )
    assert got is not None
    assert got[2] == pytest.approx(60.0)


def test_text_mode_keeps_the_ratio_of_the_snapped_width():
    page = renderer.Page(
        dom.parse(
            "<style>body{margin:0}</style>"
            "<div style='width:80px;aspect-ratio:2;background:#ccc'></div>x"
        )
    )
    root = page.layout(width=640.0, measurer=renderer.fonts.metrics.CellMeasurer())
    box = next(
        b
        for b in boxes(root)
        if b.element is not None
        and b.element.get_attribute("style")
        == "width:80px;aspect-ratio:2;background:#ccc"
    )
    # 80px is 10 cells; half of that is 40px, 2.5 rows, which snaps to whole rows.
    assert box.border_box.width == 80.0
    assert box.border_box.height % 16.0 == 0.0
    grid = TextBackend(columns=40).render(page)
    assert grid.to_string()


@pytest.mark.parametrize(
    "ratio", ["1e300/1", "1/1e300", "1e300/1e-300", "1e-300/1e300", "0/0", "1e308/1"]
)
def test_huge_and_tiny_ratios_stay_finite(ratio):
    for markup in (
        f"<div id=t style='width:100px;aspect-ratio:{ratio}'></div>",
        f"<div id=t style='height:100px;aspect-ratio:{ratio}'></div>",
        f"<div id=t style='aspect-ratio:{ratio}'></div>",
        f"<div id=t style='display:inline-block;height:9px;aspect-ratio:{ratio}'></div>",
        f"<div id=t style='position:absolute;height:9px;aspect-ratio:{ratio}'></div>",
        f"<div style='display:flex;height:9px'><div id=t style='aspect-ratio:{ratio}'></div></div>",
        f"<div style='display:grid'><div id=t style='aspect-ratio:{ratio}'></div></div>",
    ):
        got = rect(markup)
        assert got is not None
        assert all(abs(v) < 1e8 and not math.isnan(v) for v in got), (markup, got)


def test_nested_ratio_boxes_do_not_recurse():
    depth = 3000
    html = "<div style='aspect-ratio:2'>" * depth + "</div>" * depth
    page = renderer.Page(dom.parse(BASE + html), measurer=Fixed())
    assert page.layout(width=400.0, measurer=Fixed()) is not None
