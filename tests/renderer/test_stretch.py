"""``stretch`` and ``-webkit-fill-available`` (step 6c-4b, phase 3): the boxes Chrome 158 gives, measured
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
        "<div id=t style='display:inline-block;width:stretch;margin:0 10px;padding:5px;border:2px solid'>x</div>",
        (10.0, 0.0, 380.0, 44.0),
    ),
    (
        "<div id=t style='display:inline-block;width:-webkit-fill-available;box-sizing:border-box;margin:0 10px;padding:5px;border:2px solid'>x</div>",
        (10.0, 0.0, 380.0, 44.0),
    ),
    (
        "<div id=t style='float:left;width:stretch;margin-left:30px'>x</div>",
        (30.0, 0.0, 370.0, 30.0),
    ),
    (
        "<div id=t style='position:absolute;width:stretch;left:20px;margin-right:10px;top:0'>x</div>",
        (20.0, 0.0, 370.0, 30.0),
    ),
    (
        "<div style='display:flex'><div id=t style='width:stretch;flex:none'>x</div><div>yy</div></div>",
        (0.0, 0.0, 400.0, 30.0),
    ),
    (
        "<div style='display:flex'><div id=t style='flex-basis:stretch;flex-shrink:0'>x</div></div>",
        (0.0, 0.0, 400.0, 30.0),
    ),
    (
        "<div style='display:grid;grid-template-columns:200px'><div id=t style='width:stretch;justify-self:start;margin-left:20px'>x</div></div>",
        (20.0, 0.0, 180.0, 30.0),
    ),
    (
        "<table id=t style='width:stretch;margin:0 10px'><tr><td>x</td></tr></table>",
        (10.0, 0.0, 380.0, 36.0),
    ),
    ("<input id=t style='width:stretch;margin:0 5px'>", (5.0, 7.0, 390.0, 21.0)),
    (
        "<div style='width:100px'><div id=t style='min-width:stretch;width:20px'>x</div></div>",
        (0.0, 0.0, 100.0, 30.0),
    ),
    (
        "<div id=t style='display:inline-block;max-width:stretch;width:900px'>x</div>",
        (0.0, 0.0, 400.0, 30.0),
    ),
    (
        "<div style='height:200px;border:1px solid'><div id=t style='height:stretch;margin:10px 0;padding:5px'></div></div>",
        (1.0, 11.0, 398.0, 180.0),
    ),
    (
        "<div style='height:200px;border:1px solid'><div id=t style='height:stretch;margin:10px 0;padding:5px;box-sizing:border-box'></div></div>",
        (1.0, 11.0, 398.0, 180.0),
    ),
    (
        # The margins take no room from the size, yet the box keeps them: the
        # collapsed margin moves both boxes down.
        "<div style='height:200px'><div id=t style='height:stretch;margin:10px 0;padding:5px'></div></div>",
        (0.0, 10.0, 400.0, 200.0),
    ),
    (
        "<div style='height:200px'><div id=t style='display:inline-block;height:stretch;margin:16px;border:2px solid'>x</div></div>",
        (16.0, 16.0, 16.04, 168.0),
    ),
    (
        "<div style='height:200px'><div id=t style='float:left;width:50px;height:stretch;margin:10px 0;padding:5px'></div></div>",
        (0.0, 10.0, 60.0, 180.0),
    ),
    (
        "<div><div id=t style='min-height:stretch;margin:5px'>x</div></div>",
        (5.0, 5.0, 390.0, 30.0),
    ),
    (
        "<div style='height:200px;border:1px solid'><div style='height:30px'></div><div id=t style='height:stretch'>x</div></div>",
        (1.0, 31.0, 398.0, 200.0),
    ),
    (
        "<div style='height:200px;position:relative'><div id=t style='position:absolute;top:20px;height:stretch;margin-bottom:5px'>x</div></div>",
        (0.0, 20.0, 12.05, 175.0),
    ),
    (
        "<div style='height:200px;display:grid;align-items:start'><div id=t style='height:stretch'>x</div></div>",
        (0.0, 0.0, 400.0, 200.0),
    ),
    (
        "<div style='height:200px;display:flex'><div id=t style='height:stretch;width:20px;align-self:flex-start;margin-top:10px'>x</div></div>",
        (0.0, 10.0, 20.0, 190.0),
    ),
    (
        "<div style='height:200px'><div id=t style='height:stretch;max-height:50px'></div></div>",
        (0.0, 0.0, 400.0, 50.0),
    ),
    (
        "<div style='height:100px'><div id=t style='min-height:stretch'></div></div>",
        (0.0, 0.0, 400.0, 100.0),
    ),
    ("<div id=t style='height:stretch'>x</div>", (0.0, 0.0, 400.0, 30.0)),
]


@pytest.mark.parametrize(("markup", "expected"), CASES)
def test_boxes_match_chrome(markup, expected):
    got = rect(markup)
    assert got is not None
    assert got == pytest.approx(expected, abs=0.02)


def test_the_keywords_parse_where_chrome_accepts_them():
    for prop in (
        "width",
        "height",
        "min-width",
        "min-height",
        "max-width",
        "max-height",
        "flex-basis",
        "inline-size",
        "block-size",
        "min-inline-size",
        "max-block-size",
    ):
        for keyword in ("stretch", "-webkit-fill-available"):
            assert css.properties.parse_declaration(prop, keyword), (prop, keyword)
        for bad in ("-moz-available", "fit-content(10px)", "stretch 1px"):
            assert css.properties.parse_declaration(prop, bad) is None, (prop, bad)
    assert css.properties.parse_declaration("width", "STRETCH") == {"width": "stretch"}
    assert css.properties.parse_declaration("width", "-webkit-fill-available") == {
        "width": "-webkit-fill-available"
    }


def test_serialization_keeps_the_written_keyword():
    for keyword in ("stretch", "-webkit-fill-available"):
        longhands = css.properties.parse_declaration("width", keyword)
        assert css.serialize.serialize_specified("width", longhands["width"]) == keyword


def test_text_mode_snaps_a_stretched_box():
    page = renderer.Page(
        dom.parse(
            "<style>body{margin:0}</style>"
            "<div style='display:inline-block;width:stretch;margin:0 10px'>x</div>"
        )
    )
    root = page.layout(width=640.0, measurer=renderer.fonts.metrics.CellMeasurer())
    box = next(
        b
        for b in boxes(root)
        if b.element is not None
        and b.element.get_attribute("style")
        == "display:inline-block;width:stretch;margin:0 10px"
    )
    # The margins snap to cells (10px to 8px) and so does the width, which
    # leaves the margin box exactly as wide as the line.
    assert box.border_box.x == 8.0
    assert box.border_box.width == 624.0


def test_deep_nests_of_stretch_do_not_recurse_or_blow_up():
    depth = 2000
    html = (
        "<div style='width:stretch;height:stretch;margin:1px;padding:1px'>" * depth
        + "x"
        + "</div>" * depth
    )
    page = renderer.Page(dom.parse(BASE + html), measurer=Fixed())
    assert page.layout(width=400.0, measurer=Fixed()) is not None


def test_stretch_with_huge_values_stays_finite():
    got = rect(
        "<div id=t style='width:stretch;margin:0 1e9px;padding:0 1e9px;height:stretch'>x</div>"
    )
    assert got is not None
    assert all(abs(v) < 1e9 * 10 for v in got)
