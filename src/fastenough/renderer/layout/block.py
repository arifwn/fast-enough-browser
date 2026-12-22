"""Block formatting context: widths, heights, and CSS 2.2 margin collapsing.

Implements CSS 2.2 section 10.3.3 widths (auto margins, ``width``,
``box-sizing``), sections 10.4 and 10.7 (``min-width``, ``max-width``,
``min-height``, ``max-height``), section 10.6.3 auto heights, padding and
borders, and section 8.3.1 margin collapsing. Every length goes through
the measurer's snapping (``snap_inline``/``snap_block``).

All tree traversals are strictly iterative.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from fastenough.css import values
from fastenough.utils.progress import _Reporter, _Work

from .._transforms import has_transform
from ..boxes import (
    BlockBox,
    Box,
    ControlBox,
    FieldsetInfo,
    InlineBox,
    LineBox,
    LineEllipsis,
    ReplacedBox,
    TextBox,
    build_container_subtree,
    container_size_axes,
    sync_tree_flags,
)
from ..fonts.metrics import TextMeasurer
from ..geometry import Edges, Rect
from ._lengths import has_percentage as _has_percentage
from ._ratio import h_to_w, ratio_border_box, style_ratio, w_to_h
from .control import (
    center_offset,
    control_baseline,
    decorate_block_button,
    layout_content,
    natural_size,
)
from .fieldset import finalize_fieldset, reserve_legend
from .flex import layout_flex_container
from .float import FloatContext, FloatEnv, logical_float_side
from .grid import layout_grid_container
from .intrinsic import (
    IntrinsicCache,
    IntrinsicSizes,
    compute_intrinsic_sizes,
    resolve_fit_content,
)
from .position import layout_positioned_tree
from .replaced import compute_replaced_size, layout_marker_box
from .table import layout_table_wrapper

__all__ = ["layout_block_tree"]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
_ZERO_GROUP: tuple[float, float] = (0.0, 0.0)
_SIZING_KEYWORDS = frozenset({"min-content", "max-content", "fit-content"})
_BFC_DISPLAYS = frozenset(
    {
        "flow-root",
        "flow-root list-item",
        "inline flow-root list-item",
        "flex",
        "grid",
        "table",
        "inline-block",
        "inline-flex",
        "inline-grid",
        "inline-table",
    }
)


def _resolve_overflow_propagation(root: BlockBox) -> BlockBox:
    """Return the box whose ``overflow`` propagates to the viewport (CSS Overflow 3 §3.1.4)."""
    el = root.element
    if el is not None:
        ns = getattr(el, "namespace_uri", _HTML_NAMESPACE)
        if (ns is None or ns == _HTML_NAMESPACE) and el.local_name == "html":
            rstyle = root.style
            if rstyle["overflow-x"] == "visible" and rstyle["overflow-y"] == "visible":
                for child in root.children:
                    if isinstance(child, BlockBox) and child.element is not None:
                        cel = child.element
                        cns = getattr(cel, "namespace_uri", _HTML_NAMESPACE)
                        if (
                            cns is None or cns == _HTML_NAMESPACE
                        ) and cel.local_name == "body":
                            return child
    return root


def _establishes_bfc(box: BlockBox, is_root: bool, *, overflow_bfc: bool) -> bool:
    """Whether ``box`` establishes a block formatting context (CSS 2.2 §9.4.1)."""
    # Floats, abspos, table-cell, and flex/grid items will slot in here in steps 2b-5.
    if (
        is_root
        or box.is_inline_block
        or box.out_of_flow
        or box.is_flex_item
        or box.is_grid_item
        or isinstance(box, ControlBox)
        or box.fieldset is not None
        or box.is_legend
    ):
        return True
    if box.table_role in ("wrapper", "table", "cell", "caption"):
        return True
    if box.is_anonymous:
        return False
    if box.style["display"] in _BFC_DISPLAYS:
        return True
    x_cont, y_cont = container_size_axes(box)
    if x_cont or y_cont:
        return True
    return overflow_bfc


def _is_block_level(box: Box) -> bool:
    if box.out_of_flow:
        return False
    return (isinstance(box, BlockBox) and not box.is_inline_block) or (
        isinstance(box, ReplacedBox) and box.is_block
    )


def _collect_inline_blocks(children: list[Box]) -> list[BlockBox]:
    """Iteratively collect ``is_inline_block`` descendants of an IFC."""
    result: list[BlockBox] = []
    stack: list[Box] = list(reversed(children))
    while stack:
        box = stack.pop()
        if isinstance(box, InlineBox):
            stack.extend(reversed(box.children))
        elif isinstance(box, BlockBox) and box.is_inline_block:
            result.append(box)
    return result


def _resolve_length(val: Any, basis: float) -> float:
    """Resolve a computed length, ``Percentage``, or ``Calc`` against ``basis``."""
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, values.Percentage):
        return val.value / 100.0 * basis
    if isinstance(val, values.Calc):
        return float(val.resolve(basis))
    return 0.0


def _margin_group(val: float) -> tuple[float, float]:
    """Convert a signed margin into a ``(positive_max, negative_max)`` pair."""
    if val >= 0.0:
        return (val, 0.0)
    return (0.0, -val)


def _merge_groups(
    a: tuple[float, float], b: tuple[float, float]
) -> tuple[float, float]:
    """Combine two margin groups per CSS 2.2 §8.3.1."""
    return (max(a[0], b[0]), max(a[1], b[1]))


def _collapse_value(group: tuple[float, float]) -> float:
    """Return the effective collapsed margin from a ``(pos, neg)`` group."""
    return group[0] - group[1]


# Quirks mode, as browsers lay it out: a start margin that the user-agent sheet
# gave a default-margin element (and the end margin of ``p`` and ``pre``) is
# "quirky", and does not count where it collapses up to the start edge of
# ``body`` or a cell, or down to the end edge of a cell. A margin group there is
# ``(positive, negative, positive, negative)``, the second pair without the
# quirky margins; its first two items read as the ordinary pair. A quirky
# margin is negative only for an empty box, whose end margin follows its start
# margin in this, whatever it is; a negative one still counts at the end of a
# cell.
_Group = tuple[float, ...]


def _merge_quirk_groups(a: _Group, b: _Group) -> _Group:
    return (max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _quirk_group(val: float, quirky: int) -> _Group:
    positive, negative = _margin_group(val)
    if quirky:
        return (positive, negative, 0.0, 0.0)
    return (positive, negative, positive, negative)


def _without_quirky(group: _Group) -> _Group:
    return (group[2], group[3], group[2], group[3])


def _without_quirky_at_end(group: _Group) -> _Group:
    """``group`` at the end edge of a cell, where a negative margin stays."""
    return (group[2], group[1], group[2], group[1])


def _quirk_flags(box: Box) -> int:
    """1 when the start margin of ``box`` is quirky, 2 when its end margin is."""
    style = box.style
    return getattr(getattr(style, "_base", style), "_quirky_margins", 0)


def _is_quirk_container(box: Box) -> bool:
    """Whether ``box`` is the ``body`` element or a table cell."""
    return (
        getattr(box, "table_role", None) == "cell"
        or getattr(box.element, "local_name", None) == "body"
    )


def _resolve_text_align(
    raw_align: str,
    direction: str,
    parent_align: str,
    parent_direction: str,
) -> str:
    """Resolve ``start``, ``end``, and ``match-parent`` into physical alignment."""
    # ``-webkit-center`` and friends align lines like the plain keywords; the
    # box tree has already given block descendants their alignment.
    raw_align = raw_align.removeprefix("-webkit-")
    parent_align = parent_align.removeprefix("-webkit-")
    if raw_align == "match-parent":
        if parent_align in ("start", "end"):
            if parent_align == "start":
                return "right" if parent_direction == "rtl" else "left"
            return "left" if parent_direction == "rtl" else "right"
        return parent_align
    if raw_align == "start":
        return "right" if direction == "rtl" else "left"
    if raw_align == "end":
        return "left" if direction == "rtl" else "right"
    return raw_align


def _solve_horizontal(
    containing_width: float,
    spec_width: float | None,
    raw_ml: Any,
    raw_mr: Any,
    pad_h: float,
    bor_h: float,
    direction: str,
    measurer: TextMeasurer,
    block_align: str | None = None,
) -> tuple[float, float, float]:
    """Solve CSS 2.2 §10.3.3 horizontal constraint equation.

    Returns ``(margin_left, content_width, margin_right)``.
    """
    ml_auto = raw_ml == "auto"
    mr_auto = raw_mr == "auto"
    ml = (
        0.0
        if ml_auto
        else measurer.snap_inline(_resolve_length(raw_ml, containing_width))
    )
    mr = (
        0.0
        if mr_auto
        else measurer.snap_inline(_resolve_length(raw_mr, containing_width))
    )

    if spec_width is None:
        content_w = max(0.0, containing_width - ml - mr - pad_h - bor_h)
        return ml, content_w, mr

    content_w = max(0.0, spec_width)
    remaining = containing_width - content_w - pad_h - bor_h
    if ml_auto and mr_auto:
        if remaining >= 0.0:
            ml = measurer.snap_inline(remaining / 2.0)
            mr = remaining - ml
        else:
            if direction == "rtl":
                mr = 0.0
                ml = remaining
            else:
                ml = 0.0
                mr = remaining
    elif ml_auto:
        ml = remaining - mr
    elif mr_auto:
        mr = remaining - ml
    else:
        # Over-constrained: apply HTML "align descendants" when positive space
        # remains, otherwise ignore right margin in LTR, left margin in RTL.
        extra = remaining - (ml + mr)
        if extra > 0.0 and block_align is not None:
            if block_align == "center":
                half = measurer.snap_inline(extra / 2.0)
                ml += half
                mr += extra - half
            elif block_align == "right":
                ml += extra
            elif block_align == "left":
                mr += extra
        elif direction == "rtl":
            ml = remaining - mr
        else:
            mr = remaining - ml
    return ml, content_w, mr


def _resolve_width_keyword(
    keyword: str,
    box: BlockBox,
    containing_width: float,
    raw_ml: Any,
    raw_mr: Any,
    pad_h: float,
    bor_h: float,
    measurer: TextMeasurer,
    intrinsic_cache: dict[int, IntrinsicSizes],
) -> float:
    intrinsic = compute_intrinsic_sizes(box, measurer, intrinsic_cache)
    if keyword == "min-content":
        return intrinsic.min_content
    if keyword == "max-content":
        return intrinsic.max_content
    ml_known = (
        0.0
        if raw_ml == "auto"
        else measurer.snap_inline(_resolve_length(raw_ml, containing_width))
    )
    mr_known = (
        0.0
        if raw_mr == "auto"
        else measurer.snap_inline(_resolve_length(raw_mr, containing_width))
    )
    avail = max(0.0, containing_width - ml_known - mr_known - pad_h - bor_h)
    return resolve_fit_content(intrinsic, avail)


def _ratio_width_terms(
    box: BlockBox,
    style: Mapping[str, Any],
    containing_width: float,
    parent_def_h: float | None,
    measurer: TextMeasurer,
    chrome_h: float,
) -> tuple[float | None, float, float | None] | None:
    """What ``aspect-ratio`` says about the width of a box whose width is
    ``auto``: ``(width, min width, max width)`` in content-box pixels, or
    ``None`` when there is no usable ratio.

    With a definite height the width follows from it (the first term). With
    an ``auto`` height the ratio carries ``min-height`` and ``max-height`` over
    to the width (the other two terms; CSS Box Sizing 4 §5.1).
    """
    if box.table_role is not None:
        return None
    ratio = style_ratio(style)
    if ratio is None:
        return None
    pad_v = max(
        0.0,
        measurer.snap_block(_resolve_length(style["padding-top"], containing_width)),
    ) + max(
        0.0,
        measurer.snap_block(_resolve_length(style["padding-bottom"], containing_width)),
    )
    bor_v = max(0.0, measurer.snap_block(float(style["border-top-width"]))) + max(
        0.0, measurer.snap_block(float(style["border-bottom-width"]))
    )
    chrome_v = pad_v + bor_v
    border_box = ratio_border_box(style)
    definite_h, min_h, max_h = _vertical_sizes(style, parent_def_h, measurer, chrome_v)
    if definite_h is not None:
        if max_h is not None:
            definite_h = min(definite_h, max_h)
        definite_h = max(definite_h, min_h)
        width = h_to_w(ratio, definite_h, chrome_h, chrome_v, border_box)
        return measurer.snap_inline(width), 0.0, None
    low = (
        measurer.snap_inline(h_to_w(ratio, min_h, chrome_h, chrome_v, border_box))
        if min_h > 0.0
        else 0.0
    )
    high = (
        None
        if max_h is None
        else measurer.snap_inline(h_to_w(ratio, max_h, chrome_h, chrome_v, border_box))
    )
    return None, low, high


def _compute_horizontal_geometry(
    box: BlockBox,
    style: Mapping[str, Any],
    containing_width: float,
    measurer: TextMeasurer,
    intrinsic_cache: dict[int, IntrinsicSizes],
    eq_width: float | None = None,
    parent_dir: str = "ltr",
    parent_def_h: float | None = None,
) -> tuple[float, float, float, float, float, float, float]:
    """Compute horizontal padding, borders, margins, and content width.

    Returns ``(pad_l, pad_r, bor_l, bor_r, mar_l, content_w, mar_r)``.
    ``eq_width`` replaces the containing block's width in the margin equation
    of §10.3.3 (a block that establishes a BFC and sits beside floats solves
    it against the space the floats leave; percentages still resolve against
    the containing block). ``parent_dir`` is the containing block's direction,
    which decides the margin an over-constrained box gives up.
    """
    pad_l = max(
        0.0,
        measurer.snap_inline(_resolve_length(style["padding-left"], containing_width)),
    )
    pad_r = max(
        0.0,
        measurer.snap_inline(_resolve_length(style["padding-right"], containing_width)),
    )
    bor_l = max(0.0, measurer.snap_inline(float(style["border-left-width"])))
    bor_r = max(0.0, measurer.snap_inline(float(style["border-right-width"])))

    pad_h = pad_l + pad_r
    bor_h = bor_l + bor_r
    is_border_box = style["box-sizing"] == "border-box"

    raw_ml = style["margin-left"]
    raw_mr = style["margin-right"]

    raw_w = style["width"]
    if raw_w == "auto" and isinstance(box, ControlBox) and box.kind != "option":
        # A control is as wide as itself, also as a block.
        raw_w = "fit-content"
    if raw_w == "auto":
        spec_w: float | None = None
    elif raw_w in _SIZING_KEYWORDS:
        spec_w = _resolve_width_keyword(
            raw_w,
            box,
            containing_width,
            raw_ml,
            raw_mr,
            pad_h,
            bor_h,
            measurer,
            intrinsic_cache,
        )
    else:
        w = measurer.snap_inline(_resolve_length(raw_w, containing_width))
        if is_border_box:
            w -= pad_h + bor_h
        spec_w = max(0.0, w)

    raw_min_w = style["min-width"]
    if raw_min_w == "auto":
        min_w = 0.0
    elif raw_min_w in _SIZING_KEYWORDS:
        min_w = _resolve_width_keyword(
            raw_min_w,
            box,
            containing_width,
            raw_ml,
            raw_mr,
            pad_h,
            bor_h,
            measurer,
            intrinsic_cache,
        )
    else:
        mw = measurer.snap_inline(_resolve_length(raw_min_w, containing_width))
        if is_border_box:
            mw -= pad_h + bor_h
        min_w = max(0.0, mw)

    raw_max_w = style["max-width"]
    if raw_max_w == "none":
        max_w: float | None = None
    elif raw_max_w in _SIZING_KEYWORDS:
        max_w = _resolve_width_keyword(
            raw_max_w,
            box,
            containing_width,
            raw_ml,
            raw_mr,
            pad_h,
            bor_h,
            measurer,
            intrinsic_cache,
        )
    else:
        xw = measurer.snap_inline(_resolve_length(raw_max_w, containing_width))
        if is_border_box:
            xw -= pad_h + bor_h
        max_w = max(0.0, xw)

    # The ratio also gives a box its min-content and max-content widths
    # (CSS Box Sizing 4 §5.1), so the sizing keywords take them too.
    if (raw_w == "auto" or raw_w in _SIZING_KEYWORDS) and style[
        "aspect-ratio"
    ] != "auto":
        terms = _ratio_width_terms(
            box, style, containing_width, parent_def_h, measurer, pad_h + bor_h
        )
        if terms is not None:
            ratio_w, low, high = terms
            if ratio_w is not None:
                spec_w = ratio_w
            else:
                # A transferred limit never overrides the inline axis's own
                # ``min-width`` and ``max-width`` (CSS Box Sizing 4 §5.1).
                if max_w is not None:
                    low = min(low, max_w)
                if high is not None:
                    high = max(high, min_w)
                min_w = max(min_w, low)
                if high is not None:
                    max_w = high if max_w is None else min(max_w, high)

    direction = parent_dir
    eq = containing_width if eq_width is None else eq_width

    block_align = box.block_align
    ml, content_w, mr = _solve_horizontal(
        eq, spec_w, raw_ml, raw_mr, pad_h, bor_h, direction, measurer, block_align
    )

    if max_w is not None and content_w > max_w:
        ml, content_w, mr = _solve_horizontal(
            eq, max_w, raw_ml, raw_mr, pad_h, bor_h, direction, measurer, block_align
        )
    if content_w < min_w:
        ml, content_w, mr = _solve_horizontal(
            eq, min_w, raw_ml, raw_mr, pad_h, bor_h, direction, measurer, block_align
        )

    return pad_l, pad_r, bor_l, bor_r, ml, content_w, mr


def _compute_inline_block_horizontal_geometry(
    box: BlockBox,
    style: Mapping[str, Any],
    containing_width: float,
    measurer: TextMeasurer,
    intrinsic_cache: dict[int, IntrinsicSizes],
    parent_def_h: float | None = None,
) -> tuple[float, float, float, float, float, float, float]:
    """Compute horizontal geometry for an ``inline-block`` (CSS 2.2 §10.3.9)."""
    pad_l = max(
        0.0,
        measurer.snap_inline(_resolve_length(style["padding-left"], containing_width)),
    )
    pad_r = max(
        0.0,
        measurer.snap_inline(_resolve_length(style["padding-right"], containing_width)),
    )
    bor_l = max(0.0, measurer.snap_inline(float(style["border-left-width"])))
    bor_r = max(0.0, measurer.snap_inline(float(style["border-right-width"])))

    raw_ml = style["margin-left"]
    raw_mr = style["margin-right"]
    ml = (
        0.0
        if raw_ml == "auto"
        else measurer.snap_inline(_resolve_length(raw_ml, containing_width))
    )
    mr = (
        0.0
        if raw_mr == "auto"
        else measurer.snap_inline(_resolve_length(raw_mr, containing_width))
    )

    pad_h = pad_l + pad_r
    bor_h = bor_l + bor_r
    is_border_box = style["box-sizing"] == "border-box"

    raw_w = style["width"]
    terms = None
    if (raw_w == "auto" or raw_w in _SIZING_KEYWORDS) and style[
        "aspect-ratio"
    ] != "auto":
        terms = _ratio_width_terms(
            box, style, containing_width, parent_def_h, measurer, pad_h + bor_h
        )
    if terms is not None and terms[0] is not None:
        content_w = terms[0]
    elif raw_w == "auto" or raw_w == "fit-content":
        content_w = _resolve_width_keyword(
            "fit-content",
            box,
            containing_width,
            raw_ml,
            raw_mr,
            pad_h,
            bor_h,
            measurer,
            intrinsic_cache,
        )
    elif raw_w in _SIZING_KEYWORDS:
        content_w = _resolve_width_keyword(
            raw_w,
            box,
            containing_width,
            raw_ml,
            raw_mr,
            pad_h,
            bor_h,
            measurer,
            intrinsic_cache,
        )
    else:
        w = measurer.snap_inline(_resolve_length(raw_w, containing_width))
        if is_border_box:
            w -= pad_h + bor_h
        content_w = max(0.0, w)

    if terms is not None and terms[0] is None:
        # The ratio carries ``min-height`` and ``max-height`` to the width,
        # before ``min-width`` and ``max-width`` apply (they win).
        if terms[2] is not None:
            content_w = min(content_w, terms[2])
        content_w = max(content_w, terms[1])

    raw_max_w = style["max-width"]
    if raw_max_w != "none":
        if raw_max_w in _SIZING_KEYWORDS:
            max_w = _resolve_width_keyword(
                raw_max_w,
                box,
                containing_width,
                raw_ml,
                raw_mr,
                pad_h,
                bor_h,
                measurer,
                intrinsic_cache,
            )
        else:
            xw = measurer.snap_inline(_resolve_length(raw_max_w, containing_width))
            if is_border_box:
                xw -= pad_h + bor_h
            max_w = max(0.0, xw)
        content_w = min(content_w, max_w)

    raw_min_w = style["min-width"]
    if raw_min_w != "auto":
        if raw_min_w in _SIZING_KEYWORDS:
            min_w = _resolve_width_keyword(
                raw_min_w,
                box,
                containing_width,
                raw_ml,
                raw_mr,
                pad_h,
                bor_h,
                measurer,
                intrinsic_cache,
            )
        else:
            mw = measurer.snap_inline(_resolve_length(raw_min_w, containing_width))
            if is_border_box:
                mw -= pad_h + bor_h
            min_w = max(0.0, mw)
        content_w = max(content_w, min_w)

    return pad_l, pad_r, bor_l, bor_r, ml, content_w, mr


class _BlockState:
    """Intermediate layout state for a ``BlockBox`` during the two-pass walk."""

    __slots__ = (
        "auto_h",
        "bor_b",
        "bor_l",
        "bor_r",
        "bor_t",
        "bottom_group",
        "box",
        "child_rel_y",
        "cleared",
        "content_h",
        "content_w",
        "definite_h",
        "first_line_baseline",
        "inline_h",
        "is_bfc",
        "is_root",
        "last_line_baseline",
        "mar_b",
        "mar_l",
        "mar_r",
        "mar_t",
        "max_h",
        "min_h",
        "pad_b",
        "pad_l",
        "pad_r",
        "pad_t",
        "quirk_fill",
        "quirk_h",
        "resolved_align",
        "self_collapsing",
        "top_group",
        "x",
        "y",
    )

    def __init__(self, box: BlockBox | ReplacedBox, is_root: bool) -> None:
        self.box = box
        self.is_root = is_root
        self.is_bfc = False
        self.first_line_baseline: float | None = None
        self.last_line_baseline: float | None = None
        self.content_w = 0.0
        self.content_h = 0.0
        # The height of the contents, whatever ``height`` says.
        self.auto_h = 0.0
        self.definite_h: float | None = None
        # Quirks mode only: what percentage heights of the children resolve
        # against when this box has an ``auto`` height.
        self.quirk_h: float | None = None
        # Quirks mode only: the height that ``html`` or ``body`` fills, with its
        # (collapsed) margins.
        self.quirk_fill: float | None = None
        self.min_h = 0.0
        self.max_h: float | None = None
        self.pad_t = 0.0
        self.pad_r = 0.0
        self.pad_b = 0.0
        self.pad_l = 0.0
        self.bor_t = 0.0
        self.bor_r = 0.0
        self.bor_b = 0.0
        self.bor_l = 0.0
        self.mar_t = 0.0
        self.mar_r = 0.0
        self.mar_b = 0.0
        self.mar_l = 0.0
        self.resolved_align = "left"
        self.self_collapsing = False
        self.top_group: tuple[float, float] = _ZERO_GROUP
        self.bottom_group: tuple[float, float] = _ZERO_GROUP
        self.child_rel_y: list[float] = []


def _resolve_vertical_box_props(
    st: _BlockState,
    containing_width: float,
    parent_definite_h: float | None,
    measurer: TextMeasurer,
) -> None:
    """Resolve vertical padding, borders, margins, and definite/min/max heights."""
    style = st.box.style
    st.pad_t = max(
        0.0,
        measurer.snap_block(_resolve_length(style["padding-top"], containing_width)),
    )
    st.pad_b = max(
        0.0,
        measurer.snap_block(_resolve_length(style["padding-bottom"], containing_width)),
    )
    st.bor_t = max(0.0, measurer.snap_block(float(style["border-top-width"])))
    st.bor_b = max(0.0, measurer.snap_block(float(style["border-bottom-width"])))

    raw_mt = style["margin-top"]
    raw_mb = style["margin-bottom"]
    st.mar_t = (
        0.0
        if raw_mt == "auto"
        else measurer.snap_block(_resolve_length(raw_mt, containing_width))
    )
    st.mar_b = (
        0.0
        if raw_mb == "auto"
        else measurer.snap_block(_resolve_length(raw_mb, containing_width))
    )

    vert_chrome = st.pad_t + st.pad_b + st.bor_t + st.bor_b
    st.definite_h, st.min_h, st.max_h = _vertical_sizes(
        style, parent_definite_h, measurer, vert_chrome
    )
    if style["aspect-ratio"] != "auto":
        _apply_ratio_height(st, style, vert_chrome, measurer)


def _vertical_sizes(
    style: Mapping[str, Any],
    parent_definite_h: float | None,
    measurer: TextMeasurer,
    vert_chrome: float,
) -> tuple[float | None, float, float | None]:
    """The content-box ``height`` (``None`` when it is not definite),
    ``min-height`` and ``max-height`` (``None`` for ``none``)."""
    is_border_box = style["box-sizing"] == "border-box"
    definite_h: float | None
    max_h: float | None
    raw_h = style["height"]
    if (
        raw_h == "auto"
        or raw_h in _SIZING_KEYWORDS
        or (_has_percentage(raw_h) and parent_definite_h is None)
    ):
        definite_h = None
    else:
        basis = parent_definite_h if parent_definite_h is not None else 0.0
        h = measurer.snap_block(_resolve_length(raw_h, basis))
        if is_border_box:
            h -= vert_chrome
        definite_h = max(0.0, h)

    raw_min_h = style["min-height"]
    if (
        raw_min_h == "auto"
        or raw_min_h in _SIZING_KEYWORDS
        or (_has_percentage(raw_min_h) and parent_definite_h is None)
    ):
        min_h = 0.0
    else:
        basis = parent_definite_h if parent_definite_h is not None else 0.0
        mh = measurer.snap_block(_resolve_length(raw_min_h, basis))
        if is_border_box:
            mh -= vert_chrome
        min_h = max(0.0, mh)

    raw_max_h = style["max-height"]
    if (
        raw_max_h == "none"
        or raw_max_h in _SIZING_KEYWORDS
        or (_has_percentage(raw_max_h) and parent_definite_h is None)
    ):
        max_h = None
    else:
        basis = parent_definite_h if parent_definite_h is not None else 0.0
        xh = measurer.snap_block(_resolve_length(raw_max_h, basis))
        if is_border_box:
            xh -= vert_chrome
        max_h = max(0.0, xh)
    return definite_h, min_h, max_h


def _apply_ratio_height(
    st: _BlockState,
    style: Mapping[str, Any],
    vert_chrome: float,
    measurer: TextMeasurer,
) -> None:
    """``aspect-ratio`` on a box with an ``auto`` height: the height follows
    from the width the box got (CSS Box Sizing 4 §5.1).

    Unless ``min-height`` is set or the box scrolls, its automatic minimum
    height is its content (a floor under the ratio height, which ``max-height``
    still caps), so a ratio box grows with what it holds.
    """
    box = st.box
    if st.definite_h is not None or not isinstance(box, BlockBox):
        return
    if box.table_role is not None:
        return
    ratio = style_ratio(style)
    if ratio is None:
        return
    horizontal = st.pad_l + st.pad_r + st.bor_l + st.bor_r
    height = w_to_h(
        ratio,
        st.content_w,
        horizontal,
        vert_chrome,
        ratio_border_box(style),
    )
    height = measurer.snap_block(height)
    if (
        style["min-height"] == "auto"
        and style["overflow-y"] == "visible"
        and not container_size_axes(box)[1]
    ):
        if st.max_h is not None:
            height = min(height, st.max_h)
        st.min_h = max(st.min_h, height)
    else:
        st.definite_h = height


def _apply_height_quirks(
    ctx: _Ctx, st: _BlockState, parent_def_h: float | None
) -> None:
    """The layout quirks of the Quirks Mode Standard, §3.5 to §3.7.

    A percentage height looks past ancestors with an ``auto`` height, and such
    an ``html`` or ``body`` fills the viewport.
    """
    box = st.box
    style = box.style
    if (
        style["height"] != "auto"
        or style["position"] in ("absolute", "fixed")
        or getattr(box, "table_role", None) is not None
    ):
        return
    st.quirk_h = parent_def_h
    name = getattr(box.element, "local_name", None)
    is_html = box is ctx.root
    is_body = name == "body" and not box.is_float and not box.is_inline_block
    if parent_def_h is None or not (is_html or is_body):
        return
    fill = parent_def_h - st.bor_t - st.bor_b - st.pad_t - st.pad_b
    st.quirk_h = _clamp_height(st, fill - st.mar_t - st.mar_b)
    if isinstance(box, BlockBox) and (box.is_flex or box.is_grid):
        # Flex and grid layout know only ``min_h``; their margins do not collapse.
        st.min_h = st.quirk_h
    else:
        st.quirk_fill = fill


def _fill_viewport(st: _BlockState, auto_h: float, top: float, bottom: float) -> float:
    """``auto_h``, or what is left of the viewport between the margins."""
    if st.quirk_fill is None:
        return auto_h
    return max(auto_h, st.quirk_fill - top - bottom)


def _child_basis(st: _BlockState) -> float | None:
    """The height that percentage heights of ``st``'s children refer to."""
    return st.quirk_h if st.definite_h is None else st.definite_h


def _clamp_height(st: _BlockState, h: float) -> float:
    if st.max_h is not None and h > st.max_h:
        h = st.max_h
    h = max(h, st.min_h)
    return max(0.0, h)


def _mark_text_overflow(box: BlockBox) -> None:
    """Give the lines of a block container their ``text-overflow`` ellipsis.

    It is not inherited, so it reaches the lines of the container and of the
    anonymous blocks in it, not those of its block children.
    """
    style = box.style
    end = style["text-overflow"][-1]
    if end == "clip" or style["overflow-x"] == "visible" or box.is_flex:
        return
    text = None if end == "ellipsis" else end[1]
    targets = [box]
    targets += [
        child
        for child in box.children
        if isinstance(child, BlockBox) and child.is_anonymous
    ]
    for target in targets:
        for line in target.lines:
            line.ellipsis = LineEllipsis(text, style, box.element, line.room)


def _clamp_lines(
    ctx: _Ctx,
    box: BlockBox,
    st: _BlockState,
    states: Mapping[int, _BlockState],
    absolute: bool,
) -> float | None:
    """Apply the ``-webkit-line-clamp`` of ``box``, whose subtree is laid out.

    Counts the lines of the in-flow blocks in order, leaving out those in a
    formatting context of their own. When something follows the last line
    that counts, that line gets an ellipsis, and the content height that ends
    below it is returned. ``absolute`` says whether the states hold ``y``
    positions (the float pass) or offsets in their parent.
    """
    limit = getattr(getattr(box.style, "_base", box.style), "_line_clamp", 0)
    if not limit:
        return None
    count = 0
    found: tuple[LineBox, float, float] | None = None  # line, top, bottom
    followed = False
    # (block, its content top, what its ancestors add below it)
    stack: list[tuple[BlockBox | ReplacedBox, float, float]] = [(box, 0.0, 0.0)]
    top = (st.y + st.bor_t + st.pad_t) if absolute else 0.0
    while stack and not followed:
        cur, y, below = stack.pop()
        if cur is not box:
            followed = found is not None
            if isinstance(cur, ReplacedBox) or _bfc_info(ctx, cur):
                continue
        assert isinstance(cur, BlockBox)
        children = [c for c in cur.children if _is_block_level(c)]
        if not children:
            for line in cur.lines:
                if found is not None:
                    followed = True
                    break
                count += 1
                if count == limit:
                    found = line, y, y + line.rect.bottom + below
            continue
        cur_state = st if cur is box else states[id(cur)]
        for number in range(len(children) - 1, -1, -1):
            child = children[number]
            if child.is_float or child.is_abs_pos:
                continue
            cst = states.get(id(child))
            if cst is None or isinstance(child, ReplacedBox) or _bfc_info(ctx, child):
                # A formatting context of its own: only that it follows
                # matters, and the float pass may not have positioned it.
                stack.append((child, y, below))
                continue
            if absolute:
                child_y = (cst.y or 0.0) - top
            else:
                rel = cur_state.child_rel_y
                child_y = y + (rel[number] if number < len(rel) else 0.0)
            child_y += cst.bor_t + cst.pad_t
            stack.append((child, child_y, below + cst.pad_b + cst.bor_b))
    if not followed or found is None:
        return None
    line, line_top, height = found
    line.ellipsis = LineEllipsis(None, box.style, box.element, line.room, clamped=True)
    st.last_line_baseline = st.bor_t + st.pad_t + line_top + line.baseline
    return height


def _finalize_legend_box(
    st: _BlockState, child_states: list[_BlockState], measurer: TextMeasurer
) -> None:
    """Finish a ``<fieldset>`` with a rendered legend (``layout/fieldset.py``)."""
    box = st.box
    assert isinstance(box, BlockBox)
    legend_st, content_st = child_states
    auto_h = finalize_fieldset(box, st, legend_st, content_st, measurer)
    raw_h = auto_h if st.definite_h is None else st.definite_h
    assert box.fieldset is not None
    st.content_h = max(box.fieldset.spill, _clamp_height(st, raw_h))
    # The legend has no say in the baselines.
    top = st.bor_t + st.pad_t + st.child_rel_y[1]
    if content_st.first_line_baseline is not None:
        st.first_line_baseline = top + content_st.first_line_baseline
    if content_st.last_line_baseline is not None:
        st.last_line_baseline = top + content_st.last_line_baseline
    st.self_collapsing = False
    st.top_group = _margin_group(st.mar_t)
    st.bottom_group = _margin_group(st.mar_b)


def _finalize_block_container(
    st: _BlockState,
    child_states: list[_BlockState],
    measurer: TextMeasurer,
    *,
    force_wrap: bool = False,
    inline_block_baselines: Mapping[int, float] | None = None,
    static_pos: dict[int, tuple[float, float]] | None = None,
    blocks: dict[ControlBox, None],
    quirks: bool = False,
    tick: Callable[[], object] | None = None,
) -> None:
    """Compute inline/block heights and collapse margins for ``st`` (post-order)."""
    box = st.box
    has_block_children = bool(child_states)
    fieldset = box.fieldset
    if fieldset is not None and fieldset.rendered:
        _finalize_legend_box(st, child_states, measurer)
        return

    if not has_block_children:
        inline_h = layout_content(
            box,
            st,
            measurer,
            force_wrap=force_wrap,
            inline_block_baselines=inline_block_baselines,
            static_pos=static_pos,
            tick=tick,
        )
        st.first_line_baseline = (
            st.bor_t + st.pad_t + box.lines[0].baseline if box.lines else None
        )
        st.last_line_baseline = (
            st.bor_t + st.pad_t + box.lines[-1].baseline if box.lines else None
        )
        # Special case: <hr> whose 1px border snapped to 0 still occupies 1 row in text mode.
        if (
            inline_h == 0.0
            and box.element is not None
            and getattr(box.element, "local_name", None) == "hr"
            and st.bor_t == 0.0
            and st.bor_b == 0.0
            and st.definite_h is None
        ):
            inline_h = measurer.line_height(box.style)

        auto_h = _fill_viewport(st, inline_h, st.mar_t, st.mar_b)
        st.auto_h = auto_h
        raw_h = auto_h if st.definite_h is None else st.definite_h
        st.content_h = _clamp_height(st, raw_h)
        control_baseline(box, st)

        is_empty = (
            inline_h == 0.0
            and not isinstance(box, ControlBox)
            and st.bor_t == 0.0
            and st.bor_b == 0.0
            and st.pad_t == 0.0
            and st.pad_b == 0.0
            and st.content_h == 0.0
            and not st.is_root
            and not st.is_bfc
        )
        flags = _quirk_flags(box) if quirks else 0
        if is_empty:
            st.self_collapsing = True
            if quirks:
                # A quirky start margin makes both margins of an empty box so.
                st.top_group = _quirk_group(st.mar_t, flags & 1)
                st.bottom_group = _merge_quirk_groups(
                    st.top_group, _quirk_group(st.mar_b, flags)
                )
            else:
                st.top_group = _margin_group(st.mar_t)
                st.bottom_group = _merge_groups(st.top_group, _margin_group(st.mar_b))
        else:
            st.self_collapsing = False
            if quirks:
                st.top_group = _quirk_group(st.mar_t, flags & 1)
                st.bottom_group = _quirk_group(st.mar_b, flags & 2)
            else:
                st.top_group = _margin_group(st.mar_t)
                st.bottom_group = _margin_group(st.mar_b)
        return

    # Block container with block children: collapse margins per CSS 2.2 §8.3.1.
    has_top_sep = st.is_bfc or st.bor_t > 0.0 or st.pad_t > 0.0
    has_bot_sep = (
        st.is_bfc or st.bor_b > 0.0 or st.pad_b > 0.0 or st.definite_h is not None
    )

    cur_y = 0.0
    if quirks:
        merge = _merge_quirk_groups
        flags = _quirk_flags(box)
        own_top = _quirk_group(st.mar_t, flags & 1)
        at_start = _is_quirk_container(box)
    else:
        merge = _merge_groups
        flags = 0
        own_top = _margin_group(st.mar_t)
        at_start = False
    pending: _Group | None = None if has_top_sep else own_top
    saw_non_collapsing = False
    resolved_top_group = own_top
    child_rel_y: list[float] = []

    record_abs = static_pos is not None and box.has_abs_pos
    abs_static_x = st.content_w if box.style["direction"] == "rtl" else 0.0
    c_idx = 0
    for child in box.children:
        if record_abs and child.is_abs_pos:
            assert static_pos is not None
            gap = 0.0
            if pending is not None:
                if at_start and not saw_non_collapsing:
                    gap = _collapse_value(_without_quirky(pending))
                else:
                    gap = _collapse_value(pending)
            sy = 0.0 if not saw_non_collapsing and not has_top_sep else cur_y + gap
            static_pos[id(child)] = (abs_static_x, sy)
            continue
        if c_idx >= len(child_states) or child is not child_states[c_idx].box:
            continue
        cst = child_states[c_idx]
        c_idx += 1
        c_border_h = cst.bor_t + cst.pad_t + cst.content_h + cst.pad_b + cst.bor_b
        if quirks and cst.is_bfc:
            # Its margins do not collapse with its contents, and flex, grid
            # and table layout wrote plain pairs.
            c_flags = _quirk_flags(child)
            cst.top_group = _quirk_group(cst.mar_t, c_flags & 1)
            cst.bottom_group = _quirk_group(cst.mar_b, c_flags & 2)
        if cst.self_collapsing:
            # Its own end margin collapses through it without moving its top
            # edge (CSS 2.2 section 8.3.1), so ``top_group`` leaves that out.
            before = cst.top_group if pending is None else merge(pending, cst.top_group)
            pending = merge(before, cst.bottom_group)
            if not saw_non_collapsing and not has_top_sep:
                child_rel_y.append(0.0)
            elif at_start and not saw_non_collapsing:
                child_rel_y.append(cur_y + _collapse_value(_without_quirky(before)))
            else:
                child_rel_y.append(cur_y + _collapse_value(before))
        else:
            m_top = cst.top_group if pending is None else merge(pending, cst.top_group)
            if at_start and not saw_non_collapsing:
                m_top = _without_quirky(m_top)
            if not saw_non_collapsing and not has_top_sep:
                # First non-self-collapsing child collapses with parent's top margin.
                resolved_top_group = m_top
                child_rel_y.append(0.0)
                cur_y = c_border_h
            else:
                cur_y += _collapse_value(m_top)
                child_rel_y.append(cur_y)
                cur_y += c_border_h
            saw_non_collapsing = True
            pending = cst.bottom_group

    st.child_rel_y = child_rel_y
    if pending is not None:
        if at_start and not saw_non_collapsing:
            pending = _without_quirky(pending)
        elif quirks and getattr(box, "table_role", None) == "cell":
            pending = _without_quirky_at_end(pending)

    if (
        not saw_non_collapsing
        and not st.is_bfc
        and st.bor_t == 0.0
        and st.bor_b == 0.0
        and st.pad_t == 0.0
        and st.pad_b == 0.0
        and (st.definite_h is None or st.definite_h == 0.0)
        and st.min_h == 0.0
        and st.quirk_fill is None
    ):
        st.self_collapsing = True
        own = _quirk_group(st.mar_b, flags) if quirks else _margin_group(st.mar_b)
        st.top_group = own_top if pending is None else merge(own_top, pending)
        st.bottom_group = merge(st.top_group, own)
        st.content_h = 0.0
        return

    st.self_collapsing = False
    if not saw_non_collapsing and not has_top_sep and pending is not None:
        # Margins that collapsed through every child move this box down too.
        resolved_top_group = pending
        pending = None
    st.top_group = resolved_top_group

    own = _quirk_group(st.mar_b, flags & 2) if quirks else _margin_group(st.mar_b)
    if not has_bot_sep:
        st.bottom_group = own if pending is None else merge(pending, own)
        auto_h = _fill_viewport(
            st,
            cur_y,
            _collapse_value(st.top_group),
            _collapse_value(st.bottom_group),
        )
        if _clamp_height(st, auto_h) != auto_h:
            # A height set by min-height or max-height keeps the margin inside.
            st.bottom_group = own
    else:
        st.bottom_group = own
        gap = _collapse_value(pending) if pending is not None else 0.0
        auto_h = _fill_viewport(st, cur_y + gap, st.mar_t, st.mar_b)

    if isinstance(box, ControlBox) and box.kind == "list":
        auto_h = natural_size(box, measurer)[1]
    if container_size_axes(box)[1] and not (
        isinstance(box, BlockBox) and box.fieldset is not None and box.fieldset.rendered
    ):
        auto_h = 0.0
    st.auto_h = auto_h
    raw_h = auto_h if st.definite_h is None else st.definite_h
    st.content_h = _clamp_height(st, raw_h)
    if isinstance(box, ControlBox):
        offset = center_offset(box, st.content_h, auto_h, measurer)
        if offset:
            st.child_rel_y = [y + offset for y in st.child_rel_y]
        if box.cells and box.kind == "button-element":
            blocks[box] = None
    for idx, cst in enumerate(child_states):
        if cst.first_line_baseline is not None:
            st.first_line_baseline = (
                st.bor_t + st.pad_t + st.child_rel_y[idx] + cst.first_line_baseline
            )
            break
    for idx in range(len(child_states) - 1, -1, -1):
        cst = child_states[idx]
        if cst.last_line_baseline is not None:
            st.last_line_baseline = (
                st.bor_t + st.pad_t + st.child_rel_y[idx] + cst.last_line_baseline
            )
            break


def _shift_lines(
    box: BlockBox,
    dx: float,
    dy: float,
    pos_stack: list[tuple[BlockBox | ReplacedBox, float, float]] | None = None,
    tick: Callable[[], object] | None = None,
) -> None:
    """Translate ``box.lines`` and their fragments from local to page coordinates."""
    if not box.lines:
        return
    for line in box.lines:
        if tick is not None:
            tick()
        lr = line.rect
        line.rect = Rect(lr.x + dx, lr.y + dy, lr.width, lr.height)
        line.baseline += dy
        if line.inline_boxes:
            for ibf in line.inline_boxes:
                ir = ibf.rect
                ibf.rect = Rect(ir.x + dx, ir.y + dy, ir.width, ir.height)
                ibf.baseline += dy
        for frag in line.fragments:
            fr = frag.rect
            frag.rect = Rect(fr.x + dx, fr.y + dy, fr.width, fr.height)
            frag.baseline += dy
            if isinstance(frag.box, ReplacedBox):
                rb = frag.box.border_box
                frag.box.border_box = Rect(rb.x + dx, rb.y + dy, rb.width, rb.height)
            elif isinstance(frag.box, BlockBox) and frag.box.is_inline_block:
                rb = frag.box.border_box
                nx = rb.x + dx
                ny = rb.y + dy
                frag.box.border_box = Rect(nx, ny, rb.width, rb.height)
                if pos_stack is not None:
                    pos_stack.append((frag.box, nx, ny))


class _ContainerSubtree:
    """Built subtree snapshot for one ``(element, recorded size, outer deps)``."""

    __slots__ = (
        "box_style",
        "child_deferred",
        "children",
        "current_box",
        "element",
        "fieldset",
        "flex_items",
        "grid_items",
        "has_abs_pos",
        "has_float",
        "has_paint_float",
        "has_stacking",
        "is_flex",
        "is_grid",
        "layout_key",
        "layout_seq",
        "outer_deps",
        "overflow_clip",
        "owner_box_id",
        "rec_size",
        "resolver",
    )

    def __init__(
        self,
        *,
        element: Any,
        resolver: Any,
        rec_size: tuple[float, float],
        outer_deps: tuple[tuple[Any, tuple[float, float]], ...],
        box: BlockBox,
        child_deferred: dict[int, Any],
    ) -> None:
        self.element = element
        self.resolver = resolver
        self.rec_size = rec_size
        self.outer_deps = outer_deps
        self.box_style = box.style
        self.is_flex = box.is_flex
        self.is_grid = box.is_grid
        self.fieldset = box.fieldset
        self.children = box.children
        self.flex_items = box.flex_items
        self.grid_items = box.grid_items
        self.has_float = box.has_float
        self.has_paint_float = box.has_paint_float
        self.has_abs_pos = box.has_abs_pos
        self.has_stacking = box.has_stacking
        self.overflow_clip = box.overflow_clip
        self.child_deferred = child_deferred
        self.current_box: BlockBox | None = box
        self.owner_box_id = id(box)
        self.layout_seq = 0
        self.layout_key: Any = None

    def park(self, ctx: _Ctx) -> None:
        """Detach this subtree from ``current_box`` without retiring its boxes."""
        if ctx.deferred is not None and self.child_deferred:
            for cid in self.child_deferred:
                ctx.deferred.pop(cid, None)
        if self.current_box is not None:
            ctx.active_entry.pop(id(self.current_box), None)
            self.current_box = None

    def apply_to(self, box: BlockBox, ctx: _Ctx, *, invalidate: bool = True) -> None:
        """Attach this remembered subtree onto ``box`` and sync container state."""
        if self.current_box is not None and self.current_box is not box:
            prev_box = self.current_box
            if ctx.active_entry.get(id(prev_box)) is self:
                ctx.active_entry.pop(id(prev_box), None)
            prev_box.children = []
            self.current_box = None
        prev = ctx.active_entry.get(id(box))
        if prev is not None and prev is not self:
            prev.park(ctx)
        box.style = self.box_style
        box.is_flex = self.is_flex
        box.is_grid = self.is_grid
        box.fieldset = self.fieldset
        box.children = self.children
        box.flex_items = self.flex_items
        box.grid_items = self.grid_items
        box.has_float = self.has_float
        box.has_paint_float = self.has_paint_float
        box.has_abs_pos = self.has_abs_pos
        box.has_stacking = self.has_stacking
        box.overflow_clip = self.overflow_clip
        self.current_box = box
        ctx.active_entry[id(box)] = self
        ctx.prepared_containers[id(box)] = self.rec_size
        if ctx.deferred is not None and self.child_deferred:
            ctx.deferred.update(self.child_deferred)
        ctx._sync_container_size(
            self.element, self.rec_size, self.resolver, invalidate=invalidate
        )


def _copy_block_state(st: _BlockState, box: BlockBox | ReplacedBox) -> _BlockState:
    """Return a shallow copy of ``st`` rebound to ``box``."""
    copy = object.__new__(_BlockState)
    for slot in _BlockState.__slots__:
        if hasattr(st, slot):
            setattr(copy, slot, getattr(st, slot))
    copy.box = box
    if st.child_rel_y:
        copy.child_rel_y = list(st.child_rel_y)
    return copy


class _Ctx:
    """Layout-wide state shared by every frame job."""

    __slots__ = (
        "_frame_gen",
        "_retired",
        "active_entry",
        "block_buttons",
        "box_gen",
        "cb_info",
        "container_frame_cache",
        "container_sizes",
        "deferred",
        "element_outer_deps",
        "first_baselines",
        "flags_dirty",
        "flex_measure_cache",
        "force_wrap",
        "ib_baselines",
        "intrinsic_cache",
        "last_baselines",
        "measurer",
        "overflow_prop",
        "prepared_containers",
        "quirks",
        "record_pos",
        "resolver_sizes",
        "root",
        "root_dir",
        "states",
        "static_pos",
        "style_reporter",
        "style_url",
        "subtree_cache",
        "table_cell_cache",
        "tick",
        "work",
    )

    def __init__(
        self,
        measurer: TextMeasurer,
        force_wrap: bool,
        overflow_prop: BlockBox,
        root: BlockBox,
        record_pos: bool = False,
        quirks: bool = False,
        work: _Work | None = None,
        deferred: dict[int, Any] | None = None,
        container_sizes: dict[Any, tuple[float, float]] | None = None,
        style_reporter: _Reporter | None = None,
        style_url: str | None = None,
    ) -> None:
        self.work = work
        self.tick = None if work is None else work.tick
        self.quirks = quirks
        self.measurer = measurer
        self.root = root
        self.root_dir = _principal_direction(root)
        self.force_wrap = force_wrap
        self.overflow_prop = overflow_prop
        self.record_pos = record_pos
        self.deferred = deferred
        self.container_sizes = container_sizes
        self.prepared_containers: dict[int, tuple[float, float]] = {}
        self.active_entry: dict[int, _ContainerSubtree] = {}
        self.subtree_cache: dict[tuple[Any, ...], list[_ContainerSubtree]] = {}
        self.container_frame_cache: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        self.resolver_sizes: dict[Any, tuple[float, float]] = {}
        self.element_outer_deps: dict[Any, set[Any]] = {}
        self.flags_dirty = False
        self.style_reporter = style_reporter
        self.style_url = style_url
        self._retired: list[Box] = []
        self._frame_gen = 0
        self.box_gen: dict[int, int] = {}
        self.states: dict[int, _BlockState] = {}
        self.intrinsic_cache = IntrinsicCache(self.tick)
        # Text-mode buttons whose brackets wait for their final place.
        self.block_buttons: dict[ControlBox, None] = {}
        self.ib_baselines: dict[int, float] = {}
        self.first_baselines: dict[int, float] = {}
        self.last_baselines: dict[int, float] = {}
        self.flex_measure_cache: dict[
            tuple[Any, ...],
            tuple[Any, float, float, float | None, float | None],
        ] = {}
        self.static_pos: dict[int, tuple[float, float]] = {}
        self.cb_info: dict[int, tuple[float, float | None]] = {}
        self.table_cell_cache: dict[
            tuple[Any, ...], tuple[Any, float, float | None]
        ] = {}

    def mark_frame_live(self, fr: _Frame) -> None:
        """Record that ``fr`` is now the live layout of ``fr.root``."""
        gen = self._frame_gen + 1
        self._frame_gen = gen
        fr.gen = gen
        self.box_gen[id(fr.root)] = gen

    def is_frame_live(self, fr: _Frame) -> bool:
        """Return whether ``fr`` is still the live layout of ``fr.root``."""
        return fr.gen != 0 and self.box_gen.get(id(fr.root)) == fr.gen

    def direction(self, box: Box) -> str:
        """The used direction of ``box`` as a containing block."""
        return self.root_dir if box is self.root else box.style["direction"]

    def _sync_container_size(
        self,
        element: Any,
        rec_size: tuple[float, float],
        resolver: Any,
        *,
        invalidate: bool = True,
    ) -> None:
        """Update ``container_sizes`` and invalidate ``resolver`` only on change."""
        if self.container_sizes is not None:
            self.container_sizes[element] = rec_size
        prev_res = self.resolver_sizes.get(element)
        if prev_res != rec_size:
            if invalidate and prev_res is not None:
                resolver.invalidate_container(element)
            self.resolver_sizes[element] = rec_size

    def _outer_deps_valid(
        self, outer_deps: tuple[tuple[Any, tuple[float, float]], ...]
    ) -> bool:
        if not outer_deps:
            return True
        sizes = self.container_sizes
        if sizes is None:
            return False
        for anc, sz in outer_deps:
            if sizes.get(anc) != sz:
                return False
        return True

    def prepare_container(
        self, box: BlockBox, st: _BlockState, layout_key: Any = None
    ) -> _ContainerSubtree | None:
        """Record ``box``'s size and build or restore its deferred subtree."""
        if self.deferred is None:
            return None
        d = self.deferred.get(id(box))
        if d is None:
            return None
        _, y_cont = container_size_axes(box)
        rec_w = float(st.content_w)
        if y_cont and st.definite_h is not None:
            rec_h = float(_clamp_height(st, st.definite_h))
        else:
            rec_h = 0.0
        rec_size = (rec_w, rec_h)
        bid = id(box)
        snap = d.counters_snap
        counters_key = (
            snap[0],
            tuple((k, tuple(v)) for k, v in snap[1].items()) if snap[1] else (),
        )
        base_key = (
            d.element,
            rec_w,
            rec_h,
            id(d.el_style),
            d.quote_depth,
            d.parent_transparent,
            counters_key,
            0 if d.inside_marker is None else id(d.inside_marker),
        )

        active = self.active_entry.get(bid)
        if (
            active is not None
            and active.rec_size == rec_size
            and active.current_box is box
            and box.children is active.children
            and (active.layout_seq == 0 or active.layout_key == layout_key)
            and self._outer_deps_valid(active.outer_deps)
        ):
            self._sync_container_size(d.element, rec_size, d.resolver)
            return active

        candidates = self.subtree_cache.get(base_key)
        if candidates is not None:
            for entry in candidates:
                if (
                    (entry.layout_seq == 0 and entry.owner_box_id == bid)
                    or (
                        entry.layout_key == layout_key
                        and (
                            entry.owner_box_id == bid
                            or (
                                isinstance(entry.layout_key, tuple)
                                and entry.layout_key[0] == "root"
                            )
                        )
                    )
                ) and self._outer_deps_valid(entry.outer_deps):
                    prev_active = self.active_entry.get(bid)
                    old_flags = (
                        box.has_paint_float,
                        box.has_abs_pos,
                        box.has_stacking,
                    )
                    entry.apply_to(box, self)
                    if (
                        prev_active is not None
                        or (
                            box.has_paint_float,
                            box.has_abs_pos,
                            box.has_stacking,
                        )
                        != old_flags
                    ):
                        self.flags_dirty = True
                    return entry

        prev = self.prepared_containers.get(bid)
        prev_active = self.active_entry.get(bid)
        if prev_active is not None:
            prev_active.park(self)
        elif prev is not None:
            self._discard_container_subtree(box)
        if prev is not None:
            box.style = d.el_style
            box.is_flex = d.is_flex
            box.is_grid = d.is_grid
            box.flex_items = []
            box.grid_items = []
            if d.is_fieldset:
                box.fieldset = FieldsetInfo(rendered=False, cells=d.cells)
            box.children = [d.inside_marker] if d.inside_marker is not None else []
            box.has_float = False
            box.has_paint_float = False
            box.has_abs_pos = False
            box.has_stacking = d.base_has_stacking
        self._sync_container_size(d.element, rec_size, d.resolver)
        self.prepared_containers[bid] = rec_size
        old_flags = (box.has_paint_float, box.has_abs_pos, box.has_stacking)
        local_deferred: dict[int, Any] = {}
        dep_sink: set[Any] = set()
        has_sink = hasattr(d.resolver, "_container_dep_sink")
        prev_sink = d.resolver._container_dep_sink if has_sink else None
        if has_sink:
            d.resolver._container_dep_sink = dep_sink
        try:
            if self.style_reporter is None:
                build_container_subtree(d, deferred=local_deferred)
            else:
                with self.style_reporter.start("style", self.style_url) as style_work:
                    build_container_subtree(d, work=style_work, deferred=local_deferred)
        finally:
            if has_sink:
                d.resolver._container_dep_sink = prev_sink
        if local_deferred:
            self.deferred.update(local_deferred)
        if (
            isinstance(box, BlockBox)
            and box.fieldset is not None
            and box.fieldset.rendered
        ):
            box.overflow_clip = 0
        if (
            prev is not None
            or (box.has_paint_float, box.has_abs_pos, box.has_stacking) != old_flags
        ):
            self.flags_dirty = True
        sizes = self.container_sizes
        elem_deps = self.element_outer_deps.get(d.element)
        if dep_sink:
            if elem_deps is None:
                elem_deps = {anc for anc in dep_sink if anc is not d.element}
                if elem_deps:
                    self.element_outer_deps[d.element] = elem_deps
            else:
                elem_deps.update(anc for anc in dep_sink if anc is not d.element)
        outer_deps = (
            tuple(
                sorted(
                    ((anc, sizes[anc]) for anc in elem_deps if anc in sizes),
                    key=lambda item: id(item[0]),
                )
            )
            if elem_deps and sizes is not None
            else ()
        )
        entry = _ContainerSubtree(
            element=d.element,
            resolver=d.resolver,
            rec_size=rec_size,
            outer_deps=outer_deps,
            box=box,
            child_deferred=local_deferred,
        )
        self.active_entry[bid] = entry
        self.subtree_cache.setdefault(base_key, []).append(entry)
        return entry

    def ensure_frame_valid(
        self, fr: _Frame, *, skip_root: BlockBox | None = None
    ) -> bool:
        """Validate a cached ``_Frame`` and restore any parked container subtrees."""
        if not fr.has_containers:
            return True
        stack: list[_Frame] = [fr]
        to_restore: list[tuple[BlockBox, _ContainerSubtree, bool]] = []
        inv_or_covered: set[Any] = set()
        sizes = self.container_sizes
        while stack:
            cur = stack.pop()
            if cur.own_bindings:
                for cbox, entry, seq in cur.own_bindings:
                    if entry.layout_seq != seq or not self._outer_deps_valid(
                        entry.outer_deps
                    ):
                        return False
                    if cur is fr and cbox is skip_root:
                        continue
                    needs_size = (
                        sizes is not None and sizes.get(entry.element) != entry.rec_size
                    )
                    if (
                        entry.current_box is not cbox
                        or self.active_entry.get(id(cbox)) is not entry
                        or cbox.children is not entry.children
                        or needs_size
                    ):
                        if self.resolver_sizes.get(entry.element) != entry.rec_size:
                            covered = False
                            if inv_or_covered:
                                p = getattr(entry.element, "parent", None)
                                while p is not None:
                                    if p in inv_or_covered:
                                        covered = True
                                        break
                                    p = getattr(p, "parent", None)
                            do_inv = not covered
                            inv_or_covered.add(entry.element)
                        else:
                            do_inv = False
                        to_restore.append((cbox, entry, do_inv))
            for sf, _, _ in cur.subframes:
                if sf.has_containers:
                    stack.append(sf)
        for cbox, entry, do_inv in to_restore:
            entry.apply_to(cbox, self, invalidate=do_inv)
            self.flags_dirty = True
        return True

    def reuse_container_frame(
        self,
        box: BlockBox,
        entry: _ContainerSubtree,
        frame_key: tuple[Any, ...],
    ) -> _Frame | None:
        """Reuse a cached container ``_Frame`` when layout inputs and subtrees match."""
        cached = self.container_frame_cache.get(frame_key)
        if cached is None:
            return None
        (
            seq,
            cached_fr,
            cached_st,
            saved_bbox,
            saved_grid_geom,
            saved_padding,
            saved_border,
            saved_margin,
            saved_lines,
            saved_marker_bbox,
            saved_overflow_clip,
            f_bl,
            l_bl,
            ib_bl,
            cb,
        ) = cached
        old_root = cached_fr.root
        if entry.layout_seq != seq or not self.ensure_frame_valid(
            cached_fr, skip_root=None if old_root is box else old_root
        ):
            self.container_frame_cache.pop(frame_key, None)
            return None
        bid = id(box)
        self.states[bid] = _copy_block_state(cached_st, box)
        box.border_box = saved_bbox
        box.grid_geometry = saved_grid_geom
        box.padding = saved_padding
        box.border = saved_border
        box.margin = saved_margin
        box.lines = list(saved_lines)
        box.overflow_clip = saved_overflow_clip
        if box.marker is not None and saved_marker_bbox is not None:
            box.marker.border_box = saved_marker_bbox
        if f_bl is not None:
            self.first_baselines[bid] = f_bl
        else:
            self.first_baselines.pop(bid, None)
        if l_bl is not None:
            self.last_baselines[bid] = l_bl
        else:
            self.last_baselines.pop(bid, None)
        if ib_bl is not None:
            self.ib_baselines[bid] = ib_bl
        else:
            self.ib_baselines.pop(bid, None)
        if cb is not None:
            self.cb_info[bid] = cb
        else:
            self.cb_info.pop(bid, None)
        _note_block_button(self, box)
        if old_root is box:
            self.mark_frame_live(cached_fr)
            return cached_fr
        new_fr = _Frame(box)
        new_fr.members = [box if m is old_root else m for m in cached_fr.members]
        new_fr.subframes = list(cached_fr.subframes)
        new_fr.abs_static = list(cached_fr.abs_static)
        new_fr.has_containers = cached_fr.has_containers
        if cached_fr.own_bindings:
            new_fr.own_bindings = [
                (box if b is old_root else b, e, s)
                for b, e, s in cached_fr.own_bindings
            ]
        self.mark_frame_live(new_fr)
        return new_fr

    def store_container_frame(
        self,
        frame_key: tuple[Any, ...],
        seq: int,
        fr: _Frame,
        box: BlockBox,
    ) -> None:
        """Store a container ``_Frame`` and its root layout outputs for reuse."""
        bid = id(box)
        self.container_frame_cache[frame_key] = (
            seq,
            fr,
            _copy_block_state(self.states[bid], box),
            box.border_box,
            box.grid_geometry,
            box.padding,
            box.border,
            box.margin,
            list(box.lines) if box.lines else [],
            None if box.marker is None else box.marker.border_box,
            box.overflow_clip,
            self.first_baselines.get(bid),
            self.last_baselines.get(bid),
            self.ib_baselines.get(bid),
            self.cb_info.get(bid),
        )

    def _discard_container_subtree(self, container: BlockBox) -> None:
        """Retire ``container``'s old descendants before rebuilding at a new size."""
        assert self.deferred is not None
        stack: list[Box] = list(container.children)
        self._retired.extend(stack)
        while stack:
            node = stack.pop()
            nid = id(node)
            self.deferred.pop(nid, None)
            self.prepared_containers.pop(nid, None)
            self.states.pop(nid, None)
            self.intrinsic_cache.pop(nid, None)
            self.first_baselines.pop(nid, None)
            self.last_baselines.pop(nid, None)
            self.ib_baselines.pop(nid, None)
            self.static_pos.pop(nid, None)
            self.cb_info.pop(nid, None)
            if isinstance(node, ControlBox):
                self.block_buttons.pop(node, None)
            children = getattr(node, "children", ())
            if children:
                self._retired.extend(children)
                stack.extend(children)


class _Frame:
    """An isolated layout: a BFC root (float, inline-block, ...) and its subtree.

    Coordinates inside are relative to the root's border box until
    :func:`_absolutize` places the frame. ``members`` lists the boxes whose
    geometry needs that translation; ``subframes`` are nested frames with the
    offset of their root's border box in this frame.
    """

    __slots__ = (
        "abs_static",
        "gen",
        "has_containers",
        "members",
        "own_bindings",
        "root",
        "subframes",
    )

    def __init__(self, root: Box) -> None:
        self.root = root
        self.members: list[Box] = []
        self.subframes: list[tuple[_Frame, float, float]] = []
        self.abs_static: list[Box] = []
        self.own_bindings: list[tuple[BlockBox, _ContainerSubtree, int]] | None = None
        self.has_containers = False
        self.gen = 0


def _drive(job: Any) -> Any:
    """Run a job generator, and the jobs it yields, without recursion."""
    stack = [job]
    send: Any = None
    while True:
        try:
            request = stack[-1].send(send)
        except StopIteration as stop:
            stack.pop()
            send = stop.value
            if not stack:
                return send
            continue
        stack.append(request)
        send = None


def _translate_lines(
    box: BlockBox,
    dx: float,
    dy: float,
    tick: Callable[[], object] | None = None,
) -> None:
    """Shift a block's line boxes (and inline replaced boxes) by ``(dx, dy)``."""
    for line in box.lines:
        if tick is not None:
            tick()
        lr = line.rect
        line.rect = Rect(lr.x + dx, lr.y + dy, lr.width, lr.height)
        line.baseline += dy
        for ibf in line.inline_boxes:
            ir = ibf.rect
            ibf.rect = Rect(ir.x + dx, ir.y + dy, ir.width, ir.height)
            ibf.baseline += dy
        for frag in line.fragments:
            fr = frag.rect
            frag.rect = Rect(fr.x + dx, fr.y + dy, fr.width, fr.height)
            frag.baseline += dy
            if isinstance(frag.box, ReplacedBox):
                rb = frag.box.border_box
                frag.box.border_box = Rect(rb.x + dx, rb.y + dy, rb.width, rb.height)


def _shift_ifc_static_pos(
    box: BlockBox,
    dx: float,
    dy: float,
    static_pos: dict[int, tuple[float, float]],
    abs_static: list[Box] | None = None,
) -> None:
    """Shift recorded static positions of abs-pos descendants in an IFC block."""
    stack: list[Box] = list(box.children)
    while stack:
        c = stack.pop()
        if c.is_abs_pos:
            sp = static_pos.get(id(c))
            if sp is not None:
                static_pos[id(c)] = (sp[0] + dx, sp[1] + dy)
                if abs_static is not None:
                    abs_static.append(c)
        elif isinstance(c, InlineBox) and c.has_abs_pos:
            stack.extend(c.children)


def _absolutize(
    frame: _Frame,
    static_pos: dict[int, tuple[float, float]] | None = None,
    tick: Callable[[], object] | None = None,
) -> None:
    """Turn the frame-relative coordinates of every nested frame into page ones."""
    stack = [(sf, dx, dy) for sf, dx, dy in frame.subframes]
    while stack:
        fr, ax, ay = stack.pop()
        root = fr.root
        for box in fr.members:
            if box is not root:
                rb = box.border_box
                box.border_box = Rect(rb.x + ax, rb.y + ay, rb.width, rb.height)
            if isinstance(box, BlockBox) and box.lines:
                _translate_lines(box, ax, ay, tick)
            if isinstance(box, BlockBox) and box.marker is not None:
                mb = box.marker.border_box
                box.marker.border_box = Rect(mb.x + ax, mb.y + ay, mb.width, mb.height)
        if static_pos is not None and fr.abs_static:
            for ab in fr.abs_static:
                sp = static_pos.get(id(ab))
                if sp is not None:
                    static_pos[id(ab)] = (sp[0] + ax, sp[1] + ay)
        rb = root.border_box
        root.border_box = Rect(ax, ay, rb.width, rb.height)
        for sf, dx, dy in fr.subframes:
            stack.append((sf, ax + dx, ay + dy))


def _note_block_button(ctx: _Ctx, box: BlockBox) -> None:
    """Keep a flex or grid ``<button>`` in text mode for its brackets."""
    if isinstance(box, ControlBox) and box.cells and box.kind == "button-element":
        ctx.block_buttons[box] = None


def _bfc_info(ctx: _Ctx, box: Box) -> bool:
    """Set ``overflow_clip`` and return whether ``box`` establishes a BFC."""
    if isinstance(box, ReplacedBox):
        return True
    assert isinstance(box, BlockBox)
    if box is ctx.overflow_prop or box.is_anonymous:
        box.overflow_clip = 0
        return _establishes_bfc(box, False, overflow_bfc=False)
    style = box.style
    ox = style["overflow-x"]
    oy = style["overflow-y"]
    box.overflow_clip = (1 if ox != "visible" else 0) | (2 if oy != "visible" else 0)
    overflow_bfc = ox not in ("visible", "clip") or oy not in ("visible", "clip")
    return _establishes_bfc(box, False, overflow_bfc=overflow_bfc)


def _new_state(
    ctx: _Ctx,
    box: BlockBox,
    containing_w: float,
    parent_def_h: float | None,
    parent_align: str,
    parent_dir: str,
) -> _BlockState:
    """State of an in-flow block that does not establish a BFC (engine)."""
    measurer = ctx.measurer
    style = box.style
    if ctx.work is not None:
        ctx.work.visit(id(box))
    st = _BlockState(box, False)
    st.resolved_align = _resolve_text_align(
        style["text-align"], style["direction"], parent_align, parent_dir
    )
    pad_l, pad_r, bor_l, bor_r, ml, cw, mr = _compute_horizontal_geometry(
        box,
        style,
        containing_w,
        measurer,
        ctx.intrinsic_cache,
        parent_dir=parent_dir,
        parent_def_h=parent_def_h,
    )
    st.pad_l, st.pad_r, st.bor_l, st.bor_r = pad_l, pad_r, bor_l, bor_r
    st.mar_l, st.mar_r, st.content_w = ml, mr, cw
    _resolve_vertical_box_props(st, containing_w, parent_def_h, measurer)
    if ctx.quirks:
        _apply_height_quirks(ctx, st, parent_def_h)
    box.padding = Edges(st.pad_t, st.pad_r, st.pad_b, st.pad_l)
    box.border = Edges(st.bor_t, st.bor_r, st.bor_b, st.bor_l)
    box.margin = Edges(st.mar_t, st.mar_r, st.mar_b, st.mar_l)
    st.x = 0.0
    st.y = None  # type: ignore[assignment]
    st.cleared = False
    st.inline_h = 0.0
    ctx.states[id(box)] = st
    if ctx.record_pos and style["position"] == "relative":
        ctx.cb_info[id(box)] = (containing_w, parent_def_h)
    return st


def _bfc_need(ctx: _Ctx, box: Box, cw: float) -> tuple[bool, float]:
    """Margin-box width a BFC root needs beside floats (CSS 2.2 §9.5).

    Returns ``(is_auto, need)``: for an auto width ``need`` is the smallest
    margin box (min-content plus chrome), otherwise the margin box of the
    resolved width, with auto margins counted as zero.
    """
    measurer = ctx.measurer
    style = box.style
    raw_ml = style["margin-left"]
    raw_mr = style["margin-right"]
    ml = 0.0 if raw_ml == "auto" else measurer.snap_inline(_resolve_length(raw_ml, cw))
    mr = 0.0 if raw_mr == "auto" else measurer.snap_inline(_resolve_length(raw_mr, cw))
    if isinstance(box, ReplacedBox):
        pad = max(
            0.0, measurer.snap_inline(_resolve_length(style["padding-left"], cw))
        ) + max(0.0, measurer.snap_inline(_resolve_length(style["padding-right"], cw)))
        bor = max(0.0, measurer.snap_inline(float(style["border-left-width"]))) + max(
            0.0, measurer.snap_inline(float(style["border-right-width"]))
        )
        rep_w, _ = compute_replaced_size(box, cw, None, measurer)
        return False, rep_w + pad + bor + ml + mr
    assert isinstance(box, BlockBox)
    pad_l, pad_r, bor_l, bor_r, _ml, content_w, _mr = _compute_horizontal_geometry(
        box, style, cw, measurer, ctx.intrinsic_cache
    )
    chrome = pad_l + pad_r + bor_l + bor_r
    if style["width"] == "auto":
        intrinsic = compute_intrinsic_sizes(box, measurer, ctx.intrinsic_cache)
        return True, intrinsic.min_content + chrome + ml + mr
    return False, content_w + chrome + ml + mr


def _collect_ifc_jobs(children: list[Box]) -> list[Box]:
    """Inline-blocks and floats in an inline formatting context, in source order."""
    result: list[Box] = []
    stack: list[Box] = list(reversed(children))
    while stack:
        box = stack.pop()
        if box.is_float:
            result.append(box)
        elif isinstance(box, InlineBox):
            stack.extend(reversed(box.children))
        elif isinstance(box, BlockBox) and box.is_inline_block:
            result.append(box)
    return result


def _only_floats(box: BlockBox) -> bool:
    """Whether ``box`` holds floats and nothing else but collapsible space.

    Such a box is walked like one with blocks inside, so that the floats wait
    until the margins that collapse through it are known.
    """
    if not box.has_float or isinstance(box, ControlBox):
        return False
    for child in box.children:
        if child.is_float:
            continue
        if not isinstance(child, TextBox) or child.text.strip(" \t\n\r\f"):
            return False
        if child.text and child.style["white-space-collapse"] != "collapse":
            return False
    return True


class _Walk:
    """A block container being walked in order by the float-aware engine."""

    __slots__ = ("align", "box", "cw", "cx", "dir", "idx", "kids", "st")

    def __init__(
        self,
        box: BlockBox | None,
        st: _BlockState | None,
        cx: float,
        cw: float,
        kids: list[Box],
        align: str,
        direction: str,
    ) -> None:
        self.box = box
        self.st = st
        self.cx = cx
        self.cw = cw
        self.kids = kids
        self.idx = 0
        self.align = align
        self.dir = direction


def _engine(ctx: _Ctx, root: BlockBox, rst: _BlockState, ox0: float, oy0: float) -> Any:
    """Lay out the block formatting context rooted at ``root`` in order.

    Used for BFC roots whose subtree holds floats (``has_float``): vertical
    positions depend on the floats placed so far, so heights cannot be
    computed bottom-up as the float-free pass does. Coordinates are those of
    ``root``'s border box (BFC coordinates); isolated children (floats,
    inline-blocks, blocks that establish BFCs) are separate frames laid out
    by yielded jobs. Margin collapsing follows CSS 2.2 §8.3.1 with a "chain"
    of boxes whose top margins still collapse with the pending margin: their
    position is decided when the first non-collapsing content is met.
    """
    measurer = ctx.measurer
    states = ctx.states
    fc = FloatContext(rst.content_w)
    frame = _Frame(root)
    members = frame.members
    members.append(root)
    subframes = frame.subframes
    region: list[tuple[BlockBox, _BlockState]] = []
    ifcs: list[tuple[BlockBox, _BlockState, dict[int, _Frame]]] = []
    ufl: list[tuple[Box, _BlockState, str, float, float, str, _Frame]] = []
    chain: list[_BlockState] = []
    # Absolutely positioned boxes whose static position is that of the chain.
    chain_abs: list[tuple[Box, float]] = []
    y = 0.0
    pending: _Group | None = None
    first_bl: float | None = None
    last_bl: float | None = None
    root_ct = rst.bor_t + rst.pad_t
    quirks = ctx.quirks
    merge = _merge_quirk_groups if quirks else _merge_groups
    # Whether nothing has been placed since the start edge of ``body`` or of a
    # cell, so that the pending quirky margins do not count.
    at_start = quirks and _is_quirk_container(root)

    def own_group(box: Box, val: float, side: int) -> _Group:
        if quirks:
            return _quirk_group(val, _quirk_flags(box) & side)
        return _margin_group(val)

    def tentative() -> float:
        if pending is None:
            return y
        if at_start:
            return y + pending[2] - pending[3]
        return y + pending[0] - pending[1]

    def place_float(
        fb: Box,
        fst: _BlockState,
        side: str,
        cl: float,
        cr: float,
        clr: str,
        fr: _Frame,
        ymin: float,
    ) -> None:
        bw = fst.bor_l + fst.pad_l + fst.content_w + fst.pad_r + fst.bor_r
        bh = fst.bor_t + fst.pad_t + fst.content_h + fst.pad_b + fst.bor_b
        mw = fst.mar_l + bw + fst.mar_r
        mh = fst.mar_t + bh + fst.mar_b
        if clr != "none":
            cy = fc.clear_y(clr)
            ymin = max(ymin, cy)
        fx, fy = fc.place(side, mw, mh, cl, cr, ymin)
        subframes.append((fr, fx + fst.mar_l + ox0, fy + fst.mar_t + oy0))

    def flush() -> None:
        if not ufl:
            return
        ty = tentative()
        for entry in ufl:
            place_float(*entry, ty)
        ufl.clear()

    def place_chain(at: float) -> None:
        for c in chain:
            c.y = at
        chain.clear()
        for ab, sx in chain_abs:
            ctx.static_pos[id(ab)] = (sx, at)
        chain_abs.clear()

    def resolve() -> None:
        nonlocal y, pending, at_start
        if pending is not None:
            y = tentative()
            pending = None
        at_start = False
        place_chain(y)
        flush()
        if fc.count:
            fc.prune(y)

    def settle() -> float:
        """Place what waits for the pending margin at the end of a box whose
        own height hides that margin, and return that position."""
        nonlocal at_start
        flush()
        y_end = tentative()
        at_start = False
        place_chain(y_end)
        return y_end

    def top_edge(kid: Box, mt: float, direction: str) -> float | None:
        """Join ``kid``'s top margin to the pending one, or apply clearance.

        Returns the border-edge position when clearance is introduced
        (CSS 2.2 §9.5.2): the margins collapsed so far are then resolved
        without ``kid``'s own top margin, which no longer collapses with them.
        """
        nonlocal pending
        mg = own_group(kid, mt, 1)
        merged = mg if pending is None else merge(pending, mg)
        clr = logical_float_side(kid.style["clear"], direction)
        if clr != "none":
            waiting = bool(ufl)
            flush()
            if fc.count:
                cy = fc.clear_y(clr)
                if waiting and cy > tentative():
                    # The floats just placed settled where everything before
                    # ``kid`` goes, whatever its own margin is (as Chrome).
                    resolve()
                    return cy
                hypothetical = _without_quirky(merged) if at_start else merged
                if cy > y + _collapse_value(hypothetical):
                    resolve()
                    return cy
        pending = merged
        return None

    def finish(box: BlockBox, st: _BlockState, is_ifc: bool, ih: float) -> None:
        nonlocal y, pending
        is_root = st is rst
        top_sep = st.bor_t > 0.0 or st.pad_t > 0.0
        bot_sep = st.bor_b > 0.0 or st.pad_b > 0.0
        if not is_root and not st.cleared and not top_sep and not bot_sep:
            if is_ifc:
                raw = 0.0 if st.definite_h is None else st.definite_h
                collapsible = (
                    ih == 0.0
                    and _clamp_height(st, raw) == 0.0
                    and st.quirk_fill is None
                )
            else:
                collapsible = (
                    st.y is None
                    and (st.definite_h is None or st.definite_h == 0.0)
                    and st.min_h == 0.0
                    and st.quirk_fill is None
                )
            if collapsible:
                st.content_h = 0.0
                st.self_collapsing = True
                parent = walks[-1].st
                if parent is not None and parent.y is not None:
                    # Its own end margin does not move its top edge, nor what
                    # it holds (CSS 2.2 section 8.3.1).
                    flush()
                    place_chain(tentative())
                # A quirky start margin makes both margins of an empty box so.
                mg = own_group(box, st.mar_b, 3)
                pending = mg if pending is None else merge(pending, mg)
                region.append((box, st))
                return
        st.self_collapsing = False
        if (
            is_root
            and quirks
            and pending is not None
            and getattr(box, "table_role", None) == "cell"
        ):
            strip = _without_quirky if at_start else _without_quirky_at_end
            pending = strip(pending)
        if st.y is None or is_root:
            resolve()
        ct = st.y + st.bor_t + st.pad_t
        if is_ifc:
            ih = _fill_viewport(st, ih, st.mar_t, st.mar_b)
        if box.style["text-overflow"][-1] != "clip":
            _mark_text_overflow(box)
        if is_root:
            if container_size_axes(box)[1]:
                auto = 0.0
            else:
                auto = ih if is_ifc else y - ct
                if fc.count and fc.max_bottom - ct > auto:
                    auto = fc.max_bottom - ct
                clamped = _clamp_lines(ctx, box, st, states, True)
                if clamped is not None:
                    auto = clamped
            auto = _fill_viewport(st, auto, st.mar_t, st.mar_b)
            st.auto_h = auto
            st.content_h = _clamp_height(
                st, auto if st.definite_h is None else st.definite_h
            )
        elif is_ifc:
            st.content_h = _clamp_height(
                st, ih if st.definite_h is None else st.definite_h
            )
            y = ct + st.content_h + st.pad_b + st.bor_b
            pending = own_group(box, st.mar_b, 2)
        elif bot_sep or st.definite_h is not None:
            y_end = settle()
            auto = _fill_viewport(st, y_end - ct, st.y - root_ct, st.mar_b)
            st.content_h = _clamp_height(
                st, auto if st.definite_h is None else st.definite_h
            )
            y = ct + st.content_h + st.pad_b + st.bor_b
            pending = own_group(box, st.mar_b, 2)
        else:
            mg = own_group(box, st.mar_b, 2)
            merged = mg if pending is None else merge(pending, mg)
            auto = _fill_viewport(st, y - ct, st.y - root_ct, _collapse_value(merged))
            st.content_h = _clamp_height(st, auto)
            if st.content_h != y - ct:
                settle()
            # A height set by min-height or max-height keeps the margin inside.
            pending = merged if st.content_h == auto else mg
            y = ct + st.content_h
        st.top_group = _margin_group(st.mar_t)
        st.bottom_group = _margin_group(st.mar_b)
        region.append((box, st))

    rst.x = 0.0
    rst.y = 0.0
    rst.cleared = False
    rst.inline_h = 0.0
    walks: list[_Walk] = [
        _Walk(None, None, 0.0, 0.0, [root], rst.resolved_align, "ltr")
    ]
    while walks:
        w = walks[-1]
        if w.idx >= len(w.kids):
            walks.pop()
            if w.box is not None and w.st is not None:
                finish(w.box, w.st, False, 0.0)
            continue
        kid = w.kids[w.idx]
        w.idx += 1
        kstyle = kid.style

        if kid is root:
            st = rst
            y = root_ct
            pending = None
            cx = rst.bor_l + rst.pad_l
        elif kid.is_float:
            fr = yield _frame(
                ctx,
                kid,
                w.cw,
                _child_basis(w.st) if w.st is not None else None,
                w.align,
                w.dir,
                False,
            )
            fst = states[id(kid)]
            side = logical_float_side(kstyle["float"], w.dir)
            clr = logical_float_side(kstyle["clear"], w.dir)
            entry = (
                kid,
                fst,
                "right" if side == "right" else "left",
                w.cx,
                w.cx + w.cw,
                clr,
                fr,
            )
            if w.st is not None and w.st.y is None:
                ufl.append(entry)
            else:
                # As in browsers, a margin that follows does not move it.
                flush()
                place_float(*entry, tentative())
            continue
        elif kid.is_abs_pos:
            if ctx.record_pos:
                sx = w.cx + w.cw if w.dir == "rtl" else w.cx
                if w.st is not None and w.st.y is None:
                    chain_abs.append((kid, sx))
                else:
                    ctx.static_pos[id(kid)] = (sx, tentative())
                frame.abs_static.append(kid)
            continue
        elif not isinstance(kid, (BlockBox, ReplacedBox)) or not _is_block_level(kid):
            continue
        elif _bfc_info(ctx, kid):
            cw = w.cw
            raw_mt = kstyle["margin-top"]
            mt = (
                0.0
                if raw_mt == "auto"
                else measurer.snap_block(_resolve_length(raw_mt, cw))
            )
            cy = top_edge(kid, mt, w.dir)
            if cy is None:
                resolve()
                ytop = y
            else:
                ytop = cy
            auto_w, need = _bfc_need(ctx, kid, cw)
            del auto_w
            y_try = ytop
            eq: float | None = None
            left = w.cx
            while True:
                lx, rx = fc.band(y_try, 0.0)
                if lx == -math.inf and rx == math.inf:
                    break
                lo = max(lx, w.cx)
                hi = min(rx, w.cx + cw)
                if hi >= lo and hi - lo + 1e-6 >= need:
                    if lo > w.cx or hi < w.cx + cw:
                        left = lo
                        eq = hi - lo
                    break
                ny = fc.next_change(y_try, 0.0)
                if ny == math.inf or ny <= y_try:
                    break
                y_try = ny
            fr = yield _frame(
                ctx,
                kid,
                cw,
                _child_basis(w.st) if w.st is not None else None,
                w.align,
                w.dir,
                False,
                eq,
            )
            kst = states[id(kid)]
            subframes.append((fr, left + kst.mar_l + ox0, y_try + oy0))
            kh = kst.bor_t + kst.pad_t + kst.content_h + kst.pad_b + kst.bor_b
            if kst.first_line_baseline is not None and first_bl is None:
                first_bl = y_try + kst.first_line_baseline
            if kst.last_line_baseline is not None:
                last_bl = y_try + kst.last_line_baseline
            y = y_try + kh
            pending = own_group(kid, kst.mar_b, 2)
            if fc.count and not chain and kst.mar_b >= 0.0:
                fc.prune(y)
            continue
        else:
            assert isinstance(kid, BlockBox)
            st = _new_state(
                ctx,
                kid,
                w.cw,
                _child_basis(w.st) if w.st is not None else None,
                w.align,
                w.dir,
            )
            st.x = w.cx + st.mar_l
            cy = top_edge(kid, st.mar_t, w.dir)
            if cy is not None:
                st.cleared = True
                st.y = cy
            else:
                chain.append(st)
                if st.bor_t > 0.0 or st.pad_t > 0.0:
                    resolve()
            if quirks and _is_quirk_container(kid):
                at_start = True
            if st.y is not None:
                y = st.y + st.bor_t + st.pad_t
            cx = st.x + st.bor_l + st.pad_l
        assert isinstance(kid, BlockBox)

        kdir = ctx.direction(kid)
        if any(_is_block_level(c) for c in kid.children) or _only_floats(kid):
            walks.append(
                _Walk(kid, st, cx, st.content_w, kid.children, st.resolved_align, kdir)
            )
            continue

        # Inline formatting context: isolated children first, then the lines.
        jframes: dict[int, _Frame] = {}
        for jb in _collect_ifc_jobs(kid.children):
            jframes[id(jb)] = yield _frame(
                ctx, jb, st.content_w, _child_basis(st), st.resolved_align, kdir, False
            )
        if kid.children or isinstance(kid, ControlBox):
            # An empty box leaves earlier floats waiting for the final margin.
            flush()
        ty = tentative()
        env = (
            FloatEnv(fc, cx, ty, cx, cx + st.content_w)
            if (kid.has_float or fc.count)
            else None
        )
        ih = layout_content(
            kid,
            st,
            measurer,
            force_wrap=ctx.force_wrap,
            inline_block_baselines=ctx.ib_baselines,
            floats=env,
            static_pos=ctx.static_pos if ctx.record_pos else None,
            tick=ctx.tick,
        )
        if env is not None:
            for fb, fx, fy in env.placed:
                fst = states[id(fb)]
                subframes.append(
                    (jframes[id(fb)], fx + fst.mar_l + ox0, fy + fst.mar_t + oy0)
                )
        control_baseline(kid, st)
        st.inline_h = ih
        ifcs.append((kid, st, jframes))
        if kid.lines:
            if first_bl is None:
                first_bl = ty + kid.lines[0].baseline
            last_bl = ty + kid.lines[-1].baseline
        finish(kid, st, True, ih)

    for kid, st, jframes in ifcs:
        if not kid.lines and not kid.has_abs_pos:
            continue
        cxl = st.x + st.bor_l + st.pad_l + ox0
        cyl = st.y + st.bor_t + st.pad_t + oy0
        _shift_lines(kid, cxl, cyl, tick=ctx.tick)
        if ctx.record_pos and kid.has_abs_pos:
            _shift_ifc_static_pos(kid, cxl, cyl, ctx.static_pos, frame.abs_static)
        for line in kid.lines:
            for frag in line.fragments:
                fb = frag.box
                if isinstance(fb, BlockBox) and fb.is_inline_block:
                    rb = fb.border_box
                    subframes.append((jframes[id(fb)], rb.x, rb.y))

    for box, st in region:
        bw = st.bor_l + st.pad_l + st.content_w + st.pad_r + st.bor_r
        bh = st.bor_t + st.pad_t + st.content_h + st.pad_b + st.bor_b
        box.border_box = Rect(st.x + ox0, st.y + oy0, bw, bh)
        if box is not root:
            members.append(box)
        if box.marker is not None and box.marker.is_outside:
            content_x = st.x + ox0 + st.bor_l + st.pad_l
            content_y = st.y + oy0 + st.bor_t + st.pad_t
            _place_outside_marker(
                box, content_x, content_y, st.content_w, st.definite_h, measurer
            )

    rst.first_line_baseline = first_bl
    rst.last_line_baseline = last_bl
    if root.overflow_clip == 0:
        if first_bl is not None:
            ctx.first_baselines[id(root)] = first_bl
        if last_bl is not None:
            ctx.last_baselines[id(root)] = last_bl
    if root.is_inline_block:
        border_h = rst.bor_t + rst.pad_t + rst.content_h + rst.pad_b + rst.bor_b
        if root.overflow_clip == 0 and last_bl is not None:
            ctx.ib_baselines[id(root)] = rst.mar_t + last_bl
        else:
            ctx.ib_baselines[id(root)] = rst.mar_t + border_h + rst.mar_b
    return frame


def _place_outside_marker(
    box: BlockBox,
    content_x: float,
    content_y: float,
    content_w: float,
    definite_h: float | None,
    measurer: TextMeasurer,
) -> None:
    m = box.marker
    if m is None or not m.is_outside:
        return
    if m.items:
        items_w, above, below = layout_marker_box(m, content_w, definite_h, measurer)
        m_fm = measurer.font_metrics(m.style)
        baseline = (
            box.lines[0].baseline if box.lines else content_y + max(m_fm.ascent, above)
        )
        m.border_box = Rect(
            content_x - items_w - m.gap,
            baseline - above,
            items_w,
            above + below,
        )
    else:
        marker_w = measurer.measure_width(m.text, m.style)
        marker_h = measurer.line_height(m.style)
        marker_y = box.lines[0].rect.y if box.lines else content_y
        m.border_box = Rect(content_x - marker_w, marker_y, marker_w, marker_h)


def _finish_frame(
    ctx: _Ctx,
    fr: _Frame,
    own_bindings: list[tuple[BlockBox, _ContainerSubtree, int]] | None,
    root_cache_info: tuple[tuple[Any, ...], _ContainerSubtree, int] | None,
) -> _Frame:
    """Attach container bindings, mark ``fr`` live, and store cached frames."""
    ctx.mark_frame_live(fr)
    if own_bindings is not None:
        if own_bindings:
            fr.own_bindings = own_bindings
            fr.has_containers = True
        elif fr.subframes:
            for sf, _, _ in fr.subframes:
                if sf.has_containers:
                    fr.has_containers = True
                    break
        if root_cache_info is not None:
            frame_key, _entry, seq = root_cache_info
            rbox = fr.root
            assert isinstance(rbox, BlockBox)
            ctx.store_container_frame(frame_key, seq, fr, rbox)
    return fr


def _frame(
    ctx: _Ctx,
    root_box: BlockBox | ReplacedBox,
    containing_w: float,
    parent_def_h: float | None,
    parent_align: str,
    parent_dir: str,
    is_root: bool,
    eq_width: float | None = None,
    abs_size: tuple[float, float | None] | None = None,
) -> Any:
    """Job: lay out the subtree of ``root_box`` and return its :class:`_Frame`.

    The float-free pass: pass 1 sizes boxes top-down and finishes heights and
    margin collapsing bottom-up, pass 2 positions them top-down. A subtree
    that holds floats and establishes a BFC is a job of its own (a nested
    frame), and the BFC root of this frame goes to :func:`_engine` when it
    holds floats itself. Only the document frame (``is_root``) positions in
    page coordinates; the others are translated by :func:`_absolutize`.
    """
    measurer = ctx.measurer
    states = ctx.states
    intrinsic_cache = ctx.intrinsic_cache
    ib_baselines = ctx.ib_baselines
    overflow_prop = ctx.overflow_prop
    force_wrap = ctx.force_wrap
    job_frames: dict[int, _Frame] = {}
    result = _Frame(root_box)
    root: Any = root_box
    has_deferred = ctx.deferred is not None
    own_bindings: list[tuple[BlockBox, _ContainerSubtree, int]] | None = (
        [] if has_deferred else None
    )
    root_cache_info: tuple[tuple[Any, ...], _ContainerSubtree, int] | None = None

    # Pass 1: Iterative pre-order + post-order sizing and margin collapsing.
    # Frame: ("enter", box, containing_w, parent_def_h, parent_align, parent_dir, is_root)
    #        ("exit", box)
    stack: list[Any] = [
        ("enter", root, containing_w, parent_def_h, parent_align, parent_dir, is_root)
    ]

    while stack:
        frame = stack.pop()
        if frame[0] == "exit":
            box: BlockBox = frame[1]
            st = states[id(box)]
            cstates = [states[id(c)] for c in box.children if _is_block_level(c)]
            _finalize_block_container(
                st,
                cstates,
                measurer,
                force_wrap=force_wrap,
                inline_block_baselines=ib_baselines,
                static_pos=ctx.static_pos if ctx.record_pos else None,
                blocks=ctx.block_buttons,
                quirks=ctx.quirks,
                tick=ctx.tick,
            )
            if box.style["text-overflow"][-1] != "clip":
                _mark_text_overflow(box)
            clamped = _clamp_lines(ctx, box, st, states, False)
            if clamped is not None and st.definite_h is None:
                st.content_h = _clamp_height(st, clamped)
            keeps_baseline = box.overflow_clip == 0 or isinstance(box, ControlBox)
            if keeps_baseline:
                if st.first_line_baseline is not None:
                    ctx.first_baselines[id(box)] = st.first_line_baseline
                else:
                    ctx.first_baselines.pop(id(box), None)
                if st.last_line_baseline is not None:
                    ctx.last_baselines[id(box)] = st.last_line_baseline
                else:
                    ctx.last_baselines.pop(id(box), None)
            else:
                ctx.first_baselines.pop(id(box), None)
                ctx.last_baselines.pop(id(box), None)
            if box.is_inline_block:
                border_w = st.bor_l + st.pad_l + st.content_w + st.pad_r + st.bor_r
                border_h = st.bor_t + st.pad_t + st.content_h + st.pad_b + st.bor_b
                box.border_box = Rect(0.0, 0.0, border_w, border_h)
                if keeps_baseline and st.last_line_baseline is not None:
                    ib_baselines[id(box)] = st.mar_t + st.last_line_baseline
                else:
                    ib_baselines[id(box)] = st.mar_t + border_h + st.mar_b
            continue

        if frame[0] == "content":
            # A fieldset's legend is done: size its content box.
            fbox: BlockBox = frame[1]
            st = states[id(fbox)]
            legend, content = fbox.children
            assert isinstance(legend, BlockBox)
            reserve_legend(fbox, st, states[id(legend)], measurer)
            stack.append(
                (
                    "enter",
                    content,
                    st.content_w,
                    _child_basis(st),
                    st.resolved_align,
                    fbox.style["direction"],
                    False,
                )
            )
            continue

        # Not ``is_root``: pass 2 needs this function's own argument.
        _, box, containing_w, parent_def_h, parent_align, parent_dir, at_root = frame
        if ctx.work is not None:
            ctx.work.visit(id(box))
        if has_deferred and id(box) in ctx.deferred:  # type: ignore[operator]
            d_pre = ctx.deferred[id(box)]  # type: ignore[index]
            if box.style is not d_pre.el_style:
                box.style = d_pre.el_style
                box.is_flex = d_pre.is_flex
                box.is_grid = d_pre.is_grid
        st = _BlockState(box, at_root)
        style = box.style
        if isinstance(box, ReplacedBox):
            st.is_bfc = True
        elif box is overflow_prop or box.is_anonymous:
            box.overflow_clip = 0
            st.is_bfc = _establishes_bfc(box, at_root, overflow_bfc=False)
        else:
            ox = style["overflow-x"]
            oy = style["overflow-y"]
            box.overflow_clip = (1 if ox != "visible" else 0) | (
                2 if oy != "visible" else 0
            )
            overflow_bfc = ox not in ("visible", "clip") or oy not in (
                "visible",
                "clip",
            )
            st.is_bfc = _establishes_bfc(box, at_root, overflow_bfc=overflow_bfc)
        if (
            st.is_bfc
            and (
                box.has_float
                or (
                    isinstance(box, BlockBox)
                    and (box.is_flex or box.is_grid or box.table_role == "wrapper")
                )
            )
            and box is not root
        ):
            job_frames[id(box)] = yield _frame(
                ctx, box, containing_w, parent_def_h, parent_align, parent_dir, False
            )
            continue
        st.resolved_align = _resolve_text_align(
            style["text-align"], style["direction"], parent_align, parent_dir
        )
        if ctx.record_pos and style["position"] == "relative":
            ctx.cb_info[id(box)] = (containing_w, parent_def_h)

        if isinstance(box, ReplacedBox):
            pad_l = max(
                0.0,
                measurer.snap_inline(
                    _resolve_length(style["padding-left"], containing_w)
                ),
            )
            pad_r = max(
                0.0,
                measurer.snap_inline(
                    _resolve_length(style["padding-right"], containing_w)
                ),
            )
            bor_l = max(0.0, measurer.snap_inline(float(style["border-left-width"])))
            bor_r = max(0.0, measurer.snap_inline(float(style["border-right-width"])))
            rep_w, rep_h = compute_replaced_size(
                box, containing_w, parent_def_h, measurer
            )
            if box.is_float:
                raw_ml = style["margin-left"]
                raw_mr = style["margin-right"]
                ml = (
                    0.0
                    if raw_ml == "auto"
                    else measurer.snap_inline(_resolve_length(raw_ml, containing_w))
                )
                mr = (
                    0.0
                    if raw_mr == "auto"
                    else measurer.snap_inline(_resolve_length(raw_mr, containing_w))
                )
                cw = rep_w
            else:
                eq = eq_width if box is root and eq_width is not None else containing_w
                ml, cw, mr = _solve_horizontal(
                    eq,
                    rep_w,
                    style["margin-left"],
                    style["margin-right"],
                    pad_l + pad_r,
                    bor_l + bor_r,
                    parent_dir,
                    measurer,
                    box.block_align,
                )
            st.pad_l, st.pad_r = pad_l, pad_r
            st.bor_l, st.bor_r = bor_l, bor_r
            st.mar_l, st.mar_r = ml, mr
            st.content_w = cw
            _resolve_vertical_box_props(st, containing_w, parent_def_h, measurer)
            st.definite_h = rep_h
            st.content_h = rep_h
            st.self_collapsing = False
            st.top_group = _margin_group(st.mar_t)
            st.bottom_group = _margin_group(st.mar_b)
            box.padding = Edges(st.pad_t, st.pad_r, st.pad_b, st.pad_l)
            box.border = Edges(st.bor_t, st.bor_r, st.bor_b, st.bor_l)
            box.margin = Edges(st.mar_t, st.mar_r, st.mar_b, st.mar_l)
            states[id(box)] = st
            continue

        if box.is_inline_block or box.is_float or box.is_legend:
            pad_l, pad_r, bor_l, bor_r, ml, cw, mr = (
                _compute_inline_block_horizontal_geometry(
                    box,
                    style,
                    containing_w,
                    measurer,
                    intrinsic_cache,
                    parent_def_h,
                )
            )
        else:
            pad_l, pad_r, bor_l, bor_r, ml, cw, mr = _compute_horizontal_geometry(
                box,
                style,
                containing_w,
                measurer,
                intrinsic_cache,
                eq_width if box is root else None,
                parent_dir,
                parent_def_h,
            )
        st.pad_l = pad_l
        st.pad_r = pad_r
        st.bor_l = bor_l
        st.bor_r = bor_r
        st.mar_l = ml
        st.mar_r = mr
        st.content_w = cw

        _resolve_vertical_box_props(st, containing_w, parent_def_h, measurer)
        if ctx.quirks:
            _apply_height_quirks(ctx, st, parent_def_h)
        if (
            box is root
            and abs_size is not None
            and isinstance(box, BlockBox)
            and box.table_role == "cell"
        ):
            st.bor_t = box.border.top
            st.bor_r = box.border.right
            st.bor_b = box.border.bottom
            st.bor_l = box.border.left
            st.pad_t = box.padding.top
            st.pad_r = box.padding.right
            st.pad_b = box.padding.bottom
            st.pad_l = box.padding.left
        else:
            box.padding = Edges(st.pad_t, st.pad_r, st.pad_b, st.pad_l)
            box.border = Edges(st.bor_t, st.bor_r, st.bor_b, st.bor_l)
        box.margin = Edges(st.mar_t, st.mar_r, st.mar_b, st.mar_l)

        if box is root and abs_size is not None:
            st.content_w = abs_size[0]
            st.mar_l = 0.0
            st.mar_r = 0.0
            st.definite_h = abs_size[1]
            st.mar_t = 0.0
            st.mar_b = 0.0
            if abs_size[1] is not None:
                st.min_h = 0.0
                st.max_h = None
            elif style["aspect-ratio"] != "auto":
                # The ratio height follows the width the box was given, not
                # the in-flow width computed above.
                vert_chrome = st.pad_t + st.pad_b + st.bor_t + st.bor_b
                st.min_h, st.max_h = _vertical_sizes(
                    style, None, measurer, vert_chrome
                )[1:]
                _apply_ratio_height(st, style, vert_chrome, measurer)

        states[id(box)] = st

        if has_deferred and id(box) in ctx.deferred:  # type: ignore[operator]
            if box is root:
                cw_key = (
                    None
                    if abs_size is not None
                    and style["position"] != "relative"
                    and box.table_role != "wrapper"
                    else containing_w
                )
                pdh_key = (
                    None
                    if abs_size is not None
                    and style["position"] != "relative"
                    and st.quirk_h is None
                    else parent_def_h
                )
                layout_key: Any = (
                    "root",
                    cw_key,
                    pdh_key,
                    st.content_w,
                    st.definite_h,
                    st.min_h,
                    st.max_h,
                    st.quirk_h,
                    st.quirk_fill,
                    st.pad_l,
                    st.pad_r,
                    st.pad_t,
                    st.pad_b,
                    st.bor_l,
                    st.bor_r,
                    st.bor_t,
                    st.bor_b,
                    st.mar_l,
                    st.mar_r,
                    st.mar_t,
                    st.mar_b,
                    st.resolved_align,
                    parent_dir,
                    is_root,
                    eq_width,
                    abs_size,
                    box.is_inline_block,
                    box.is_float,
                    box.is_legend,
                )
            else:
                layout_key = (
                    "inflow",
                    containing_w,
                    parent_def_h,
                    st.content_w,
                    st.definite_h,
                    st.min_h,
                    st.max_h,
                    st.pad_l,
                    st.pad_r,
                    st.pad_t,
                    st.pad_b,
                    st.bor_l,
                    st.bor_r,
                    st.bor_t,
                    st.bor_b,
                    st.mar_l,
                    st.mar_r,
                    st.mar_t,
                    st.mar_b,
                    st.resolved_align,
                    parent_dir,
                    box.is_inline_block,
                    box.is_float,
                    box.is_legend,
                )
            entry = ctx.prepare_container(box, st, layout_key)
            if box is not root and (
                box.has_float
                or (isinstance(box, BlockBox) and (box.is_flex or box.is_grid))
            ):
                job_frames[id(box)] = yield _frame(
                    ctx,
                    box,
                    containing_w,
                    parent_def_h,
                    parent_align,
                    parent_dir,
                    False,
                )
                continue
            if entry is not None:
                if box is root:
                    frame_key = (id(entry), layout_key)
                    reused = ctx.reuse_container_frame(box, entry, frame_key)
                    if reused is not None:
                        return reused
                    entry.layout_key = layout_key
                    entry.layout_seq += 1
                    root_cache_info = (frame_key, entry, entry.layout_seq)
                else:
                    entry.layout_key = layout_key
                    entry.layout_seq += 1
                assert own_bindings is not None
                own_bindings.append((box, entry, entry.layout_seq))

        if box is root and isinstance(box, BlockBox) and box.is_flex:
            ox = st.mar_l if (is_root and abs_size is None) else 0.0
            oy = st.mar_t if (is_root and abs_size is None) else 0.0
            _note_block_button(ctx, box)
            fr = yield layout_flex_container(
                ctx, box, st, ox, oy, is_root, _Frame, _frame
            )
            return _finish_frame(ctx, fr, own_bindings, root_cache_info)

        if box is root and isinstance(box, BlockBox) and box.is_grid:
            ox = st.mar_l if (is_root and abs_size is None) else 0.0
            oy = st.mar_t if (is_root and abs_size is None) else 0.0
            _note_block_button(ctx, box)
            fr = yield layout_grid_container(
                ctx, box, st, ox, oy, is_root, _Frame, _frame
            )
            return _finish_frame(ctx, fr, own_bindings, root_cache_info)

        if box is root and isinstance(box, BlockBox) and box.table_role == "wrapper":
            ox = st.mar_l if (is_root and abs_size is None) else 0.0
            oy = st.mar_t if (is_root and abs_size is None) else 0.0
            cw_in = eq_width if (is_root and eq_width is not None) else containing_w
            fr = yield layout_table_wrapper(
                ctx, box, st, ox, oy, is_root, _Frame, _frame, cw_in
            )
            return _finish_frame(ctx, fr, own_bindings, root_cache_info)

        if box is root and box.has_float:
            ox = st.mar_l if (is_root and abs_size is None) else 0.0
            oy = st.mar_t if (is_root and abs_size is None) else 0.0
            fr = yield _engine(ctx, box, st, ox, oy)
            return _finish_frame(ctx, fr, own_bindings, root_cache_info)

        child_blocks: list[Box] = [c for c in box.children if _is_block_level(c)]
        stack.append(("exit", box))
        child_dir = ctx.direction(box)
        fieldset = box.fieldset
        if fieldset is not None and fieldset.rendered:
            stack.append(("content", box))
            stack.append(
                (
                    "enter",
                    box.children[0],
                    st.content_w,
                    _child_basis(st),
                    st.resolved_align,
                    child_dir,
                    False,
                )
            )
        elif child_blocks:
            for cbox in reversed(child_blocks):
                stack.append(
                    (
                        "enter",
                        cbox,
                        st.content_w,
                        _child_basis(st),
                        st.resolved_align,
                        child_dir,
                        False,
                    )
                )
        elif box.children and not (
            len(box.children) == 1
            and not isinstance(box.children[0], (InlineBox, BlockBox))
        ):
            for ib in reversed(_collect_inline_blocks(box.children)):
                stack.append(
                    (
                        "enter",
                        ib,
                        st.content_w,
                        _child_basis(st),
                        st.resolved_align,
                        child_dir,
                        False,
                    )
                )

    # Pass 2: Iterative pre-order positioning (absolute CSS px coordinates).
    root_st = states[id(root)]
    pos_stack: list[tuple[BlockBox | ReplacedBox, float, float]] = [
        (root, root_st.mar_l, root_st.mar_t)
        if (is_root and abs_size is None)
        else (root, 0.0, 0.0)
    ]
    members = result.members
    collect = not is_root

    while pos_stack:
        box, border_x, border_y = pos_stack.pop()
        if job_frames and id(box) in job_frames:
            result.subframes.append((job_frames[id(box)], border_x, border_y))
            continue
        st = states[id(box)]
        if collect:
            members.append(box)
        border_w = st.bor_l + st.pad_l + st.content_w + st.pad_r + st.bor_r
        border_h = st.bor_t + st.pad_t + st.content_h + st.pad_b + st.bor_b
        box.border_box = Rect(border_x, border_y, border_w, border_h)

        if isinstance(box, ReplacedBox):
            continue

        content_x = border_x + st.bor_l + st.pad_l
        content_y = border_y + st.bor_t + st.pad_t

        if box.lines:
            _shift_lines(box, content_x, content_y, pos_stack, ctx.tick)

        if box.marker is not None and box.marker.is_outside:
            _place_outside_marker(
                box, content_x, content_y, st.content_w, st.definite_h, measurer
            )

        child_blocks = [c for c in box.children if _is_block_level(c)]
        if ctx.record_pos and box.has_abs_pos:
            if not child_blocks:
                _shift_ifc_static_pos(
                    box, content_x, content_y, ctx.static_pos, result.abs_static
                )
            else:
                for cbox in box.children:
                    if cbox.is_abs_pos:
                        sp = ctx.static_pos.get(id(cbox))
                        if sp is not None:
                            ctx.static_pos[id(cbox)] = (
                                sp[0] + content_x,
                                sp[1] + content_y,
                            )
                            result.abs_static.append(cbox)
        if child_blocks:
            for idx in range(len(child_blocks) - 1, -1, -1):
                cbox = child_blocks[idx]
                cst = states[id(cbox)]
                rel_y = st.child_rel_y[idx] if idx < len(st.child_rel_y) else 0.0
                pos_stack.append((cbox, content_x + cst.mar_l, content_y + rel_y))
    return _finish_frame(ctx, result, own_bindings, root_cache_info)


def _shift_abs_subtree(
    root_box: Box,
    dx: float,
    dy: float,
    static_pos: dict[int, tuple[float, float]],
) -> None:
    """Shift an abs-pos subtree laid out at (0, 0) to ``(dx, dy)`` iteratively."""
    if dx == 0.0 and dy == 0.0:
        return
    stack: list[Box] = [root_box]
    while stack:
        box = stack.pop()
        if box is not root_box and box.is_abs_pos:
            sp = static_pos.get(id(box))
            if sp is not None:
                static_pos[id(box)] = (sp[0] + dx, sp[1] + dy)
            continue
        if isinstance(box, InlineBox):
            for c in box.children:
                if c.is_abs_pos or isinstance(c, InlineBox):
                    stack.append(c)
            continue
        if not isinstance(box, (BlockBox, ReplacedBox)):
            continue
        rb = box.border_box
        box.border_box = Rect(rb.x + dx, rb.y + dy, rb.width, rb.height)
        if isinstance(box, BlockBox):
            _translate_lines(box, dx, dy)
            if box.marker is not None:
                mb = box.marker.border_box
                box.marker.border_box = Rect(mb.x + dx, mb.y + dy, mb.width, mb.height)
            for line in box.lines:
                for frag in line.fragments:
                    if isinstance(frag.box, BlockBox) and frag.box.is_inline_block:
                        stack.append(frag.box)
            stack.extend(box.children)


def _principal_direction(root: BlockBox) -> str:
    """The direction of the page (CSS Writing Modes 4 §8).

    It is the ``body`` element's when there is one, and the viewport and the
    root element's box both use it.
    """
    for child in root.children:
        element = child.element
        if element is not None and element.local_name == "body":
            return child.style["direction"]
    return root.style["direction"]


def layout_block_tree(
    root: BlockBox,
    viewport_width: float,
    measurer: TextMeasurer,
    *,
    viewport_height: float = 720.0,
    force_wrap: bool = False,
    quirks: bool = False,
    work: _Work | None = None,
    deferred: dict[int, Any] | None = None,
    container_sizes: dict[Any, tuple[float, float]] | None = None,
    style_reporter: _Reporter | None = None,
    style_url: str | None = None,
) -> None:
    """Lay out the box tree rooted at ``root`` in place (strictly iterative).

    ``quirks`` is true for a document in quirks mode. ``work`` counts each
    block box once, however often it is laid out, and says "still working"
    in between. ``deferred``, ``container_sizes``, ``style_reporter``, and
    ``style_url`` support interleaved sizing and subtree building for query
    containers (ADR 0027).
    """
    overflow_prop = _resolve_overflow_propagation(root)
    root.overflow_propagated = overflow_prop
    has_deferred = bool(deferred)
    record_pos = (
        has_deferred
        or root.has_stacking
        or root.has_abs_pos
        or root.style["position"] != "static"
        or has_transform(root.style)
    )
    ctx = _Ctx(
        measurer,
        force_wrap,
        overflow_prop,
        root,
        record_pos=record_pos,
        quirks=quirks,
        work=work,
        deferred=deferred if has_deferred else None,
        container_sizes=container_sizes,
        style_reporter=style_reporter,
        style_url=style_url,
    )
    root_dir = ctx.root_dir
    # The containing block of the root is the initial containing block, so
    # percentage heights on it resolve against the viewport (CSS 2.2 §10.1).
    icb_height = measurer.snap_block(viewport_height)
    frame = _drive(
        _frame(ctx, root, viewport_width, icb_height, "start", root_dir, True)
    )
    _absolutize(frame, ctx.static_pos if record_pos else None, ctx.tick)
    if ctx.flags_dirty:
        sync_tree_flags(root)
        ctx.flags_dirty = False
    if record_pos:
        icb = Rect(0.0, 0.0, viewport_width, icb_height)

        def _lay_out_abs(abox: BlockBox, cw: float, def_h: float | None) -> float:
            sub = _drive(
                _frame(
                    ctx,
                    abox,
                    cw,
                    def_h,
                    "start",
                    abox.style["direction"],
                    True,
                    abs_size=(cw, def_h),
                )
            )
            _absolutize(sub, ctx.static_pos, ctx.tick)
            return ctx.states[id(abox)].content_h

        layout_positioned_tree(
            root,
            icb,
            measurer,
            ctx.static_pos,
            ctx.cb_info,
            ctx.intrinsic_cache,
            _lay_out_abs,
            lambda b, dx, dy: _shift_abs_subtree(b, dx, dy, ctx.static_pos),
            tick=ctx.tick,
        )
        if ctx.flags_dirty:
            sync_tree_flags(root)
            ctx.flags_dirty = False
    for button in ctx.block_buttons:
        decorate_block_button(button, measurer)
