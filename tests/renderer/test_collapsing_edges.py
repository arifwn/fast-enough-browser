"""Where a box is whose margins collapse through it, and what it holds.

The positions were measured in Chrome 158.
"""

from __future__ import annotations

import pytest

from fastenough import dom, renderer

_K = "<div style='height: 7px'></div>"
_A = "<div id=a style='position: absolute; width: 30px; height: 9px'></div>"
_F = "<div id=f style='float: left; width: 30px; height: 9px'></div>"
_N = "<div id=n style='height: 7px'></div>"
# A float in the page makes the other of the two block layout passes run.
_EXTRA = "<div style='float: right; width: 3px; height: 3px'></div>"


def _tops(body: str, doctype: str = "<!DOCTYPE html>") -> dict[str, float]:
    page = renderer.Page(
        dom.parse(
            f"{doctype}<style>body {{ margin: 0; font-size: 10px }}</style>{body}"
        )
    )
    tops = {}
    stack = [page.layout()]
    while stack:
        box = stack.pop()
        read = getattr(box.element, "get_attribute", None)
        if read is not None and read("id"):
            tops.setdefault(read("id"), box.border_box.y)
        stack.extend(box.children)
    return tops


@pytest.mark.parametrize("extra", ["", _EXTRA], ids=["no-float", "float"])
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # The end margin of an empty box does not move its own top edge.
        (f"<div id=e style='margin-bottom: 20px'>{_A}</div>", (7, 7, 27)),
        (f"<div id=e style='margin: 5px 0 20px'>{_A}</div>", (12, 12, 27)),
        (f"<div id=e style='margin: 5px 0 -4px'>{_A}</div>", (12, 12, 8)),
        # Margins of what it holds do.
        (
            (
                "<div id=e style='margin: 5px 0 20px'>"
                f"<div style='margin: 8px 0 11px'>{_A}</div></div>"
            ),
            (18, 18, 27),
        ),
        # Nothing collapses through a block formatting context.
        (
            f"<div id=e style='margin: 5px 0 20px; overflow: hidden'>{_A}</div>",
            (12, 12, 32),
        ),
        (
            f"<div id=e style='margin: 5px 0 20px; display: flow-root'>{_A}</div>",
            (12, 12, 32),
        ),
    ],
)
def test_empty_box(body, expected, extra) -> None:
    tops = _tops(extra + _K + body + _N)
    assert (tops["e"], tops["a"], tops["n"]) == expected


@pytest.mark.parametrize("extra", ["", _EXTRA], ids=["no-float", "float"])
def test_absolute_box_before_the_margin_is_known(extra) -> None:
    body = f"<div style='margin-top: 5px'>{_A}<div style='margin-top: 20px'>{_N}"
    tops = _tops(extra + body)
    assert (tops["a"], tops["n"]) == (20, 20)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # A float waits for the margins that collapse with those of its parent.
        (f"<div>{_F}</div><h1 style='margin: 20px 0'>{_N}</h1>", (20, 20)),
        (f"<div> {_F}\n</div> <h1 style='margin: 20px 0'>{_N}</h1>", (20, 20)),
        (f"{_F}<div></div><h1 style='margin: 20px 0'>{_N}</h1>", (20, 20)),
        # Not for a margin that follows once the parent has its place.
        (f"{_K}{_F}<h1 style='margin: 20px 0'>{_N}</h1>", (7, 27)),
        (
            (
                f"{_K}<p style='margin: 0 0 10px'></p>{_F}"
                f"<div style='margin-top: -5px'>{_N}</div>"
            ),
            (17, 12),
        ),
        # Clearing a float that waits settles it without the new margin.
        (f"<div>{_F}</div><h1 style='margin: 20px 0; clear: left'>{_N}</h1>", (0, 9)),
        (
            f"{_F}<div style='clear: both'></div><h1 style='margin: 20px 0'>{_N}</h1>",
            (0, 29),
        ),
    ],
)
def test_float_and_the_margins_around_it(body, expected) -> None:
    tops = _tops(body)
    assert (tops["f"], tops["n"]) == expected


@pytest.mark.parametrize("extra", ["", "<div style='float: left'></div>"])
def test_empty_form_in_quirks_mode(extra) -> None:
    """Chrome gives a form a quirky start margin of zero, so the end margin
    of an empty one does not count at the start of ``body``."""
    form = "<form id=e></form>"
    assert _tops(form + _N + extra, "")["n"] == 0
    assert _tops(_K + form + _N + extra, "") == {"e": 7, "n": 17}
    # An author's start margin is not quirky.
    form = "<form style='margin-top: 0'></form>"
    assert _tops(form + _N + extra, "")["n"] == 10
