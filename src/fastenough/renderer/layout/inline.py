"""Inline formatting context: line boxes, wrapping, and text alignment.

Places text runs and inline boxes on line boxes, breaking only at break
opportunities across the entire inline formatting context (spaces, hyphens,
soft hyphens, zero-width spaces, UAX 14 CJK opportunities, ``word-break``,
and ``overflow-wrap`` / ``force_wrap``). Text widths come from the
``TextMeasurer`` protocol, so the text and raster backends share this code.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping
from typing import Any

from fastenough.css import values
from fastenough.utils.progress import _stride

from ..boxes import (
    BlockBox,
    Box,
    InlineBox,
    InlineBoxFragment,
    InlineFragment,
    LineBox,
    LineBreakBox,
    MarkerBox,
    ReplacedBox,
    TextBox,
)
from ..fonts.metrics import TextMeasurer
from ..geometry import Edges, Rect
from .float import FloatEnv, logical_float_side
from .replaced import compute_replaced_size
from .text import (
    apply_text_transform,
    collapse_inline_text,
    is_cjk_break_between,
    is_wrapping_ws,
    preserves_spaces,
    split_clusters,
    tab_advance,
)

__all__ = ["layout_inline"]

_COLLAPSIBLE_WS = frozenset({"normal", "nowrap", "pre-line"})
_ZERO_WIDTH_CATS = frozenset({"Mn", "Me", "Cf"})


def _resolve_length_pct(val: Any, basis: float) -> float:
    """Resolve a computed length, ``Percentage``, or ``Calc`` against ``basis``."""
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, values.Percentage):
        return val.value / 100.0 * basis
    if isinstance(val, values.Calc):
        return float(val.resolve(basis))
    return 0.0


def _collect_inline_items(
    children: list[Box],
) -> list[tuple[str, Box, tuple[InlineBox, ...]]]:
    """Iteratively flatten inline-level boxes with enter/exit markers for ``InlineBox``."""
    items: list[tuple[str, Box, tuple[InlineBox, ...]]] = []
    stack: list[tuple[str, Box, tuple[InlineBox, ...]]] = [
        ("enter", child, ()) for child in reversed(children)
    ]
    while stack:
        ev, box, ancestors = stack.pop()
        if ev == "exit":
            assert isinstance(box, InlineBox)
            items.append(("exit_inline", box, ancestors))
            continue
        if box.is_float:
            items.append(("float", box, ancestors))
            continue
        if box.is_abs_pos:
            items.append(("abs_pos", box, ancestors))
            continue
        if isinstance(box, InlineBox):
            items.append(("enter_inline", box, ancestors))
            next_ancestors = (*ancestors, box)
            stack.append(("exit", box, ancestors))
            for child in reversed(box.children):
                stack.append(("enter", child, next_ancestors))
        elif isinstance(box, (TextBox, MarkerBox, LineBreakBox, ReplacedBox)) or (
            isinstance(box, BlockBox) and box.is_inline_block
        ):
            items.append(("leaf", box, ancestors))
    return items


class _LineItem:
    __slots__ = (
        "ancestors",
        "box",
        "is_space",
        "is_tab",
        "kind",
        "style",
        "text",
        "width",
    )

    def __init__(
        self,
        text: str,
        width: float,
        style: Mapping[str, Any],
        box: Box,
        ancestors: tuple[InlineBox, ...],
        is_space: bool,
        is_tab: bool = False,
        kind: str = "text",
    ) -> None:
        self.text = text
        self.width = width
        self.style = style
        self.box = box
        self.ancestors = ancestors
        self.is_space = is_space
        self.is_tab = is_tab
        self.kind = kind


_ZERO_EDGES = Edges(0.0, 0.0, 0.0, 0.0)


def _inline_box_extents(
    style: Mapping[str, Any], measurer: TextMeasurer
) -> tuple[float, float]:
    """Return ``(above_baseline, below_baseline)`` for ``style`` (CSS 2.2 §10.8)."""
    fm = measurer.font_metrics(style)
    lh = measurer.line_height(style)
    half_leading = (lh - (fm.ascent + fm.descent)) / 2.0
    return fm.ascent + half_leading, fm.descent + half_leading


def _flush_line(
    items: list[_LineItem],
    y: float,
    line_x_start: float,
    content_width: float,
    block_style: Mapping[str, Any],
    align: str,
    forced_break: bool,
    is_last_line: bool,
    measurer: TextMeasurer,
    extents_cache: dict[int, tuple[float, float]] | None = None,
    inline_block_baselines: Mapping[int, float] | None = None,
    x_shift: float = 0.0,
) -> tuple[LineBox, float]:
    """Finalize one ``LineBox`` at vertical offset ``y`` with alignment applied."""
    # Trim trailing collapsible spaces (even if followed by inline_end chrome).
    while items:
        idx = len(items) - 1
        while idx >= 0 and items[idx].kind == "inline_end":
            idx -= 1
        if idx >= 0 and items[idx].is_space:
            ws = items[idx].style["white-space"]
            if ws in _COLLAPSIBLE_WS:
                items.pop(idx)
                continue
        break

    if extents_cache is None:
        extents_cache = {}
    bsid = id(block_style)
    bext = extents_cache.get(bsid)
    if bext is None:
        bext = _inline_box_extents(block_style, measurer)
        extents_cache[bsid] = bext
    max_above, max_below = bext
    total_w = 0.0
    seen_styles: set[int] = {bsid}
    for it in items:
        if it.kind == "replaced":
            assert isinstance(it.box, ReplacedBox)
            above = it.box.margin.top + it.box.border_box.height + it.box.margin.bottom
            max_above = max(max_above, above)
        elif it.kind == "inline_block":
            assert isinstance(it.box, BlockBox)
            total_h = (
                it.box.margin.top + it.box.border_box.height + it.box.margin.bottom
            )
            above = (
                inline_block_baselines.get(id(it.box), total_h)
                if inline_block_baselines is not None
                else total_h
            )
            below = total_h - above
            max_above = max(max_above, above)
            max_below = max(max_below, below)
        else:
            sid = id(it.style)
            if sid not in seen_styles:
                seen_styles.add(sid)
                ext = extents_cache.get(sid)
                if ext is None:
                    ext = _inline_box_extents(it.style, measurer)
                    extents_cache[sid] = ext
                above, below = ext
                max_above = max(max_above, above)
                max_below = max(max_below, below)
        if it.ancestors:
            for anc in it.ancestors:
                asid = id(anc.style)
                if asid not in seen_styles:
                    seen_styles.add(asid)
                    ext = extents_cache.get(asid)
                    if ext is None:
                        ext = _inline_box_extents(anc.style, measurer)
                        extents_cache[asid] = ext
                    above, below = ext
                    max_above = max(max_above, above)
                    max_below = max(max_below, below)
        total_w += it.width

    line_h = max(0.0, max_above + max_below)
    baseline = y + max_above

    extra = max(0.0, content_width - (line_x_start + total_w))

    # Alignment offset
    offset_x = x_shift + line_x_start
    if align == "right":
        offset_x = x_shift + line_x_start + measurer.snap_inline(extra)
    elif align == "center":
        offset_x = x_shift + line_x_start + measurer.snap_inline(extra / 2.0)
    elif align == "justify" and not forced_break and not is_last_line and extra > 0.0:
        space_indices = [idx for idx, it in enumerate(items) if it.is_space]
        # Avoid justifying a trailing hanging space if one exists
        if space_indices and space_indices[-1] == len(items) - 1:
            space_indices.pop()
        if space_indices:
            unit = measurer.space_width(items[0].style)
            k = len(space_indices)
            if unit > 0.0:
                cols = int(extra // unit)
                base_add = (cols // k) * unit
                rem = cols % k
                for rank, idx in enumerate(space_indices):
                    add = base_add + (unit if rank < rem else 0.0)
                    items[idx].width += add
                    total_w += add

    # Merge adjacent non-tab, non-space text items sharing (box, style, ancestors)
    # in linear time using a pending text-parts buffer, while tracking
    # inline box extents on this line.
    fragments: list[InlineFragment] = []
    inline_order: list[InlineBox] = []
    inline_min_x: dict[int, float] = {}
    inline_max_x: dict[int, float] = {}
    inline_has_start: set[int] = set()
    inline_has_end: set[int] = set()
    cx = offset_x
    pending_parts: list[str] = []
    pending_x = 0.0
    pending_w = 0.0
    pending_style: Mapping[str, Any] | None = None
    pending_box: Box | None = None
    pending_ancestors: tuple[InlineBox, ...] = ()

    def _emit_pending() -> None:
        if pending_box is None or pending_style is None:
            return
        text = pending_parts[0] if len(pending_parts) == 1 else "".join(pending_parts)
        fragments.append(
            InlineFragment(
                text,
                Rect(pending_x, y, pending_w, line_h),
                pending_style,
                pending_box,
                pending_ancestors,
                baseline=baseline,
            )
        )
        pending_parts.clear()

    for it in items:
        it_end = cx + it.width
        if it.ancestors:
            for anc in it.ancestors:
                aid = id(anc)
                if aid not in inline_min_x:
                    inline_order.append(anc)
                    inline_min_x[aid] = cx
                    inline_max_x[aid] = it_end
                elif it_end > inline_max_x[aid]:
                    inline_max_x[aid] = it_end
        if it.kind == "inline_start":
            inline_has_start.add(id(it.box))
            if pending_box is not None:
                _emit_pending()
                pending_box = None
            cx = it_end
            continue
        if it.kind == "inline_end":
            inline_has_end.add(id(it.box))
            if pending_box is not None:
                _emit_pending()
                pending_box = None
            cx = it_end
            continue

        if it.kind == "replaced":
            assert isinstance(it.box, ReplacedBox)
            if pending_box is not None:
                _emit_pending()
                pending_box = None
            rb = it.box.border_box
            it.box.border_box = Rect(
                cx + it.box.margin.left,
                baseline - it.box.margin.bottom - rb.height,
                rb.width,
                rb.height,
            )
            fragments.append(
                InlineFragment(
                    "",
                    it.box.border_box,
                    it.style,
                    it.box,
                    it.ancestors,
                    baseline=baseline,
                )
            )
            cx = it_end
            continue

        if it.kind == "inline_block":
            assert isinstance(it.box, BlockBox)
            if pending_box is not None:
                _emit_pending()
                pending_box = None
            ib = it.box
            rb = ib.border_box
            total_h = ib.margin.top + rb.height + ib.margin.bottom
            above = (
                inline_block_baselines.get(id(ib), total_h)
                if inline_block_baselines is not None
                else total_h
            )
            ib.border_box = Rect(
                cx + ib.margin.left,
                baseline - above + ib.margin.top,
                rb.width,
                rb.height,
            )
            fragments.append(
                InlineFragment(
                    "",
                    ib.border_box,
                    it.style,
                    ib,
                    it.ancestors,
                    baseline=baseline,
                )
            )
            cx = it_end
            continue

        if it.is_tab or it.is_space:
            if pending_box is not None:
                _emit_pending()
                pending_box = None
            fragments.append(
                InlineFragment(
                    it.text,
                    Rect(cx, y, it.width, line_h),
                    it.style,
                    it.box,
                    it.ancestors,
                    baseline=baseline,
                )
            )
        elif (
            pending_box is it.box
            and pending_style is it.style
            and pending_ancestors == it.ancestors
        ):
            pending_parts.append(it.text)
            pending_w += it.width
        else:
            if pending_box is not None:
                _emit_pending()
            pending_parts = [it.text]
            pending_x = cx
            pending_w = it.width
            pending_style = it.style
            pending_box = it.box
            pending_ancestors = it.ancestors
        cx = it_end

    if pending_box is not None:
        _emit_pending()

    inline_boxes: list[InlineBoxFragment] = []
    for anc in inline_order:
        aid = id(anc)
        has_s = aid in inline_has_start
        has_e = aid in inline_has_end
        left_x = inline_min_x[aid] + (anc.margin.left if has_s else 0.0)
        right_x = inline_max_x[aid] - (anc.margin.right if has_e else 0.0)
        afm = measurer.font_metrics(anc.style)
        top_y = baseline - afm.ascent - anc.padding.top - anc.border.top
        bot_y = baseline + afm.descent + anc.padding.bottom + anc.border.bottom
        inline_boxes.append(
            InlineBoxFragment(
                anc,
                Rect(
                    left_x, top_y, max(0.0, right_x - left_x), max(0.0, bot_y - top_y)
                ),
                baseline=baseline,
                is_first=has_s,
                is_last=has_e,
            )
        )

    line_rect = Rect(offset_x, y, total_w, line_h)
    return LineBox(
        line_rect, fragments, baseline=baseline, inline_boxes=inline_boxes
    ), line_h


def layout_inline(
    block: BlockBox,
    content_width: float,
    measurer: TextMeasurer,
    resolved_align: str,
    *,
    force_wrap: bool = False,
    inline_block_baselines: Mapping[int, float] | None = None,
    floats: FloatEnv | None = None,
    static_pos: dict[int, tuple[float, float]] | None = None,
    tick: Callable[[], object] | None = None,
) -> float:
    """Lay out ``block``'s inline children into ``block.lines``.

    With ``floats``, floats met among the inline items are placed through the
    block formatting context's float context, and every line is shortened to
    the space the floats leave at its height (CSS 2.2 §9.5, §9.5.1).

    Returns the total inline content height in CSS pixels. When
    ``force_wrap`` is ``True``, any run (including ``white-space: nowrap`` or
    ``pre``) that still overflows its line box is broken between grapheme
    clusters so text never extends past ``content_width``.
    """
    inline_items = _collect_inline_items(block.children)
    if not inline_items:
        block.lines = []
        return 0.0

    raw_indent = block.style["text-indent"]
    text_indent = measurer.snap_inline(_resolve_length_pct(raw_indent, content_width))

    lines: list[LineBox] = []
    current_items: list[_LineItem] = []
    y = 0.0
    line_start_x = text_indent
    cursor_x = line_start_x
    prev_was_space = True

    # Pending soft-hyphen break at the end of the last committed run on this line:
    # (box, style, ancestors, hyphen_width)
    pending_shy: tuple[Box, Mapping[str, Any], tuple[InlineBox, ...], float] | None = (
        None
    )

    # Unbreakable run accumulated across inline box boundaries.
    run_items: list[_LineItem] = []
    run_width = 0.0

    # Cross-box character state for CJK break opportunities.
    prev_char = ""
    prev_wrap = False
    prev_word_break = "normal"
    every = pieces = _stride(256)

    extents_cache: dict[int, tuple[float, float]] = {}

    # Float state (``floats`` is None for float-free contexts: every line then
    # uses the whole content width and none of this code runs).
    avail_w = content_width
    band_left = 0.0
    bfc_y = 0.0
    deferred: list[Box] = []
    clear_mark: tuple[int, float, float] | None = None
    if floats is not None:
        fc = floats.context
        ox = floats.origin_x
        oy = floats.origin_y
        bfc_y = oy
        cb_l = floats.cb_left
        cb_r = floats.cb_right
        block_dir = block.style["direction"]
        strut_h = measurer.line_height(block.style)
    elif static_pos is not None:
        block_dir = block.style["direction"]
        strut_h = measurer.line_height(block.style)

    def _query_band(y_bfc: float, h: float) -> tuple[float, float]:
        lx, rx = fc.band(y_bfc, h)
        left = max(lx, cb_l) - ox
        right = min(rx, cb_r) - ox
        return left, (right - left if right > left else 0.0)

    def _band() -> None:
        nonlocal avail_w, band_left
        band_left, avail_w = _query_band(bfc_y, strut_h)

    def _place_float(fbox: Box) -> None:
        side = logical_float_side(fbox.style["float"], block_dir)
        mw = fbox.margin.left + fbox.border_box.width + fbox.margin.right
        mh = fbox.margin.top + fbox.border_box.height + fbox.margin.bottom
        ymin = bfc_y
        clr = logical_float_side(fbox.style["clear"], block_dir)
        if clr != "none":
            cy = fc.clear_y(clr)
            ymin = max(ymin, cy)
        fx, fy = fc.place(
            "right" if side == "right" else "left", mw, mh, cb_l, cb_r, ymin
        )
        floats.placed.append((fbox, fx, fy))

    def _begin_line() -> None:
        if deferred:
            for dbox in deferred:
                _place_float(dbox)
            deferred.clear()
        _band()

    def _flush_current(forced_break: bool, is_last_line: bool) -> None:
        nonlocal current_items, y, bfc_y, line_start_x, cursor_x, pending_shy
        nonlocal avail_w, band_left
        if tick is not None:
            tick()
        if not forced_break and not is_last_line and pending_shy is not None:
            shy_box, shy_style, shy_anc, shy_w = pending_shy
            if not force_wrap or cursor_x + shy_w <= avail_w + 1e-6:
                current_items.append(
                    _LineItem("-", shy_w, shy_style, shy_box, shy_anc, is_space=False)
                )
        pending_shy = None
        saved_widths = (
            [it.width for it in current_items]
            if floats is not None and resolved_align == "justify"
            else None
        )
        while True:
            line_box, lh = _flush_line(
                current_items,
                y,
                line_start_x,
                avail_w,
                block.style,
                resolved_align,
                forced_break=forced_break,
                is_last_line=is_last_line,
                measurer=measurer,
                extents_cache=extents_cache,
                inline_block_baselines=inline_block_baselines,
                x_shift=band_left,
            )
            if floats is None:
                break
            # The line grew taller than the strut used to find its band: a
            # lower float may now intersect it. Re-place the line: narrower
            # if its content still fits, else below that float.
            nl, new_w = _query_band(bfc_y, lh)
            if nl <= band_left + 1e-6 and nl + new_w >= band_left + avail_w - 1e-6:
                break
            if saved_widths is not None:
                for it, w0 in zip(current_items, saved_widths, strict=False):
                    it.width = w0
            used_w = line_start_x + sum(it.width for it in current_items)
            if new_w > 0.0 and used_w <= new_w + 1e-6:
                band_left = nl
                avail_w = new_w
                continue
            ny = fc.next_change(bfc_y, lh)
            if ny == float("inf") or ny <= bfc_y:
                break
            bfc_y = ny
            y = ny - oy
            _band()
        lines.append(line_box)
        y += lh
        current_items = []
        line_start_x = 0.0
        cursor_x = 0.0
        if floats is not None:
            bfc_y += lh
            fc.prune(bfc_y)
            _begin_line()

    def _can_break_within_run() -> bool:
        if force_wrap:
            return True
        for it in run_items:
            if is_wrapping_ws(it.style["white-space"]) and it.style[
                "overflow-wrap"
            ] in (
                "anywhere",
                "break-word",
            ):
                return True
        return False

    def _commit_run(
        ends_with_shy: (
            tuple[Box, Mapping[str, Any], tuple[InlineBox, ...], float] | None
        ) = None,
    ) -> None:
        nonlocal cursor_x, pending_shy, run_width
        if not run_items:
            if ends_with_shy is not None:
                pending_shy = ends_with_shy
            return

        nonlocal y, bfc_y
        extra_w = ends_with_shy[3] if ends_with_shy is not None else 0.0
        if (
            floats is not None
            and not current_items
            and (cursor_x + run_width > avail_w + 1e-6 or avail_w <= 0.0)
            and avail_w < content_width
        ):
            # Nothing fits beside the floats: the line goes down to where the
            # unbreakable run fits (or below all the floats).
            while (
                cursor_x + run_width > avail_w + 1e-6 or avail_w <= 0.0
            ) and avail_w < content_width:
                ny = fc.next_change(bfc_y, strut_h)
                if ny == float("inf") or ny <= bfc_y:
                    break
                bfc_y = ny
                y = ny - oy
                _band()
        if current_items and cursor_x + run_width + extra_w > avail_w + 1e-6:
            _flush_current(forced_break=False, is_last_line=False)

        if cursor_x + run_width > avail_w + 1e-6 and _can_break_within_run():
            for it in run_items:
                if it.is_tab or it.is_space or it.kind != "text":
                    if current_items and cursor_x + it.width > avail_w + 1e-6:
                        _flush_current(forced_break=False, is_last_line=False)
                    current_items.append(it)
                    cursor_x += it.width
                    continue
                for cluster in split_clusters(it.text):
                    cw = measurer.measure_width(cluster, it.style)
                    if current_items and cursor_x + cw > avail_w + 1e-6:
                        _flush_current(forced_break=False, is_last_line=False)
                    current_items.append(
                        _LineItem(
                            cluster,
                            cw,
                            it.style,
                            it.box,
                            it.ancestors,
                            is_space=False,
                        )
                    )
                    cursor_x += cw
        else:
            current_items.extend(run_items)
            cursor_x += run_width

        run_items.clear()
        run_width = 0.0
        pending_shy = ends_with_shy

    if floats is not None:
        _band()

    for ev, box, ancestors in inline_items:
        if ev == "enter_inline":
            assert isinstance(box, InlineBox)
            istyle = box.style
            raw_pl = istyle["padding-left"]
            raw_pr = istyle["padding-right"]
            raw_pt = istyle["padding-top"]
            raw_pb = istyle["padding-bottom"]
            if raw_pl == 0.0 and raw_pr == 0.0 and raw_pt == 0.0 and raw_pb == 0.0:
                pad_l = pad_r = 0.0
                box.padding = _ZERO_EDGES
            else:
                pad_l = (
                    0.0
                    if raw_pl == 0.0
                    else max(
                        0.0,
                        measurer.snap_inline(
                            _resolve_length_pct(raw_pl, content_width)
                        ),
                    )
                )
                pad_r = (
                    0.0
                    if raw_pr == 0.0
                    else max(
                        0.0,
                        measurer.snap_inline(
                            _resolve_length_pct(raw_pr, content_width)
                        ),
                    )
                )
                pad_t = (
                    0.0
                    if raw_pt == 0.0
                    else max(
                        0.0,
                        measurer.snap_block(_resolve_length_pct(raw_pt, content_width)),
                    )
                )
                pad_b = (
                    0.0
                    if raw_pb == 0.0
                    else max(
                        0.0,
                        measurer.snap_block(_resolve_length_pct(raw_pb, content_width)),
                    )
                )
                box.padding = Edges(pad_t, pad_r, pad_b, pad_l)

            raw_bl = istyle["border-left-width"]
            raw_br = istyle["border-right-width"]
            raw_bt = istyle["border-top-width"]
            raw_bb = istyle["border-bottom-width"]
            if raw_bl == 0.0 and raw_br == 0.0 and raw_bt == 0.0 and raw_bb == 0.0:
                bor_l = bor_r = 0.0
                box.border = _ZERO_EDGES
            else:
                bor_l = (
                    0.0
                    if raw_bl == 0.0
                    else max(0.0, measurer.snap_inline(float(raw_bl)))
                )
                bor_r = (
                    0.0
                    if raw_br == 0.0
                    else max(0.0, measurer.snap_inline(float(raw_br)))
                )
                bor_t = (
                    0.0
                    if raw_bt == 0.0
                    else max(0.0, measurer.snap_block(float(raw_bt)))
                )
                bor_b = (
                    0.0
                    if raw_bb == 0.0
                    else max(0.0, measurer.snap_block(float(raw_bb)))
                )
                box.border = Edges(bor_t, bor_r, bor_b, bor_l)

            raw_ml = istyle["margin-left"]
            raw_mr = istyle["margin-right"]
            if (raw_ml == 0.0 or raw_ml == "auto") and (
                raw_mr == 0.0 or raw_mr == "auto"
            ):
                mar_l = mar_r = 0.0
                box.margin = _ZERO_EDGES
            else:
                mar_l = (
                    0.0
                    if raw_ml == "auto" or raw_ml == 0.0
                    else measurer.snap_inline(
                        _resolve_length_pct(raw_ml, content_width)
                    )
                )
                mar_r = (
                    0.0
                    if raw_mr == "auto" or raw_mr == 0.0
                    else measurer.snap_inline(
                        _resolve_length_pct(raw_mr, content_width)
                    )
                )
                box.margin = Edges(0.0, mar_r, 0.0, mar_l)
            start_chrome = mar_l + bor_l + pad_l
            if start_chrome != 0.0:
                run_items.append(
                    _LineItem(
                        "",
                        start_chrome,
                        istyle,
                        box,
                        (*ancestors, box),
                        is_space=False,
                        kind="inline_start",
                    )
                )
                run_width += start_chrome
            continue

        if ev == "exit_inline":
            assert isinstance(box, InlineBox)
            end_chrome = box.padding.right + box.border.right + box.margin.right
            if end_chrome != 0.0:
                run_items.append(
                    _LineItem(
                        "",
                        end_chrome,
                        box.style,
                        box,
                        (*ancestors, box),
                        is_space=False,
                        kind="inline_end",
                    )
                )
                run_width += end_chrome
            continue

        if ev == "abs_pos":
            if static_pos is not None:
                if box.abs_static_inline:
                    sx = (
                        band_left + avail_w - (cursor_x + run_width)
                        if block_dir == "rtl"
                        else band_left + cursor_x + run_width
                    )
                    static_pos[id(box)] = (sx, y)
                else:
                    sx = content_width if block_dir == "rtl" else 0.0
                    sy = y + strut_h if (current_items or run_items) else y
                    static_pos[id(box)] = (sx, sy)
            continue

        if ev == "float":
            if floats is None:
                continue
            fmw = box.margin.left + box.border_box.width + box.margin.right
            if (not current_items and not run_items) or (
                cursor_x + run_width + fmw <= avail_w + 1e-6
            ):
                _place_float(box)
                _band()
            else:
                deferred.append(box)
            continue

        if isinstance(box, LineBreakBox):
            _commit_run()
            _flush_current(forced_break=True, is_last_line=False)
            prev_was_space = True
            prev_char = ""
            if floats is not None:
                clr = logical_float_side(box.style["clear"], block_dir)
                if clr != "none":
                    cy = fc.clear_y(clr)
                    if cy > bfc_y:
                        clear_mark = (len(lines), y, bfc_y)
                        bfc_y = cy
                        y = cy - oy
                        _band()
            continue

        if isinstance(box, BlockBox) and box.is_inline_block:
            parent_wrap = is_wrapping_ws(
                (ancestors[-1].style if ancestors else block.style)["white-space"]
            )
            if parent_wrap:
                _commit_run()
            total_w = box.margin.left + box.border_box.width + box.margin.right
            run_items.append(
                _LineItem(
                    "",
                    total_w,
                    box.style,
                    box,
                    ancestors,
                    is_space=False,
                    kind="inline_block",
                )
            )
            run_width += total_w
            if parent_wrap:
                _commit_run()
            prev_was_space = False
            prev_char = ""
            continue

        if isinstance(box, ReplacedBox):
            parent_wrap = is_wrapping_ws(
                (ancestors[-1].style if ancestors else block.style)["white-space"]
            )
            if parent_wrap:
                _commit_run()
            rstyle = box.style
            rep_w, rep_h = compute_replaced_size(box, content_width, None, measurer)
            pad_l = max(
                0.0,
                measurer.snap_inline(
                    _resolve_length_pct(rstyle["padding-left"], content_width)
                ),
            )
            pad_r = max(
                0.0,
                measurer.snap_inline(
                    _resolve_length_pct(rstyle["padding-right"], content_width)
                ),
            )
            pad_t = max(
                0.0,
                measurer.snap_block(
                    _resolve_length_pct(rstyle["padding-top"], content_width)
                ),
            )
            pad_b = max(
                0.0,
                measurer.snap_block(
                    _resolve_length_pct(rstyle["padding-bottom"], content_width)
                ),
            )
            bor_l = max(0.0, measurer.snap_inline(float(rstyle["border-left-width"])))
            bor_r = max(0.0, measurer.snap_inline(float(rstyle["border-right-width"])))
            bor_t = max(0.0, measurer.snap_block(float(rstyle["border-top-width"])))
            bor_b = max(0.0, measurer.snap_block(float(rstyle["border-bottom-width"])))
            raw_ml = rstyle["margin-left"]
            raw_mr = rstyle["margin-right"]
            raw_mt = rstyle["margin-top"]
            raw_mb = rstyle["margin-bottom"]
            mar_l = (
                0.0
                if raw_ml == "auto"
                else measurer.snap_inline(_resolve_length_pct(raw_ml, content_width))
            )
            mar_r = (
                0.0
                if raw_mr == "auto"
                else measurer.snap_inline(_resolve_length_pct(raw_mr, content_width))
            )
            mar_t = (
                0.0
                if raw_mt == "auto"
                else measurer.snap_block(_resolve_length_pct(raw_mt, content_width))
            )
            mar_b = (
                0.0
                if raw_mb == "auto"
                else measurer.snap_block(_resolve_length_pct(raw_mb, content_width))
            )
            box.padding = Edges(pad_t, pad_r, pad_b, pad_l)
            box.border = Edges(bor_t, bor_r, bor_b, bor_l)
            box.margin = Edges(mar_t, mar_r, mar_b, mar_l)
            border_w = bor_l + pad_l + rep_w + pad_r + bor_r
            border_h = bor_t + pad_t + rep_h + pad_b + bor_b
            box.border_box = Rect(0.0, 0.0, border_w, border_h)
            total_w = mar_l + border_w + mar_r
            run_items.append(
                _LineItem(
                    "",
                    total_w,
                    rstyle,
                    box,
                    ancestors,
                    is_space=False,
                    kind="replaced",
                )
            )
            run_width += total_w
            if parent_wrap:
                _commit_run()
            prev_was_space = False
            prev_char = ""
            continue

        style = box.style
        ws = style["white-space"]
        transform = style["text-transform"]
        word_break = style["word-break"]
        space_w = measurer.space_width(style)

        collapsed, prev_was_space = collapse_inline_text(box.text, ws, prev_was_space)
        transformed = apply_text_transform(collapsed, transform)
        if not transformed:
            continue

        wrap = is_wrapping_ws(ws)
        pres_sp = preserves_spaces(ws)
        n = len(transformed)
        i = 0

        while i < n:
            ch = transformed[i]
            if tick is not None:
                # Text without a space or a line break takes time too.
                pieces -= 1
                if pieces <= 0:
                    pieces = every
                    tick()

            if ch == "\n":
                _commit_run()
                _flush_current(forced_break=True, is_last_line=False)
                prev_char = ""
                i += 1
                continue

            if ch == "\t":
                if wrap:
                    _commit_run()
                    w = tab_advance(cursor_x, style["tab-size"], space_w)
                    current_items.append(
                        _LineItem(
                            "\t", w, style, box, ancestors, is_space=False, is_tab=True
                        )
                    )
                    cursor_x += w
                    pending_shy = None
                else:
                    w = tab_advance(cursor_x + run_width, style["tab-size"], space_w)
                    run_items.append(
                        _LineItem(
                            "\t", w, style, box, ancestors, is_space=False, is_tab=True
                        )
                    )
                    run_width += w
                prev_char = ""
                i += 1
                continue

            if ch == " ":
                if wrap:
                    _commit_run()
                    if (
                        (ws == "break-spaces" or (force_wrap and pres_sp))
                        and current_items
                        and cursor_x + space_w > avail_w + 1e-6
                    ):
                        _flush_current(forced_break=False, is_last_line=False)
                    current_items.append(
                        _LineItem(" ", space_w, style, box, ancestors, is_space=True)
                    )
                    cursor_x += space_w
                    pending_shy = None
                else:
                    run_items.append(
                        _LineItem(" ", space_w, style, box, ancestors, is_space=True)
                    )
                    run_width += space_w
                prev_char = ""
                i += 1
                continue

            if ch == "\u00ad":
                if wrap:
                    shy_w = measurer.measure_width("-", style)
                    _commit_run(ends_with_shy=(box, style, ancestors, shy_w))
                    prev_char = ""
                i += 1
                continue

            if ch == "\u200b":
                if wrap:
                    _commit_run()
                    prev_char = ""
                i += 1
                continue

            # Visible character / cluster.
            if (
                prev_char
                and wrap
                and prev_wrap
                and word_break != "keep-all"
                and prev_word_break != "keep-all"
                and is_cjk_break_between(prev_char, ch)
            ):
                _commit_run()

            if ch < "\x80" and ch != "-" and word_break != "break-all":
                j = i + 1
                last_base = ch
                while j < n:
                    nj = transformed[j]
                    if nj < "\x80":
                        if nj in ("\n", "\t", " ", "-"):
                            break
                        last_base = nj
                        j += 1
                    elif (
                        nj not in ("\u00ad", "\u200b")
                        and unicodedata.category(nj) in _ZERO_WIDTH_CATS
                    ):
                        j += 1
                    else:
                        break
                seg = transformed[i:j]
                i = j
                w = measurer.measure_width(seg, style)
                run_items.append(
                    _LineItem(seg, w, style, box, ancestors, is_space=False)
                )
                run_width += w
                prev_char = last_base
                prev_wrap = wrap
                prev_word_break = word_break
                continue

            # Single cluster (non-ASCII, hyphen, or word-break: break-all).
            j = i + 1
            while j < n:
                nj = transformed[j]
                if (
                    nj not in ("\u00ad", "\u200b")
                    and unicodedata.category(nj) in _ZERO_WIDTH_CATS
                ):
                    j += 1
                else:
                    break
            cluster = transformed[i:j]
            i = j
            cw = measurer.measure_width(cluster, style)
            run_items.append(
                _LineItem(cluster, cw, style, box, ancestors, is_space=False)
            )
            run_width += cw

            if wrap and (word_break == "break-all" or ch == "-"):
                _commit_run()
                prev_char = ""
            else:
                prev_char = ch
                prev_wrap = wrap
                prev_word_break = word_break

    _commit_run()
    if current_items:
        _flush_current(forced_break=False, is_last_line=True)
    if floats is not None:
        for dbox in deferred:
            _place_float(dbox)
        deferred.clear()
        if clear_mark is not None and clear_mark[0] == len(lines):
            # ``<br clear>`` with nothing after it clears nothing.
            y = clear_mark[1]
            bfc_y = clear_mark[2]

    # Mark first/last line slice for each InlineBox across lines.
    first_line_idx: dict[int, int] = {}
    last_line_idx: dict[int, int] = {}
    for idx, line in enumerate(lines):
        for ibf in line.inline_boxes:
            bid = id(ibf.box)
            if bid not in first_line_idx:
                first_line_idx[bid] = idx
            last_line_idx[bid] = idx
    for idx, line in enumerate(lines):
        for ibf in line.inline_boxes:
            bid = id(ibf.box)
            ibf.is_first = idx == first_line_idx[bid]
            ibf.is_last = idx == last_line_idx[bid]

    block.lines = lines
    return y
