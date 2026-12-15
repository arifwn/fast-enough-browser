"""Sizing keywords on flex and grid items (step 6c-4b, phase 4): the boxes Chrome
158 gives in a 100px wide container, measured
in a 400px wide block with a monospace font of 20px/30px (the numbers of
DejaVu Sans Mono), through the same measurer ``test_inline_css`` uses.
"""

from __future__ import annotations

import pytest

from fastenough import css, dom, renderer
from fastenough.renderer.fonts.metrics import TextMetrics, text_cell_width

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
    (
        "<div style='display:flex'><div id=t>xxxxxxxxxx</div></div>",
        (0.0, 0.0, 120.42, 30.0),
    ),
    (
        "<div style='display:flex'><div id=t style='min-width:min-content'>xxxxxxxxxx</div></div>",
        (0.0, 0.0, 120.42, 30.0),
    ),
    (
        "<div style='display:flex'><div id=t style='min-width:max-content'>xxx xxx xxx xxx</div></div>",
        (0.0, 0.0, 180.62, 30.0),
    ),
    (
        "<div style='display:flex'><div id=t style='min-width:fit-content'>xxx xxx xxx xxx</div></div>",
        (0.0, 0.0, 100.0, 60.0),
    ),
    (
        "<div style='display:flex'><div id=t style='width:max-content'>xxx xxx xxx xxx</div><div>y</div></div>",
        (0.0, 0.0, 87.95, 60.0),
    ),
    (
        "<div style='display:flex'><div id=t style='width:min-content;flex:none'>xxx xxx</div></div>",
        (0.0, 0.0, 36.12, 60.0),
    ),
    (
        "<div style='display:flex;width:300px'><div id=t style='max-width:min-content;flex:1'>xxx xxx</div></div>",
        (0.0, 0.0, 36.12, 60.0),
    ),
    (
        "<div style='display:flex;flex-direction:column;height:60px'><div id=t style='min-height:max-content;flex:1 1 0'>x</div></div>",
        (0.0, 0.0, 100.0, 60.0),
    ),
    (
        "<div style='display:grid;grid-template-columns:minmax(0,100px)'><div id=t style='min-width:max-content'>xxx xxx xxx xxx</div></div>",
        (0.0, 0.0, 180.62, 30.0),
    ),
    (
        "<div style='display:grid;grid-template-columns:100px'><div id=t style='width:min-content'>xxx xxx</div></div>",
        (0.0, 0.0, 36.12, 60.0),
    ),
    (
        "<div style='display:grid;grid-template-columns:1fr'><div id=t style='min-width:max-content'>xxx xxx xxx xxx</div></div>",
        (0.0, 0.0, 180.62, 30.0),
    ),
    (
        "<div style='display:grid;grid-template-columns:300px'><div id=t style='max-width:min-content'>xxx xxx</div></div>",
        (0.0, 0.0, 36.12, 60.0),
    ),
]


@pytest.mark.parametrize(("markup", "expected"), CASES)
def test_items_match_chrome(markup, expected):
    got = rect(markup, width=100)
    assert got is not None
    assert got[2:] == pytest.approx(expected[2:], abs=0.02)


def test_block_axis_keywords_stay_auto():
    for keyword in ("min-content", "max-content", "fit-content"):
        for prop in ("height", "min-height", "max-height"):
            got = rect(
                f"<div style='display:flex'><div id=t style='{prop}:{keyword}'>x</div></div>",
                width=100,
            )
            assert got is not None
            assert got[3] == pytest.approx(30.0)


def test_deep_flex_and_grid_nests_with_keywords():
    depth = 300
    html = (
        (
            "<div style='display:flex;min-width:max-content'>"
            "<div style='display:grid;max-width:min-content;width:fit-content'>"
        )
        * depth
        + "xxx xxx"
        + "</div></div>" * depth
    )
    page = renderer.Page(dom.parse(BASE + html), measurer=Fixed())
    assert page.layout(width=100.0, measurer=Fixed()) is not None
