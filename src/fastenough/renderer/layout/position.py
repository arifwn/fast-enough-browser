"""Positioning layout: relative, sticky, absolute, and fixed (CSS 2.2 §9.3, §9.4.3, §9.6, §10.1, §10.3.7-8, §10.6.4-5, CSS Position 3)."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from typing import Any

from fastenough.css import values

from .._masking import has_mask
from .._scrolling import VIEWPORT, StickyAnchor
from .._transforms import has_transform
from ..boxes import (
    BlockBox,
    Box,
    InlineBox,
    ReplacedBox,
)
from ..fonts.metrics import TextMeasurer
from ..geometry import Edges, Rect
from ._lengths import resolve_non_pct_length
from ._ratio import h_to_w, ratio_border_box, style_ratio
from .flex import compute_alignment_offset
from .intrinsic import IntrinsicSizes, compute_intrinsic_sizes
from .replaced import compute_replaced_size

__all__ = ["ClipRect", "clip_reference", "layout_positioned_tree", "overflow_clip_edge"]

ClipRect = tuple[float | None, float | None, float | None, float | None]

_SCROLLABLE_OVERFLOWS = frozenset({"hidden", "scroll", "auto"})
_TABLE_PARTS = frozenset({"row-group", "header-group", "footer-group", "row", "cell"})


def _resolve_length_pct(val: Any, basis: float | None) -> float | None:
    """Resolve a length, ``Percentage``, or ``Calc`` against ``basis``; ``None`` if unresolvable."""
    if val == "auto" or val == "none":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, values.Percentage):
        return None if basis is None else (val.value / 100.0) * basis
    if isinstance(val, values.Calc):
        if basis is None:
            return resolve_non_pct_length(val)
        return float(val.resolve(basis))
    return None


def _resolve_length(val: Any, basis: float) -> float:
    resolved = _resolve_length_pct(val, basis)
    return 0.0 if resolved is None else resolved


def clip_reference(box: BlockBox) -> tuple[str, float, float]:
    """The box ``overflow-clip-margin`` measures from, and how far it grows the
    clip on x and y: ``("padding-box", 0, 0)`` unless ``overflow: clip`` says
    otherwise (``hidden``, ``scroll`` and ``auto`` ignore the margin, as in
    Chrome)."""
    mask = box.overflow_clip
    style = box.style
    clip_x = style["overflow-x"] == "clip" if mask & 1 else False
    clip_y = style["overflow-y"] == "clip" if mask & 2 else False
    if not (clip_x or clip_y):
        return "padding-box", 0.0, 0.0
    margin = style.get("overflow-clip-margin")
    if margin is None:
        return "padding-box", 0.0, 0.0
    length = margin.length
    grow = float(length) if isinstance(length, (int, float)) and length > 0 else 0.0
    return margin.box, grow if clip_x else 0.0, grow if clip_y else 0.0


def overflow_clip_edge(box: BlockBox) -> ClipRect:
    """The rectangle ``box`` clips its contents to, ``None`` on an axis it does not clip.

    CSS Overflow 3: the padding box, or with ``overflow: clip`` on an axis, the
    box ``overflow-clip-margin`` names grown by its length on that axis.
    """
    mask = box.overflow_clip
    kw, grow_x, grow_y = clip_reference(box)
    if kw == "content-box":
        ref = box.content_box
    elif kw == "border-box":
        ref = box.border_box
    else:
        ref = box.padding_box
    return (
        ref.x - grow_x if mask & 1 else None,
        ref.y - grow_y if mask & 2 else None,
        ref.right + grow_x if mask & 1 else None,
        ref.bottom + grow_y if mask & 2 else None,
    )


class _Clip(tuple):  # type: ignore[type-arg]
    """A :data:`ClipRect` that also knows the boxes with rounded corners that
    clipped it (``chain``, innermost first as ``(box, outer chain)``), which
    the painter draws as rounded clips. Plain tuples are every clip of a page
    without a ``border-radius`` on a clipping box."""

    chain: Any = None


def _rounded_corners(style: Mapping[str, Any]) -> bool:
    return (
        style["border-top-left-radius"] != (0.0, 0.0)
        or style["border-top-right-radius"] != (0.0, 0.0)
        or style["border-bottom-right-radius"] != (0.0, 0.0)
        or style["border-bottom-left-radius"] != (0.0, 0.0)
    )


def _intersect_clip(clip: ClipRect | None, box: BlockBox) -> ClipRect | None:
    """Intersect ``clip`` with the edge ``box`` clips to (:func:`overflow_clip_edge`)."""
    mask = box.overflow_clip
    if not mask:
        return clip
    ex0, ey0, ex1, ey1 = overflow_clip_edge(box)
    x0, y0, x1, y1 = (None, None, None, None) if clip is None else clip
    if ex0 is not None and ex1 is not None:
        x0 = ex0 if x0 is None else max(x0, ex0)
        x1 = ex1 if x1 is None else min(x1, ex1)
    if ey0 is not None and ey1 is not None:
        y0 = ey0 if y0 is None else max(y0, ey0)
        y1 = ey1 if y1 is None else min(y1, ey1)
    chain = getattr(clip, "chain", None)
    if mask == 3 and _rounded_corners(box.style):
        chain = (box, chain)
    if chain is None:
        return (x0, y0, x1, y1)
    result = _Clip((x0, y0, x1, y1))
    result.chain = chain
    return result


def _relative_offset(
    style: Mapping[str, Any],
    cb_w: float,
    cb_h: float | None,
    cb_dir: str,
    measurer: TextMeasurer,
) -> tuple[float, float]:
    """Compute CSS 2.2 §9.4.3 relative positioning offset."""
    raw_left = style["left"]
    raw_right = style["right"]
    dx = 0.0
    if cb_dir == "rtl":
        if raw_right != "auto":
            dx = -measurer.snap_inline(_resolve_length(raw_right, cb_w))
        elif raw_left != "auto":
            dx = measurer.snap_inline(_resolve_length(raw_left, cb_w))
    else:
        if raw_left != "auto":
            dx = measurer.snap_inline(_resolve_length(raw_left, cb_w))
        elif raw_right != "auto":
            dx = -measurer.snap_inline(_resolve_length(raw_right, cb_w))

    raw_top = style["top"]
    raw_bottom = style["bottom"]
    dy = 0.0
    if raw_top != "auto":
        v = _resolve_length_pct(raw_top, cb_h)
        if v is not None:
            dy = measurer.snap_block(v)
    elif raw_bottom != "auto":
        v = _resolve_length_pct(raw_bottom, cb_h)
        if v is not None:
            dy = -measurer.snap_block(v)
    return dx, dy


def _sticky_anchor(
    box: Box,
    block: Rect,
    view: Rect,
    measurer: TextMeasurer,
) -> StickyAnchor | None:
    """What a sticky box is held by, ``None`` when all its insets are ``auto``."""
    style = box.style

    def inset(name: str, basis: float, snap: Callable[[float], float]) -> float | None:
        raw = style[name]
        if raw == "auto":
            return None
        value = _resolve_length_pct(raw, basis)
        return None if value is None else snap(value)

    top = inset("top", view.height, measurer.snap_block)
    bottom = inset("bottom", view.height, measurer.snap_block)
    left = inset("left", view.width, measurer.snap_inline)
    right = inset("right", view.width, measurer.snap_inline)
    if top is None and bottom is None and left is None and right is None:
        return None
    margin = box.margin
    if margin.top or margin.right or margin.bottom or margin.left:
        block = Rect(
            block.x + margin.left,
            block.y + margin.top,
            max(0.0, block.width - margin.left - margin.right),
            max(0.0, block.height - margin.top - margin.bottom),
        )
    return StickyAnchor(box.border_box, block, view, top, right, bottom, left)


def _shift_box_geometry(
    box: Box,
    dx: float,
    dy: float,
) -> None:
    """Shift ``box``'s border_box, lines, and marker."""
    if dx == 0.0 and dy == 0.0:
        return
    rb = box.border_box
    box.border_box = Rect(rb.x + dx, rb.y + dy, rb.width, rb.height)
    if isinstance(box, BlockBox):
        for line in box.lines:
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
        if box.marker is not None:
            mb = box.marker.border_box
            box.marker.border_box = Rect(mb.x + dx, mb.y + dy, mb.width, mb.height)


_KEYWORD_SIZES = ("auto", "min-content", "max-content", "fit-content")


def _abs_ratio_width(
    box: BlockBox,
    style: Mapping[str, Any],
    cb_rect: Rect,
    measurer: TextMeasurer,
    chrome_h: float,
) -> float | None:
    """The content width an ``auto`` width gets from ``aspect-ratio`` and the
    height of an absolutely positioned box, or ``None`` when its height is
    not known before its width (CSS Box Sizing 4 §5.1)."""
    if box.table_role is not None:
        return None
    ratio = style_ratio(style)
    if ratio is None:
        return None
    cb_w, cb_h = cb_rect.width, cb_rect.height
    chrome_v = (
        max(0.0, measurer.snap_block(_resolve_length(style["padding-top"], cb_w)))
        + max(0.0, measurer.snap_block(_resolve_length(style["padding-bottom"], cb_w)))
        + max(0.0, measurer.snap_block(float(style["border-top-width"])))
        + max(0.0, measurer.snap_block(float(style["border-bottom-width"])))
    )
    border_box = ratio_border_box(style)
    raw_h = style["height"]
    height: float | None = None
    if raw_h not in _KEYWORD_SIZES:
        value = _resolve_length_pct(raw_h, cb_h)
        if value is not None:
            height = measurer.snap_block(value)
            if border_box:
                height -= chrome_v
    elif style["top"] != "auto" and style["bottom"] != "auto":
        top = measurer.snap_block(_resolve_length(style["top"], cb_h))
        bottom = measurer.snap_block(_resolve_length(style["bottom"], cb_h))
        margins = 0.0
        for side in ("margin-top", "margin-bottom"):
            if style[side] != "auto":
                margins += measurer.snap_block(_resolve_length(style[side], cb_w))
        height = cb_h - top - bottom - margins - chrome_v
    if height is None:
        return None
    height = max(0.0, height)
    raw_max = style["max-height"]
    if raw_max not in ("none", *_KEYWORD_SIZES[1:]):
        value = _resolve_length_pct(raw_max, cb_h)
        if value is not None:
            height = min(
                height,
                max(
                    0.0, measurer.snap_block(value) - (chrome_v if border_box else 0.0)
                ),
            )
    raw_min = style["min-height"]
    if raw_min not in _KEYWORD_SIZES:
        value = _resolve_length_pct(raw_min, cb_h)
        if value is not None:
            height = max(
                height,
                max(
                    0.0, measurer.snap_block(value) - (chrome_v if border_box else 0.0)
                ),
            )
    return measurer.snap_inline(h_to_w(ratio, height, chrome_h, chrome_v, border_box))


def _solve_abs_horizontal(
    box: BlockBox | ReplacedBox,
    cb_rect: Rect,
    cb_dir: str,
    static_x: float,
    measurer: TextMeasurer,
    intrinsic_cache: dict[int, IntrinsicSizes],
    fixed_width: float | None = None,
) -> tuple[float, float, float, float, float, float, float, float]:
    """Solve CSS 2.2 §10.3.7 (or §10.3.8 if ``fixed_width`` is given).

    Returns ``(border_x, content_w, mar_l, mar_r, pad_l, pad_r, bor_l, bor_r)``.
    """
    style = box.style
    cb_w = cb_rect.width
    pad_l = max(0.0, measurer.snap_inline(_resolve_length(style["padding-left"], cb_w)))
    pad_r = max(
        0.0, measurer.snap_inline(_resolve_length(style["padding-right"], cb_w))
    )
    bor_l = max(0.0, measurer.snap_inline(float(style["border-left-width"])))
    bor_r = max(0.0, measurer.snap_inline(float(style["border-right-width"])))
    chrome = pad_l + pad_r + bor_l + bor_r

    raw_left = style["left"]
    raw_right = style["right"]
    left = (
        None
        if raw_left == "auto"
        else measurer.snap_inline(_resolve_length(raw_left, cb_w))
    )
    right = (
        None
        if raw_right == "auto"
        else measurer.snap_inline(_resolve_length(raw_right, cb_w))
    )

    raw_ml = style["margin-left"]
    raw_mr = style["margin-right"]
    ml = (
        None
        if raw_ml == "auto"
        else measurer.snap_inline(_resolve_length(raw_ml, cb_w))
    )
    mr = (
        None
        if raw_mr == "auto"
        else measurer.snap_inline(_resolve_length(raw_mr, cb_w))
    )

    if fixed_width is not None:
        spec_w: float | None = fixed_width
    else:
        w_style = style
        if isinstance(box, BlockBox) and box.table_role == "wrapper":
            for tc in box.children:
                if isinstance(tc, BlockBox) and tc.table_role == "table":
                    w_style = tc.style
                    break
        raw_w = w_style["width"]
        is_bb = w_style["box-sizing"] == "border-box"
        if raw_w == "auto":
            spec_w = None
            if (
                style["aspect-ratio"] != "auto"
                and isinstance(box, BlockBox)
                and (left is None or right is None)
            ):
                spec_w = _abs_ratio_width(box, style, cb_rect, measurer, chrome)
        elif raw_w in ("min-content", "max-content", "fit-content"):
            intr = compute_intrinsic_sizes(box, measurer, intrinsic_cache)
            if raw_w == "min-content":
                spec_w = max(0.0, intr.min_content)
            elif raw_w == "max-content":
                spec_w = max(0.0, intr.max_content)
            else:
                avail_fc = max(0.0, cb_w - chrome)
                spec_w = max(
                    0.0,
                    min(
                        intr.max_content,
                        max(intr.min_content, avail_fc),
                    ),
                )
        else:
            w_px = measurer.snap_inline(_resolve_length(raw_w, cb_w))
            spec_w = max(0.0, w_px - chrome) if is_bb else max(0.0, w_px)

    if left is None and right is None:
        if cb_dir == "rtl":
            right = cb_rect.right - static_x
        else:
            left = static_x - cb_rect.x

    def _solve_for(w_val: float | None) -> tuple[float, float, float, float]:
        if left is not None and w_val is not None and right is not None:
            rem = cb_w - left - right - chrome - w_val
            if ml is None and mr is None:
                if rem >= 0.0:
                    half = measurer.snap_inline(rem / 2.0)
                    u_ml, u_mr = half, rem - half
                elif cb_dir == "rtl":
                    u_ml, u_mr = rem, 0.0
                else:
                    u_ml, u_mr = 0.0, rem
                x_cb = left + u_ml
            elif ml is None:
                assert mr is not None
                u_mr = mr
                u_ml = rem - u_mr
                x_cb = left + u_ml
            elif mr is None:
                u_ml = ml
                u_mr = rem - u_ml
                x_cb = left + u_ml
            else:
                u_ml, u_mr = ml, mr
                if cb_dir == "rtl":
                    x_cb = cb_w - right - u_mr - chrome - w_val
                else:
                    x_cb = left + u_ml
            return x_cb, w_val, u_ml, u_mr

        u_ml = 0.0 if ml is None else ml
        u_mr = 0.0 if mr is None else mr
        avail = cb_w - u_ml - u_mr - chrome
        if w_val is not None:
            cw = w_val
            if left is not None:
                x_cb = left + u_ml
            else:
                assert right is not None
                x_cb = cb_w - right - u_mr - chrome - cw
            return x_cb, cw, u_ml, u_mr

        if left is not None and right is not None:
            cw = max(0.0, avail - left - right)
            x_cb = left + u_ml
            return x_cb, cw, u_ml, u_mr

        intr = compute_intrinsic_sizes(box, measurer, intrinsic_cache)
        min_c = max(0.0, intr.min_content)
        max_c = max(0.0, intr.max_content)
        if left is not None:
            cw = min(max(min_c, avail - left), max_c)
            x_cb = left + u_ml
        else:
            assert right is not None
            cw = min(max(min_c, avail - right), max_c)
            x_cb = cb_w - right - u_mr - chrome - cw
        return x_cb, cw, u_ml, u_mr

    x_cb, cw, final_ml, final_mr = _solve_for(spec_w)

    if fixed_width is None:
        is_bb = style["box-sizing"] == "border-box"
        raw_min = style["min-width"]
        raw_max = style["max-width"]
        min_w = 0.0
        if raw_min not in ("auto", "min-content", "max-content", "fit-content"):
            mv = _resolve_length_pct(raw_min, cb_w)
            if mv is not None:
                min_w = max(
                    0.0,
                    measurer.snap_inline(mv) - (chrome if is_bb else 0.0),
                )
        max_w = float("inf")
        if raw_max not in ("none", "min-content", "max-content", "fit-content"):
            xv = _resolve_length_pct(raw_max, cb_w)
            if xv is not None:
                max_w = max(
                    0.0,
                    measurer.snap_inline(xv) - (chrome if is_bb else 0.0),
                )
        clamped = max(min_w, min(cw, max_w))
        if clamped != cw:
            x_cb, cw, final_ml, final_mr = _solve_for(clamped)

    return cb_rect.x + x_cb, cw, final_ml, final_mr, pad_l, pad_r, bor_l, bor_r


def _solve_abs_vertical(
    box: BlockBox | ReplacedBox,
    cb_rect: Rect,
    static_y: float,
    measurer: TextMeasurer,
    auto_height_fn: Callable[[float | None], float],
    fixed_height: float | None = None,
) -> tuple[float, float, float, float, float, float, float, float]:
    """Solve CSS 2.2 §10.6.4 (or §10.6.5 if ``fixed_height`` is given).

    Returns ``(border_y, content_h, mar_t, mar_b, pad_t, pad_b, bor_t, bor_b)``.
    """
    style = box.style
    cb_w = cb_rect.width
    cb_h = cb_rect.height

    pad_t = max(0.0, measurer.snap_block(_resolve_length(style["padding-top"], cb_w)))
    pad_b = max(
        0.0, measurer.snap_block(_resolve_length(style["padding-bottom"], cb_w))
    )
    bor_t = max(0.0, measurer.snap_block(float(style["border-top-width"])))
    bor_b = max(0.0, measurer.snap_block(float(style["border-bottom-width"])))
    v_chrome = pad_t + pad_b + bor_t + bor_b

    raw_top = style["top"]
    raw_bot = style["bottom"]
    top = (
        None
        if raw_top == "auto"
        else measurer.snap_block(_resolve_length(raw_top, cb_h))
    )
    bot = (
        None
        if raw_bot == "auto"
        else measurer.snap_block(_resolve_length(raw_bot, cb_h))
    )

    raw_mt = style["margin-top"]
    raw_mb = style["margin-bottom"]
    mt = (
        None if raw_mt == "auto" else measurer.snap_block(_resolve_length(raw_mt, cb_w))
    )
    mb = (
        None if raw_mb == "auto" else measurer.snap_block(_resolve_length(raw_mb, cb_w))
    )

    is_bb = style["box-sizing"] == "border-box"
    if fixed_height is not None:
        spec_h: float | None = fixed_height
    else:
        h_style = style
        if isinstance(box, BlockBox) and box.table_role == "wrapper":
            for tc in box.children:
                if isinstance(tc, BlockBox) and tc.table_role == "table":
                    h_style = tc.style
                    break
            is_bb = h_style["box-sizing"] == "border-box"
        raw_h = h_style["height"]
        if raw_h in ("auto", "min-content", "max-content", "fit-content"):
            spec_h = None
        else:
            hv = _resolve_length_pct(raw_h, cb_h)
            if hv is None:
                spec_h = None
            else:
                h_px = measurer.snap_block(hv)
                spec_h = max(0.0, h_px - v_chrome) if is_bb else max(0.0, h_px)

    if spec_h is None and top is not None and bot is not None:
        u_mt = 0.0 if mt is None else mt
        u_mb = 0.0 if mb is None else mb
        pre_def_h: float | None = max(0.0, cb_h - top - bot - u_mt - u_mb - v_chrome)
    else:
        pre_def_h = spec_h

    measured_h = auto_height_fn(pre_def_h)
    ch = pre_def_h if pre_def_h is not None else measured_h

    if fixed_height is None:
        raw_min = style["min-height"]
        raw_max = style["max-height"]
        min_h = 0.0
        if raw_min not in ("auto", "min-content", "max-content", "fit-content"):
            mv = _resolve_length_pct(raw_min, cb_h)
            if mv is not None:
                min_h = max(
                    0.0,
                    measurer.snap_block(mv) - (v_chrome if is_bb else 0.0),
                )
        max_h = float("inf")
        if raw_max not in ("none", "min-content", "max-content", "fit-content"):
            xv = _resolve_length_pct(raw_max, cb_h)
            if xv is not None:
                max_h = max(
                    0.0,
                    measurer.snap_block(xv) - (v_chrome if is_bb else 0.0),
                )
        ch = max(min_h, min(ch, max_h))

    if top is None and bot is None:
        top = static_y - cb_rect.y

    if top is not None and bot is not None:
        rem = cb_h - top - bot - v_chrome - ch
        if mt is None and mb is None:
            if spec_h is not None:
                if rem >= 0.0:
                    half = measurer.snap_block(rem / 2.0)
                    u_mt, u_mb = half, rem - half
                else:
                    u_mt, u_mb = 0.0, rem
            else:
                u_mt, u_mb = 0.0, 0.0
        elif mt is None:
            assert mb is not None
            u_mb = mb
            u_mt = rem - u_mb
        elif mb is None:
            u_mt = mt
            u_mb = rem - u_mt
        else:
            u_mt, u_mb = mt, mb
        y_cb = top + u_mt
    else:
        u_mt = 0.0 if mt is None else mt
        u_mb = 0.0 if mb is None else mb
        if top is not None:
            y_cb = top + u_mt
        else:
            assert bot is not None
            y_cb = cb_h - bot - u_mb - v_chrome - ch

    return cb_rect.y + y_cb, ch, u_mt, u_mb, pad_t, pad_b, bor_t, bor_b


def _compute_inline_cb_rects(
    block: BlockBox,
    inline_cb_rects: dict[int, Rect],
) -> None:
    """Compute CSS 2.2 §10.1 point 4 bounding padding boxes for positioned/transformed InlineBoxes."""
    first_x: dict[int, float] = {}
    first_y: dict[int, float] = {}
    last_right: dict[int, float] = {}
    last_bottom: dict[int, float] = {}
    boxes_by_id: dict[int, InlineBox] = {}
    for line in block.lines:
        for ibf in line.inline_boxes:
            ib = ibf.box
            if ib.style["position"] == "static":
                continue
            bid = id(ib)
            boxes_by_id[bid] = ib
            r = ibf.rect
            if ibf.is_first or bid not in first_x:
                first_x[bid] = r.x
                first_y[bid] = r.y
            last_right[bid] = r.right
            last_bottom[bid] = r.bottom
    for bid, ib in boxes_by_id.items():
        fx = first_x[bid]
        fy = first_y[bid]
        lx = max(fx, last_right[bid])
        ly = max(fy, last_bottom[bid])
        bor = ib.border
        x0 = fx + bor.left
        y0 = fy + bor.top
        x1 = max(x0, lx - bor.right)
        y1 = max(y0, ly - bor.bottom)
        inline_cb_rects[bid] = Rect(x0, y0, x1 - x0, y1 - y0)


def _apply_inline_relative_offsets(
    block: BlockBox,
    acc_dx: float,
    acc_dy: float,
    cb_w: float,
    cb_h: float | None,
    cb_dir: str,
    measurer: TextMeasurer,
    static_pos: dict[int, tuple[float, float]],
    ib_extra_offsets: dict[int, tuple[float, float]],
) -> None:
    """Apply relative offsets of ``InlineBox``es inside ``block.lines``."""
    # Iteratively compute accumulated relative offsets for InlineBoxes in block.
    rel_offsets: dict[int, tuple[float, float]] = {}
    stack: list[tuple[Box, float, float]] = [
        (c, 0.0, 0.0) for c in reversed(block.children) if not c.is_abs_pos
    ]
    while stack:
        node, pdx, pdy = stack.pop()
        if isinstance(node, InlineBox):
            odx, ody = (0.0, 0.0)
            if node.style["position"] == "relative":
                odx, ody = _relative_offset(node.style, cb_w, cb_h, cb_dir, measurer)
            ndx, ndy = pdx + odx, pdy + ody
            if ndx != 0.0 or ndy != 0.0:
                rel_offsets[id(node)] = (ndx, ndy)
            for c in reversed(node.children):
                if c.is_abs_pos:
                    if ndx != 0.0 or ndy != 0.0:
                        sp = static_pos.get(id(c))
                        if sp is not None:
                            static_pos[id(c)] = (sp[0] + ndx, sp[1] + ndy)
                elif isinstance(c, InlineBox):
                    stack.append((c, ndx, ndy))
                elif isinstance(c, ReplacedBox) and not c.out_of_flow:
                    if ndx != 0.0 or ndy != 0.0:
                        ib_extra_offsets[id(c)] = (ndx, ndy)
                elif (
                    isinstance(c, BlockBox)
                    and c.is_inline_block
                    and (ndx != 0.0 or ndy != 0.0)
                ):
                    ib_extra_offsets[id(c)] = (ndx, ndy)
    if not rel_offsets:
        return
    for line in block.lines:
        for ibf in line.inline_boxes:
            off = rel_offsets.get(id(ibf.box))
            if off is not None:
                ir = ibf.rect
                ibf.rect = Rect(ir.x + off[0], ir.y + off[1], ir.width, ir.height)
                ibf.baseline += off[1]
        for frag in line.fragments:
            if frag.ancestors:
                off = rel_offsets.get(id(frag.ancestors[-1]))
                if off is not None:
                    fr = frag.rect
                    frag.rect = Rect(fr.x + off[0], fr.y + off[1], fr.width, fr.height)
                    frag.baseline += off[1]
    del acc_dx, acc_dy


def _apply_flex_static(
    flex_parent: BlockBox | None,
    abox: BlockBox | ReplacedBox,
    measurer: TextMeasurer,
    cur_bx: float,
    cur_by: float,
    bw: float,
    bh: float,
    ml_v: float,
    mr_v: float,
    mt_v: float,
    mb_v: float,
) -> tuple[float, float]:
    """Adjust auto-inset static position for an abs-pos child of a flex container."""
    if flex_parent is None or not flex_parent.is_flex:
        return cur_bx, cur_by
    fstyle = flex_parent.style
    fdir = fstyle["flex-direction"]
    is_row = fdir in ("row", "row-reverse")
    is_rev = fdir in ("row-reverse", "column-reverse")
    wrap_rev = fstyle["flex-wrap"] == "wrap-reverse"
    wdir = fstyle["direction"]
    fc = flex_parent.content_box
    jc = fstyle["justify-content"]
    raw_a = abox.style["align-self"]
    al = fstyle["align-items"] if raw_a == "auto" else raw_a

    if abox.style["left"] == "auto" and abox.style["right"] == "auto":
        outer_w = bw + ml_v + mr_v
        h_align = jc if is_row else al
        h_rev = (wdir == "rtl") ^ (is_rev if is_row else wrap_rev)
        free_x = fc.width - outer_w
        off_x = compute_alignment_offset(
            h_align,
            free_x,
            is_reverse_axis=is_rev if is_row else wrap_rev,
            is_horizontal=True,
            writing_dir=wdir,
            is_content_align=is_row,
        )
        mx = fc.x + (free_x - off_x if h_rev else off_x)
        cur_bx = measurer.snap_inline(mx + ml_v)

    if abox.style["top"] == "auto" and abox.style["bottom"] == "auto":
        outer_h = bh + mt_v + mb_v
        v_align = al if is_row else jc
        v_rev = wrap_rev if is_row else is_rev
        free_y = fc.height - outer_h
        off_y = compute_alignment_offset(
            v_align,
            free_y,
            is_reverse_axis=v_rev,
            is_horizontal=False,
            writing_dir=wdir,
            is_content_align=not is_row,
        )
        my = fc.y + (free_y - off_y if v_rev else off_y)
        cur_by = measurer.snap_block(my + mt_v)
    return cur_bx, cur_by


def layout_positioned_tree(
    root: BlockBox,
    icb_rect: Rect,
    measurer: TextMeasurer,
    static_pos: dict[int, tuple[float, float]],
    cb_info: dict[int, tuple[float, float | None]],
    intrinsic_cache: dict[int, IntrinsicSizes],
    lay_out_abs_subtree: Callable[[BlockBox, float, float | None], float],
    shift_subtree: Callable[[Box, float, float], None],
    tick: Callable[[], object] | None = None,
) -> None:
    """Apply relative/sticky offsets and lay out all absolute/fixed boxes iteratively."""
    if (
        not root.has_stacking
        and root.style["position"] == "static"
        and not has_transform(root.style)
    ):
        return

    inline_cb_rects: dict[int, Rect] = {}
    #: A table's content box, by the ``id`` of its row groups, rows and cells:
    #: it is what holds them when they are sticky.
    table_blocks: dict[int, Rect] = {}
    ib_extra_offsets: dict[int, tuple[float, float]] = {}

    # work_queue entries: (subtree_root, acc_dx, acc_dy, abs_cb, abs_dir, abs_clip, fixed_cb, fixed_clip, sticky_view, parent_block_cb)
    work_queue: deque[
        tuple[
            Box,
            float,
            float,
            Rect,
            str,
            ClipRect | None,
            Rect,
            ClipRect | None,
            Rect,
            Rect,
        ]
    ] = deque(
        [
            (
                root,
                0.0,
                0.0,
                icb_rect,
                root.style["direction"],
                None,
                icb_rect,
                None,
                icb_rect,
                icb_rect,
            )
        ]
    )

    # abs_queue entries: (abox, cb_rect, cb_dir, paint_clip, fixed_cb, fixed_clip, sticky_view, flex_parent)
    abs_queue: deque[
        tuple[
            BlockBox | ReplacedBox,
            Rect,
            str,
            ClipRect | None,
            Rect,
            ClipRect | None,
            Rect,
            BlockBox | None,
        ]
    ] = deque()

    while work_queue or abs_queue:
        if tick is not None:
            tick()
        if work_queue:
            (
                sub_root,
                init_dx,
                init_dy,
                init_abs_cb,
                init_abs_dir,
                init_abs_clip,
                init_fixed_cb,
                init_fixed_clip,
                init_sticky_view,
                init_parent_cb,
            ) = work_queue.popleft()

            # Iterative pre-order walk of in-flow boxes inside sub_root.
            walk: list[
                tuple[
                    Box,
                    float,
                    float,
                    Rect,
                    str,
                    ClipRect | None,
                    ClipRect | None,
                    Rect,
                    ClipRect | None,
                    Rect,
                    Rect,
                    Rect | None,
                    BlockBox | None,
                ]
            ] = [
                (
                    sub_root,
                    init_dx,
                    init_dy,
                    init_abs_cb,
                    init_abs_dir,
                    init_abs_clip,
                    init_abs_clip,
                    init_fixed_cb,
                    init_fixed_clip,
                    init_sticky_view,
                    init_parent_cb,
                    None,
                    None,
                )
            ]

            while walk:
                (
                    box,
                    acc_dx,
                    acc_dy,
                    abs_cb,
                    abs_dir,
                    abs_clip,
                    inflow_clip,
                    fixed_cb,
                    fixed_clip,
                    sticky_view,
                    parent_cb,
                    inline_abs_cb,
                    flex_parent,
                ) = walk.pop()

                if box.is_abs_pos and box is not sub_root:
                    if acc_dx != 0.0 or acc_dy != 0.0:
                        sp = static_pos.get(id(box))
                        if sp is not None:
                            static_pos[id(box)] = (sp[0] + acc_dx, sp[1] + acc_dy)
                    is_fixed = box.style["position"] == "fixed"
                    eff_cb = fixed_cb if is_fixed else (inline_abs_cb or abs_cb)
                    eff_dir = abs_dir
                    eff_clip = fixed_clip if is_fixed else abs_clip
                    assert isinstance(box, (BlockBox, ReplacedBox))
                    abs_queue.append(
                        (
                            box,
                            eff_cb,
                            eff_dir,
                            eff_clip,
                            fixed_cb,
                            fixed_clip,
                            sticky_view,
                            flex_parent,
                        )
                    )
                    continue

                if isinstance(box, InlineBox):
                    # InlineBox geometry and relative offsets were handled on its
                    # owning BlockBox; here we only track CB/clip for any abs-pos
                    # or inline-block descendants.
                    cur_abs_cb = abs_cb
                    cur_abs_dir = abs_dir
                    cur_abs_clip = abs_clip
                    cur_fixed_cb = fixed_cb
                    cur_fixed_clip = fixed_clip
                    cur_inline_cb = inline_abs_cb
                    # A transform does not apply to an inline box.
                    if box.style["position"] != "static":
                        box.paint_clip = inflow_clip
                        cb_rect = inline_cb_rects.get(id(box), abs_cb)
                        cur_inline_cb = cb_rect
                        cur_abs_cb = cb_rect
                        cur_abs_dir = box.style["direction"]
                        cur_abs_clip = inflow_clip
                    for child in reversed(box.children):
                        walk.append(
                            (
                                child,
                                acc_dx,
                                acc_dy,
                                cur_abs_cb,
                                cur_abs_dir,
                                cur_abs_clip,
                                inflow_clip,
                                cur_fixed_cb,
                                cur_fixed_clip,
                                sticky_view,
                                parent_cb,
                                cur_inline_cb,
                                None,
                            )
                        )
                    continue

                if not isinstance(box, (BlockBox, ReplacedBox)):
                    continue

                is_doc_root = box is root
                pos = box.style["position"]
                has_tf = has_transform(box.style)
                if (
                    not is_doc_root
                    and (
                        pos != "static"
                        or has_tf
                        or box.style["opacity"] < 1.0
                        or box.style["isolation"] == "isolate"
                        or box.style["mix-blend-mode"] != "normal"
                        or box.style["filter"] != "none"
                        or has_mask(box.style)
                    )
                    and box is not sub_root
                ):
                    box.paint_clip = inflow_clip

                extra_dx, extra_dy = ib_extra_offsets.get(id(box), (0.0, 0.0))
                _shift_box_geometry(box, acc_dx + extra_dx, acc_dy + extra_dy)

                odx, ody = 0.0, 0.0
                if not is_doc_root and box is not sub_root:
                    if pos == "relative":
                        cb_w, cb_h = cb_info.get(
                            id(box), (parent_cb.width, parent_cb.height)
                        )
                        odx, ody = _relative_offset(
                            box.style, cb_w, cb_h, abs_dir, measurer
                        )
                    elif pos == "sticky":
                        anchor = _sticky_anchor(
                            box,
                            table_blocks.get(id(box), parent_cb),
                            sticky_view,
                            measurer,
                        )
                        if anchor is not None:
                            # The view at scroll 0 is where it starts.
                            odx, ody = anchor.offset(0.0, 0.0)
                            # Only the viewport scrolls, and only what is not
                            # transformed is moved with it.
                            if sticky_view is icb_rect and fixed_cb is icb_rect:
                                box.scroll_anchor = anchor
                elif is_doc_root and pos == "relative":
                    odx, ody = _relative_offset(
                        box.style,
                        icb_rect.width,
                        icb_rect.height,
                        "ltr",
                        measurer,
                    )

                _shift_box_geometry(box, odx, ody)
                ndx = acc_dx + extra_dx + odx
                ndy = acc_dy + extra_dy + ody

                if isinstance(box, BlockBox) and box.lines and box.has_stacking:
                    _apply_inline_relative_offsets(
                        box,
                        ndx,
                        ndy,
                        box.content_box.width,
                        None
                        if box.style["height"] == "auto"
                        else box.content_box.height,
                        box.style["direction"],
                        measurer,
                        static_pos,
                        ib_extra_offsets,
                    )
                    _compute_inline_cb_rects(box, inline_cb_rects)

                if isinstance(box, ReplacedBox):
                    continue

                if box.table_role == "table" or id(box) in table_blocks:
                    block = table_blocks.get(id(box), box.content_box)
                    if box.table_role != "cell":
                        for child in box.children:
                            if getattr(child, "table_role", None) in _TABLE_PARTS:
                                table_blocks[id(child)] = block

                # What a transformed box clips is in its own coordinates, and
                # the clips around it stay around its transform.
                child_inflow_clip = _intersect_clip(
                    None if has_tf else inflow_clip, box
                )
                pb = box.padding_box
                cb = box.content_box

                cur_abs_cb = abs_cb
                cur_abs_dir = abs_dir
                cur_abs_clip = abs_clip
                cur_fixed_cb = fixed_cb
                cur_fixed_clip = fixed_clip
                if is_doc_root:
                    if pos != "static" or has_tf:
                        cur_abs_cb = pb
                        cur_abs_dir = box.style["direction"]
                        cur_abs_clip = child_inflow_clip
                    if has_tf:
                        cur_fixed_cb = pb
                        cur_fixed_clip = child_inflow_clip
                else:
                    if pos != "static" or has_tf:
                        cur_abs_cb = pb
                        cur_abs_dir = box.style["direction"]
                        cur_abs_clip = child_inflow_clip
                    if has_tf:
                        cur_fixed_cb = pb
                        cur_fixed_clip = child_inflow_clip

                ox = box.style["overflow-x"]
                oy = box.style["overflow-y"]
                cur_sticky_view = (
                    pb
                    if (
                        box.overflow_clip
                        and (ox in _SCROLLABLE_OVERFLOWS or oy in _SCROLLABLE_OVERFLOWS)
                    )
                    else sticky_view
                )

                # Walk regular children (including inline-blocks and inline replaced boxes).
                child_fg_parent = (
                    box
                    if isinstance(box, BlockBox) and (box.is_flex or box.is_grid)
                    else None
                )
                for child in reversed(box.children):
                    walk.append(
                        (
                            child,
                            ndx,
                            ndy,
                            cur_abs_cb,
                            cur_abs_dir,
                            cur_abs_clip,
                            child_inflow_clip,
                            cur_fixed_cb,
                            cur_fixed_clip,
                            cur_sticky_view,
                            cb,
                            None,
                            child_fg_parent if child.is_abs_pos else None,
                        )
                    )
            continue

        # Process next absolutely/fixed positioned box.
        abox, cb_rect, cb_dir, p_clip, f_cb, f_clip, s_view, flex_parent = (
            abs_queue.popleft()
        )
        abox.paint_clip = p_clip
        if abox.style["position"] == "fixed" and f_cb is icb_rect:
            abox.scroll_anchor = VIEWPORT
        if (
            flex_parent is not None
            and flex_parent.is_grid
            and abox.style["position"] == "absolute"
            and (
                flex_parent.style["position"] != "static"
                or has_transform(flex_parent.style)
            )
        ):
            from .grid import resolve_abspos_grid_area

            cb_rect = resolve_abspos_grid_area(flex_parent, abox)
        sx, sy = static_pos.get(id(abox), (cb_rect.x, cb_rect.y))

        if isinstance(abox, ReplacedBox):
            # An image with only a ratio stretches between the insets.
            available = cb_rect.width
            for side in ("left", "right"):
                inset = abox.style[side]
                if inset != "auto":
                    available -= measurer.snap_inline(
                        _resolve_length(inset, cb_rect.width)
                    )
            rep_w, rep_h = compute_replaced_size(
                abox, cb_rect.width, cb_rect.height, measurer, available
            )
            bx, cw, ml, mr, pl, pr, bl, br = _solve_abs_horizontal(
                abox,
                cb_rect,
                cb_dir,
                sx,
                measurer,
                intrinsic_cache,
                fixed_width=rep_w,
            )
            by, ch, mt, mb, pt, pb_pad, bt, bb_w = _solve_abs_vertical(
                abox,
                cb_rect,
                sy,
                measurer,
                lambda _dh, _h=rep_h: _h,
                fixed_height=rep_h,
            )
            bw = bl + pl + cw + pr + br
            bh = bt + pt + ch + pb_pad + bb_w
            bx, by = _apply_flex_static(
                flex_parent, abox, measurer, bx, by, bw, bh, ml, mr, mt, mb
            )
            abox.padding = Edges(pt, pr, pb_pad, pl)
            abox.border = Edges(bt, br, bb_w, bl)
            abox.margin = Edges(mt, mr, mb, ml)
            abox.border_box = Rect(bx, by, bw, bh)
            continue

        bx, cw, ml, mr, pl, pr, bl, br = _solve_abs_horizontal(
            abox, cb_rect, cb_dir, sx, measurer, intrinsic_cache
        )
        by, ch, mt, mb, pt, pb_pad, bt, bb_w = _solve_abs_vertical(
            abox,
            cb_rect,
            sy,
            measurer,
            lambda def_h, _b=abox, _w=cw: lay_out_abs_subtree(_b, _w, def_h),
        )
        abox.padding = Edges(pt, pr, pb_pad, pl)
        abox.border = Edges(bt, br, bb_w, bl)
        abox.margin = Edges(mt, mr, mb, ml)
        bw = bl + pl + cw + pr + br
        bh = bt + pt + ch + pb_pad + bb_w
        bx, by = _apply_flex_static(
            flex_parent, abox, measurer, bx, by, bw, bh, ml, mr, mt, mb
        )
        shift_subtree(abox, bx, by)
        abox.border_box = Rect(bx, by, bw, bh)

        # Enqueue abox's own subtree so its relative/sticky/abs-pos descendants are processed.
        has_tf = has_transform(abox.style)
        child_clip = _intersect_clip(None if has_tf else p_clip, abox)
        ox = abox.style["overflow-x"]
        oy = abox.style["overflow-y"]
        abox_sticky_view = (
            abox.padding_box
            if (
                abox.overflow_clip
                and (ox in _SCROLLABLE_OVERFLOWS or oy in _SCROLLABLE_OVERFLOWS)
            )
            else s_view
        )
        work_queue.append(
            (
                abox,
                0.0,
                0.0,
                abox.padding_box,
                abox.style["direction"],
                child_clip,
                abox.padding_box if has_tf else f_cb,
                child_clip if has_tf else f_clip,
                abox_sticky_view,
                abox.content_box,
            )
        )
