"""CSS 2.2 §17 and CSS Tables 3 table grid, sizing, borders, and layout."""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from operator import itemgetter
from typing import Any

from fastenough.css import values

from ..boxes import BlockBox, Box, ReplacedBox
from ..display_list import RGBA, color_to_rgba
from ..fonts.metrics import CellMeasurer, TextMeasurer
from ..geometry import Edges, Rect
from ._lengths import has_percentage, resolve_non_pct_length
from .intrinsic import IntrinsicSizes, compute_intrinsic_sizes

_MAX_FINITE = 1e12
_interval_end = itemgetter(1)

# CSS 2.2 §17.6.2.1 border style priority (higher wins).
_BORDER_STYLE_RANK: dict[str, int] = {
    "hidden": 100,
    "double": 8,
    "solid": 7,
    "dashed": 6,
    "dotted": 5,
    "ridge": 4,
    "outset": 3,
    "groove": 2,
    "inset": 1,
    "none": 0,
}

# Source priority (higher wins): cell > row > row-group > col > col-group > table.
_SRC_CELL = 5
_SRC_ROW = 4
_SRC_ROW_GROUP = 3
_SRC_COL = 2
_SRC_COL_GROUP = 1
_SRC_TABLE = 0

_TRANSPARENT = values.Color(0.0, 0.0, 0.0, alpha=0.0)


def _sanitize(val: float, default: float = 0.0) -> float:
    """Clamp non-finite or extreme floats to a safe finite range."""
    if not math.isfinite(val):
        return default
    if val > _MAX_FINITE:
        return _MAX_FINITE
    if val < -_MAX_FINITE:
        return -_MAX_FINITE
    return val


def _resolve_length(val: Any, basis: float) -> float:
    """Resolve a computed length, ``Percentage``, or ``Calc`` against ``basis``."""
    if isinstance(val, (int, float)):
        return _sanitize(float(val))
    if isinstance(val, values.Percentage):
        return _sanitize(basis * val.value / 100.0)
    if isinstance(val, values.Calc):
        return _sanitize(float(val.resolve(basis)))
    return 0.0


def _resolve_px_or_none(
    val: Any, basis: float | None, measurer: TextMeasurer, *, horizontal: bool
) -> float | None:
    """Resolve a length/percentage to snapped px, or ``None`` if auto/unresolvable."""
    if val in ("auto", "none", "min-content", "max-content", "fit-content", None):
        return None
    if has_percentage(val):
        if basis is None:
            return None
        px = _resolve_length(val, basis)
    else:
        resolved = resolve_non_pct_length(val)
        if resolved is None:
            return None
        px = _sanitize(resolved)
    snapped = measurer.snap_inline(px) if horizontal else measurer.snap_block(px)
    return max(0.0, _sanitize(snapped))


def _resolve_pct_or_none(val: Any) -> float | None:
    """Return percentage value (0..100+) if ``val`` is a pure ``Percentage``."""
    if isinstance(val, values.Percentage):
        return _sanitize(float(val.value))
    return None


def _has_pct_height_descendant(cell_box: BlockBox) -> bool:
    """Iteratively check if any direct/nested child of ``cell_box`` has a % height."""
    stack: list[Box] = list(cell_box.children)
    while stack:
        b = stack.pop()
        if isinstance(b, (BlockBox, ReplacedBox)):
            st = b.style
            if (
                has_percentage(st["height"])
                or has_percentage(st["min-height"])
                or has_percentage(st["max-height"])
            ):
                return True
            if isinstance(b, BlockBox) and b.table_role != "wrapper":
                stack.extend(b.children)
        elif hasattr(b, "children"):
            stack.extend(b.children)
    return False


class CollapsedBorderSegment:
    """One resolved border segment (local to the inner table box's border box)."""

    __slots__ = (
        "c0",
        "c1",
        "color",
        "is_horizontal",
        "r0",
        "r1",
        "style",
        "width",
        "x0",
        "x1",
        "y0",
        "y1",
    )

    def __init__(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        width: float,
        style: str,
        color: RGBA | None,
        *,
        is_horizontal: bool,
        r0: int = 0,
        c0: int = 0,
        r1: int = 0,
        c1: int = 0,
    ) -> None:
        self.x0 = x0
        self.y0 = y0
        self.x1 = x1
        self.y1 = y1
        self.width = width
        self.style = style
        self.color = color
        self.is_horizontal = is_horizontal
        self.r0 = r0
        self.c0 = c0
        self.r1 = r1
        self.c1 = c1


class TableBgLayer:
    """Background layer rect (local to inner table box) for colgroup/col/rowgroup/row."""

    __slots__ = ("box", "idx0", "idx1", "kind", "rect", "style")

    def __init__(
        self,
        box: BlockBox,
        kind: str,
        idx0: int,
        idx1: int,
        rect: Rect,
    ) -> None:
        self.box = box
        self.style = box.style
        self.kind = kind
        self.idx0 = idx0
        self.idx1 = idx1
        self.rect = rect


class _ColSpec:
    """Column or column-group span descriptor."""

    __slots__ = ("col_box", "colgroup_box", "count", "start")

    def __init__(
        self,
        col_box: BlockBox | None,
        colgroup_box: BlockBox | None,
        start: int,
        count: int,
    ) -> None:
        self.col_box = col_box
        self.colgroup_box = colgroup_box
        self.start = start
        self.count = count


class _GridCell:
    """One placed cell in the sparse table grid."""

    __slots__ = (
        "baseline",
        "bor_b",
        "bor_l",
        "bor_r",
        "bor_t",
        "box",
        "col",
        "colspan",
        "content_h",
        "content_w",
        "dy_align",
        "frame",
        "group_box",
        "is_empty",
        "measured_h",
        "pad_b",
        "pad_l",
        "pad_r",
        "pad_t",
        "row",
        "row_box",
        "rowspan",
        "vis_hidden",
    )

    def __init__(
        self,
        box: BlockBox,
        row: int,
        col: int,
        rowspan: int,
        colspan: int,
        row_box: BlockBox,
        group_box: BlockBox | None,
    ) -> None:
        self.box = box
        self.row = row
        self.col = col
        self.rowspan = rowspan
        self.colspan = colspan
        self.row_box = row_box
        self.group_box = group_box
        self.pad_t = 0.0
        self.pad_r = 0.0
        self.pad_b = 0.0
        self.pad_l = 0.0
        self.bor_t = 0.0
        self.bor_r = 0.0
        self.bor_b = 0.0
        self.bor_l = 0.0
        self.content_w = 0.0
        self.content_h = 0.0
        self.measured_h = 0.0
        self.baseline: float | None = None
        self.is_empty = False
        self.vis_hidden = box.style["visibility"] == "hidden"
        self.frame: Any = None
        self.dy_align = 0.0


class _GridRow:
    """One row in the table grid."""

    __slots__ = ("baseline", "box", "cells", "collapsed", "group_box", "h", "y")

    def __init__(
        self,
        box: BlockBox,
        group_box: BlockBox | None,
    ) -> None:
        self.box = box
        self.group_box = group_box
        self.cells: list[_GridCell] = []
        self.collapsed = box.style["visibility"] == "collapse" or (
            group_box is not None and group_box.style["visibility"] == "collapse"
        )
        self.y = 0.0
        self.h = 0.0
        self.baseline: float | None = None


class TableLayoutData:
    """Resolved grid, border, background, and text-mode metadata on ``table_box``."""

    __slots__ = (
        "bg_layers",
        "border_collapse",
        "cell_grid_rects",
        "cells",
        "col_w",
        "col_x",
        "collapsed_borders",
        "collapsed_cols",
        "collapsed_rows",
        "effective_text_collapse",
        "empty_hidden_cells",
        "first_row_baseline",
        "h_spacing",
        "num_cols",
        "num_rows",
        "row_h",
        "row_y",
        "rows",
        "v_spacing",
    )

    def __init__(self) -> None:
        self.num_rows: int = 0
        self.num_cols: int = 0
        self.rows: list[_GridRow] = []
        self.cells: list[_GridCell] = []
        self.col_x: list[float] = []
        self.col_w: list[float] = []
        self.row_y: list[float] = []
        self.row_h: list[float] = []
        self.border_collapse: str = "separate"
        self.effective_text_collapse: bool = False
        self.h_spacing: float = 0.0
        self.v_spacing: float = 0.0
        self.collapsed_borders: list[CollapsedBorderSegment] = []
        self.bg_layers: list[TableBgLayer] = []
        self.empty_hidden_cells: set[int] = set()
        self.collapsed_rows: set[int] = set()
        self.collapsed_cols: set[int] = set()
        self.first_row_baseline: float | None = None
        self.cell_grid_rects: dict[int, tuple[int, int, int, int]] | None = None


# ---------------------------------------------------------------------------
# Border conflict resolution (CSS 2.2 §17.6.2.1)
# ---------------------------------------------------------------------------

# Tuple: (is_hidden, width, style_rank, source_rank, style_name, color_rgba)
_BorderCandidate = tuple[int, float, int, int, str, RGBA | None]
_NO_BORDER: _BorderCandidate = (0, 0.0, 0, -1, "none", None)


def _edge_candidate(style: Any, side: str, source_rank: int) -> _BorderCandidate:
    bstyle = style[f"border-{side}-style"]
    if bstyle == "hidden":
        return (1, _MAX_FINITE, 100, source_rank, "hidden", None)
    if bstyle == "none":
        return _NO_BORDER
    bw = max(0.0, _sanitize(float(style[f"border-{side}-width"])))
    if bw <= 0.0:
        return _NO_BORDER
    srank = _BORDER_STYLE_RANK.get(bstyle, 0)
    rgba = color_to_rgba(style[f"border-{side}-color"])
    return (0, bw, srank, source_rank, bstyle, rgba)


def _pick_border(a: _BorderCandidate, b: _BorderCandidate) -> _BorderCandidate:
    """Return the winning border candidate per CSS 2.2 §17.6.2.1."""
    if a[0]:
        return a
    if b[0]:
        return b
    if a[1] != b[1]:
        return a if a[1] > b[1] else b
    if a[2] != b[2]:
        return a if a[2] > b[2] else b
    if a[3] != b[3]:
        return a if a[3] > b[3] else b
    return a


def _has_any_visible_border(style: Any) -> bool:
    for side in ("top", "right", "bottom", "left"):
        bs = style[f"border-{side}-style"]
        if bs not in ("none", "hidden") and float(style[f"border-{side}-width"]) > 0.0:
            return True
    return False


def _has_visible_bg(style: Any) -> bool:
    if style["background-image"] is not None:
        return True
    c = color_to_rgba(style["background-color"])
    return c is not None


def _is_cell_empty(cell_box: BlockBox) -> bool:
    """Whether ``cell_box`` has no visible content for ``empty-cells: hide``."""
    stack: list[Box] = list(cell_box.children)
    while stack:
        b = stack.pop()
        if isinstance(b, ReplacedBox):
            return False
        if hasattr(b, "text"):
            if getattr(b, "text", "").strip(" \t\r\n\f"):
                return False
        elif isinstance(b, BlockBox):
            if b.style["visibility"] == "hidden":
                continue
            if b.children:
                stack.extend(b.children)
        elif hasattr(b, "children") and b.children:
            stack.extend(b.children)
    return True


# ---------------------------------------------------------------------------
# Grid construction
# ---------------------------------------------------------------------------


def _build_grid(
    table_box: BlockBox,
) -> tuple[
    list[_ColSpec],
    list[_GridRow],
    list[_GridCell],
    list[tuple[BlockBox, int, int]],
    int,
]:
    """Build sparse grid of rows, cells, column specs, and row-group ranges."""
    col_specs: list[_ColSpec] = []
    col_cursor = 0

    first_header: BlockBox | None = None
    first_footer: BlockBox | None = None
    middle_items: list[BlockBox] = []

    for child in table_box.children:
        if not isinstance(child, BlockBox):
            continue
        role = child.table_role
        if role == "column-group":
            has_col_kid = False
            for gc in child.children:
                if isinstance(gc, BlockBox) and gc.table_role == "column":
                    has_col_kid = True
                    sp = max(1, gc.table_span)
                    col_specs.append(_ColSpec(gc, child, col_cursor, sp))
                    col_cursor += sp
            if not has_col_kid:
                sp = max(1, child.table_span)
                col_specs.append(_ColSpec(None, child, col_cursor, sp))
                col_cursor += sp
        elif role == "column":
            sp = max(1, child.table_span)
            col_specs.append(_ColSpec(child, None, col_cursor, sp))
            col_cursor += sp
        elif role == "header-group" and first_header is None:
            first_header = child
        elif role == "footer-group" and first_footer is None:
            first_footer = child
        elif role in ("row-group", "header-group", "footer-group", "row"):
            middle_items.append(child)

    ordered_groups: list[tuple[BlockBox | None, list[BlockBox]]] = []
    if first_header is not None:
        h_rows = [
            r
            for r in first_header.children
            if isinstance(r, BlockBox) and r.table_role == "row"
        ]
        ordered_groups.append((first_header, h_rows))
    for item in middle_items:
        if item.table_role == "row":
            ordered_groups.append((None, [item]))
        else:
            g_rows = [
                r
                for r in item.children
                if isinstance(r, BlockBox) and r.table_role == "row"
            ]
            ordered_groups.append((item, g_rows))
    if first_footer is not None:
        f_rows = [
            r
            for r in first_footer.children
            if isinstance(r, BlockBox) and r.table_role == "row"
        ]
        ordered_groups.append((first_footer, f_rows))

    grid_rows: list[_GridRow] = []
    all_cells: list[_GridCell] = []
    group_ranges: list[tuple[BlockBox, int, int]] = []
    max_col = col_cursor
    row_idx = 0

    for g_box, r_boxes in ordered_groups:
        g_start = row_idx
        g_len = len(r_boxes)
        # Active downward spans within this row group: (c_start, c_end, end_row_excl)
        active_spans: list[tuple[int, int, int]] = []

        for i_in_g, r_box in enumerate(r_boxes):
            gr = _GridRow(r_box, g_box)
            cur_col = 0
            span_idx = 0
            n_spans = len(active_spans)
            rem_in_group = g_len - i_in_g

            for c_box in r_box.children:
                if not isinstance(c_box, BlockBox) or c_box.table_role != "cell":
                    continue
                while span_idx < n_spans and active_spans[span_idx][0] <= cur_col:
                    cur_col = max(cur_col, active_spans[span_idx][1])
                    span_idx += 1

                c_span = max(1, c_box.table_span)
                raw_rspan = c_box.table_rowspan
                r_span = (
                    rem_in_group if raw_rspan == 0 else min(raw_rspan, rem_in_group)
                )
                r_span = max(1, r_span)

                cell = _GridCell(c_box, row_idx, cur_col, r_span, c_span, r_box, g_box)
                gr.cells.append(cell)
                all_cells.append(cell)

                end_c = cur_col + c_span
                max_col = max(max_col, end_c)
                if r_span > 1:
                    bisect.insort(active_spans, (cur_col, end_c, row_idx + r_span))
                    n_spans = len(active_spans)
                    # Re-sync span_idx if inserted before current position
                    while span_idx < n_spans and active_spans[span_idx][0] < end_c:
                        span_idx += 1
                cur_col = end_c

            grid_rows.append(gr)
            row_idx += 1
            if active_spans:
                active_spans = [s for s in active_spans if s[2] > row_idx]

        if g_box is not None and row_idx > g_start:
            group_ranges.append((g_box, g_start, row_idx))

    return col_specs, grid_rows, all_cells, group_ranges, max_col


def _lookup_col_spec(col_specs: list[_ColSpec], col: int) -> _ColSpec | None:
    """Binary-search ``col_specs`` for column index ``col``."""
    lo = 0
    hi = len(col_specs) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        sp = col_specs[mid]
        if col < sp.start:
            hi = mid - 1
        elif col >= sp.start + sp.count:
            lo = mid + 1
        else:
            return sp
    return None


# ---------------------------------------------------------------------------
# Intrinsic sizes (Phase 4 integration, also used by auto layout)
# ---------------------------------------------------------------------------


def _compute_table_column_metrics(
    table_box: BlockBox,
    col_specs: list[_ColSpec],
    grid_rows: list[_GridRow],
    all_cells: list[_GridCell],
    num_cols: int,
    measurer: TextMeasurer,
    intrinsic_cache: dict[int, IntrinsicSizes],
    *,
    effective_collapse: bool,
    h_spacing: float,
) -> tuple[list[float], list[float], list[float], list[bool], list[float]]:
    """Compute per-column (col_min, col_max, col_pct, col_fixed, col_gaps)."""
    col_min = [0.0] * num_cols
    col_max = [0.0] * num_cols
    col_pct = [0.0] * num_cols
    col_fixed = [False] * num_cols
    col_gaps = [0.0 if effective_collapse else h_spacing] * max(0, num_cols - 1)

    is_text = isinstance(measurer, CellMeasurer)
    cw = measurer.cell_width if is_text else 0.0

    # Apply <col> / <colgroup> specified widths.
    for sp in col_specs:
        c_style = (
            sp.col_box.style
            if sp.col_box is not None
            else (sp.colgroup_box.style if sp.colgroup_box is not None else None)
        )
        if c_style is None:
            continue
        raw_w = c_style["width"]
        pct = _resolve_pct_or_none(raw_w)
        px = (
            None
            if pct is not None
            else _resolve_px_or_none(raw_w, None, measurer, horizontal=True)
        )
        end_c = min(num_cols, sp.start + sp.count)
        if pct is not None:
            for c in range(sp.start, end_c):
                col_pct[c] = max(col_pct[c], pct)
        elif px is not None:
            for c in range(sp.start, end_c):
                col_min[c] = max(col_min[c], px)
                col_max[c] = max(col_max[c], px)
                col_fixed[c] = True

    # Process single-column cells first, then spanning cells in increasing colspan order.
    spanning: list[_GridCell] = []
    for cell in all_cells:
        cstyle = cell.box.style
        raw_pl = max(0.0, _sanitize(_resolve_length(cstyle["padding-left"], 0.0)))
        raw_pr = max(0.0, _sanitize(_resolve_length(cstyle["padding-right"], 0.0)))
        cell.pad_l = max(0.0, _sanitize(measurer.snap_inline(raw_pl)))
        cell.pad_r = max(0.0, _sanitize(measurer.snap_inline(raw_pr)))
        cell.pad_t = max(
            0.0,
            _sanitize(measurer.snap_block(_resolve_length(cstyle["padding-top"], 0.0))),
        )
        cell.pad_b = max(
            0.0,
            _sanitize(
                measurer.snap_block(_resolve_length(cstyle["padding-bottom"], 0.0))
            ),
        )
        raw_bl = (
            max(0.0, _sanitize(float(cstyle["border-left-width"])))
            if cstyle["border-left-style"] not in ("none", "hidden")
            else 0.0
        )
        raw_br = (
            max(0.0, _sanitize(float(cstyle["border-right-width"])))
            if cstyle["border-right-style"] not in ("none", "hidden")
            else 0.0
        )
        if not effective_collapse:
            cell.bor_l = max(0.0, _sanitize(measurer.snap_inline(raw_bl)))
            cell.bor_r = max(0.0, _sanitize(measurer.snap_inline(raw_br)))
            if cstyle["border-top-style"] not in ("none", "hidden"):
                cell.bor_t = max(
                    0.0,
                    _sanitize(measurer.snap_block(float(cstyle["border-top-width"]))),
                )
            if cstyle["border-bottom-style"] not in ("none", "hidden"):
                cell.bor_b = max(
                    0.0,
                    _sanitize(
                        measurer.snap_block(float(cstyle["border-bottom-width"]))
                    ),
                )

        chrome_h = cell.pad_l + cell.pad_r + cell.bor_l + cell.bor_r
        intr = compute_intrinsic_sizes(cell.box, measurer, intrinsic_cache)
        c_min = max(0.0, _sanitize(intr.min_content + chrome_h))
        c_max = max(c_min, _sanitize(intr.max_content + chrome_h))

        raw_w = cstyle["width"]
        pct = _resolve_pct_or_none(raw_w)
        px = (
            None
            if pct is not None
            else _resolve_px_or_none(raw_w, None, measurer, horizontal=True)
        )
        if px is not None:
            spec_border_w = (
                px if cstyle["box-sizing"] == "border-box" else px + chrome_h
            )
            c_max = max(c_min, _sanitize(spec_border_w))

        if cell.colspan == 1:
            c = cell.col
            col_min[c] = max(col_min[c], c_min)
            col_max[c] = max(col_max[c], c_max, col_min[c])
            if pct is not None:
                col_pct[c] = max(col_pct[c], pct)
            elif px is not None:
                col_fixed[c] = True
        else:
            spanning.append(cell)

    if spanning:
        spanning.sort(key=lambda ce: ce.colspan)
        for cell in spanning:
            c0 = cell.col
            c1 = min(num_cols, c0 + cell.colspan)
            if c1 <= c0:
                continue
            chrome_h = cell.pad_l + cell.pad_r + cell.bor_l + cell.bor_r
            intr = compute_intrinsic_sizes(cell.box, measurer, intrinsic_cache)
            span_gaps = sum(col_gaps[c] for c in range(c0, c1 - 1))
            c_min = max(0.0, _sanitize(intr.min_content + chrome_h - span_gaps))
            raw_w = cell.box.style["width"]
            px = _resolve_px_or_none(raw_w, None, measurer, horizontal=True)
            if px is not None:
                spec_bw = (
                    px
                    if cell.box.style["box-sizing"] == "border-box"
                    else px + chrome_h
                )
                c_max = max(c_min, _sanitize(spec_bw - span_gaps))
            else:
                c_max = max(c_min, _sanitize(intr.max_content + chrome_h - span_gaps))

            cur_min = sum(col_min[c0:c1])
            if c_min > cur_min:
                _distribute_span_excess(
                    col_min, col_max, col_fixed, c0, c1, c_min - cur_min
                )
            cur_max = sum(col_max[c0:c1])
            if c_max > cur_max:
                _distribute_span_excess(
                    col_max, col_max, col_fixed, c0, c1, c_max - cur_max
                )
            for c in range(c0, c1):
                col_max[c] = max(col_max[c], col_min[c])

    # In text mode, any two adjacent non-zero columns with no border between them
    # get at least one blank column gap (w3m rule).
    if is_text and not effective_collapse and num_cols > 1:
        prev_nz: int | None = None
        for c in range(num_cols):
            if measurer.snap_inline(col_max[c]) > 0.0:
                if prev_nz is not None and sum(col_gaps[prev_nz:c]) == 0.0:
                    col_gaps[c - 1] = cw
                prev_nz = c

    return col_min, col_max, col_pct, col_fixed, col_gaps


def _distribute_span_excess(
    target: list[float],
    weights: list[float],
    fixed: list[bool],
    c0: int,
    c1: int,
    excess: float,
) -> None:
    """Distribute ``excess`` across columns ``[c0, c1)``."""
    non_fixed = [c for c in range(c0, c1) if not fixed[c]]
    cols = non_fixed if non_fixed else list(range(c0, c1))
    total_w = sum(weights[c] for c in cols)
    if total_w > 0.0:
        for c in cols:
            target[c] += excess * (weights[c] / total_w)
    else:
        share = excess / len(cols)
        for c in cols:
            target[c] += share


def compute_table_intrinsic_sizes(
    wrapper: BlockBox,
    measurer: TextMeasurer,
    intrinsic_cache: dict[int, IntrinsicSizes],
) -> IntrinsicSizes:
    """Compute min-content and max-content border-box widths of a table wrapper."""
    table_box: BlockBox | None = None
    captions: list[BlockBox] = []
    for child in wrapper.children:
        if isinstance(child, BlockBox):
            if child.table_role == "table":
                table_box = child
            elif child.table_role == "caption":
                captions.append(child)

    cap_min = 0.0
    cap_max = 0.0
    for cap in captions:
        ci = compute_intrinsic_sizes(cap, measurer, intrinsic_cache)
        cs = cap.style
        c_chrome = (
            max(0.0, measurer.snap_inline(_resolve_length(cs["padding-left"], 0.0)))
            + max(0.0, measurer.snap_inline(_resolve_length(cs["padding-right"], 0.0)))
            + (
                max(0.0, measurer.snap_inline(float(cs["border-left-width"])))
                if cs["border-left-style"] not in ("none", "hidden")
                else 0.0
            )
            + (
                max(0.0, measurer.snap_inline(float(cs["border-right-width"])))
                if cs["border-right-style"] not in ("none", "hidden")
                else 0.0
            )
        )
        cap_min = max(cap_min, ci.min_content + c_chrome)
        cap_max = max(cap_max, ci.max_content + c_chrome)

    if table_box is None:
        return IntrinsicSizes(cap_min, cap_max)

    tstyle = table_box.style
    effective_collapse = tstyle["border-collapse"] == "collapse"
    is_text = isinstance(measurer, CellMeasurer)
    cw_unit = measurer.cell_width if is_text else 0.0
    col_specs, grid_rows, all_cells, group_ranges, num_cols = _build_grid(table_box)
    num_rows = len(grid_rows)

    if is_text and not effective_collapse:
        for cell in all_cells:
            if _has_any_visible_border(cell.box.style):
                effective_collapse = True
                break

    h_by_line: dict[int, list[tuple[int, int, _BorderCandidate]]] = {}
    v_by_line: dict[int, list[tuple[int, int, _BorderCandidate]]] = {}
    if effective_collapse and num_rows > 0 and num_cols > 0:
        _, h_by_line, v_by_line = _resolve_collapsed_borders(
            table_box,
            col_specs,
            grid_rows,
            all_cells,
            group_ranges,
            num_rows,
            num_cols,
            is_text=is_text,
        )
        if not is_text:
            _apply_collapsed_cell_borders(
                all_cells, num_rows, num_cols, h_by_line, v_by_line
            )

    if effective_collapse:
        t_pad_l = t_pad_r = 0.0
        h_spacing = 0.0
        if is_text:
            t_bor_l = cw_unit if 0 in v_by_line else 0.0
            t_bor_r = cw_unit if num_cols in v_by_line else 0.0
        else:
            t_bor_l = (
                max((cand[1] for _, _, cand in v_by_line.get(0, ())), default=0.0) * 0.5
            )
            t_bor_r = (
                max(
                    (cand[1] for _, _, cand in v_by_line.get(num_cols, ())),
                    default=0.0,
                )
                * 0.5
            )
    else:
        t_pad_l = max(
            0.0, measurer.snap_inline(_resolve_length(tstyle["padding-left"], 0.0))
        )
        t_pad_r = max(
            0.0, measurer.snap_inline(_resolve_length(tstyle["padding-right"], 0.0))
        )
        t_bor_l = (
            max(0.0, measurer.snap_inline(float(tstyle["border-left-width"])))
            if tstyle["border-left-style"] not in ("none", "hidden")
            else 0.0
        )
        t_bor_r = (
            max(0.0, measurer.snap_inline(float(tstyle["border-right-width"])))
            if tstyle["border-right-style"] not in ("none", "hidden")
            else 0.0
        )
        h_spacing = max(0.0, measurer.snap_inline(float(tstyle["border-spacing"][0])))

    if num_cols == 0:
        w = t_pad_l + t_pad_r + t_bor_l + t_bor_r
        return IntrinsicSizes(max(w, cap_min), max(w, cap_max))

    col_min, col_max, _, _, col_gaps = _compute_table_column_metrics(
        table_box,
        col_specs,
        grid_rows,
        all_cells,
        num_cols,
        measurer,
        intrinsic_cache,
        effective_collapse=effective_collapse,
        h_spacing=h_spacing,
    )
    outer_h_chrome = (
        t_pad_l
        + t_pad_r
        + t_bor_l
        + t_bor_r
        + (0.0 if effective_collapse else 2.0 * h_spacing)
        + sum(col_gaps)
    )
    t_min = sum(col_min) + outer_h_chrome
    t_max = sum(col_max) + outer_h_chrome

    spec_px = _resolve_px_or_none(tstyle["width"], None, measurer, horizontal=True)
    if spec_px is not None:
        if tstyle["box-sizing"] != "border-box":
            spec_px += t_pad_l + t_pad_r + t_bor_l + t_bor_r
        t_min = max(t_min, spec_px)
        t_max = max(t_min, spec_px)

    return IntrinsicSizes(max(t_min, cap_min), max(t_max, cap_max))


# ---------------------------------------------------------------------------
# Collapsed border resolution (CSS 2.2 §17.6.2)
# ---------------------------------------------------------------------------


def _resolve_collapsed_borders(
    table_box: BlockBox,
    col_specs: list[_ColSpec],
    grid_rows: list[_GridRow],
    all_cells: list[_GridCell],
    group_ranges: list[tuple[BlockBox, int, int]],
    num_rows: int,
    num_cols: int,
    *,
    is_text: bool,
) -> tuple[
    list[CollapsedBorderSegment],
    dict[int, list[tuple[int, int, _BorderCandidate]]],
    dict[int, list[tuple[int, int, _BorderCandidate]]],
]:
    """Resolve collapsed borders in O(num_cells) without allocating R*C matrices.

    Returns ``(segments, h_by_line, v_by_line)`` where ``h_by_line[row_line]``
    and ``v_by_line[col_line]`` list ``(start, end, winning_candidate)``.
    Coordinates on segments are filled in after column/row positions are known.
    """
    tstyle = table_box.style
    t_top = _edge_candidate(tstyle, "top", _SRC_TABLE)
    t_bot = _edge_candidate(tstyle, "bottom", _SRC_TABLE)
    t_left = _edge_candidate(tstyle, "left", _SRC_TABLE)
    t_right = _edge_candidate(tstyle, "right", _SRC_TABLE)

    # Row & row-group edge lookups per row index.
    row_top_cand: list[_BorderCandidate] = []
    row_bot_cand: list[_BorderCandidate] = []
    row_left_cand: list[_BorderCandidate] = []
    row_right_cand: list[_BorderCandidate] = []

    group_bounds: dict[int, tuple[int, int]] = {}
    for g_box, gs, ge in group_ranges:
        group_bounds[id(g_box)] = (gs, ge)

    for r_idx, gr in enumerate(grid_rows):
        rs = gr.box.style
        rt = _edge_candidate(rs, "top", _SRC_ROW)
        rb = _edge_candidate(rs, "bottom", _SRC_ROW)
        rl = _edge_candidate(rs, "left", _SRC_ROW)
        rr = _edge_candidate(rs, "right", _SRC_ROW)
        if gr.group_box is not None:
            gs_style = gr.group_box.style
            gs, ge = group_bounds[id(gr.group_box)]
            if r_idx == gs:
                rt = _pick_border(rt, _edge_candidate(gs_style, "top", _SRC_ROW_GROUP))
            if r_idx + 1 == ge:
                rb = _pick_border(
                    rb, _edge_candidate(gs_style, "bottom", _SRC_ROW_GROUP)
                )
            rl = _pick_border(rl, _edge_candidate(gs_style, "left", _SRC_ROW_GROUP))
            rr = _pick_border(rr, _edge_candidate(gs_style, "right", _SRC_ROW_GROUP))
        if r_idx == 0:
            rt = _pick_border(rt, t_top)
        if r_idx + 1 == num_rows:
            rb = _pick_border(rb, t_bot)
        row_top_cand.append(rt)
        row_bot_cand.append(rb)
        row_left_cand.append(rl)
        row_right_cand.append(rr)

    # Column & colgroup edge lookups (only for columns touched by specs).
    col_top_cand: dict[int, _BorderCandidate] = {}
    col_bot_cand: dict[int, _BorderCandidate] = {}
    col_left_cand: dict[int, _BorderCandidate] = {}
    col_right_cand: dict[int, _BorderCandidate] = {}
    for sp in col_specs:
        cs_box = sp.col_box
        cg_box = sp.colgroup_box
        for c in range(sp.start, min(num_cols, sp.start + sp.count)):
            ct = _NO_BORDER
            cb = _NO_BORDER
            cl = _NO_BORDER
            cr = _NO_BORDER
            if cs_box is not None:
                cstyle = cs_box.style
                ct = _edge_candidate(cstyle, "top", _SRC_COL)
                cb = _edge_candidate(cstyle, "bottom", _SRC_COL)
                cl = _edge_candidate(cstyle, "left", _SRC_COL)
                cr = _edge_candidate(cstyle, "right", _SRC_COL)
            if cg_box is not None:
                cgstyle = cg_box.style
                ct = _pick_border(ct, _edge_candidate(cgstyle, "top", _SRC_COL_GROUP))
                cb = _pick_border(
                    cb, _edge_candidate(cgstyle, "bottom", _SRC_COL_GROUP)
                )
                if c == sp.start and cs_box is None:
                    cl = _pick_border(
                        cl, _edge_candidate(cgstyle, "left", _SRC_COL_GROUP)
                    )
                if c + 1 == sp.start + sp.count and cs_box is None:
                    cr = _pick_border(
                        cr, _edge_candidate(cgstyle, "right", _SRC_COL_GROUP)
                    )
            col_top_cand[c] = ct
            col_bot_cand[c] = cb
            col_left_cand[c] = cl
            col_right_cand[c] = cr

    # Accumulate horizontal segments on row lines (r in 0..num_rows)
    # and vertical segments on col lines (c in 0..num_cols).
    # For each line, store interval -> winning candidate; split only at interval endpoints.
    h_intervals: dict[int, list[tuple[int, int, _BorderCandidate]]] = {}
    v_intervals: dict[int, list[tuple[int, int, _BorderCandidate]]] = {}

    for cell in all_cells:
        r0 = cell.row
        r1 = min(num_rows, r0 + cell.rowspan)
        c0 = cell.col
        c1 = min(num_cols, c0 + cell.colspan)
        cs = cell.box.style

        # Top edge on row line r0, spanning [c0, c1)
        ct = _pick_border(_edge_candidate(cs, "top", _SRC_CELL), row_top_cand[r0])
        if r0 == 0:
            for c in range(c0, c1):
                ct_c = _pick_border(ct, col_top_cand.get(c, _NO_BORDER))
                h_intervals.setdefault(r0, []).append((c, c + 1, ct_c))
        else:
            h_intervals.setdefault(r0, []).append((c0, c1, ct))

        # Bottom edge on row line r1, spanning [c0, c1)
        cb = _pick_border(
            _edge_candidate(cs, "bottom", _SRC_CELL), row_bot_cand[r1 - 1]
        )
        if r1 == num_rows:
            for c in range(c0, c1):
                cb_c = _pick_border(cb, col_bot_cand.get(c, _NO_BORDER))
                h_intervals.setdefault(r1, []).append((c, c + 1, cb_c))
        else:
            h_intervals.setdefault(r1, []).append((c0, c1, cb))

        # Left edge on col line c0, spanning [r0, r1)
        cl = _pick_border(
            _edge_candidate(cs, "left", _SRC_CELL), col_left_cand.get(c0, _NO_BORDER)
        )
        if c0 == 0:
            cl = _pick_border(cl, t_left)
            for r in range(r0, r1):
                cl_r = _pick_border(cl, row_left_cand[r])
                v_intervals.setdefault(c0, []).append((r, r + 1, cl_r))
        else:
            v_intervals.setdefault(c0, []).append((r0, r1, cl))

        # Right edge on col line c1, spanning [r0, r1)
        cr = _pick_border(
            _edge_candidate(cs, "right", _SRC_CELL),
            col_right_cand.get(c1 - 1, _NO_BORDER),
        )
        if c1 == num_cols:
            cr = _pick_border(cr, t_right)
            for r in range(r0, r1):
                cr_r = _pick_border(cr, row_right_cand[r])
                v_intervals.setdefault(c1, []).append((r, r + 1, cr_r))
        else:
            v_intervals.setdefault(c1, []).append((r0, r1, cr))

    def _merge_line(
        raw_map: dict[int, list[tuple[int, int, _BorderCandidate]]],
    ) -> dict[int, list[tuple[int, int, _BorderCandidate]]]:
        out: dict[int, list[tuple[int, int, _BorderCandidate]]] = {}
        for line_idx, ivs in raw_map.items():
            pts_set: set[int] = set()
            for a, b, _ in ivs:
                pts_set.add(a)
                pts_set.add(b)
            pts = sorted(pts_set)
            if len(pts) < 2:
                continue
            pt_to_i = {p: i for i, p in enumerate(pts)}
            winners: list[_BorderCandidate] = [_NO_BORDER] * (len(pts) - 1)
            for a, b, cand in ivs:
                ia = pt_to_i[a]
                ib = pt_to_i[b]
                for k in range(ia, ib):
                    winners[k] = _pick_border(winners[k], cand)
            line_out: list[tuple[int, int, _BorderCandidate]] = []
            for k, cand in enumerate(winners):
                if cand[0] == 0 and cand[1] > 0.0 and cand[4] not in ("none", "hidden"):
                    line_out.append((pts[k], pts[k + 1], cand))
            if line_out:
                out[line_idx] = line_out
        return out

    h_by_line = _merge_line(h_intervals)
    v_by_line = _merge_line(v_intervals)
    segments: list[CollapsedBorderSegment] = []
    for r_line, ivs in h_by_line.items():
        for c_a, c_b, cand in ivs:
            w = 1.0 if is_text else cand[1]
            segments.append(
                CollapsedBorderSegment(
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    w,
                    cand[4],
                    cand[5],
                    is_horizontal=True,
                    r0=r_line,
                    c0=c_a,
                    r1=r_line,
                    c1=c_b,
                )
            )
    for c_line, ivs in v_by_line.items():
        for r_a, r_b, cand in ivs:
            w = 1.0 if is_text else cand[1]
            segments.append(
                CollapsedBorderSegment(
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    w,
                    cand[4],
                    cand[5],
                    is_horizontal=False,
                    r0=r_a,
                    c0=c_line,
                    r1=r_b,
                    c1=c_line,
                )
            )
    return segments, h_by_line, v_by_line


# ---------------------------------------------------------------------------
# Main table wrapper layout job
# ---------------------------------------------------------------------------


def _widest_border(
    line: Sequence[tuple[int, int, _BorderCandidate]], start: int, end: int
) -> float:
    """The widest border on ``line`` between ``start`` and ``end``.

    The intervals of a line are sorted and do not overlap, so the first one is
    found by bisection: a column line has one per row, and looking at all of
    them for every cell would be quadratic.
    """
    widest = 0.0
    for i in range(bisect.bisect_right(line, start, key=_interval_end), len(line)):
        first, _, cand = line[i]
        if first >= end:
            break
        widest = max(widest, cand[1])
    return widest


def _apply_collapsed_cell_borders(
    all_cells: list[_GridCell],
    num_rows: int,
    num_cols: int,
    h_by_line: dict[int, list[tuple[int, int, _BorderCandidate]]],
    v_by_line: dict[int, list[tuple[int, int, _BorderCandidate]]],
) -> None:
    """Set each cell's collapsed border half-widths in CSS px."""
    for cell in all_cells:
        r0 = cell.row
        r1 = min(num_rows, r0 + cell.rowspan)
        c0 = cell.col
        c1 = min(num_cols, c0 + cell.colspan)
        cell.bor_l = _widest_border(v_by_line.get(c0, ()), r0, r1) * 0.5
        cell.bor_r = _widest_border(v_by_line.get(c1, ()), r0, r1) * 0.5
        cell.bor_t = _widest_border(h_by_line.get(r0, ()), c0, c1) * 0.5
        cell.bor_b = _widest_border(h_by_line.get(r1, ()), c0, c1) * 0.5


def _distribute_table_height(
    row_h: list[float],
    grid_rows: list[_GridRow],
    avail_rows_h: float,
    measurer: TextMeasurer,
    *,
    is_text: bool,
) -> None:
    """Distribute extra table height proportionally across non-collapsed rows."""
    active_rows = [r for r, gr in enumerate(grid_rows) if not gr.collapsed]
    if not active_rows:
        return
    cur_active_h = sum(row_h[r] for r in active_rows)
    if avail_rows_h > cur_active_h:
        extra_h = avail_rows_h - cur_active_h
        if cur_active_h > 0.0:
            for r in active_rows:
                row_h[r] += extra_h * (row_h[r] / cur_active_h)
        else:
            share = extra_h / len(active_rows)
            for r in active_rows:
                row_h[r] += share
    if is_text:
        cum = 0.0
        prev_snapped = 0.0
        for r in active_rows:
            cum += row_h[r]
            cur_snapped = max(prev_snapped, measurer.snap_block(cum))
            row_h[r] = cur_snapped - prev_snapped
            prev_snapped = cur_snapped


def layout_table_wrapper(
    ctx: Any,
    wrapper: BlockBox,
    wst: Any,
    ox: float,
    oy: float,
    is_root: bool,
    frame_cls: Any,
    frame_fn: Any,
    containing_w: float | None = None,
) -> Any:
    """Generator job: lay out a table wrapper (captions + table) and return ``_Frame``."""
    measurer: TextMeasurer = ctx.measurer
    is_text = isinstance(measurer, CellMeasurer)
    cw_unit = measurer.cell_width if is_text else 0.0
    ch_unit = measurer.cell_height if is_text else 0.0
    frame = frame_cls(wrapper)

    table_box: BlockBox | None = None
    top_captions: list[BlockBox] = []
    bot_captions: list[BlockBox] = []
    seen_table = False
    for child in wrapper.children:
        if isinstance(child, BlockBox):
            if child.table_role == "table":
                table_box = child
                seen_table = True
            elif child.table_role == "caption":
                if not seen_table:
                    top_captions.append(child)
                else:
                    bot_captions.append(child)

    if table_box is None:
        wst.content_w = 0.0
        wst.content_h = 0.0
        wst.self_collapsing = False
        wst.top_group = (wst.mar_t, 0.0) if wst.mar_t >= 0.0 else (0.0, -wst.mar_t)
        wst.bottom_group = (wst.mar_b, 0.0) if wst.mar_b >= 0.0 else (0.0, -wst.mar_b)
        wrapper.border_box = Rect(ox, oy, 0.0, 0.0)
        ctx.states[id(wrapper)] = wst
        return frame

    tstyle = table_box.style
    if ctx.record_pos and tstyle["position"] == "relative":
        ctx.cb_info[id(table_box)] = (wst.content_w, wst.definite_h)

    col_specs, grid_rows, all_cells, group_ranges, num_cols = _build_grid(table_box)
    num_rows = len(grid_rows)

    border_collapse = tstyle["border-collapse"]
    effective_collapse = border_collapse == "collapse"
    if is_text and not effective_collapse:
        for cell in all_cells:
            if _has_any_visible_border(cell.box.style):
                effective_collapse = True
                break
        if not effective_collapse:
            for gr in grid_rows:
                if _has_any_visible_border(gr.box.style) or (
                    gr.group_box is not None
                    and _has_any_visible_border(gr.group_box.style)
                ):
                    effective_collapse = True
                    break

    tdata = TableLayoutData()
    tdata.num_rows = num_rows
    tdata.num_cols = num_cols
    tdata.rows = grid_rows
    tdata.cells = all_cells
    tdata.border_collapse = border_collapse
    tdata.effective_text_collapse = effective_collapse

    if effective_collapse and num_rows > 0 and num_cols > 0:
        segs, h_by_line, v_by_line = _resolve_collapsed_borders(
            table_box,
            col_specs,
            grid_rows,
            all_cells,
            group_ranges,
            num_rows,
            num_cols,
            is_text=is_text,
        )
        tdata.collapsed_borders = segs
        if not is_text:
            _apply_collapsed_cell_borders(
                all_cells, num_rows, num_cols, h_by_line, v_by_line
            )
    else:
        h_by_line = {}
        v_by_line = {}

    # Compute table chrome (padding, border, spacing).
    if effective_collapse:
        t_pad_l = t_pad_r = t_pad_t = t_pad_b = 0.0
        h_spacing = 0.0
        v_spacing = 0.0
        if is_text:
            t_bor_l = cw_unit if 0 in v_by_line else 0.0
            t_bor_r = cw_unit if num_cols in v_by_line else 0.0
            t_bor_t = ch_unit if 0 in h_by_line else 0.0
            t_bor_b = ch_unit if num_rows in h_by_line else 0.0
        else:
            max_l = max((cand[1] for _, _, cand in v_by_line.get(0, ())), default=0.0)
            max_r = max(
                (cand[1] for _, _, cand in v_by_line.get(num_cols, ())), default=0.0
            )
            max_t = max((cand[1] for _, _, cand in h_by_line.get(0, ())), default=0.0)
            max_b = max(
                (cand[1] for _, _, cand in h_by_line.get(num_rows, ())), default=0.0
            )
            t_bor_l = max_l * 0.5
            t_bor_r = max_r * 0.5
            t_bor_t = max_t * 0.5
            t_bor_b = max_b * 0.5
    else:
        avail_basis = wst.content_w
        t_pad_l = max(
            0.0,
            _sanitize(
                measurer.snap_inline(
                    _resolve_length(tstyle["padding-left"], avail_basis)
                )
            ),
        )
        t_pad_r = max(
            0.0,
            _sanitize(
                measurer.snap_inline(
                    _resolve_length(tstyle["padding-right"], avail_basis)
                )
            ),
        )
        t_pad_t = max(
            0.0,
            _sanitize(
                measurer.snap_block(_resolve_length(tstyle["padding-top"], avail_basis))
            ),
        )
        t_pad_b = max(
            0.0,
            _sanitize(
                measurer.snap_block(
                    _resolve_length(tstyle["padding-bottom"], avail_basis)
                )
            ),
        )
        if is_text:
            t_bor_l = (
                cw_unit
                if tstyle["border-left-style"] not in ("none", "hidden")
                and float(tstyle["border-left-width"]) > 0.0
                else 0.0
            )
            t_bor_r = (
                cw_unit
                if tstyle["border-right-style"] not in ("none", "hidden")
                and float(tstyle["border-right-width"]) > 0.0
                else 0.0
            )
            t_bor_t = (
                ch_unit
                if tstyle["border-top-style"] not in ("none", "hidden")
                and float(tstyle["border-top-width"]) > 0.0
                else 0.0
            )
            t_bor_b = (
                ch_unit
                if tstyle["border-bottom-style"] not in ("none", "hidden")
                and float(tstyle["border-bottom-width"]) > 0.0
                else 0.0
            )
        else:
            t_bor_l = (
                max(
                    0.0,
                    _sanitize(measurer.snap_inline(float(tstyle["border-left-width"]))),
                )
                if tstyle["border-left-style"] not in ("none", "hidden")
                else 0.0
            )
            t_bor_r = (
                max(
                    0.0,
                    _sanitize(
                        measurer.snap_inline(float(tstyle["border-right-width"]))
                    ),
                )
                if tstyle["border-right-style"] not in ("none", "hidden")
                else 0.0
            )
            t_bor_t = (
                max(
                    0.0,
                    _sanitize(measurer.snap_block(float(tstyle["border-top-width"]))),
                )
                if tstyle["border-top-style"] not in ("none", "hidden")
                else 0.0
            )
            t_bor_b = (
                max(
                    0.0,
                    _sanitize(
                        measurer.snap_block(float(tstyle["border-bottom-width"]))
                    ),
                )
                if tstyle["border-bottom-style"] not in ("none", "hidden")
                else 0.0
            )
        h_spacing = max(
            0.0, _sanitize(measurer.snap_inline(float(tstyle["border-spacing"][0])))
        )
        v_spacing = max(
            0.0, _sanitize(measurer.snap_block(float(tstyle["border-spacing"][1])))
        )

    tdata.h_spacing = h_spacing
    tdata.v_spacing = v_spacing
    table_box.padding = Edges(t_pad_t, t_pad_r, t_pad_b, t_pad_l)
    table_box.border = Edges(t_bor_t, t_bor_r, t_bor_b, t_bor_l)
    table_box.margin = Edges()

    # Column widths.
    avail_w = max(0.0, _sanitize(wst.content_w))
    # Percentages refer to the containing block, margins included.
    percent_w = avail_w if containing_w is None else max(0.0, _sanitize(containing_w))
    spec_table_w = _resolve_px_or_none(
        tstyle["width"], percent_w, measurer, horizontal=True
    )
    if spec_table_w is not None and tstyle["box-sizing"] != "border-box":
        spec_table_w += t_pad_l + t_pad_r + t_bor_l + t_bor_r

    if num_cols == 0:
        cap_min_w = 0.0
        for cap in top_captions + bot_captions:
            ci = compute_intrinsic_sizes(cap, measurer, ctx.intrinsic_cache)
            cap_min_w = max(cap_min_w, ci.min_content)
        min_w = max(t_pad_l + t_pad_r + t_bor_l + t_bor_r, cap_min_w)
        used_w = max(min_w, spec_table_w) if spec_table_w is not None else min_w
        min_tw = _resolve_px_or_none(
            tstyle["min-width"], percent_w, measurer, horizontal=True
        )
        max_tw = _resolve_px_or_none(
            tstyle["max-width"], percent_w, measurer, horizontal=True
        )
        if min_tw is not None:
            used_w = max(used_w, min_tw)
        if max_tw is not None:
            used_w = min(used_w, max(min_w, max_tw))

        col_w: list[float] = []
        col_x: list[float] = []
        col_gaps: list[float] = []
        spec_h = _resolve_px_or_none(
            tstyle["height"], wst.definite_h, measurer, horizontal=False
        )
        if spec_h is not None and tstyle["box-sizing"] != "border-box":
            spec_h += t_pad_t + t_pad_b + t_bor_t + t_bor_b

        if num_rows == 0:
            row_h: list[float] = []
            row_y: list[float] = []
            used_h = max(t_pad_t + t_pad_b + t_bor_t + t_bor_b, spec_h or 0.0)
        else:
            row_gaps = [0.0 if effective_collapse else v_spacing] * max(0, num_rows - 1)
            row_h = [0.0] * num_rows
            for r_idx, gr in enumerate(grid_rows):
                spec_rh = _resolve_px_or_none(
                    gr.box.style["height"], spec_h, measurer, horizontal=False
                )
                if spec_rh is not None:
                    row_h[r_idx] = max(row_h[r_idx], spec_rh)
            if is_text:
                row_h = [max(0.0, measurer.snap_block(h)) for h in row_h]
            outer_v_chrome = (
                t_pad_t
                + t_pad_b
                + t_bor_t
                + t_bor_b
                + (0.0 if effective_collapse else 2.0 * v_spacing)
                + sum(row_gaps)
            )
            if spec_h is not None:
                avail_rows_h = max(0.0, spec_h - outer_v_chrome)
                _distribute_table_height(
                    row_h, grid_rows, avail_rows_h, measurer, is_text=is_text
                )
            collapsed_rows_0: set[int] = set()
            for r_idx, gr in enumerate(grid_rows):
                if gr.collapsed:
                    collapsed_rows_0.add(r_idx)
                    row_h[r_idx] = 0.0
                    if r_idx < num_rows - 1:
                        row_gaps[r_idx] = 0.0
            tdata.collapsed_rows = collapsed_rows_0
            row_y = [0.0] * num_rows
            cur_y = t_bor_t + t_pad_t + (0.0 if effective_collapse else v_spacing)
            for r in range(num_rows):
                row_y[r] = cur_y
                grid_rows[r].y = cur_y
                grid_rows[r].h = row_h[r]
                cur_y += row_h[r]
                if r < num_rows - 1:
                    cur_y += row_gaps[r]
            used_h = (
                cur_y + (0.0 if effective_collapse else v_spacing) + t_pad_b + t_bor_b
            )
            for r in range(num_rows):
                if r not in collapsed_rows_0:
                    tdata.first_row_baseline = row_y[r] + row_h[r]
                    break
    elif num_rows == 0:
        min_w = t_pad_l + t_pad_r + t_bor_l + t_bor_r
        used_w = max(min_w, spec_table_w) if spec_table_w is not None else min_w
        spec_h = _resolve_px_or_none(
            tstyle["height"], wst.definite_h, measurer, horizontal=False
        )
        if spec_h is not None and tstyle["box-sizing"] != "border-box":
            spec_h += t_pad_t + t_pad_b + t_bor_t + t_bor_b
        used_h = max(t_pad_t + t_pad_b + t_bor_t + t_bor_b, spec_h or 0.0)
        col_w = []
        col_x = []
        col_gaps = []
        row_h = []
        row_y = []
    else:
        col_min, col_max, col_pct, col_fixed, col_gaps = _compute_table_column_metrics(
            table_box,
            col_specs,
            grid_rows,
            all_cells,
            num_cols,
            measurer,
            ctx.intrinsic_cache,
            effective_collapse=effective_collapse,
            h_spacing=h_spacing,
        )
        # In text collapsed mode, interior vertical borders occupy 1 cell column,
        # and adjacent non-zero columns with no border between them still get a gap.
        if effective_collapse and is_text and num_cols > 1:
            for c in range(num_cols - 1):
                if (c + 1) in v_by_line:
                    col_gaps[c] = cw_unit
            prev_nz_c: int | None = None
            for c in range(num_cols):
                if measurer.snap_inline(col_max[c]) > 0.0:
                    if prev_nz_c is not None and sum(col_gaps[prev_nz_c:c]) == 0.0:
                        col_gaps[c - 1] = cw_unit
                    prev_nz_c = c

        outer_h_chrome = (
            t_pad_l
            + t_pad_r
            + t_bor_l
            + t_bor_r
            + (0.0 if effective_collapse else 2.0 * h_spacing)
            + sum(col_gaps)
        )

        # Collapsed columns keep their width during sizing, then zero out later (§17.5.5).
        collapsed_cols: set[int] = set()
        for sp in col_specs:
            vis_col = (
                sp.col_box.style["visibility"] if sp.col_box is not None else "visible"
            )
            vis_cg = (
                sp.colgroup_box.style["visibility"]
                if sp.colgroup_box is not None
                else "visible"
            )
            if vis_col == "collapse" or vis_cg == "collapse":
                for c in range(sp.start, min(num_cols, sp.start + sp.count)):
                    collapsed_cols.add(c)
        tdata.collapsed_cols = collapsed_cols

        is_fixed_layout = tstyle["table-layout"] == "fixed" and spec_table_w is not None
        if is_fixed_layout:
            assert spec_table_w is not None
            avail_cols = max(0.0, spec_table_w - outer_h_chrome)
            col_w = _solve_fixed_columns(
                col_specs, grid_rows[0], num_cols, avail_cols, measurer
            )
            used_w = max(spec_table_w, sum(col_w) + outer_h_chrome)
        else:
            table_min_w = sum(col_min) + outer_h_chrome
            table_max_w = sum(col_max) + outer_h_chrome
            cap_min_w = 0.0
            for cap in top_captions + bot_captions:
                ci = compute_intrinsic_sizes(cap, measurer, ctx.intrinsic_cache)
                cap_min_w = max(cap_min_w, ci.min_content)
            eff_min_w = max(table_min_w, cap_min_w)
            if spec_table_w is not None:
                used_w = max(eff_min_w, spec_table_w)
            elif wrapper.is_inline_block or wrapper.is_float or wrapper.is_abs_pos:
                used_w = max(eff_min_w, min(max(table_max_w, eff_min_w), avail_w))
            else:
                used_w = max(eff_min_w, min(max(table_max_w, eff_min_w), avail_w))

            min_tw = _resolve_px_or_none(
                tstyle["min-width"], percent_w, measurer, horizontal=True
            )
            max_tw = _resolve_px_or_none(
                tstyle["max-width"], percent_w, measurer, horizontal=True
            )
            if min_tw is not None:
                used_w = max(used_w, min_tw)
            if max_tw is not None:
                used_w = min(used_w, max(eff_min_w, max_tw))

            avail_cols = max(0.0, used_w - outer_h_chrome)
            col_w = _distribute_auto_columns(
                col_min, col_max, col_pct, col_fixed, avail_cols, measurer
            )

        # Snap cumulative column edges in text mode so cells align to grid columns.
        if is_text:
            col_w = [max(0.0, measurer.snap_inline(w)) for w in col_w]

        # Handle visibility: collapse on columns (§17.5.5).
        if collapsed_cols:
            for c in collapsed_cols:
                col_w[c] = 0.0
                if c < num_cols - 1:
                    col_gaps[c] = 0.0
            used_w = (
                t_pad_l
                + t_pad_r
                + t_bor_l
                + t_bor_r
                + (0.0 if effective_collapse else 2.0 * h_spacing)
                + sum(col_w)
                + sum(col_gaps)
            )

        col_x = [0.0] * num_cols
        cur_x = t_bor_l + t_pad_l + (0.0 if effective_collapse else h_spacing)
        for c in range(num_cols):
            col_x[c] = cur_x
            cur_x += col_w[c]
            if c < num_cols - 1:
                cur_x += col_gaps[c]
        used_w = cur_x + (0.0 if effective_collapse else h_spacing) + t_pad_r + t_bor_r

        # Check empty-cells: hide (§17.6.1.1).
        empty_hidden: set[int] = set()
        if not effective_collapse:
            for cell in all_cells:
                if cell.box.style["empty-cells"] == "hide" and _is_cell_empty(cell.box):
                    cell.is_empty = True
                    empty_hidden.add(id(cell.box))
        tdata.empty_hidden_cells = empty_hidden

        # Lay out each cell as a _frame job at its column-span width.
        row_gaps = [0.0 if effective_collapse else v_spacing] * max(0, num_rows - 1)
        if effective_collapse and is_text and num_rows > 1:
            for r in range(num_rows - 1):
                if (r + 1) in h_by_line:
                    row_gaps[r] = ch_unit

        cell_cache = ctx.table_cell_cache
        for cell in all_cells:
            c0 = cell.col
            c1 = min(num_cols, c0 + cell.colspan)
            cell_border_w = sum(col_w[c] for c in range(c0, c1)) + sum(
                col_gaps[c] for c in range(c0, c1 - 1)
            )
            chrome_w = cell.pad_l + cell.pad_r + cell.bor_l + cell.bor_r
            cell.content_w = max(0.0, cell_border_w - chrome_w)

            c_key = (
                id(cell.box),
                cell.content_w,
                None,
                cell.pad_t,
                cell.pad_r,
                cell.pad_b,
                cell.pad_l,
                cell.bor_t,
                cell.bor_r,
                cell.bor_b,
                cell.bor_l,
            )
            cached = cell_cache.get(c_key)
            if (
                cached is not None
                and ctx.is_frame_live(cached[0])
                and (ctx.deferred is None or ctx.ensure_frame_valid(cached[0]))
            ):
                cframe, ch_val, bl_val = cached
            else:
                if cached is not None:
                    del cell_cache[c_key]
                cell.box.padding = Edges(cell.pad_t, cell.pad_r, cell.pad_b, cell.pad_l)
                cell.box.border = Edges(cell.bor_t, cell.bor_r, cell.bor_b, cell.bor_l)
                cframe = yield frame_fn(
                    ctx,
                    cell.box,
                    cell.content_w,
                    None,
                    cell.box.style["text-align"],
                    cell.box.style["direction"],
                    False,
                    abs_size=(cell.content_w, None),
                )
                cst = ctx.states[id(cell.box)]
                ch_val = cst.content_h
                bl_val = cst.first_line_baseline
                cell_cache[c_key] = (cframe, ch_val, bl_val)

            cell.frame = cframe
            cell.measured_h = ch_val
            cell.content_h = ch_val
            # Baseline relative to cell border-box top.
            if bl_val is not None:
                cell.baseline = bl_val
            else:
                cell.baseline = cell.bor_t + cell.pad_t + ch_val

        # Compute row heights (CSS 2.2 §17.5.3).
        row_h = [0.0] * num_rows
        row_bl: list[float | None] = [None] * num_rows
        table_def_h = _resolve_px_or_none(
            tstyle["height"], wst.definite_h, measurer, horizontal=False
        )
        if table_def_h is not None and tstyle["box-sizing"] != "border-box":
            table_def_h += t_pad_t + t_pad_b + t_bor_t + t_bor_b

        for r_idx, gr in enumerate(grid_rows):
            spec_rh = _resolve_px_or_none(
                gr.box.style["height"], table_def_h, measurer, horizontal=False
            )
            if spec_rh is not None:
                row_h[r_idx] = max(row_h[r_idx], spec_rh)

            max_ascent = 0.0
            max_descent = 0.0
            has_bl_cell = False
            for cell in gr.cells:
                if cell.rowspan != 1:
                    continue
                cell_min_h = (
                    cell.bor_t + cell.pad_t + cell.measured_h + cell.pad_b + cell.bor_b
                )
                spec_ch = _resolve_px_or_none(
                    cell.box.style["height"], None, measurer, horizontal=False
                )
                if spec_ch is not None:
                    if cell.box.style["box-sizing"] != "border-box":
                        spec_ch += cell.bor_t + cell.pad_t + cell.pad_b + cell.bor_b
                    cell_min_h = max(cell_min_h, spec_ch)
                row_h[r_idx] = max(row_h[r_idx], cell_min_h)

                va = cell.box.style["vertical-align"]
                if va not in ("top", "middle", "bottom"):
                    has_bl_cell = True
                    bl = cell.baseline if cell.baseline is not None else cell_min_h
                    max_ascent = max(max_ascent, bl)
                    max_descent = max(max_descent, max(0.0, cell_min_h - bl))

            if has_bl_cell:
                row_bl[r_idx] = max_ascent
                row_h[r_idx] = max(row_h[r_idx], max_ascent + max_descent)

        # Row-spanning cells distribute excess height over spanned rows.
        span_r_cells = [c for c in all_cells if c.rowspan > 1]
        if span_r_cells:
            span_r_cells.sort(key=lambda ce: ce.rowspan)
            for cell in span_r_cells:
                r0 = cell.row
                r1 = min(num_rows, r0 + cell.rowspan)
                cell_min_h = (
                    cell.bor_t + cell.pad_t + cell.measured_h + cell.pad_b + cell.bor_b
                )
                spec_ch = _resolve_px_or_none(
                    cell.box.style["height"], None, measurer, horizontal=False
                )
                if spec_ch is not None:
                    if cell.box.style["box-sizing"] != "border-box":
                        spec_ch += cell.bor_t + cell.pad_t + cell.pad_b + cell.bor_b
                    cell_min_h = max(cell_min_h, spec_ch)
                span_gaps = sum(row_gaps[r] for r in range(r0, r1 - 1))
                needed = max(0.0, cell_min_h - span_gaps)
                cur_sum = sum(row_h[r0:r1])
                if needed > cur_sum:
                    extra = needed - cur_sum
                    share = extra / (r1 - r0)
                    for r in range(r0, r1):
                        row_h[r] += share

        # Distribute specified table height if larger than sum of rows.
        outer_v_chrome = (
            t_pad_t
            + t_pad_b
            + t_bor_t
            + t_bor_b
            + (0.0 if effective_collapse else 2.0 * v_spacing)
            + sum(row_gaps)
        )
        if is_text:
            row_h = [max(0.0, measurer.snap_block(h)) for h in row_h]
        if table_def_h is not None:
            avail_rows_h = max(0.0, table_def_h - outer_v_chrome)
            _distribute_table_height(
                row_h, grid_rows, avail_rows_h, measurer, is_text=is_text
            )

        # Handle visibility: collapse on rows/row-groups (§17.5.5).
        collapsed_rows: set[int] = set()
        for r_idx, gr in enumerate(grid_rows):
            if gr.collapsed:
                collapsed_rows.add(r_idx)
                row_h[r_idx] = 0.0
                if r_idx < num_rows - 1:
                    row_gaps[r_idx] = 0.0
        tdata.collapsed_rows = collapsed_rows

        row_y = [0.0] * num_rows
        cur_y = t_bor_t + t_pad_t + (0.0 if effective_collapse else v_spacing)
        for r in range(num_rows):
            row_y[r] = cur_y
            grid_rows[r].y = cur_y
            grid_rows[r].h = row_h[r]
            grid_rows[r].baseline = row_bl[r]
            cur_y += row_h[r]
            if r < num_rows - 1:
                cur_y += row_gaps[r]
        used_h = cur_y + (0.0 if effective_collapse else v_spacing) + t_pad_b + t_bor_b

        # Bounded 2nd layout (if % height children) + vertical-align + place cell subframes.
        for cell in all_cells:
            r0 = cell.row
            r1 = min(num_rows, r0 + cell.rowspan)
            c0 = cell.col
            c1 = min(num_cols, c0 + cell.colspan)
            cell_border_w = sum(col_w[c] for c in range(c0, c1)) + sum(
                col_gaps[c] for c in range(c0, c1 - 1)
            )
            cell_border_h = sum(row_h[r] for r in range(r0, r1)) + sum(
                row_gaps[r] for r in range(r0, r1 - 1)
            )
            final_ch = max(
                0.0, cell_border_h - cell.bor_t - cell.pad_t - cell.pad_b - cell.bor_b
            )
            content_h = cell.measured_h
            # As in Chrome, percentage heights in a cell refer to its final
            # height only when the cell has a length or the table a height.
            spec_h = cell.box.style["height"]
            if (
                table_def_h is not None
                or (spec_h != "auto" and not has_percentage(spec_h))
            ) and _has_pct_height_descendant(cell.box):
                c_key2 = (
                    id(cell.box),
                    cell.content_w,
                    final_ch,
                    cell.pad_t,
                    cell.pad_r,
                    cell.pad_b,
                    cell.pad_l,
                    cell.bor_t,
                    cell.bor_r,
                    cell.bor_b,
                    cell.bor_l,
                )
                cached2 = cell_cache.get(c_key2)
                if (
                    cached2 is not None
                    and ctx.is_frame_live(cached2[0])
                    and (ctx.deferred is None or ctx.ensure_frame_valid(cached2[0]))
                ):
                    cframe2, content_h, bl2 = cached2
                else:
                    if cached2 is not None:
                        del cell_cache[c_key2]
                    cframe2 = yield frame_fn(
                        ctx,
                        cell.box,
                        cell.content_w,
                        final_ch,
                        cell.box.style["text-align"],
                        cell.box.style["direction"],
                        False,
                        abs_size=(cell.content_w, final_ch),
                    )
                    cst2 = ctx.states[id(cell.box)]
                    bl2 = cst2.first_line_baseline
                    content_h = cst2.auto_h
                    cell_cache[c_key2] = (cframe2, content_h, bl2)
                cell.frame = cframe2
                if bl2 is not None:
                    cell.baseline = bl2

            # Compute vertical-align offset inside cell_border_h.
            nat_bh = cell.bor_t + cell.pad_t + content_h + cell.pad_b + cell.bor_b
            va = cell.box.style["vertical-align"]
            dy_align = 0.0
            if va == "top":
                dy_align = 0.0
            elif va == "middle":
                dy_align = max(0.0, (cell_border_h - nat_bh) * 0.5)
                if is_text:
                    dy_align = measurer.snap_block(dy_align)
            elif va == "bottom":
                dy_align = max(0.0, cell_border_h - nat_bh)
                if is_text:
                    dy_align = measurer.snap_block(dy_align)
            else:
                # baseline (or length/pct fallback to baseline)
                r_bl = row_bl[r0]
                if r_bl is not None and cell.baseline is not None:
                    dy_align = max(0.0, r_bl - cell.baseline)
                    if is_text:
                        dy_align = measurer.snap_block(dy_align)
            cell.dy_align = dy_align

            # Adjust cell state and shift inner children/lines if dy_align != 0.
            cst = ctx.states[id(cell.box)]
            cst.bor_t = cell.bor_t
            cst.bor_r = cell.bor_r
            cst.bor_b = cell.bor_b
            cst.bor_l = cell.bor_l
            cst.pad_t = cell.pad_t
            cst.pad_r = cell.pad_r
            cst.pad_b = cell.pad_b
            cst.pad_l = cell.pad_l
            cst.content_w = cell.content_w
            cst.content_h = final_ch
            cell.content_h = final_ch
            cell.box.border_box = Rect(0.0, 0.0, cell_border_w, cell_border_h)
            cell.box.padding = Edges(cell.pad_t, cell.pad_r, cell.pad_b, cell.pad_l)
            cell.box.border = Edges(cell.bor_t, cell.bor_r, cell.bor_b, cell.bor_l)
            cell.box.margin = Edges()
            if ctx.record_pos and cell.box.style["position"] == "relative":
                ctx.cb_info[id(cell.box)] = (cell.content_w, final_ch)

        if row_bl[0] is not None:
            tdata.first_row_baseline = row_y[0] + row_bl[0]
        else:
            tdata.first_row_baseline = row_y[0] + row_h[0]

    tdata.col_x = col_x
    tdata.col_w = col_w
    tdata.row_y = row_y
    tdata.row_h = row_h

    # Populate segment coordinates (local to table_box border-box).
    if tdata.collapsed_borders and num_rows > 0 and num_cols > 0:
        _populate_collapsed_segment_coords(
            tdata,
            col_x,
            col_w,
            row_y,
            row_h,
            t_bor_l,
            t_bor_t,
            t_bor_r,
            t_bor_b,
            used_w,
            used_h,
            is_text=is_text,
            cw=cw_unit,
            ch=ch_unit,
            v_lines=set(v_by_line),
        )
    elif (
        is_text
        and not effective_collapse
        and (t_bor_t > 0.0 or t_bor_r > 0.0 or t_bor_b > 0.0 or t_bor_l > 0.0)
    ):
        max_c = max(0, round(used_w / cw_unit) - 1)
        max_r = max(0, round(used_h / ch_unit) - 1)
        if t_bor_t > 0.0:
            tdata.collapsed_borders.append(
                CollapsedBorderSegment(
                    0.0,
                    0.0,
                    (max_c + 1) * cw_unit,
                    ch_unit,
                    1.0,
                    tstyle["border-top-style"],
                    color_to_rgba(tstyle["border-top-color"]),
                    is_horizontal=True,
                    r0=0,
                    c0=0,
                    r1=0,
                    c1=max_c,
                )
            )
        if t_bor_b > 0.0:
            tdata.collapsed_borders.append(
                CollapsedBorderSegment(
                    0.0,
                    max_r * ch_unit,
                    (max_c + 1) * cw_unit,
                    (max_r + 1) * ch_unit,
                    1.0,
                    tstyle["border-bottom-style"],
                    color_to_rgba(tstyle["border-bottom-color"]),
                    is_horizontal=True,
                    r0=max_r,
                    c0=0,
                    r1=max_r,
                    c1=max_c,
                )
            )
        if t_bor_l > 0.0:
            tdata.collapsed_borders.append(
                CollapsedBorderSegment(
                    0.0,
                    0.0,
                    cw_unit,
                    (max_r + 1) * ch_unit,
                    1.0,
                    tstyle["border-left-style"],
                    color_to_rgba(tstyle["border-left-color"]),
                    is_horizontal=False,
                    r0=0,
                    c0=0,
                    r1=max_r,
                    c1=0,
                )
            )
        if t_bor_r > 0.0:
            tdata.collapsed_borders.append(
                CollapsedBorderSegment(
                    max_c * cw_unit,
                    0.0,
                    (max_c + 1) * cw_unit,
                    (max_r + 1) * ch_unit,
                    1.0,
                    tstyle["border-right-style"],
                    color_to_rgba(tstyle["border-right-color"]),
                    is_horizontal=False,
                    r0=0,
                    c0=max_c,
                    r1=max_r,
                    c1=max_c,
                )
            )

    # Record background layers for colgroups, cols, rowgroups, rows (local to table_box).
    if num_rows > 0 and num_cols > 0:
        _record_bg_layers(
            tdata, col_specs, grid_rows, group_ranges, col_x, col_w, row_y, row_h
        )

    # Lay out captions at table_box border-box width ``used_w``.
    cap_y = 0.0
    for cap in top_captions:
        cframe = yield frame_fn(
            ctx,
            cap,
            used_w,
            None,
            cap.style["text-align"],
            cap.style["direction"],
            False,
        )
        cst = ctx.states[id(cap)]
        cap_bh = cst.bor_t + cst.pad_t + cst.content_h + cst.pad_b + cst.bor_b
        frame.subframes.append((cframe, ox + cst.mar_l, oy + cap_y + cst.mar_t))
        cap_y += cst.mar_t + cap_bh + cst.mar_b

    table_y_in_wrapper = cap_y
    table_box.border_box = Rect(ox, oy + table_y_in_wrapper, used_w, used_h)
    table_box.table_data = tdata
    frame.members.append(table_box)

    # Place row-group, row, and cell boxes + subframes.
    for g_box, gs, ge in group_ranges:
        gy = row_y[gs]
        gh = (row_y[ge - 1] + row_h[ge - 1]) - gy
        g_box.border_box = Rect(ox, oy + table_y_in_wrapper + gy, used_w, max(0.0, gh))
        frame.members.append(g_box)
        if ctx.record_pos and g_box.style["position"] == "relative":
            ctx.cb_info[id(g_box)] = (used_w, gh)

    for r_idx, gr in enumerate(grid_rows):
        gr.box.border_box = Rect(
            ox, oy + table_y_in_wrapper + row_y[r_idx], used_w, row_h[r_idx]
        )
        frame.members.append(gr.box)
        if ctx.record_pos and gr.box.style["position"] == "relative":
            ctx.cb_info[id(gr.box)] = (used_w, row_h[r_idx])

    for cell in all_cells:
        cx = ox + col_x[cell.col]
        cy = oy + table_y_in_wrapper + row_y[cell.row]
        frame.subframes.append((cell.frame, cx, cy))
        if cell.dy_align != 0.0:
            _shift_frame_contents_y(
                cell.frame,
                cell.dy_align,
                ctx.static_pos if ctx.record_pos else None,
            )

    if is_text and num_rows > 0 and num_cols > 0:
        grid_rects: dict[int, tuple[int, int, int, int]] = {}
        for cell in all_cells:
            c0 = cell.col
            c1 = min(num_cols, c0 + cell.colspan)
            r0 = cell.row
            r1 = min(num_rows, r0 + cell.rowspan)
            cx0 = round(col_x[c0] / cw_unit)
            cx1 = round((col_x[c1 - 1] + col_w[c1 - 1]) / cw_unit)
            ry0 = round(row_y[r0] / ch_unit)
            ry1 = round((row_y[r1 - 1] + row_h[r1 - 1]) / ch_unit)
            grid_rects[id(cell.box)] = (cx0, ry0, cx1, ry1)
        tdata.cell_grid_rects = grid_rects

    # Bottom captions.
    bot_y = table_y_in_wrapper + used_h
    for cap in bot_captions:
        cframe = yield frame_fn(
            ctx,
            cap,
            used_w,
            None,
            cap.style["text-align"],
            cap.style["direction"],
            False,
        )
        cst = ctx.states[id(cap)]
        cap_bh = cst.bor_t + cst.pad_t + cst.content_h + cst.pad_b + cst.bor_b
        frame.subframes.append((cframe, ox + cst.mar_l, oy + bot_y + cst.mar_t))
        bot_y += cst.mar_t + cap_bh + cst.mar_b

    # Direct abs-pos children of table/row-group/row.
    if ctx.record_pos and wrapper.has_abs_pos:
        for child in table_box.children:
            if child.is_abs_pos:
                ctx.static_pos[id(child)] = (ox, oy + table_y_in_wrapper)
                frame.abs_static.append(child)

    # Solve wrapper horizontal margins for block-level tables (CSS 2.2 §10.3.3 + §17.4).
    if not wrapper.is_inline_block and not wrapper.is_float and not wrapper.is_abs_pos:
        wstyle = wrapper.style
        avail_cb_w = (
            containing_w
            if containing_w is not None
            else (wst.mar_l + wst.content_w + wst.mar_r)
        )
        raw_ml = wstyle["margin-left"]
        raw_mr = wstyle["margin-right"]
        w_dir = wstyle["direction"]
        ml_auto = raw_ml == "auto"
        mr_auto = raw_mr == "auto"
        ml = (
            0.0
            if ml_auto
            else measurer.snap_inline(_resolve_length(raw_ml, avail_cb_w))
        )
        mr = (
            0.0
            if mr_auto
            else measurer.snap_inline(_resolve_length(raw_mr, avail_cb_w))
        )
        rem = avail_cb_w - used_w
        if ml_auto and mr_auto:
            if rem >= 0.0:
                ml = measurer.snap_inline(rem / 2.0)
                mr = rem - ml
            elif w_dir == "rtl":
                mr = 0.0
                ml = rem
            else:
                ml = 0.0
                mr = rem
        elif ml_auto:
            ml = rem - mr
        elif mr_auto:
            mr = rem - ml
        else:
            extra = rem - (ml + mr)
            if extra > 0.0 and wrapper.block_align is not None:
                if wrapper.block_align == "center":
                    half = measurer.snap_inline(extra / 2.0)
                    ml += half
                    mr += extra - half
                elif wrapper.block_align == "right":
                    ml += extra
                elif wrapper.block_align == "left":
                    mr += extra
            elif w_dir == "rtl":
                ml = rem - mr
            else:
                mr = rem - ml
        wst.mar_l = ml
        wst.mar_r = mr
        wrapper.margin = Edges(wst.mar_t, wst.mar_r, wst.mar_b, wst.mar_l)

    # Finalize wrapper state.
    wst.content_w = used_w
    wst.content_h = bot_y
    wst.self_collapsing = False
    wst.top_group = (wst.mar_t, 0.0) if wst.mar_t >= 0.0 else (0.0, -wst.mar_t)
    wst.bottom_group = (wst.mar_b, 0.0) if wst.mar_b >= 0.0 else (0.0, -wst.mar_b)
    wrapper.border_box = Rect(ox, oy, used_w, bot_y)

    if tdata.first_row_baseline is not None:
        bl = table_y_in_wrapper + tdata.first_row_baseline
        wst.first_line_baseline = bl
        wst.last_line_baseline = bl
        ctx.first_baselines[id(wrapper)] = bl
        ctx.last_baselines[id(wrapper)] = bl
    if wrapper.is_inline_block:
        if tdata.first_row_baseline is not None and wrapper.overflow_clip == 0:
            ctx.ib_baselines[id(wrapper)] = (
                wst.mar_t + table_y_in_wrapper + tdata.first_row_baseline
            )
        else:
            ctx.ib_baselines[id(wrapper)] = wst.mar_t + bot_y + wst.mar_b

    ctx.states[id(wrapper)] = wst
    return frame


def _shift_frame_contents_y(
    cframe: Any,
    dy: float,
    static_pos: dict[int, tuple[float, float]] | None = None,
) -> None:
    """Shift a cell's inner contents down by ``dy`` (subframes own inline-blocks)."""
    if dy == 0.0:
        return
    cframe.subframes = [(sf, sx, sy + dy) for sf, sx, sy in cframe.subframes]
    if static_pos is not None and cframe.abs_static:
        for ab in cframe.abs_static:
            sp = static_pos.get(id(ab))
            if sp is not None:
                static_pos[id(ab)] = (sp[0], sp[1] + dy)
    for m in cframe.members:
        if m is not cframe.root:
            rb = m.border_box
            m.border_box = Rect(rb.x, rb.y + dy, rb.width, rb.height)
        if isinstance(m, BlockBox):
            if m.marker is not None:
                mb = m.marker.border_box
                m.marker.border_box = Rect(mb.x, mb.y + dy, mb.width, mb.height)
            if m.lines:
                for line in m.lines:
                    lr = line.rect
                    line.rect = Rect(lr.x, lr.y + dy, lr.width, lr.height)
                    line.baseline += dy
                    for ibf in line.inline_boxes:
                        ir = ibf.rect
                        ibf.rect = Rect(ir.x, ir.y + dy, ir.width, ir.height)
                        ibf.baseline += dy
                    for frag in line.fragments:
                        fr = frag.rect
                        frag.rect = Rect(fr.x, fr.y + dy, fr.width, fr.height)
                        frag.baseline += dy
                        if isinstance(frag.box, ReplacedBox):
                            rb = frag.box.border_box
                            frag.box.border_box = Rect(
                                rb.x, rb.y + dy, rb.width, rb.height
                            )


def _solve_fixed_columns(
    col_specs: list[_ColSpec],
    first_row: _GridRow,
    num_cols: int,
    avail_cols: float,
    measurer: TextMeasurer,
) -> list[float]:
    """CSS 2.2 §17.5.2.1 fixed table layout column widths."""
    widths: list[float | None] = [None] * num_cols
    for sp in col_specs:
        cstyle = (
            sp.col_box.style
            if sp.col_box is not None
            else (sp.colgroup_box.style if sp.colgroup_box is not None else None)
        )
        if cstyle is None:
            continue
        w = _resolve_px_or_none(cstyle["width"], avail_cols, measurer, horizontal=True)
        if w is not None:
            for c in range(sp.start, min(num_cols, sp.start + sp.count)):
                widths[c] = w

    for cell in first_row.cells:
        w = _resolve_px_or_none(
            cell.box.style["width"], avail_cols, measurer, horizontal=True
        )
        if w is not None:
            if cell.box.style["box-sizing"] != "border-box":
                w += cell.pad_l + cell.pad_r + cell.bor_l + cell.bor_r
            per = w / max(1, cell.colspan)
            for c in range(cell.col, min(num_cols, cell.col + cell.colspan)):
                if widths[c] is None:
                    widths[c] = per

    auto_cols = [c for c in range(num_cols) if widths[c] is None]
    fixed_sum = sum(w for w in widths if w is not None)
    out = [0.0] * num_cols
    if auto_cols:
        rem = max(0.0, avail_cols - fixed_sum)
        share = rem / len(auto_cols)
        for c in range(num_cols):
            out[c] = share if widths[c] is None else float(widths[c])  # type: ignore[arg-type]
    else:
        for c in range(num_cols):
            out[c] = float(widths[c])  # type: ignore[arg-type]
        if fixed_sum < avail_cols and num_cols > 0:
            extra = avail_cols - fixed_sum
            if fixed_sum > 0.0:
                for c in range(num_cols):
                    out[c] += extra * (out[c] / fixed_sum)
            else:
                share = extra / num_cols
                for c in range(num_cols):
                    out[c] += share
    return out


def _distribute_auto_columns(
    col_min: list[float],
    col_max: list[float],
    col_pct: list[float],
    col_fixed: list[bool],
    avail_cols: float,
    measurer: TextMeasurer,
) -> list[float]:
    """Distribute ``avail_cols`` across columns per CSS Tables 3 / browser rules."""
    n = len(col_min)
    col_w = list(col_min)
    extra = avail_cols - sum(col_w)
    if extra <= 0.0 or n == 0:
        return col_w

    # 1. Percentage columns first (capped at 100% total).
    pct_cols = [c for c in range(n) if col_pct[c] > 0.0]
    if pct_cols:
        rem_pct = 100.0
        pct_wants: list[tuple[int, float]] = []
        for c in pct_cols:
            p = min(col_pct[c], rem_pct)
            rem_pct = max(0.0, rem_pct - p)
            target = max(col_w[c], avail_cols * (p / 100.0))
            if target > col_w[c]:
                pct_wants.append((c, target - col_w[c]))
        total_pct_want = sum(d for _, d in pct_wants)
        if total_pct_want > 0.0:
            scale = min(1.0, extra / total_pct_want)
            for c, d in pct_wants:
                add = d * scale
                col_w[c] += add
                extra -= add

    if extra <= 1e-9:
        return col_w

    # 2. Grow non-percentage columns toward col_max.
    non_pct = [c for c in range(n) if col_pct[c] <= 0.0]
    needs = [max(0.0, col_max[c] - col_w[c]) for c in non_pct]
    total_need = sum(needs)
    if total_need > 0.0:
        if extra <= total_need:
            for c, need in zip(non_pct, needs, strict=False):
                col_w[c] += extra * (need / total_need)
            return col_w
        for c, need in zip(non_pct, needs, strict=False):
            col_w[c] += need
        extra -= total_need

    if extra <= 1e-9:
        return col_w

    # 3. Remaining extra: auto columns first, then fixed columns, then pct columns.
    auto_cols = [c for c in non_pct if not col_fixed[c]]
    if auto_cols:
        w_sum = sum(col_max[c] for c in auto_cols)
        if w_sum > 0.0:
            for c in auto_cols:
                col_w[c] += extra * (col_max[c] / w_sum)
        else:
            share = extra / len(auto_cols)
            for c in auto_cols:
                col_w[c] += share
    elif non_pct:
        w_sum = sum(col_max[c] for c in non_pct)
        if w_sum > 0.0:
            for c in non_pct:
                col_w[c] += extra * (col_max[c] / w_sum)
        else:
            share = extra / len(non_pct)
            for c in non_pct:
                col_w[c] += share
    else:
        p_sum = sum(col_pct[c] for c in pct_cols)
        if p_sum > 0.0:
            for c in pct_cols:
                col_w[c] += extra * (col_pct[c] / p_sum)
        else:
            share = extra / n
            for c in range(n):
                col_w[c] += share

    return col_w


def _populate_collapsed_segment_coords(
    tdata: TableLayoutData,
    col_x: list[float],
    col_w: list[float],
    row_y: list[float],
    row_h: list[float],
    t_bor_l: float,
    t_bor_t: float,
    t_bor_r: float,
    t_bor_b: float,
    used_w: float,
    used_h: float,
    *,
    is_text: bool,
    cw: float,
    ch: float,
    v_lines: set[int] | None = None,
) -> None:
    """Fill in local CSS px and cell-grid coordinates on ``tdata.collapsed_borders``."""
    num_cols = tdata.num_cols
    num_rows = tdata.num_rows

    def _col_line_x(c_line: int) -> float:
        if c_line <= 0:
            return t_bor_l * 0.5
        if c_line >= num_cols:
            return used_w - t_bor_r * 0.5
        return (col_x[c_line - 1] + col_w[c_line - 1] + col_x[c_line]) * 0.5

    def _row_line_y(r_line: int) -> float:
        if r_line <= 0:
            return t_bor_t * 0.5
        if r_line >= num_rows:
            return used_h - t_bor_b * 0.5
        return (row_y[r_line - 1] + row_h[r_line - 1] + row_y[r_line]) * 0.5

    if is_text:
        for seg in tdata.collapsed_borders:
            if seg.is_horizontal:
                r_cell = (
                    0
                    if seg.r0 == 0
                    else round(row_y[seg.r0 - 1] / ch + row_h[seg.r0 - 1] / ch)
                )
                c_a = 0 if seg.c0 == 0 else round(col_x[seg.c0] / cw) - 1
                c_b = (
                    round(used_w / cw) - 1
                    if seg.c1 >= num_cols
                    else round((col_x[seg.c1 - 1] + col_w[seg.c1 - 1]) / cw)
                    - (0 if (v_lines is None or seg.c1 in v_lines) else 1)
                )
                seg.r0 = r_cell
                seg.r1 = r_cell
                seg.c0 = max(0, c_a)
                seg.c1 = max(seg.c0, c_b)
                seg.x0 = seg.c0 * cw
                seg.x1 = (seg.c1 + 1) * cw
                seg.y0 = r_cell * ch
                seg.y1 = (r_cell + 1) * ch
            else:
                c_cell = (
                    0
                    if seg.c0 == 0
                    else round(col_x[seg.c0 - 1] / cw + col_w[seg.c0 - 1] / cw)
                )
                r_a = 0 if seg.r0 == 0 else round(row_y[seg.r0] / ch) - 1
                r_b = (
                    round(used_h / ch) - 1
                    if seg.r1 >= num_rows
                    else round((row_y[seg.r1 - 1] + row_h[seg.r1 - 1]) / ch)
                )
                seg.c0 = c_cell
                seg.c1 = c_cell
                seg.r0 = max(0, r_a)
                seg.r1 = max(seg.r0, r_b)
                seg.x0 = c_cell * cw
                seg.x1 = (c_cell + 1) * cw
                seg.y0 = seg.r0 * ch
                seg.y1 = (seg.r1 + 1) * ch
    else:
        for seg in tdata.collapsed_borders:
            if seg.is_horizontal:
                y = _row_line_y(seg.r0)
                x0 = 0.0 if seg.c0 == 0 else _col_line_x(seg.c0)
                x1 = used_w if seg.c1 >= num_cols else _col_line_x(seg.c1)
                seg.x0, seg.y0, seg.x1, seg.y1 = x0, y, x1, y
            else:
                x = _col_line_x(seg.c0)
                y0 = 0.0 if seg.r0 == 0 else _row_line_y(seg.r0)
                y1 = used_h if seg.r1 >= num_rows else _row_line_y(seg.r1)
                seg.x0, seg.y0, seg.x1, seg.y1 = x, y0, x, y1


def _record_bg_layers(
    tdata: TableLayoutData,
    col_specs: list[_ColSpec],
    grid_rows: list[_GridRow],
    group_ranges: list[tuple[BlockBox, int, int]],
    col_x: list[float],
    col_w: list[float],
    row_y: list[float],
    row_h: list[float],
) -> None:
    """Record bounding rects (local to table_box) for colgroups, cols, rowgroups, rows."""
    num_cols = tdata.num_cols
    y_top = row_y[0]
    y_bot = row_y[-1] + row_h[-1]
    x_left = col_x[0]
    x_right = col_x[-1] + col_w[-1]

    seen_cg: set[int] = set()
    for sp in col_specs:
        if sp.colgroup_box is not None and id(sp.colgroup_box) not in seen_cg:
            cg = sp.colgroup_box
            seen_cg.add(id(cg))
            if _has_visible_bg(cg.style):
                c0 = min(sp.start, num_cols - 1)
                c1 = min(num_cols, sp.start + sp.count)
                if c1 > c0:
                    rx = col_x[c0]
                    rw = (col_x[c1 - 1] + col_w[c1 - 1]) - rx
                    tdata.bg_layers.append(
                        TableBgLayer(
                            cg, "colgroup", c0, c1, Rect(rx, y_top, rw, y_bot - y_top)
                        )
                    )
        if sp.col_box is not None and _has_visible_bg(sp.col_box.style):
            c0 = min(sp.start, num_cols - 1)
            c1 = min(num_cols, sp.start + sp.count)
            if c1 > c0:
                rx = col_x[c0]
                rw = (col_x[c1 - 1] + col_w[c1 - 1]) - rx
                tdata.bg_layers.append(
                    TableBgLayer(
                        sp.col_box, "col", c0, c1, Rect(rx, y_top, rw, y_bot - y_top)
                    )
                )

    for g_box, gs, ge in group_ranges:
        if _has_visible_bg(g_box.style) and ge > gs:
            ry = row_y[gs]
            rh = (row_y[ge - 1] + row_h[ge - 1]) - ry
            tdata.bg_layers.append(
                TableBgLayer(
                    g_box, "rowgroup", gs, ge, Rect(x_left, ry, x_right - x_left, rh)
                )
            )

    for r_idx, gr in enumerate(grid_rows):
        if not gr.collapsed and _has_visible_bg(gr.box.style):
            tdata.bg_layers.append(
                TableBgLayer(
                    gr.box,
                    "row",
                    r_idx,
                    r_idx + 1,
                    Rect(x_left, row_y[r_idx], x_right - x_left, row_h[r_idx]),
                )
            )
