"""Inline formatting context: line boxes, wrapping, and text alignment.

Places text runs and inline boxes on line boxes, breaking only at break
opportunities across the entire inline formatting context (spaces, hyphens,
soft hyphens, zero-width spaces, UAX 14 CJK opportunities, ``word-break``,
and ``overflow-wrap`` / ``force_wrap``). Text widths come from the
``TextMeasurer`` protocol, so the text and raster backends share this code.
"""

from __future__ import annotations

import math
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
from .replaced import compute_replaced_size, layout_marker_box
from .text import (
    COLLAPSIBLE,
    apply_text_transform,
    collapse_inline_text,
    is_cjk_break_between,
    is_wrapping,
    preserves_spaces,
    spacing_width,
    split_clusters,
    tab_advance,
    text_spacing,
)

__all__ = ["layout_inline"]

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


_MAX_SHIFT = float(2**25)


def _baseline_shift(
    value: Any,
    parent_style: Mapping[str, Any],
    ascent: float,
    descent: float,
    style: Mapping[str, Any],
    measurer: TextMeasurer,
) -> float:
    """How far down ``vertical-align: value`` moves a box's baseline from its
    parent's (CSS 2.2 §10.8, with Chrome's ``sub`` and ``super``).

    ``ascent`` and ``descent`` are the box's own, around its baseline.
    """
    if value == "baseline":
        return 0.0
    if isinstance(value, str):
        fm = measurer.font_metrics(parent_style)
        # A bitmap or cell font can be smaller than the font size.
        size = min(float(parent_style["font-size"]), fm.ascent + fm.descent)
        if value == "sub":
            return size / 5.0 + 1.0
        if value == "super":
            return -(size / 3.0 + 1.0)
        if value == "middle":
            x_height = size / 2.0 if fm.x_height is None else fm.x_height
            return (ascent - descent - x_height) / 2.0
        if value == "text-top":
            return ascent - fm.ascent
        return fm.descent - descent  # text-bottom
    shift = -_resolve_length_pct(value, measurer.line_height(style))
    # Chrome's layout units end at 2**25 px; past them a nest of shifts adds
    # up to infinity.
    if math.isnan(shift):
        return 0.0
    return max(-_MAX_SHIFT, min(shift, _MAX_SHIFT))


def _align_line(
    items: list[_LineItem],
    block_style: Mapping[str, Any],
    measurer: TextMeasurer,
    extents_cache: dict[int, tuple[float, float]],
    inline_block_baselines: Mapping[int, float] | None,
    min_above: float = 0.0,
) -> tuple[float, float, dict[int, float], list[float]]:
    """Place the boxes of one line by ``vertical-align``.

    Returns the line's ascent and descent around its baseline, how far below
    that baseline each inline box's own lies (by ``id``), and the same for
    every item. Iterative and linear in the items and boxes of the line.

    A ``top`` or ``bottom`` box heads a group of its own: it and its
    descendants are placed around its baseline and the group is aligned to
    the line afterwards.
    """

    def extents(style: Mapping[str, Any]) -> tuple[float, float]:
        ext = extents_cache.get(id(style))
        if ext is None:
            ext = extents_cache[id(style)] = _inline_box_extents(style, measurer)
        return ext

    above, below = extents(block_style)
    above = max(above, min_above)
    # [highest top, lowest bottom, "top" or "bottom", shift] around the
    # group's baseline; group 0 is the strut's. Chrome moves a group by the
    # shift its box had in its parent's group, after the line is sized.
    groups: list[list[Any]] = [[-above, below, None, 0.0]]
    root = (0, 0.0, block_style)
    # id(inline box) -> (group, offset from the group's baseline, style)
    placed: dict[int, tuple[int, float, Mapping[str, Any]]] = {}

    def include(group: int, offset: float, ascent: float, descent: float) -> None:
        bounds = groups[group]
        bounds[0] = min(bounds[0], offset - ascent)
        bounds[1] = max(bounds[1], offset + descent)

    def place(
        parent: tuple[int, float, Mapping[str, Any]],
        style: Mapping[str, Any],
        ascent: float,
        descent: float,
    ) -> tuple[int, float, Mapping[str, Any]]:
        value = style["vertical-align"]
        group, offset, parent_style = parent
        if value == "top" or value == "bottom":
            groups.append([-ascent, descent, value, offset])
            return len(groups) - 1, 0.0, style
        offset += measurer.snap_block(
            _baseline_shift(value, parent_style, ascent, descent, style, measurer)
        )
        include(group, offset, ascent, descent)
        return group, offset, style

    item_places: list[tuple[int, float]] = []
    for it in items:
        ancestors = it.ancestors
        parent = root
        if ancestors:
            found = placed.get(id(ancestors[-1]))
            if found is None:
                start = len(ancestors) - 1
                while start > 0 and id(ancestors[start - 1]) not in placed:
                    start -= 1
                if start:
                    parent = placed[id(ancestors[start - 1])]
                for anc in ancestors[start:]:
                    parent = place(parent, anc.style, *extents(anc.style))
                    placed[id(anc)] = parent
            else:
                parent = found
        if it.kind == "replaced" or it.kind == "inline_block":
            box = it.box
            assert isinstance(box, (BlockBox, ReplacedBox))
            height = box.margin.top + box.border_box.height + box.margin.bottom
            ascent = height
            if it.kind == "inline_block" and inline_block_baselines is not None:
                ascent = inline_block_baselines.get(id(box), height)
            group, offset, _ = place(parent, box.style, ascent, height - ascent)
        else:
            group, offset = parent[0], parent[1]
            include(group, offset, *extents(it.style))
            if it.text and it.style["line-height"] == "normal":
                text_extents = getattr(measurer, "text_extents", None)
                if text_extents is not None:
                    include(group, offset, *text_extents(it.text, it.style))
        item_places.append((group, offset))

    root_height = groups[0][1] - groups[0][0]
    tallest = {"top": 0.0, "bottom": 0.0}
    for low, high, edge, _shift in groups[1:]:
        tallest[edge] = max(tallest[edge], high - low)
    height = max(root_height, tallest["top"], tallest["bottom"])
    # Chrome: the tallest group decides where the rest goes; ``top`` wins a
    # tie.
    if tallest["bottom"] > tallest["top"] and tallest["bottom"] > root_height:
        baseline = height - groups[0][1]
    else:
        baseline = -groups[0][0]
    bases = [
        baseline if edge is None else (-low if edge == "top" else height - high) + shift
        for low, high, edge, shift in groups
    ]
    box_offsets = {
        key: bases[group] + offset - baseline
        for key, (group, offset, _) in placed.items()
    }
    item_offsets = [bases[group] + offset - baseline for group, offset in item_places]
    return baseline, height - baseline, box_offsets, item_offsets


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
    min_above: float = 0.0,
) -> tuple[LineBox, float]:
    """Finalize one ``LineBox`` at vertical offset ``y`` with alignment applied."""
    # Trim trailing collapsible spaces (even if followed by inline_end chrome).
    while items:
        idx = len(items) - 1
        while idx >= 0 and items[idx].kind == "inline_end":
            idx -= 1
        if (
            idx >= 0
            and items[idx].is_space
            and items[idx].style["white-space-collapse"] in COLLAPSIBLE
        ):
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
    max_above = max(max_above, min_above)
    total_w = 0.0
    seen_styles: set[int] = {bsid}
    # Whether ``vertical-align`` moves anything, which is the uncommon case.
    shifted = False
    # The inline boxes on the line, outermost first, and each one's parent.
    # Every walk up an item's ancestors stops at a known box, so a deep nest
    # costs its depth once per line and not once per item.
    inline_order: list[InlineBox] = []
    parents: dict[int, int] = {}
    for it in items:
        if it.kind == "replaced":
            assert isinstance(it.box, ReplacedBox)
            if it.style["vertical-align"] != "baseline":
                shifted = True
            above = it.box.margin.top + it.box.border_box.height + it.box.margin.bottom
            max_above = max(max_above, above)
        elif it.kind == "inline_block":
            assert isinstance(it.box, BlockBox)
            if it.style["vertical-align"] != "baseline":
                shifted = True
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
            if it.text and it.style["line-height"] == "normal":
                text_extents = getattr(measurer, "text_extents", None)
                if text_extents is not None:
                    above, below = text_extents(it.text, it.style)
                    max_above = max(max_above, above)
                    max_below = max(max_below, below)
        ancestors = it.ancestors
        if ancestors and id(ancestors[-1]) not in parents:
            start = len(ancestors) - 1
            while start > 0 and id(ancestors[start - 1]) not in parents:
                start -= 1
            parent = id(ancestors[start - 1]) if start else 0
            for anc in ancestors[start:]:
                parents[id(anc)] = parent
                parent = id(anc)
                inline_order.append(anc)
                if anc.style["vertical-align"] != "baseline":
                    shifted = True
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

    box_offsets: dict[int, float] | None = None
    item_offsets: list[float] | None = None
    if shifted:
        max_above, max_below, box_offsets, item_offsets = _align_line(
            items,
            block_style,
            measurer,
            extents_cache,
            inline_block_baselines,
            min_above=min_above,
        )

    line_h = max(0.0, max_above + max_below)
    baseline = y + max_above

    extra = max(0.0, content_width - (line_x_start + total_w))

    # Alignment offset
    offset_x = x_shift + line_x_start
    if (
        line_x_start + total_w > content_width + 1e-6
        and block_style["direction"] == "rtl"
    ):
        # A line that does not fit sticks out of its left edge.
        offset_x = x_shift + content_width - total_w
    elif align == "right":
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
    # An inline box's extent: that of the items directly in it here, then of
    # the boxes inside it below. ``first_item`` says whose left edge it is.
    first_item: dict[int, int] = {}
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
    pending_baseline = baseline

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
                baseline=pending_baseline,
            )
        )
        pending_parts.clear()

    item_baseline = baseline
    for number, it in enumerate(items):
        if item_offsets is not None:
            item_baseline = baseline + item_offsets[number]
        it_end = cx + it.width
        if it.ancestors:
            aid = id(it.ancestors[-1])
            if aid not in first_item:
                first_item[aid] = number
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
                item_baseline - it.box.margin.bottom - rb.height,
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
                    baseline=item_baseline,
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
                item_baseline - above + ib.margin.top,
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
                    baseline=item_baseline,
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
                    baseline=item_baseline,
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
            pending_baseline = item_baseline
        cx = it_end

    if pending_box is not None:
        _emit_pending()

    for anc in reversed(inline_order):
        aid = id(anc)
        parent = parents[aid]
        if not parent:
            continue
        if parent not in first_item or first_item[aid] < first_item[parent]:
            first_item[parent] = first_item[aid]
            inline_min_x[parent] = inline_min_x[aid]
        if parent not in inline_max_x or inline_max_x[aid] > inline_max_x[parent]:
            inline_max_x[parent] = inline_max_x[aid]

    inline_boxes: list[InlineBoxFragment] = []
    for anc in inline_order:
        aid = id(anc)
        has_s = aid in inline_has_start
        has_e = aid in inline_has_end
        left_x = inline_min_x[aid] + (anc.margin.left if has_s else 0.0)
        right_x = inline_max_x[aid] - (anc.margin.right if has_e else 0.0)
        afm = measurer.font_metrics(anc.style)
        own = baseline
        if box_offsets is not None:
            own += box_offsets.get(aid, 0.0)
        top_y = own - afm.ascent - anc.padding.top - anc.border.top
        bot_y = own + afm.descent + anc.padding.bottom + anc.border.bottom
        inline_boxes.append(
            InlineBoxFragment(
                anc,
                Rect(
                    left_x, top_y, max(0.0, right_x - left_x), max(0.0, bot_y - top_y)
                ),
                baseline=own,
                is_first=has_s,
                is_last=has_e,
            )
        )

    line_rect = Rect(offset_x, y, total_w, line_h)
    line = LineBox(line_rect, fragments, baseline=baseline, inline_boxes=inline_boxes)
    line.shifted = shifted
    line.room = (x_shift - offset_x, x_shift + content_width - offset_x)
    return line, line_h


# ``text-wrap: balance`` leaves longer blocks alone, as Chrome does, and
# blocks with more places to break than this many lines can use.
_BALANCE_LINES = 6
_BALANCE_UNITS = 1000


class _Breaks:
    """What one pass over a balanced block found, and where the next breaks.

    A segment is the content between two forced breaks and a unit a run that
    a line cannot be broken in. ``units`` holds, per segment, each unit's
    ``(space before it, width, width of a hyphen if a line ends there)``;
    ``starts`` the numbers of the units that begin a line in the next pass.
    """

    __slots__ = ("counts", "floated", "gap", "starts", "units")

    def __init__(self, starts: list[set[int]] | None = None) -> None:
        self.starts = starts
        self.counts = [0]  # lines of each segment
        self.units: list[list[tuple[float, float, float]]] = [[]]
        self.gap = 0.0  # the spaces since the last unit
        self.floated = False


def _balanced_starts(
    units: list[tuple[float, float, float]],
    lines: int,
    width: float,
    indent: float,
    tick: Callable[[], object] | None,
) -> set[int]:
    """The units that begin a line when ``units`` fill ``lines`` lines with
    the least sum of squared space left over, as Chrome balances them. Empty
    when they cannot.

    A tie goes to the longest last line. The work is ``lines`` times the
    units times the units that fit on one line.
    """
    count = len(units)
    if lines < 2 or not lines <= count <= _BALANCE_UNITS:
        return set()
    # ``best[end]``: the score and the start of the last line of the best
    # way to set the units before ``end`` on the lines so far.
    best: dict[int, float] = {0: 0.0}
    chosen: list[dict[int, int]] = []
    for line in range(lines):
        row: dict[int, float] = {}
        starts: dict[int, int] = {}
        ends = (count,) if line == lines - 1 else range(1, count + 1)
        for end in ends:
            if tick is not None:
                tick()
            length = units[end - 1][2]
            for start in range(end - 1, -1, -1):
                gap, size, _hyphen = units[start]
                length += size
                room = width - length - (indent if start == 0 else 0.0)
                if room < -1e-6:
                    break
                score = best.get(start)
                if score is not None:
                    score += room * room
                    if (
                        end not in row
                        or score < row[end] - 1e-6
                        or (end == count and score <= row[end] + 1e-6)
                    ):
                        row[end] = score
                        starts[end] = start
                length += gap
        best = row
        chosen.append(starts)
    result: set[int] = set()
    end = count
    for starts in reversed(chosen):
        if end not in starts:
            return set()
        end = starts[end]
        result.add(end)
    return result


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
    containing_height: float | None = None,
) -> float:
    """Lay out ``block``'s inline children into ``block.lines``.

    See :func:`_break_lines`. With ``text-wrap-style: balance`` a block of 2
    to 6 lines without floats beside them is broken a second time, each part
    between forced breaks into as many lines as before, filled as evenly as
    they can be. Alignment uses the whole width either way.
    """

    if block.style["text-wrap-style"] != "balance":
        return _break_lines(
            block,
            content_width,
            measurer,
            resolved_align,
            force_wrap=force_wrap,
            inline_block_baselines=inline_block_baselines,
            floats=floats,
            static_pos=static_pos,
            tick=tick,
            containing_height=containing_height,
        )
    args = (block, content_width, measurer, resolved_align)
    options: dict[str, Any] = {
        "force_wrap": force_wrap,
        "inline_block_baselines": inline_block_baselines,
        "floats": floats,
        "static_pos": static_pos,
        "tick": tick,
        "containing_height": containing_height,
    }
    first = _Breaks()
    height = _break_lines(*args, **options, breaks=first)
    if first.floated or not 2 <= len(block.lines) <= _BALANCE_LINES:
        return height
    indent = measurer.snap_inline(
        _resolve_length_pct(block.style["text-indent"], content_width)
    )
    starts = [
        _balanced_starts(
            units, lines, content_width, indent if number == 0 else 0.0, tick
        )
        for number, (units, lines) in enumerate(
            zip(first.units, first.counts, strict=True)
        )
    ]
    if not any(starts):
        return height
    return _break_lines(*args, **options, breaks=_Breaks(starts))


def _break_lines(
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
    breaks: _Breaks | None = None,
    containing_height: float | None = None,
) -> float:
    """Break ``block``'s inline children into ``block.lines``.

    With ``floats``, floats met among the inline items are placed through the
    block formatting context's float context, and every line is shortened to
    the space the floats leave at its height (CSS 2.2 §9.5, §9.5.1).

    Returns the total inline content height in CSS pixels. When
    ``force_wrap`` is ``True``, any run (including one that does not
    wrap) that still overflows its line box is broken between grapheme
    clusters so text never extends past ``content_width``.
    """
    inline_items = _collect_inline_items(block.children)
    if not inline_items:
        block.lines = []
        return 0.0

    outside_marker_above = 0.0
    if block.marker is not None and block.marker.is_outside and block.marker.items:
        _, outside_marker_above, _ = layout_marker_box(
            block.marker, content_width, containing_height, measurer
        )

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

    segment = 0
    # The spacing of the styles of the text, by ``id``.
    spacings: dict[int, tuple[float, float]] = {}

    def _band() -> None:
        nonlocal avail_w, band_left
        band_left, avail_w = _query_band(bfc_y, strut_h)
        if breaks is not None and (band_left > 0.0 or avail_w < content_width):
            breaks.floated = True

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
        nonlocal avail_w, band_left, segment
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
                min_above=outside_marker_above if not lines else 0.0,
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
        if breaks is not None:
            breaks.counts[segment] += 1
            if forced_break:
                breaks.counts.append(0)
                breaks.units.append([])
                breaks.gap = 0.0
                segment += 1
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
            if is_wrapping(it.style) and it.style["overflow-wrap"] in (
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
        balanced = False
        if breaks is not None:
            units = breaks.units[segment]
            balanced = (
                breaks.starts is not None
                and segment < len(breaks.starts)
                and len(units) in breaks.starts[segment]
            )
            units.append((breaks.gap, run_width, extra_w))
            breaks.gap = 0.0
        if current_items and (
            balanced or cursor_x + run_width + extra_w > avail_w + 1e-6
        ):
            _flush_current(forced_break=False, is_last_line=False)

        if cursor_x + run_width > avail_w + 1e-6 and _can_break_within_run():
            for it in run_items:
                if it.is_tab or it.is_space or it.kind != "text":
                    if current_items and cursor_x + it.width > avail_w + 1e-6:
                        _flush_current(forced_break=False, is_last_line=False)
                    current_items.append(it)
                    cursor_x += it.width
                    continue
                letter, word = text_spacing(it.style, measurer)
                for cluster in split_clusters(it.text):
                    cw = measurer.measure_width(cluster, it.style)
                    if letter or word:
                        cw += spacing_width(cluster, letter, word)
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
            if breaks is not None:
                breaks.floated = True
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
            parent_wrap = is_wrapping(ancestors[-1].style if ancestors else block.style)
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

        if isinstance(box, MarkerBox) and box.items:
            layout_marker_box(box, content_width, containing_height, measurer)
            parent_wrap = is_wrapping(ancestors[-1].style if ancestors else block.style)
            for m_item in box.items:
                if isinstance(m_item, ReplacedBox):
                    if parent_wrap:
                        _commit_run()
                    gap_r = box.gap
                    m_item.margin = Edges(0.0, gap_r, 0.0, 0.0)
                    total_w = m_item.border_box.width + gap_r
                    run_items.append(
                        _LineItem(
                            "",
                            total_w,
                            m_item.style,
                            m_item,
                            ancestors,
                            is_space=False,
                            kind="replaced",
                        )
                    )
                    run_width += total_w
                    if parent_wrap:
                        _commit_run()
                elif isinstance(m_item, str) and m_item:
                    iw = measurer.measure_width(m_item, box.style)
                    run_items.append(
                        _LineItem(
                            m_item,
                            iw,
                            box.style,
                            box,
                            ancestors,
                            is_space=False,
                        )
                    )
                    run_width += iw
            prev_was_space = False
            prev_char = ""
            continue

        if isinstance(box, ReplacedBox):
            parent_wrap = is_wrapping(ancestors[-1].style if ancestors else block.style)
            if parent_wrap:
                _commit_run()
            rstyle = box.style
            if box.is_content_item and box.gradient is not None:
                rep_w, rep_h = compute_replaced_size(
                    box,
                    content_width,
                    containing_height,
                    measurer,
                    default_size=(content_width, containing_height or 0.0),
                )
            else:
                rep_w, rep_h = compute_replaced_size(
                    box, content_width, containing_height, measurer
                )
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
        collapse = style["white-space-collapse"]
        transform = style["text-transform"]
        word_break = style["word-break"]
        spacing = spacings.get(id(style))
        if spacing is None:
            spacing = spacings[id(style)] = text_spacing(style, measurer)
        letter, word = spacing
        spaced = letter != 0.0 or word != 0.0
        space_w = measurer.space_width(style) + letter + word

        collapsed, prev_was_space = collapse_inline_text(
            box.text, collapse, prev_was_space
        )
        transformed = apply_text_transform(collapsed, transform)
        if not transformed:
            continue

        wrap = is_wrapping(style)
        pres_sp = preserves_spaces(collapse)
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
                    if breaks is not None:
                        breaks.gap += w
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
                        (collapse == "break-spaces" or (force_wrap and pres_sp))
                        and current_items
                        and cursor_x + space_w > avail_w + 1e-6
                    ):
                        _flush_current(forced_break=False, is_last_line=False)
                    current_items.append(
                        _LineItem(" ", space_w, style, box, ancestors, is_space=True)
                    )
                    cursor_x += space_w
                    if breaks is not None:
                        breaks.gap += space_w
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
                if spaced:
                    w += spacing_width(seg, letter, word)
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
            if spaced:
                cw += spacing_width(cluster, letter, word)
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
