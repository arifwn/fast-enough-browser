"""Intrinsic size contributions (CSS Sizing 3 §5, CSS 2.2 §10.3.5/§10.3.9).

Provides iterative, memoized min-content and max-content inline-size
calculations for block containers, inline formatting contexts, replaced
elements, and atomic inline-level boxes (``inline-block``). Designed as a
shared layout service for sizing keywords, ``inline-block``, floats, and later
tables, flexbox, and grid.

Floats contribute to their containing block's intrinsic sizes using the standard
browser approximation: ``min-content`` is the maximum of the floats'
min-content contributions (and any in-flow min-content), while ``max-content``
sums adjacent float max-content contributions together with the inline or
block content beside them, resetting the float accumulator on ``clear``.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from fastenough.utils.progress import _stride

from ..boxes import (
    BlockBox,
    Box,
    ControlBox,
    InlineBox,
    LineBreakBox,
    MarkerBox,
    ReplacedBox,
    TextBox,
    container_size_axes,
    effective_replaced_natural,
)
from ..fonts.metrics import TextMeasurer
from ._lengths import (
    has_percentage as _has_percentage,
)
from ._lengths import (
    resolve_non_pct_length as _resolve_non_pct_length,
)
from ._ratio import h_to_w, ratio_border_box, style_ratio
from .text import (
    COLLAPSIBLE,
    apply_text_transform,
    collapse_inline_text,
    is_cjk_break_between,
    is_wrapping,
    spacing_width,
    split_clusters,
    tab_advance,
    text_spacing,
)

__all__ = [
    "IntrinsicSizes",
    "compute_intrinsic_contribution",
    "compute_intrinsic_sizes",
    "resolve_fit_content",
]

_ZERO_WIDTH_CATS = frozenset({"Mn", "Me", "Cf"})
_SIZING_KEYWORDS = frozenset({"min-content", "max-content", "fit-content"})


@dataclass(frozen=True, slots=True)
class IntrinsicSizes:
    """Min-content and max-content inline sizes in CSS pixels."""

    min_content: float
    max_content: float


class IntrinsicCache(dict[int, IntrinsicSizes]):
    """The sizes of one layout, carrying its "still working" call.

    The cache reaches every function that sizes boxes, so it takes ``tick``
    along (ADR 0020).
    """

    __slots__ = ("tick",)

    def __init__(self, tick: Callable[[], object] | None = None) -> None:
        super().__init__()
        self.tick = tick


def resolve_fit_content(intrinsic: IntrinsicSizes, available: float) -> float:
    """Resolve ``fit-content`` / shrink-to-fit width against ``available``."""
    return max(0.0, min(intrinsic.max_content, max(intrinsic.min_content, available)))


def _is_block_level(box: Box) -> bool:
    if box.out_of_flow:
        return False
    return (
        isinstance(box, BlockBox) and not getattr(box, "is_inline_block", False)
    ) or (isinstance(box, ReplacedBox) and box.is_block)


def _is_atomic_inline(box: Box) -> bool:
    return isinstance(box, ReplacedBox) or (
        isinstance(box, BlockBox) and getattr(box, "is_inline_block", False)
    )


def _inline_chrome(
    style: Mapping[str, Any], measurer: TextMeasurer
) -> tuple[float, float, float, float, float, float]:
    """Return non-percentage ``(pad_l, pad_r, bor_l, bor_r, mar_l, mar_r)``."""
    raw_pl = style["padding-left"]
    raw_pr = style["padding-right"]
    pad_l = (
        0.0
        if raw_pl == 0.0 or _has_percentage(raw_pl)
        else max(0.0, measurer.snap_inline(_resolve_non_pct_length(raw_pl) or 0.0))
    )
    pad_r = (
        0.0
        if raw_pr == 0.0 or _has_percentage(raw_pr)
        else max(0.0, measurer.snap_inline(_resolve_non_pct_length(raw_pr) or 0.0))
    )
    raw_bl = style["border-left-width"]
    raw_br = style["border-right-width"]
    bor_l = 0.0 if raw_bl == 0.0 else max(0.0, measurer.snap_inline(float(raw_bl)))
    bor_r = 0.0 if raw_br == 0.0 else max(0.0, measurer.snap_inline(float(raw_br)))

    raw_ml = style["margin-left"]
    raw_mr = style["margin-right"]
    mar_l = (
        0.0
        if raw_ml == 0.0 or raw_ml == "auto" or _has_percentage(raw_ml)
        else measurer.snap_inline(_resolve_non_pct_length(raw_ml) or 0.0)
    )
    mar_r = (
        0.0
        if raw_mr == 0.0 or raw_mr == "auto" or _has_percentage(raw_mr)
        else measurer.snap_inline(_resolve_non_pct_length(raw_mr) or 0.0)
    )
    return pad_l, pad_r, bor_l, bor_r, mar_l, mar_r


def _replaced_intrinsic_sizes(
    box: ReplacedBox, measurer: TextMeasurer
) -> IntrinsicSizes:
    style = box.style
    natural = effective_replaced_natural(box)
    ratio = natural.ratio
    iw = natural.width
    if iw is None:
        if box.gradient is not None:
            iw = 0.0
        elif ratio is None:
            iw = 300.0
        elif natural.height is None:
            # Only a ratio: the image takes whatever width it is given.
            iw = 0.0
        else:
            iw = natural.height * ratio

    raw_w = style["width"]
    raw_h = style["height"]
    w = iw
    if (
        ratio is not None
        and (raw_w == "auto" or raw_w in _SIZING_KEYWORDS or _has_percentage(raw_w))
        and (
            raw_h != "auto"
            and raw_h not in _SIZING_KEYWORDS
            and not _has_percentage(raw_h)
        )
    ):
        h_val = _resolve_non_pct_length(raw_h)
        if h_val is not None:
            if style["box-sizing"] == "border-box":
                pt = _resolve_non_pct_length(style["padding-top"]) or 0.0
                pb = _resolve_non_pct_length(style["padding-bottom"]) or 0.0
                bt = float(style["border-top-width"])
                bb = float(style["border-bottom-width"])
                h_val -= (
                    max(0.0, measurer.snap_block(pt))
                    + max(0.0, measurer.snap_block(pb))
                    + max(0.0, measurer.snap_block(bt))
                    + max(0.0, measurer.snap_block(bb))
                )
            w = max(0.0, h_val) * ratio
    snapped = max(0.0, measurer.snap_inline(w))
    return IntrinsicSizes(snapped, snapped)


def _collect_ifc_items(
    children: list[Box],
) -> list[tuple[str, Box]]:
    """Iteratively flatten inline-level items without descending into atomic inline boxes."""
    items: list[tuple[str, Box]] = []
    stack: list[tuple[str, Box]] = [("enter", child) for child in reversed(children)]
    while stack:
        ev, box = stack.pop()
        if ev == "exit":
            items.append(("exit_inline", box))
            continue
        if box.is_abs_pos:
            continue
        if box.is_float:
            items.append(("float", box))
            continue
        if isinstance(box, InlineBox):
            items.append(("enter_inline", box))
            stack.append(("exit", box))
            for child in reversed(box.children):
                stack.append(("enter", child))
        elif isinstance(box, (TextBox, MarkerBox, LineBreakBox)) or _is_atomic_inline(
            box
        ):
            items.append(("leaf", box))
    return items


def _collect_ifc_atomics(children: list[Box]) -> list[Box]:
    """Iteratively collect atomic inline descendants of an IFC."""
    atomics: list[Box] = []
    stack: list[Box] = list(reversed(children))
    while stack:
        box = stack.pop()
        if box.is_abs_pos:
            continue
        if box.is_float or _is_atomic_inline(box):
            atomics.append(box)
        elif isinstance(box, InlineBox):
            stack.extend(reversed(box.children))
    return atomics


def _measure_ifc_intrinsic(
    block: BlockBox,
    measurer: TextMeasurer,
    cache: dict[int, IntrinsicSizes],
) -> IntrinsicSizes:
    """Measure min-content and max-content widths for an inline formatting context."""
    items = _collect_ifc_items(block.children)
    if not items:
        return IntrinsicSizes(0.0, 0.0)

    raw_indent = block.style["text-indent"]
    indent = (
        0.0
        if _has_percentage(raw_indent)
        else measurer.snap_inline(_resolve_non_pct_length(raw_indent) or 0.0)
    )

    max_line_w = 0.0
    min_run_w = 0.0
    float_max_sum = 0.0
    line_w = indent
    run_w = max(0.0, indent)
    pending_space_w = 0.0
    prev_was_space = True
    prev_char = ""
    prev_wrap = False
    prev_word_break = "normal"

    tick = getattr(cache, "tick", None)
    every = pieces = _stride(256)

    inline_end_chrome: dict[int, float] = {}
    inline_stack: list[InlineBox] = []
    at_line_start = True

    for ev, box in items:
        if ev == "enter_inline":
            assert isinstance(box, InlineBox)
            inline_stack.append(box)
            pad_l, pad_r, bor_l, bor_r, mar_l, mar_r = _inline_chrome(
                box.style, measurer
            )
            start_chrome = mar_l + bor_l + pad_l
            inline_end_chrome[id(box)] = pad_r + bor_r + mar_r
            if start_chrome != 0.0:
                line_w += pending_space_w + start_chrome
                pending_space_w = 0.0
                run_w += start_chrome
                at_line_start = False
            continue

        if ev == "exit_inline":
            if inline_stack:
                inline_stack.pop()
            end_chrome = inline_end_chrome.get(id(box), 0.0)
            if end_chrome != 0.0:
                line_w += end_chrome
                run_w += end_chrome
                at_line_start = False
            continue

        if ev == "float":
            contrib = compute_intrinsic_contribution(box, measurer, cache)
            min_run_w = max(min_run_w, contrib.min_content)
            if box.style["clear"] != "none":
                max_line_w = max(max_line_w, line_w + float_max_sum)
                float_max_sum = contrib.max_content
                max_line_w = max(max_line_w, float_max_sum)
            else:
                float_max_sum += contrib.max_content
            continue

        if isinstance(box, LineBreakBox):
            min_run_w = max(min_run_w, run_w)
            run_w = 0.0
            max_line_w = max(max_line_w, line_w + float_max_sum)
            if box.style["clear"] != "none":
                float_max_sum = 0.0
            line_w = 0.0
            pending_space_w = 0.0
            prev_was_space = True
            prev_char = ""
            at_line_start = True
            continue

        if _is_atomic_inline(box):
            parent_wrap = is_wrapping(
                inline_stack[-1].style if inline_stack else block.style
            )
            contrib = compute_intrinsic_contribution(box, measurer, cache)
            line_w += pending_space_w + contrib.max_content
            pending_space_w = 0.0
            if parent_wrap:
                if not at_line_start:
                    min_run_w = max(min_run_w, run_w)
                    run_w = 0.0
                run_w += contrib.min_content
                min_run_w = max(min_run_w, run_w)
                run_w = 0.0
            else:
                run_w += contrib.min_content
                min_run_w = max(min_run_w, run_w)
            at_line_start = False
            prev_was_space = False
            prev_char = ""
            continue

        if isinstance(box, MarkerBox) and box.items:
            from .replaced import layout_marker_box

            line_w += pending_space_w
            pending_space_w = 0.0
            items_w, _, _ = layout_marker_box(box, 0.0, None, measurer)
            contrib_w = max(0.0, measurer.snap_inline(items_w + box.gap))
            line_w += contrib_w
            max_line_w = max(max_line_w, line_w + float_max_sum)
            run_w += contrib_w
            min_run_w = max(min_run_w, run_w)
            at_line_start = False
            prev_was_space = False
            prev_char = ""
            continue

        assert isinstance(box, (TextBox, MarkerBox))
        style = box.style
        collapse = style["white-space-collapse"]
        transform = style["text-transform"]
        word_break = style["word-break"]
        overflow_wrap = style["overflow-wrap"]
        letter, word = text_spacing(style, measurer)
        spaced = letter != 0.0 or word != 0.0
        space_w = measurer.space_width(style) + letter + word

        collapsed, prev_was_space = collapse_inline_text(
            box.text, collapse, prev_was_space
        )
        transformed = apply_text_transform(collapsed, transform)
        if not transformed:
            continue

        wrap = is_wrapping(style)
        break_anywhere = wrap and (
            word_break == "break-all" or overflow_wrap == "anywhere"
        )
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
                min_run_w = max(min_run_w, run_w)
                run_w = 0.0
                max_line_w = max(max_line_w, line_w + float_max_sum)
                line_w = 0.0
                pending_space_w = 0.0
                prev_char = ""
                at_line_start = True
                i += 1
                continue

            if ch == "\t":
                line_w += pending_space_w
                pending_space_w = 0.0
                tw = tab_advance(line_w, style["tab-size"], space_w)
                line_w += tw
                if wrap:
                    min_run_w = max(min_run_w, run_w)
                    run_w = 0.0
                else:
                    run_w += tw
                at_line_start = False
                prev_char = ""
                i += 1
                continue

            if ch == " ":
                if wrap:
                    min_run_w = max(min_run_w, run_w)
                    run_w = 0.0
                    if collapse in COLLAPSIBLE:
                        pending_space_w += space_w
                    else:
                        line_w += pending_space_w + space_w
                        pending_space_w = 0.0
                else:
                    line_w += pending_space_w + space_w
                    pending_space_w = 0.0
                    run_w += space_w
                at_line_start = False
                prev_char = ""
                i += 1
                continue

            if ch == "\u00ad":
                if wrap:
                    shy_w = measurer.measure_width("-", style)
                    min_run_w = max(min_run_w, run_w + shy_w)
                    run_w = 0.0
                    prev_char = ""
                i += 1
                continue

            if ch == "\u200b":
                if wrap:
                    min_run_w = max(min_run_w, run_w)
                    run_w = 0.0
                    prev_char = ""
                i += 1
                continue

            if (
                prev_char
                and wrap
                and prev_wrap
                and word_break != "keep-all"
                and prev_word_break != "keep-all"
                and is_cjk_break_between(prev_char, ch)
            ):
                min_run_w = max(min_run_w, run_w)
                run_w = 0.0

            if ch < "\x80" and ch != "-" and not break_anywhere:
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
                if spaced:
                    w += spacing_width(seg, letter, word)
                line_w += pending_space_w + w
                pending_space_w = 0.0
                run_w += w
                at_line_start = False
                prev_char = last_base
                prev_wrap = wrap
                prev_word_break = word_break
                continue

            # Single cluster (non-ASCII, hyphen, break-all, or overflow-wrap: anywhere).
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
            if break_anywhere:
                min_run_w = max(min_run_w, run_w)
                run_w = 0.0
                for sub in split_clusters(cluster):
                    cw = measurer.measure_width(sub, style)
                    if spaced:
                        cw += spacing_width(sub, letter, word)
                    line_w += pending_space_w + cw
                    pending_space_w = 0.0
                    min_run_w = max(min_run_w, cw)
                prev_char = ""
            else:
                cw = measurer.measure_width(cluster, style)
                if spaced:
                    cw += spacing_width(cluster, letter, word)
                line_w += pending_space_w + cw
                pending_space_w = 0.0
                run_w += cw
                if wrap and ch == "-":
                    min_run_w = max(min_run_w, run_w)
                    run_w = 0.0
                    prev_char = ""
                else:
                    prev_char = ch
                    prev_wrap = wrap
                    prev_word_break = word_break
            at_line_start = False

    min_run_w = max(min_run_w, run_w)
    max_line_w = max(max_line_w, line_w + float_max_sum)
    return IntrinsicSizes(max(0.0, min_run_w), max(0.0, max_line_w))


def compute_intrinsic_sizes(
    box: Box,
    measurer: TextMeasurer,
    cache: dict[int, IntrinsicSizes] | None = None,
) -> IntrinsicSizes:
    """Return content-box ``IntrinsicSizes`` for ``box`` (iterative & memoized)."""
    if cache is None:
        cache = {}
    bid = id(box)
    cached = cache.get(bid)
    if cached is not None:
        return cached

    tick = getattr(cache, "tick", None)
    # Post-order iterative traversal: ("enter", box) / ("exit", box).
    stack: list[tuple[str, Box]] = [("enter", box)]
    while stack:
        ev, cur = stack.pop()
        cid = id(cur)
        if tick is not None:
            tick()
        if ev == "enter":
            if cid in cache:
                continue
            if isinstance(cur, ReplacedBox):
                cache[cid] = _replaced_intrinsic_sizes(cur, measurer)
                continue
            if container_size_axes(cur)[0] and not (
                isinstance(cur, BlockBox) and cur.is_grid
            ):
                cache[cid] = IntrinsicSizes(0.0, 0.0)
                continue
            if isinstance(cur, ControlBox):
                from .control import natural_size

                width, _ = natural_size(cur, measurer)
                if width is not None:
                    width = max(0.0, measurer.snap_inline(width))
                    cache[cid] = IntrinsicSizes(width, width)
                    continue
            if not isinstance(cur, BlockBox):
                cache[cid] = IntrinsicSizes(0.0, 0.0)
                continue
            if cur.table_role == "wrapper":
                stack.append(("exit", cur))
                for tc in reversed(cur.children):
                    if isinstance(tc, BlockBox):
                        if tc.table_role == "caption" and id(tc) not in cache:
                            stack.append(("enter", tc))
                        elif tc.table_role == "table":
                            for tchild in reversed(tc.children):
                                if not isinstance(tchild, BlockBox):
                                    continue
                                if tchild.table_role == "row":
                                    for cell in reversed(tchild.children):
                                        if (
                                            isinstance(cell, BlockBox)
                                            and cell.table_role == "cell"
                                            and id(cell) not in cache
                                        ):
                                            stack.append(("enter", cell))
                                elif tchild.table_role in (
                                    "row-group",
                                    "header-group",
                                    "footer-group",
                                ):
                                    for r in reversed(tchild.children):
                                        if (
                                            isinstance(r, BlockBox)
                                            and r.table_role == "row"
                                        ):
                                            for cell in reversed(r.children):
                                                if (
                                                    isinstance(cell, BlockBox)
                                                    and cell.table_role == "cell"
                                                    and id(cell) not in cache
                                                ):
                                                    stack.append(("enter", cell))
                continue
            if cur.is_flex or cur.is_grid:
                stack.append(("exit", cur))
                if not (cur.is_grid and container_size_axes(cur)[0]):
                    items = cur.grid_items if cur.is_grid else cur.flex_items
                    for item in reversed(items):
                        if id(item) not in cache:
                            stack.append(("enter", item))
                continue
            block_children = [c for c in cur.children if _is_block_level(c)]
            stack.append(("exit", cur))
            if block_children:
                for child in reversed(cur.children):
                    if (child.is_float or _is_block_level(child)) and id(
                        child
                    ) not in cache:
                        stack.append(("enter", child))
            else:
                for atomic in reversed(_collect_ifc_atomics(cur.children)):
                    if id(atomic) not in cache:
                        stack.append(("enter", atomic))
            continue

        # ev == "exit"
        if cid in cache:
            continue
        assert isinstance(cur, BlockBox)
        if cur.table_role == "wrapper":
            from .table import compute_table_intrinsic_sizes

            cache[cid] = compute_table_intrinsic_sizes(cur, measurer, cache)
            continue
        if cur.is_grid:
            from .grid import compute_grid_intrinsic_sizes

            cache[cid] = compute_grid_intrinsic_sizes(cur, measurer, cache)
            continue
        if cur.is_flex:
            is_row = cur.style["flex-direction"] in ("row", "row-reverse")
            is_wrap = cur.style["flex-wrap"] in ("wrap", "wrap-reverse")
            raw_gap = cur.style["column-gap"]
            col_gap = 0.0
            if raw_gap != "normal" and not _has_percentage(raw_gap):
                g = _resolve_non_pct_length(raw_gap)
                if g is not None and g > 0.0:
                    col_gap = max(0.0, measurer.snap_inline(g))
            contribs = [
                _flex_item_intrinsic_contribution(item, measurer, cache, is_row=is_row)
                for item in cur.flex_items
            ]
            if is_row:
                max_c = sum(c.max_content for c in contribs) + col_gap * max(
                    0, len(contribs) - 1
                )
                min_c = (
                    max((c.min_content for c in contribs), default=0.0)
                    if is_wrap
                    else sum(c.min_content for c in contribs)
                    + col_gap * max(0, len(contribs) - 1)
                )
            else:
                min_c = max((c.min_content for c in contribs), default=0.0)
                max_c = max((c.max_content for c in contribs), default=0.0)
            cache[cid] = IntrinsicSizes(min_c, max_c)
            continue
        block_children = [c for c in cur.children if _is_block_level(c)]
        if block_children:
            min_c = 0.0
            max_c = 0.0
            float_max_sum = 0.0
            for child in cur.children:
                if child.is_float:
                    contrib = compute_intrinsic_contribution(child, measurer, cache)
                    min_c = max(min_c, contrib.min_content)
                    if child.style["clear"] != "none":
                        float_max_sum = contrib.max_content
                    else:
                        float_max_sum += contrib.max_content
                    max_c = max(max_c, float_max_sum)
                elif _is_block_level(child):
                    contrib = compute_intrinsic_contribution(child, measurer, cache)
                    min_c = max(min_c, contrib.min_content)
                    if child.style["clear"] != "none":
                        float_max_sum = 0.0
                    max_c = max(max_c, contrib.max_content + float_max_sum)
            cache[cid] = IntrinsicSizes(min_c, max_c)
        else:
            cache[cid] = _measure_ifc_intrinsic(cur, measurer, cache)

    return cache[bid]


def _flex_item_intrinsic_contribution(
    item: Box,
    measurer: TextMeasurer,
    cache: dict[int, IntrinsicSizes],
    *,
    is_row: bool,
) -> IntrinsicSizes:
    """Return outer margin-box intrinsic contribution of a flex item."""
    contrib = compute_intrinsic_contribution(item, measurer, cache)
    if not is_row:
        return contrib
    raw_basis = item.style["flex-basis"]
    if raw_basis in ("auto", "content", "fit-content") or _has_percentage(raw_basis):
        return contrib
    pad_l, pad_r, bor_l, bor_r, mar_l, mar_r = _inline_chrome(item.style, measurer)
    chrome_h = pad_l + pad_r + bor_l + bor_r
    extra = chrome_h + mar_l + mar_r
    if raw_basis == "min-content":
        basis_outer = compute_intrinsic_sizes(item, measurer, cache).min_content + extra
    elif raw_basis == "max-content":
        basis_outer = contrib.max_content
    else:
        b = _resolve_non_pct_length(raw_basis)
        if b is None:
            return contrib
        b = measurer.snap_inline(b)
        if item.style["box-sizing"] == "border-box":
            b -= chrome_h
        basis_outer = max(0.0, b) + extra
    c_max = basis_outer
    c_min = (
        basis_outer
        if item.style["flex-shrink"] == 0
        else min(contrib.min_content, basis_outer)
    )
    return IntrinsicSizes(max(0.0, c_min), max(0.0, c_max))


def fieldset_min_width(
    box: Box,
    raw: Any,
    measurer: TextMeasurer,
    cache: dict[int, IntrinsicSizes] | None,
) -> float | None:
    """A ``<fieldset>``'s ``min-inline-size: min-content`` as a flex or grid item.

    Flex and grid layout do not resolve intrinsic keywords in ``min-width``;
    this is the one the user-agent sheet asks for.
    """
    if raw != "min-content" or getattr(box, "fieldset", None) is None:
        return None
    return compute_intrinsic_sizes(box, measurer, cache).min_content


def _ratio_contribution(
    box: BlockBox,
    style: Mapping[str, Any],
    measurer: TextMeasurer,
    chrome_h: float,
) -> tuple[float | None, float, float | None] | None:
    """What ``aspect-ratio`` gives the inline-size contribution of a box with
    an ``auto`` width, as ``(width, min width, max width)``: the width follows
    from a definite height, and ``min-height`` and ``max-height`` carry over
    through the ratio when the height is ``auto`` (the same rule as layout)."""
    if box.table_role is not None:
        return None
    ratio = style_ratio(style)
    if ratio is None:
        return None
    chrome_v = (
        max(
            0.0,
            measurer.snap_block(_resolve_non_pct_length(style["padding-top"]) or 0.0),
        )
        + max(
            0.0,
            measurer.snap_block(
                _resolve_non_pct_length(style["padding-bottom"]) or 0.0
            ),
        )
        + max(0.0, measurer.snap_block(float(style["border-top-width"])))
        + max(0.0, measurer.snap_block(float(style["border-bottom-width"])))
    )
    border_box = ratio_border_box(style)

    def length(raw: Any) -> float | None:
        value = _resolve_non_pct_length(raw)
        if value is None:
            return None
        value = measurer.snap_block(value)
        return max(0.0, value - chrome_v if border_box else value)

    height = length(style["height"])
    max_h = None if style["max-height"] == "none" else length(style["max-height"])
    min_h = length(style["min-height"]) or 0.0
    if height is not None:
        if max_h is not None:
            height = min(height, max_h)
        height = max(height, min_h)
        return (
            measurer.snap_inline(h_to_w(ratio, height, chrome_h, chrome_v, border_box)),
            0.0,
            None,
        )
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


def compute_intrinsic_contribution(
    box: Box,
    measurer: TextMeasurer,
    cache: dict[int, IntrinsicSizes] | None = None,
) -> IntrinsicSizes:
    """Return outer margin-box intrinsic contribution of ``box`` (CSS Sizing 3 §5.2)."""
    if cache is None:
        cache = {}
    inner = compute_intrinsic_sizes(box, measurer, cache)
    style = box.style
    pad_l, pad_r, bor_l, bor_r, mar_l, mar_r = _inline_chrome(style, measurer)
    chrome_h = pad_l + pad_r + bor_l + bor_r
    is_border_box = style["box-sizing"] == "border-box"

    raw_w = style["width"]
    if raw_w == "min-content":
        c_min = c_max = inner.min_content
    elif raw_w == "max-content":
        c_min = c_max = inner.max_content
    elif raw_w in ("auto", "fit-content") or _has_percentage(raw_w):
        c_min, c_max = inner.min_content, inner.max_content
    else:
        w = _resolve_non_pct_length(raw_w)
        if w is not None:
            w = measurer.snap_inline(w)
            if is_border_box:
                w -= chrome_h
            w = max(0.0, w)
            c_min = c_max = w
        else:
            c_min, c_max = inner.min_content, inner.max_content

    if (
        raw_w == "auto"
        and style["aspect-ratio"] != "auto"
        and isinstance(box, BlockBox)
    ):
        ratio_terms = _ratio_contribution(box, style, measurer, chrome_h)
        if ratio_terms is not None:
            ratio_w, low, high = ratio_terms
            if ratio_w is not None:
                c_min = c_max = ratio_w
            else:
                if high is not None:
                    c_min = min(c_min, high)
                    c_max = min(c_max, high)
                c_min = max(c_min, low)
                c_max = max(c_max, low)

    raw_max_w = style["max-width"]
    if raw_max_w == "min-content":
        c_min = min(c_min, inner.min_content)
        c_max = min(c_max, inner.min_content)
    elif raw_max_w == "max-content":
        c_min = min(c_min, inner.max_content)
        c_max = min(c_max, inner.max_content)
    elif raw_max_w not in ("none", "fit-content") and not _has_percentage(raw_max_w):
        xw = _resolve_non_pct_length(raw_max_w)
        if xw is not None:
            xw = measurer.snap_inline(xw)
            if is_border_box:
                xw -= chrome_h
            xw = max(0.0, xw)
            c_min = min(c_min, xw)
            c_max = min(c_max, xw)

    raw_min_w = style["min-width"]
    if raw_min_w == "min-content":
        c_min = max(c_min, inner.min_content)
        c_max = max(c_max, inner.min_content)
    elif raw_min_w == "max-content":
        c_min = max(c_min, inner.max_content)
        c_max = max(c_max, inner.max_content)
    elif raw_min_w not in ("auto", "fit-content") and not _has_percentage(raw_min_w):
        mw = _resolve_non_pct_length(raw_min_w)
        if mw is not None:
            mw = measurer.snap_inline(mw)
            if is_border_box:
                mw -= chrome_h
            mw = max(0.0, mw)
            c_min = max(c_min, mw)
            c_max = max(c_max, mw)

    if isinstance(box, ControlBox) and (
        _has_percentage(raw_w) or _has_percentage(raw_max_w)
    ):
        # A percentage lets a control shrink to nothing (CSS Sizing 3 §5.2.1).
        c_min = 0.0

    outer_extra = chrome_h + mar_l + mar_r
    return IntrinsicSizes(
        max(0.0, c_min + outer_extra),
        max(0.0, c_max + outer_extra),
    )
