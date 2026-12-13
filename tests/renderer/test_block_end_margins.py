"""Floats, margins and fixed heights at the end of a block.

The positions were measured in Chrome 158.
"""

from __future__ import annotations

import pytest

from fastenough import dom, renderer
from fastenough.renderer.fonts.bitmap import load_spleen_font

_FLOAT = "<div id=f style='float: left; width: 20px; height: 13px'></div>"
_BLOCK = "<div style='height: 13px'></div>"


def _y_and_height(html: str) -> dict[str, tuple[float, float]]:
    page = renderer.Page(
        dom.parse(f"<!DOCTYPE html><style>body {{ margin: 0 }}</style>{html}")
    )
    found = {}
    stack = [page.layout()]
    while stack:
        box = stack.pop()
        read = getattr(box.element, "get_attribute", None)
        if read is not None and read("id"):
            rect = box.border_box
            found.setdefault(read("id"), (rect.y, rect.height))
        stack.extend(box.children)
    return found


@pytest.mark.parametrize(
    ("style", "y"),
    [
        ("padding: 5px", 18.0),
        ("border-bottom: 5px solid", 13.0),
        ("height: 100px", 13.0),
        ("min-height: 100px", 13.0),
    ],
)
def test_float_at_the_end_of_a_box(style, y) -> None:
    """The float waited for the next margin, and got a position below the
    padding or the fixed height."""
    boxes = _y_and_height(f"<div style='{style}'>{_BLOCK}{_FLOAT}</div>")
    assert boxes["f"] == (y, 13.0)


# With a float in the page, the other of the two block layout passes runs.
@pytest.mark.parametrize("extra", ["", f"<div>{_FLOAT}</div>"])
def test_min_height_keeps_the_last_margin_inside(extra) -> None:
    boxes = _y_and_height(
        "<div id=a style='min-height: 50px'>"
        f"<div style='height: 13px; margin-bottom: 30px'></div></div>"
        f"<div id=b style='height: 5px'></div>{extra}"
    )
    assert boxes["a"] == (0.0, 50.0)
    assert boxes["b"] == (50.0, 5.0)


@pytest.mark.parametrize("extra", ["", f"<div>{_FLOAT}</div>"])
def test_margins_through_empty_children_move_the_parent(extra) -> None:
    boxes = _y_and_height(
        f"<div id=a style='min-height: 50px'><p style='margin: 16px 0'></p></div>{extra}"
    )
    assert boxes["a"] == (16.0, 50.0)


@pytest.mark.parametrize("height", [12, 16, 24, 32, 64])
def test_fonts_have_common_punctuation(height) -> None:
    """The 12px font has no dashes, curly quotes or ellipsis of its own."""
    font = load_spleen_font(height)
    for char in (
        "\u2010\u2011\u2013\u2014\u2018\u2019\u201c\u201d\u201e\u2026\u2212\u202f\u2009"
    ):
        assert font.glyph(ord(char)) is not font.replacement_glyph, hex(ord(char))
    if height == 12:
        assert font.glyph(0x2014).rows != font.glyph(0x2D).rows
