"""Box positions that depend on ``direction``, and alignment that overflows.

Every expected number was read from Chrome 158.
"""

from __future__ import annotations

import pytest

from fastenough import dom
from fastenough.renderer import Page


def _boxes(html):
    document = dom.parse(f"<!DOCTYPE html><style>body {{ margin: 0 }}</style>{html}")
    root = Page(document, viewport_width=1000).layout()
    found = []
    stack = [root]
    while stack:
        box = stack.pop()
        stack.extend(reversed(box.children))
        element = box.element
        if element is not None and "t" in element.class_list:
            rect = box.border_box
            found.append((rect.x, rect.y, rect.width))
    return found


def _item(width, style=""):
    return (
        f'<div class=t style="width:{width}px;height:10px;flex-shrink:0;{style}"></div>'
    )


@pytest.mark.parametrize("dir_", ["ltr", "rtl"])
@pytest.mark.parametrize("flow", ["row", "row-reverse"])
@pytest.mark.parametrize(
    ("keyword", "side"),
    [
        ("left", "left"),
        ("right", "right"),
        ("start", "start"),
        ("end", "end"),
        ("flex-start", "main-start"),
        ("flex-end", "main-end"),
    ],
)
def test_flex_row_justify_content(dir_, flow, keyword, side):
    rtl = dir_ == "rtl"
    reverse = flow == "row-reverse"
    at_right = {
        "left": False,
        "right": True,
        "start": rtl,
        "end": not rtl,
        "main-start": rtl ^ reverse,
        "main-end": not (rtl ^ reverse),
    }[side]
    html = (
        f'<div style="display:flex;width:100px;direction:{dir_};'
        f'flex-direction:{flow};justify-content:{keyword}">{_item(30)}</div>'
    )
    assert _boxes(html)[0][0] == (70 if at_right else 0)


@pytest.mark.parametrize("keyword", ["start", "end", "left", "right"])
def test_grid_rtl_content_and_self_alignment(keyword):
    at_right = keyword in ("start", "right")
    content = (
        '<div style="display:grid;width:100px;direction:rtl;'
        f'grid-template-columns:30px;justify-content:{keyword}">{_item(30)}</div>'
    )
    assert _boxes(content)[0][0] == (70 if at_right else 0)
    itself = (
        '<div style="display:grid;width:100px;direction:rtl">'
        f"{_item(30, f'justify-self:{keyword}')}</div>"
    )
    assert _boxes(itself)[0][0] == (70 if at_right else 0)


def test_grid_rtl_item_with_a_width_starts_at_the_right():
    html = f'<div style="display:grid;width:100px;direction:rtl">{_item(30)}</div>'
    assert _boxes(html)[0][0] == 70


def test_grid_rtl_auto_margins_overflow_to_the_left():
    html = (
        '<div style="display:grid;width:100px;direction:rtl;'
        f'grid-template-columns:40px">{_item(50, "margin:0 auto")}</div>'
    )
    assert _boxes(html)[0][0] == 50


@pytest.mark.parametrize(
    ("outer", "inner", "x"),
    [("ltr", "rtl", 0), ("rtl", "ltr", 70), ("rtl", "rtl", 70), ("ltr", "ltr", 0)],
)
def test_the_containing_blocks_direction_decides_the_ignored_margin(outer, inner, x):
    html = (
        f'<div style="width:100px;direction:{outer}">{_item(30, f"direction:{inner}")}'
        "</div>"
    )
    assert _boxes(html)[0][0] == x


@pytest.mark.parametrize(
    ("html", "body", "xs"),
    [
        ("dir=rtl style=width:300px", "", (700, 700)),
        # The direction of body counts for the whole page.
        ("style=width:300px", "dir=rtl", (700, 700)),
        ("", "dir=rtl style=width:300px", (0, 700)),
        # The root's own margins used to be dropped.
        ("style='width:300px;margin:0 auto'", "", (350, 350)),
        ("style='width:300px;margin:0 0 0 40px'", "", (40, 40)),
    ],
)
def test_the_root_element_is_placed_in_the_viewport(html, body, xs):
    document = dom.parse(
        f"<!DOCTYPE html><html {html}><style>body {{ margin: 0 }}</style>"
        f"<body {body}><p>x</p>"
    )
    root = Page(document, viewport_width=1000).layout()
    assert (root.border_box.x, root.children[0].border_box.x) == xs


@pytest.mark.parametrize(
    ("justify", "flow", "x"),
    [
        # "safe center" when it overflows, and safe means start, which is not
        # the main-start edge of a reversed row.
        ("space-around", "row", [0, 60]),
        ("space-evenly", "row", [0, 60]),
        ("space-between", "row", [0, 60]),
        ("safe end", "row", [0, 60]),
        ("space-around", "row-reverse", [60, 0]),
        ("safe center", "row-reverse", [60, 0]),
        ("center", "row", [-10, 50]),
        ("flex-start", "row-reverse", [40, -20]),
    ],
)
def test_overflowing_flex_alignment(justify, flow, x):
    html = (
        f'<div style="display:flex;width:100px;flex-direction:{flow};'
        f'justify-content:{justify}">{_item(60)}{_item(60)}</div>'
    )
    assert [box[0] for box in _boxes(html)] == x


def test_start_margin_in_a_reversed_cross_axis():
    html = (
        '<div style="display:flex;width:100px;flex-flow:column wrap-reverse;'
        f'align-items:flex-end">{_item(30, "margin-left:9px")}</div>'
    )
    assert _boxes(html)[0][0] == 9


@pytest.mark.parametrize("columns", ["auto auto", "1fr 1fr", "1fr 10px"])
@pytest.mark.parametrize("style", ["", "min-width:0", "overflow:hidden"])
def test_grid_track_is_not_narrower_than_a_fixed_width_item(columns, style):
    # Grid 2 §11.5: only a width that depends on the grid area goes down to
    # the automatic minimum size. The items used to overlap.
    html = (
        f'<div style="display:grid;width:60px;grid-template-columns:{columns}">'
        f"{_item(50, style)}{_item(50, style)}</div>"
    )
    assert [box[0] for box in _boxes(html)] == [0, 50]
