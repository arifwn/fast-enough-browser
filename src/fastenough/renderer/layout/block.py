"""Block formatting context: widths, heights, and CSS 2.2 margin collapsing.

Implements CSS 2.2 section 10.3.3 widths (auto margins, ``width``,
``box-sizing``), sections 10.4 and 10.7 (``min-width``, ``max-width``,
``min-height``, ``max-height``), section 10.6.3 auto heights, padding and
borders, and section 8.3.1 margin collapsing. Every length goes through
the measurer's snapping (``snap_inline``/``snap_block``).

All tree traversals are strictly iterative.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastenough.css import values

from ..boxes import BlockBox, Box, ReplacedBox
from ..fonts.metrics import TextMeasurer
from ..geometry import Edges, Rect
from .inline import layout_inline
from .replaced import compute_replaced_size

__all__ = ["layout_block_tree"]

_ZERO_GROUP: tuple[float, float] = (0.0, 0.0)


def _is_block_level(box: Box) -> bool:
    return isinstance(box, BlockBox) or (isinstance(box, ReplacedBox) and box.is_block)


def _has_percentage(val: Any) -> bool:
    """Return whether ``val`` is or contains a ``Percentage``."""
    if isinstance(val, values.Percentage):
        return True
    if isinstance(val, values.Calc):
        stack: list[Any] = [val.tree]
        while stack:
            node = stack.pop()
            if isinstance(node, values.Percentage):
                return True
            if isinstance(node, tuple):
                for item in node:
                    if isinstance(item, (values.Percentage, tuple)):
                        stack.append(item)
    return False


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


def _resolve_text_align(
    raw_align: str,
    direction: str,
    parent_align: str,
    parent_direction: str,
) -> str:
    """Resolve ``start``, ``end``, and ``match-parent`` into physical alignment."""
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
        # Over-constrained: ignore right margin in LTR, left margin in RTL.
        if direction == "rtl":
            ml = remaining - mr
        else:
            mr = remaining - ml
    return ml, content_w, mr


def _compute_horizontal_geometry(
    style: Mapping[str, Any],
    containing_width: float,
    measurer: TextMeasurer,
) -> tuple[float, float, float, float, float, float, float]:
    """Compute horizontal padding, borders, margins, and content width.

    Returns ``(pad_l, pad_r, bor_l, bor_r, mar_l, content_w, mar_r)``.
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

    raw_w = style["width"]
    if raw_w == "auto":
        spec_w: float | None = None
    else:
        w = measurer.snap_inline(_resolve_length(raw_w, containing_width))
        if is_border_box:
            w -= pad_h + bor_h
        spec_w = max(0.0, w)

    raw_min_w = style["min-width"]
    if raw_min_w == "auto":
        min_w = 0.0
    else:
        mw = measurer.snap_inline(_resolve_length(raw_min_w, containing_width))
        if is_border_box:
            mw -= pad_h + bor_h
        min_w = max(0.0, mw)

    raw_max_w = style["max-width"]
    if raw_max_w == "none":
        max_w: float | None = None
    else:
        xw = measurer.snap_inline(_resolve_length(raw_max_w, containing_width))
        if is_border_box:
            xw -= pad_h + bor_h
        max_w = max(0.0, xw)

    raw_ml = style["margin-left"]
    raw_mr = style["margin-right"]
    direction = style["direction"]

    ml, content_w, mr = _solve_horizontal(
        containing_width, spec_w, raw_ml, raw_mr, pad_h, bor_h, direction, measurer
    )

    if max_w is not None and content_w > max_w:
        ml, content_w, mr = _solve_horizontal(
            containing_width, max_w, raw_ml, raw_mr, pad_h, bor_h, direction, measurer
        )
    if content_w < min_w:
        ml, content_w, mr = _solve_horizontal(
            containing_width, min_w, raw_ml, raw_mr, pad_h, bor_h, direction, measurer
        )

    return pad_l, pad_r, bor_l, bor_r, ml, content_w, mr


class _BlockState:
    """Intermediate layout state for a ``BlockBox`` during the two-pass walk."""

    __slots__ = (
        "bor_b",
        "bor_l",
        "bor_r",
        "bor_t",
        "bottom_group",
        "box",
        "child_rel_y",
        "content_h",
        "content_w",
        "definite_h",
        "is_root",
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
        "resolved_align",
        "self_collapsing",
        "top_group",
    )

    def __init__(self, box: BlockBox | ReplacedBox, is_root: bool) -> None:
        self.box = box
        self.is_root = is_root
        self.content_w = 0.0
        self.content_h = 0.0
        self.definite_h: float | None = None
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

    is_border_box = style["box-sizing"] == "border-box"
    vert_chrome = st.pad_t + st.pad_b + st.bor_t + st.bor_b

    raw_h = style["height"]
    if raw_h == "auto" or (_has_percentage(raw_h) and parent_definite_h is None):
        st.definite_h = None
    else:
        basis = parent_definite_h if parent_definite_h is not None else 0.0
        h = measurer.snap_block(_resolve_length(raw_h, basis))
        if is_border_box:
            h -= vert_chrome
        st.definite_h = max(0.0, h)

    raw_min_h = style["min-height"]
    if raw_min_h == "auto" or (
        _has_percentage(raw_min_h) and parent_definite_h is None
    ):
        st.min_h = 0.0
    else:
        basis = parent_definite_h if parent_definite_h is not None else 0.0
        mh = measurer.snap_block(_resolve_length(raw_min_h, basis))
        if is_border_box:
            mh -= vert_chrome
        st.min_h = max(0.0, mh)

    raw_max_h = style["max-height"]
    if raw_max_h == "none" or (
        _has_percentage(raw_max_h) and parent_definite_h is None
    ):
        st.max_h = None
    else:
        basis = parent_definite_h if parent_definite_h is not None else 0.0
        xh = measurer.snap_block(_resolve_length(raw_max_h, basis))
        if is_border_box:
            xh -= vert_chrome
        st.max_h = max(0.0, xh)


def _clamp_height(st: _BlockState, h: float) -> float:
    if st.max_h is not None and h > st.max_h:
        h = st.max_h
    h = max(h, st.min_h)
    return max(0.0, h)


def _finalize_block_container(
    st: _BlockState,
    child_states: list[_BlockState],
    measurer: TextMeasurer,
    *,
    force_wrap: bool = False,
) -> None:
    """Compute inline/block heights and collapse margins for ``st`` (post-order)."""
    box = st.box
    has_block_children = bool(child_states)

    if not has_block_children:
        inline_h = layout_inline(
            box, st.content_w, measurer, st.resolved_align, force_wrap=force_wrap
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

        auto_h = inline_h
        raw_h = auto_h if st.definite_h is None else st.definite_h
        st.content_h = _clamp_height(st, raw_h)

        is_empty = (
            inline_h == 0.0
            and st.bor_t == 0.0
            and st.bor_b == 0.0
            and st.pad_t == 0.0
            and st.pad_b == 0.0
            and st.content_h == 0.0
            and not st.is_root
        )
        if is_empty:
            st.self_collapsing = True
            combined = _merge_groups(_margin_group(st.mar_t), _margin_group(st.mar_b))
            st.top_group = combined
            st.bottom_group = combined
        else:
            st.self_collapsing = False
            st.top_group = _margin_group(st.mar_t)
            st.bottom_group = _margin_group(st.mar_b)
        return

    # Block container with block children: collapse margins per CSS 2.2 §8.3.1.
    has_top_sep = st.is_root or st.bor_t > 0.0 or st.pad_t > 0.0
    has_bot_sep = (
        st.is_root or st.bor_b > 0.0 or st.pad_b > 0.0 or st.definite_h is not None
    )

    cur_y = 0.0
    pending: tuple[float, float] | None = (
        None if has_top_sep else _margin_group(st.mar_t)
    )
    saw_non_collapsing = False
    resolved_top_group = _margin_group(st.mar_t)
    child_rel_y: list[float] = []

    for cst in child_states:
        c_border_h = cst.bor_t + cst.pad_t + cst.content_h + cst.pad_b + cst.bor_b
        if cst.self_collapsing:
            cm = _merge_groups(cst.top_group, cst.bottom_group)
            pending = cm if pending is None else _merge_groups(pending, cm)
            if not saw_non_collapsing and not has_top_sep:
                child_rel_y.append(0.0)
            else:
                child_rel_y.append(cur_y + _collapse_value(pending))
        else:
            m_top = (
                cst.top_group
                if pending is None
                else _merge_groups(pending, cst.top_group)
            )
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

    if (
        not saw_non_collapsing
        and not st.is_root
        and st.bor_t == 0.0
        and st.bor_b == 0.0
        and st.pad_t == 0.0
        and st.pad_b == 0.0
        and (st.definite_h is None or st.definite_h == 0.0)
        and st.min_h == 0.0
    ):
        st.self_collapsing = True
        combined = _merge_groups(_margin_group(st.mar_t), _margin_group(st.mar_b))
        if pending is not None:
            combined = _merge_groups(combined, pending)
        st.top_group = combined
        st.bottom_group = combined
        st.content_h = 0.0
        return

    st.self_collapsing = False
    st.top_group = resolved_top_group

    if not has_bot_sep and pending is not None:
        st.bottom_group = _merge_groups(pending, _margin_group(st.mar_b))
        auto_h = cur_y
    else:
        st.bottom_group = _margin_group(st.mar_b)
        gap = _collapse_value(pending) if pending is not None else 0.0
        auto_h = cur_y + gap

    raw_h = auto_h if st.definite_h is None else st.definite_h
    st.content_h = _clamp_height(st, raw_h)


def _shift_lines(box: BlockBox, dx: float, dy: float) -> None:
    """Translate ``box.lines`` and their fragments from local to page coordinates."""
    if not box.lines:
        return
    for line in box.lines:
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


def layout_block_tree(
    root: BlockBox,
    viewport_width: float,
    measurer: TextMeasurer,
    *,
    force_wrap: bool = False,
) -> None:
    """Lay out the box tree rooted at ``root`` in place (strictly iterative)."""
    states: dict[int, _BlockState] = {}

    # Pass 1: Iterative pre-order + post-order sizing and margin collapsing.
    # Frame: ("enter", box, containing_w, parent_def_h, parent_align, parent_dir, is_root)
    #        ("exit", box)
    stack: list[Any] = [("enter", root, viewport_width, None, "start", "ltr", True)]

    while stack:
        frame = stack.pop()
        if frame[0] == "exit":
            box: BlockBox = frame[1]
            st = states[id(box)]
            cstates = [states[id(c)] for c in box.children if _is_block_level(c)]
            _finalize_block_container(st, cstates, measurer, force_wrap=force_wrap)
            continue

        _, box, containing_w, parent_def_h, parent_align, parent_dir, is_root = frame
        st = _BlockState(box, is_root)
        style = box.style
        st.resolved_align = _resolve_text_align(
            style["text-align"], style["direction"], parent_align, parent_dir
        )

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
            ml, cw, mr = _solve_horizontal(
                containing_w,
                rep_w,
                style["margin-left"],
                style["margin-right"],
                pad_l + pad_r,
                bor_l + bor_r,
                style["direction"],
                measurer,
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

        pad_l, pad_r, bor_l, bor_r, ml, cw, mr = _compute_horizontal_geometry(
            style, containing_w, measurer
        )
        st.pad_l = pad_l
        st.pad_r = pad_r
        st.bor_l = bor_l
        st.bor_r = bor_r
        st.mar_l = ml
        st.mar_r = mr
        st.content_w = cw

        _resolve_vertical_box_props(st, containing_w, parent_def_h, measurer)
        box.padding = Edges(st.pad_t, st.pad_r, st.pad_b, st.pad_l)
        box.border = Edges(st.bor_t, st.bor_r, st.bor_b, st.bor_l)
        box.margin = Edges(st.mar_t, st.mar_r, st.mar_b, st.mar_l)

        states[id(box)] = st

        child_blocks: list[Box] = [c for c in box.children if _is_block_level(c)]
        stack.append(("exit", box))
        child_dir = style["direction"]
        for cbox in reversed(child_blocks):
            stack.append(
                (
                    "enter",
                    cbox,
                    st.content_w,
                    st.definite_h,
                    st.resolved_align,
                    child_dir,
                    False,
                )
            )

    # Pass 2: Iterative pre-order positioning (absolute CSS px coordinates).
    root_st = states[id(root)]
    pos_stack: list[tuple[BlockBox | ReplacedBox, float, float]] = [
        (root, root_st.mar_l, root_st.mar_t)
    ]

    while pos_stack:
        box, border_x, border_y = pos_stack.pop()
        st = states[id(box)]
        border_w = st.bor_l + st.pad_l + st.content_w + st.pad_r + st.bor_r
        border_h = st.bor_t + st.pad_t + st.content_h + st.pad_b + st.bor_b
        box.border_box = Rect(border_x, border_y, border_w, border_h)

        if isinstance(box, ReplacedBox):
            continue

        content_x = border_x + st.bor_l + st.pad_l
        content_y = border_y + st.bor_t + st.pad_t

        if box.lines:
            _shift_lines(box, content_x, content_y)

        if box.marker is not None and box.marker.is_outside:
            marker_w = measurer.measure_width(box.marker.text, box.marker.style)
            marker_h = measurer.line_height(box.marker.style)
            marker_y = box.lines[0].rect.y if box.lines else content_y
            box.marker.border_box = Rect(
                content_x - marker_w, marker_y, marker_w, marker_h
            )

        child_blocks = [c for c in box.children if _is_block_level(c)]
        if child_blocks:
            for idx in range(len(child_blocks) - 1, -1, -1):
                cbox = child_blocks[idx]
                cst = states[id(cbox)]
                rel_y = st.child_rel_y[idx] if idx < len(st.child_rel_y) else 0.0
                pos_stack.append((cbox, content_x + cst.mar_l, content_y + rel_y))
