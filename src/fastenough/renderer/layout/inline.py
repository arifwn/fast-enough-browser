"""Inline formatting context: line boxes, wrapping, and text alignment.

Places text runs and inline boxes on line boxes, breaking only at break
opportunities across the entire inline formatting context (spaces, hyphens,
soft hyphens, zero-width spaces, UAX 14 CJK opportunities, ``word-break``,
and ``overflow-wrap`` / ``force_wrap``). Text widths come from the
``TextMeasurer`` protocol, so the text and raster backends share this code.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from typing import Any

from fastenough.css import values

from ..boxes import (
    BlockBox,
    Box,
    InlineBox,
    InlineFragment,
    LineBox,
    LineBreakBox,
    MarkerBox,
    TextBox,
)
from ..fonts.metrics import TextMeasurer
from ..geometry import Rect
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
) -> list[tuple[Box, tuple[InlineBox, ...]]]:
    """Iteratively flatten inline-level boxes, tracking ancestor ``InlineBox``es."""
    items: list[tuple[Box, tuple[InlineBox, ...]]] = []
    stack: list[tuple[Box, tuple[InlineBox, ...]]] = [
        (child, ()) for child in reversed(children)
    ]
    while stack:
        box, ancestors = stack.pop()
        if isinstance(box, InlineBox):
            next_ancestors = (*ancestors, box)
            for child in reversed(box.children):
                stack.append((child, next_ancestors))
        elif isinstance(box, (TextBox, MarkerBox, LineBreakBox)):
            items.append((box, ancestors))
    return items


class _LineItem:
    __slots__ = ("ancestors", "box", "is_space", "is_tab", "style", "text", "width")

    def __init__(
        self,
        text: str,
        width: float,
        style: Mapping[str, Any],
        box: Box,
        ancestors: tuple[InlineBox, ...],
        is_space: bool,
        is_tab: bool = False,
    ) -> None:
        self.text = text
        self.width = width
        self.style = style
        self.box = box
        self.ancestors = ancestors
        self.is_space = is_space
        self.is_tab = is_tab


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
) -> tuple[LineBox, float]:
    """Finalize one ``LineBox`` at vertical offset ``y`` with alignment applied."""
    # Trim trailing collapsible spaces.
    while items and items[-1].is_space:
        ws = items[-1].style["white-space"]
        if ws in _COLLAPSIBLE_WS:
            items.pop()
        else:
            break

    max_above, max_below = _inline_box_extents(block_style, measurer)
    total_w = 0.0
    seen_styles: set[int] = {id(block_style)}
    for it in items:
        if id(it.style) not in seen_styles:
            seen_styles.add(id(it.style))
            above, below = _inline_box_extents(it.style, measurer)
            max_above = max(max_above, above)
            max_below = max(max_below, below)
        for anc in it.ancestors:
            if id(anc.style) not in seen_styles:
                seen_styles.add(id(anc.style))
                above, below = _inline_box_extents(anc.style, measurer)
                max_above = max(max_above, above)
                max_below = max(max_below, below)
        total_w += it.width

    line_h = max(0.0, max_above + max_below)
    baseline = y + max_above

    extra = max(0.0, content_width - (line_x_start + total_w))

    # Alignment offset
    offset_x = line_x_start
    if align == "right":
        offset_x = line_x_start + measurer.snap_inline(extra)
    elif align == "center":
        offset_x = line_x_start + measurer.snap_inline(extra / 2.0)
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

    # Merge adjacent non-tab, non-space items sharing (box, style, ancestors)
    # in linear time using a pending text-parts buffer.
    fragments: list[InlineFragment] = []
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
        if it.is_tab or it.is_space:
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
            _emit_pending()
            pending_parts = [it.text]
            pending_x = cx
            pending_w = it.width
            pending_style = it.style
            pending_box = it.box
            pending_ancestors = it.ancestors
        cx += it.width

    _emit_pending()

    line_rect = Rect(offset_x, y, total_w, line_h)
    return LineBox(line_rect, fragments, baseline=baseline), line_h


def layout_inline(
    block: BlockBox,
    content_width: float,
    measurer: TextMeasurer,
    resolved_align: str,
    *,
    force_wrap: bool = False,
) -> float:
    """Lay out ``block``'s inline children into ``block.lines``.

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

    def _flush_current(forced_break: bool, is_last_line: bool) -> None:
        nonlocal current_items, y, line_start_x, cursor_x, pending_shy
        if not forced_break and not is_last_line and pending_shy is not None:
            shy_box, shy_style, shy_anc, shy_w = pending_shy
            if not force_wrap or cursor_x + shy_w <= content_width + 1e-6:
                current_items.append(
                    _LineItem("-", shy_w, shy_style, shy_box, shy_anc, is_space=False)
                )
        pending_shy = None
        line_box, lh = _flush_line(
            current_items,
            y,
            line_start_x,
            content_width,
            block.style,
            resolved_align,
            forced_break=forced_break,
            is_last_line=is_last_line,
            measurer=measurer,
        )
        lines.append(line_box)
        y += lh
        current_items = []
        line_start_x = 0.0
        cursor_x = 0.0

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

        extra_w = ends_with_shy[3] if ends_with_shy is not None else 0.0
        if current_items and cursor_x + run_width + extra_w > content_width + 1e-6:
            _flush_current(forced_break=False, is_last_line=False)

        if cursor_x + run_width > content_width + 1e-6 and _can_break_within_run():
            for it in run_items:
                if it.is_tab or it.is_space:
                    if current_items and cursor_x + it.width > content_width + 1e-6:
                        _flush_current(forced_break=False, is_last_line=False)
                    current_items.append(it)
                    cursor_x += it.width
                    continue
                for cluster in split_clusters(it.text):
                    cw = measurer.measure_width(cluster, it.style)
                    if current_items and cursor_x + cw > content_width + 1e-6:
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

    for box, ancestors in inline_items:
        if isinstance(box, LineBreakBox):
            _commit_run()
            _flush_current(forced_break=True, is_last_line=False)
            prev_was_space = True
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
                        and cursor_x + space_w > content_width + 1e-6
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

    block.lines = lines
    return y
