"""``<fieldset>`` with a rendered ``<legend>`` (HTML §15.3.12, step 6c-3).

``boxes.py`` gives such a fieldset two children: the legend and the anonymous
fieldset content box. Both are laid out like any other block, in that order,
and this module supplies what differs:

- :func:`reserve_legend` runs between the two. The space the top border takes
  grows to hold the legend, and a definite height shrinks by as much.
- :func:`finalize_fieldset` places the two children.

The numbers that the specification leaves open follow Chrome: the legend's top
margin is ignored, ``justify-self`` has no effect, and ``text-align`` places a
legend whose margins are not ``auto``.
"""

from __future__ import annotations

from typing import Any

from ..boxes import BlockBox, container_size_axes, restyle
from ..fonts.metrics import TextMeasurer
from ..geometry import Edges

__all__ = ["finalize_fieldset", "reserve_legend"]


def _border_height(st: Any) -> float:
    return st.bor_t + st.pad_t + st.content_h + st.pad_b + st.bor_b


def reserve_legend(
    box: BlockBox, st: Any, legend_st: Any, measurer: TextMeasurer
) -> None:
    """Make room for the laid out legend before the content is laid out.

    ``st`` is the block layout state of the fieldset. Its borders stay what
    the style says, so that flex, grid and positioned layout need to know
    nothing: the part of the legend that spills past the top border counts as
    content height, which is also how ``height`` treats it.
    """
    info = box.fieldset
    assert info is not None
    border = st.bor_t
    height = _border_height(legend_st)
    if info.cells:
        # Text mode: the legend has its own rows below the border.
        spill = max(0.0, height + legend_st.mar_b)
        info.legend_top = border
        info.offset = 0.0
    else:
        spill = max(0.0, height + legend_st.mar_b - border)
        info.legend_top = max(0.0, measurer.snap_block((border - height) / 2.0))
        info.offset = max(0.0, measurer.snap_block((height - border) / 2.0))
    info.spill = spill

    pads = st.pad_t + st.pad_b
    height_value: Any = "auto"
    if st.definite_h is not None:
        height_value = max(0.0, st.definite_h - spill) + pads
    max_value: Any = "none"
    if st.max_h is not None:
        max_value = max(0.0, st.max_h - spill) + pads
    restyle(
        box.children[1],
        {
            "padding-top": st.pad_t,
            "padding-right": st.pad_r,
            "padding-bottom": st.pad_b,
            "padding-left": st.pad_l,
            "margin-top": -st.pad_t,
            "margin-right": -st.pad_r,
            "margin-bottom": -st.pad_b,
            "margin-left": -st.pad_l,
            "height": height_value,
            "max-height": max_value,
        },
    )


def _legend_x(
    legend: BlockBox,
    legend_st: Any,
    width: float,
    direction: str,
    measurer: TextMeasurer,
) -> float:
    """The legend's border box, from the start of the fieldset's content box."""
    style = legend.style
    own = legend_st.bor_l + legend_st.pad_l + legend_st.content_w
    own += legend_st.pad_r + legend_st.bor_r
    auto_l = style["margin-left"] == "auto"
    auto_r = style["margin-right"] == "auto"
    ml = 0.0 if auto_l else legend_st.mar_l
    mr = 0.0 if auto_r else legend_st.mar_r
    if auto_l or auto_r:
        free = width - own - ml - mr
        if auto_l and auto_r:
            x = max(0.0, free / 2.0)
        elif auto_l:
            x = free if direction == "rtl" else max(0.0, free)
        else:
            x = ml
    else:
        align = legend_st.resolved_align
        spare = max(0.0, width - own)
        if align == "center":
            x = ml + spare / 2.0
        elif align == "right":
            x = ml + (width - own) - mr
        else:
            x = ml
    return measurer.snap_inline(x)


def finalize_fieldset(
    box: BlockBox,
    st: Any,
    legend_st: Any,
    content_st: Any,
    measurer: TextMeasurer,
) -> float:
    """Place the legend and the content box; return the auto content height.

    Both are placed relative to the fieldset's content box, so the legend
    sits above it, over the border.
    """
    info = box.fieldset
    assert info is not None
    legend = box.children[0]
    assert isinstance(legend, BlockBox)

    own = legend_st.bor_l + legend_st.pad_l + legend_st.content_w
    own += legend_st.pad_r + legend_st.bor_r
    x = _legend_x(legend, legend_st, st.content_w, box.style["direction"], measurer)
    legend_st.mar_l = x
    legend_st.mar_r = st.content_w - own - x
    legend.margin = Edges(legend_st.mar_t, legend_st.mar_r, legend_st.mar_b, x)
    start = st.bor_l + st.pad_l + x
    info.gap = None if info.cells else (start, start + own)

    st.child_rel_y = [
        info.legend_top - st.bor_t - st.pad_t,
        info.spill - st.pad_t,
    ]
    if container_size_axes(box)[1]:
        return info.spill
    return info.spill + max(0.0, _border_height(content_st) - st.pad_t - st.pad_b)
