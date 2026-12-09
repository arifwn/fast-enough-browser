"""Inline formatting context: line boxes, wrapping, and text alignment.

Places text runs and inline boxes on line boxes, breaking at the
opportunities ``layout.text`` finds, with ``text-align``, ``text-indent``,
and forced breaks. Text widths come from the ``TextMeasurer`` protocol, so
the text and raster backends share this code.
"""

from __future__ import annotations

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
    is_wrapping_ws,
    split_clusters,
    tab_advance,
)

__all__ = ["layout_inline"]

_COLLAPSIBLE_WS = frozenset({"normal", "nowrap", "pre-line"})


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


def _segment_text(
    text: str,
    ws: str,
    word_break: str,
) -> list[str]:
    """Split ``text`` into atomic layout segments at break boundaries."""
    if not text:
        return []
    wrap = is_wrapping_ws(ws)
    segments: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in ("\n", "\t", " "):
            segments.append(ch)
            i += 1
            continue
        # Non-whitespace run
        j = i + 1
        while j < n and text[j] not in ("\n", "\t", " "):
            j += 1
        run = text[i:j]
        i = j
        if not wrap:
            segments.append(run)
        elif word_break == "break-all":
            segments.extend(split_clusters(run))
        elif "-" in run or "\u00ad" in run:
            start = 0
            for k, rch in enumerate(run):
                if rch in ("-", "\u00ad"):
                    segments.append(run[start : k + 1])
                    start = k + 1
            if start < len(run):
                segments.append(run[start:])
        else:
            segments.append(run)
    return segments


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


def _flush_line(
    items: list[_LineItem],
    y: float,
    line_x_start: float,
    content_width: float,
    default_line_height: float,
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

    line_h = default_line_height
    total_w = 0.0
    for it in items:
        h = measurer.line_height(it.style)
        line_h = max(line_h, h)
        total_w += it.width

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

    # Merge adjacent non-tab items sharing (box, style, ancestors)
    fragments: list[InlineFragment] = []
    cx = offset_x
    for it in items:
        if (
            fragments
            and not it.is_tab
            and fragments[-1].text != "\t"
            and fragments[-1].text != " "
            and fragments[-1].box is it.box
            and fragments[-1].style is it.style
            and fragments[-1].ancestors == it.ancestors
            and not it.is_space
        ):
            prev = fragments[-1]
            # Fast merge only when width didn't get justified-expanded
            fragments[-1] = InlineFragment(
                prev.text + it.text,
                Rect(prev.rect.x, y, prev.rect.width + it.width, line_h),
                prev.style,
                prev.box,
                prev.ancestors,
            )
        else:
            fragments.append(
                InlineFragment(
                    it.text,
                    Rect(cx, y, it.width, line_h),
                    it.style,
                    it.box,
                    it.ancestors,
                )
            )
        cx += it.width

    line_rect = Rect(offset_x, y, total_w, line_h)
    return LineBox(line_rect, fragments), line_h


def layout_inline(
    block: BlockBox,
    content_width: float,
    measurer: TextMeasurer,
    resolved_align: str,
) -> float:
    """Lay out ``block``'s inline children into ``block.lines``.

    Returns the total inline content height in CSS pixels.
    """
    inline_items = _collect_inline_items(block.children)
    if not inline_items:
        block.lines = []
        return 0.0

    default_lh = measurer.line_height(block.style)
    raw_indent = block.style["text-indent"]
    text_indent = measurer.snap_inline(_resolve_length_pct(raw_indent, content_width))

    lines: list[LineBox] = []
    current_items: list[_LineItem] = []
    y = 0.0
    line_start_x = text_indent
    cursor_x = line_start_x
    prev_was_space = True
    has_non_space = False

    for box, ancestors in inline_items:
        if isinstance(box, LineBreakBox):
            line_box, lh = _flush_line(
                current_items,
                y,
                line_start_x,
                content_width,
                default_lh,
                resolved_align,
                forced_break=True,
                is_last_line=False,
                measurer=measurer,
            )
            lines.append(line_box)
            y += lh
            current_items = []
            line_start_x = 0.0
            cursor_x = 0.0
            prev_was_space = True
            has_non_space = False
            continue

        style = box.style
        ws = style["white-space"]
        transform = style["text-transform"]
        word_break = style["word-break"]
        overflow_wrap = style["overflow-wrap"]
        space_w = measurer.space_width(style)

        collapsed, prev_was_space = collapse_inline_text(box.text, ws, prev_was_space)
        transformed = apply_text_transform(collapsed, transform)
        if not transformed:
            continue

        segments = _segment_text(transformed, ws, word_break)
        wrap = is_wrapping_ws(ws)

        for seg in segments:
            if seg == "\n":
                line_box, lh = _flush_line(
                    current_items,
                    y,
                    line_start_x,
                    content_width,
                    default_lh,
                    resolved_align,
                    forced_break=True,
                    is_last_line=False,
                    measurer=measurer,
                )
                lines.append(line_box)
                y += lh
                current_items = []
                line_start_x = 0.0
                cursor_x = 0.0
                has_non_space = False
                continue

            if seg == "\t":
                w = tab_advance(cursor_x, style["tab-size"], space_w)
                current_items.append(
                    _LineItem(
                        "\t", w, style, box, ancestors, is_space=False, is_tab=True
                    )
                )
                cursor_x += w
                has_non_space = True
                continue

            if seg == " ":
                if (
                    ws == "break-spaces"
                    and current_items
                    and cursor_x + space_w > content_width + 1e-6
                ):
                    line_box, lh = _flush_line(
                        current_items,
                        y,
                        line_start_x,
                        content_width,
                        default_lh,
                        resolved_align,
                        forced_break=False,
                        is_last_line=False,
                        measurer=measurer,
                    )
                    lines.append(line_box)
                    y += lh
                    current_items = []
                    line_start_x = 0.0
                    cursor_x = 0.0
                    has_non_space = False
                current_items.append(
                    _LineItem(" ", space_w, style, box, ancestors, is_space=True)
                )
                cursor_x += space_w
                continue

            # Word / non-space segment
            w = measurer.measure_width(seg, style)
            if wrap and has_non_space and cursor_x + w > content_width + 1e-6:
                line_box, lh = _flush_line(
                    current_items,
                    y,
                    line_start_x,
                    content_width,
                    default_lh,
                    resolved_align,
                    forced_break=False,
                    is_last_line=False,
                    measurer=measurer,
                )
                lines.append(line_box)
                y += lh
                current_items = []
                line_start_x = 0.0
                cursor_x = 0.0
                has_non_space = False

            if (
                wrap
                and overflow_wrap in ("anywhere", "break-word")
                and cursor_x + w > content_width + 1e-6
            ):
                for cluster in split_clusters(seg):
                    cw = measurer.measure_width(cluster, style)
                    if has_non_space and cursor_x + cw > content_width + 1e-6:
                        line_box, lh = _flush_line(
                            current_items,
                            y,
                            line_start_x,
                            content_width,
                            default_lh,
                            resolved_align,
                            forced_break=False,
                            is_last_line=False,
                            measurer=measurer,
                        )
                        lines.append(line_box)
                        y += lh
                        current_items = []
                        line_start_x = 0.0
                        cursor_x = 0.0
                        has_non_space = False
                    current_items.append(
                        _LineItem(cluster, cw, style, box, ancestors, is_space=False)
                    )
                    cursor_x += cw
                    has_non_space = True
            else:
                current_items.append(
                    _LineItem(seg, w, style, box, ancestors, is_space=False)
                )
                cursor_x += w
                has_non_space = True

    if current_items:
        line_box, lh = _flush_line(
            current_items,
            y,
            line_start_x,
            content_width,
            default_lh,
            resolved_align,
            forced_break=False,
            is_last_line=True,
            measurer=measurer,
        )
        lines.append(line_box)
        y += lh

    block.lines = lines
    return y
