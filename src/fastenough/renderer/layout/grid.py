"""CSS Grid Layout Module Level 2 (with Box Alignment 3)."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from operator import itemgetter
from typing import Any

from ...css import values
from ..boxes import (
    BlockBox,
    Box,
    ReplacedBox,
    container_size_axes,
    effective_replaced_natural,
)
from ..fonts.metrics import TextMeasurer
from ..geometry import Edges, Rect
from ._lengths import has_percentage
from ._ratio import style_ratio
from .flex import (
    _clamp,
    _measure_item,
    _parse_alignment,
    _resolve_gap,
    _resolve_length,
    _resolve_size_kw_or_len,
    _sanitize,
    compute_alignment_offset,
    distribute_alignment,
)
from .intrinsic import IntrinsicSizes, compute_intrinsic_sizes, fieldset_min_width
from .replaced import compute_replaced_size

MAX_GRID_TRACKS = 10_000
_BY_START = itemgetter(0)
_BY_END = itemgetter(1)
MIN_GRID_LINE = -10_000
MAX_GRID_LINE = 10_000
_SCROLL_OVERFLOWS = frozenset({"hidden", "scroll", "auto"})


def _clamp_int(val: int, lo: int, hi: int) -> int:
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def _resolve_int(val: Any, default: int = 1) -> int:
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, values.Calc):
        res = float(val.resolve(0.0))
        if not math.isfinite(res):
            return MAX_GRID_LINE if res > 0 else MIN_GRID_LINE
        if res > MAX_GRID_LINE:
            return MAX_GRID_LINE
        if res < MIN_GRID_LINE:
            return MIN_GRID_LINE
        return round(res)
    return default


@dataclass(slots=True)
class _TrackDef:
    size: Any
    is_auto_fit: bool = False


@dataclass(slots=True)
class _GridPlacement:
    item: Box
    row_start: int
    row_end: int
    col_start: int
    col_end: int


@dataclass(slots=True)
class _GridGeometry:
    """Finalized track positions and explicit-grid metadata for abspos children."""

    col_starts: list[float]
    col_ends: list[float]
    row_starts: list[float]
    row_ends: list[float]
    explicit_col_offset: int
    explicit_row_offset: int
    explicit_col_count: int
    explicit_row_count: int
    col_line_names: list[tuple[str, ...]]
    row_line_names: list[tuple[str, ...]]
    areas: dict[str, tuple[int, int, int, int]]
    direction: str


def _parse_grid_areas(
    raw_areas: Any,
) -> tuple[dict[str, tuple[int, int, int, int]], int, int]:
    """Parse ``grid-template-areas`` into ``(areas_dict, rows, cols)``."""
    if raw_areas == "none" or not isinstance(raw_areas, tuple) or not raw_areas:
        return {}, 0, 0
    bounds: dict[str, list[int]] = {}
    num_rows = len(raw_areas)
    num_cols = 0
    for r, row_str in enumerate(raw_areas):
        tokens = row_str.split()
        if r == 0:
            num_cols = len(tokens)
        for c, tok in enumerate(tokens):
            if tok == ".":
                continue
            b = bounds.get(tok)
            if b is None:
                bounds[tok] = [r, r + 1, c, c + 1]
            else:
                b[1] = max(b[1], r + 1)
                b[2] = min(b[2], c)
                b[3] = max(b[3], c + 1)
    areas = {k: (v[0], v[1], v[2], v[3]) for k, v in bounds.items()}
    return areas, num_rows, num_cols


def _auto_repeat_track_size(
    track: Any,
    avail_size: float | None,
    measurer: TextMeasurer,
    *,
    horizontal: bool,
) -> float:
    """Return the hypothetical fixed size of a track for ``auto-fill``/``auto-fit`` (§7.2.3.2)."""
    if isinstance(track, values.TrackMinMax):
        a = _auto_repeat_track_size(
            track.min, avail_size, measurer, horizontal=horizontal
        )
        if a > 0.0 or _is_fixed_track_fn(track.min, avail_size):
            return a
        return _auto_repeat_track_size(
            track.max, avail_size, measurer, horizontal=horizontal
        )
    if isinstance(track, values.TrackFitContent):
        return _resolve_track_fixed_px(
            track.limit, avail_size, measurer, horizontal=horizontal
        )
    return _resolve_track_fixed_px(track, avail_size, measurer, horizontal=horizontal)


def _is_fixed_track_fn(fn: Any, basis: float | None) -> bool:
    if isinstance(fn, (int, float)):
        return True
    if isinstance(fn, values.Percentage):
        return basis is not None
    if isinstance(fn, values.Calc):
        return (basis is not None) or not has_percentage(fn)
    return False


def _resolve_track_fixed_px(
    fn: Any,
    basis: float | None,
    measurer: TextMeasurer,
    *,
    horizontal: bool,
) -> float:
    if isinstance(fn, (int, float)):
        px = max(0.0, _sanitize(float(fn)))
        return measurer.snap_inline(px) if horizontal else measurer.snap_block(px)
    if isinstance(fn, values.Percentage):
        if basis is None:
            return 0.0
        px = max(0.0, _sanitize(basis * fn.value / 100.0))
        return measurer.snap_inline(px) if horizontal else measurer.snap_block(px)
    if isinstance(fn, values.Calc):
        if has_percentage(fn) and basis is None:
            return 0.0
        px = max(0.0, _sanitize(float(fn.resolve(basis or 0.0))))
        return measurer.snap_inline(px) if horizontal else measurer.snap_block(px)
    return 0.0


def _compute_auto_repeat_count(
    track_list: values.GridTrackList,
    repeat_idx: int,
    avail_size: float | None,
    gap: float,
    measurer: TextMeasurer,
    *,
    horizontal: bool,
) -> int:
    """Compute repetition count for ``auto-fill`` / ``auto-fit`` (§7.2.3.2)."""
    rep_entry = track_list.tracks[repeat_idx]
    assert isinstance(rep_entry, values.TrackRepeat)
    inner = rep_entry.tracks
    assert isinstance(inner, values.GridTrackList)
    rep_len = len(inner.tracks)
    if rep_len <= 0:
        return 1
    if avail_size is None:
        return 1

    non_rep_sum = 0.0
    non_rep_count = 0
    for i, t in enumerate(track_list.tracks):
        if i == repeat_idx:
            continue
        if isinstance(t, values.TrackRepeat):
            cnt = _clamp_int(_resolve_int(t.count, 1), 1, MAX_GRID_TRACKS)
            sub = t.tracks
            assert isinstance(sub, values.GridTrackList)
            sub_sum = sum(
                _auto_repeat_track_size(st, avail_size, measurer, horizontal=horizontal)
                for st in sub.tracks
            )
            non_rep_sum += cnt * sub_sum
            non_rep_count += cnt * len(sub.tracks)
        else:
            non_rep_sum += _auto_repeat_track_size(
                t, avail_size, measurer, horizontal=horizontal
            )
            non_rep_count += 1

    rep_unit = sum(
        _auto_repeat_track_size(st, avail_size, measurer, horizontal=horizontal)
        for st in inner.tracks
    )
    step = rep_unit + gap * rep_len
    if step <= 0.0:
        return 1
    rem = avail_size - non_rep_sum - gap * max(0, non_rep_count - 1)
    if non_rep_count > 0:
        rem -= gap
    # Space for N reps: N * rep_unit + (N * rep_len - 1) * gap <= rem
    # => N * (rep_unit + rep_len * gap) <= rem + gap
    raw_n = math.floor((rem + gap + 1e-9) / step)
    if raw_n < 1:
        return 1
    return min(int(raw_n), MAX_GRID_TRACKS)


def _expand_track_list(
    raw_list: Any,
    area_count: int,
    areas: dict[str, tuple[int, int, int, int]],
    *,
    is_row: bool,
    avail_for_repeat: float | None,
    gap: float,
    measurer: TextMeasurer,
) -> tuple[list[_TrackDef], list[tuple[str, ...]]]:
    """Expand a ``grid-template-rows``/``-columns`` value into tracks and line names."""
    tracks: list[_TrackDef] = []
    line_names: list[list[str]] = [[]]

    if isinstance(raw_list, values.GridTrackList):
        line_names[0].extend(raw_list.line_names[0])
        for i, entry in enumerate(raw_list.tracks):
            if isinstance(entry, values.TrackRepeat):
                inner = entry.tracks
                assert isinstance(inner, values.GridTrackList)
                is_auto_fit = entry.count == "auto-fit"
                if entry.count in ("auto-fill", "auto-fit"):
                    rep = _compute_auto_repeat_count(
                        raw_list,
                        i,
                        avail_for_repeat,
                        gap,
                        measurer,
                        horizontal=not is_row,
                    )
                else:
                    rep = _clamp_int(_resolve_int(entry.count, 1), 1, MAX_GRID_TRACKS)
                inner_len = len(inner.tracks)
                max_reps = (
                    max(0, (MAX_GRID_TRACKS - len(tracks)) // inner_len)
                    if inner_len > 0
                    else 0
                )
                rep = min(rep, max_reps)
                for _ in range(rep):
                    line_names[-1].extend(inner.line_names[0])
                    for j, sub_t in enumerate(inner.tracks):
                        tracks.append(_TrackDef(sub_t, is_auto_fit=is_auto_fit))
                        line_names.append(list(inner.line_names[j + 1]))
                line_names[-1].extend(raw_list.line_names[i + 1])
            else:
                if len(tracks) < MAX_GRID_TRACKS:
                    tracks.append(_TrackDef(entry))
                    line_names.append(list(raw_list.line_names[i + 1]))

    while len(tracks) < min(area_count, MAX_GRID_TRACKS):
        tracks.append(_TrackDef("auto"))
        line_names.append([])

    for area_name, (r0, r1, c0, c1) in areas.items():
        s_idx, e_idx = (r0, r1) if is_row else (c0, c1)
        if 0 <= s_idx < len(line_names):
            line_names[s_idx].append(f"{area_name}-start")
        if 0 <= e_idx < len(line_names):
            line_names[e_idx].append(f"{area_name}-end")

    return tracks, [tuple(names) for names in line_names]


def _build_line_name_index(
    line_names: list[tuple[str, ...]],
) -> dict[str, list[int]]:
    idx: dict[str, list[int]] = {}
    for i, names in enumerate(line_names):
        for name in names:
            lst = idx.get(name)
            if lst is None:
                idx[name] = [i]
            else:
                lst.append(i)
    return idx


def _resolve_definite_line(
    spec: values.GridLine,
    explicit_count: int,
    name_index: dict[str, list[int]],
    *,
    is_start: bool,
) -> int:
    """Resolve a non-auto, non-span ``GridLine`` to a 0-based line index."""
    ident = spec.ident
    integer = spec.integer

    if ident is None:
        n = _clamp_int(_resolve_int(integer, 1), MIN_GRID_LINE, MAX_GRID_LINE)
        if n > 0:
            return n - 1
        if n < 0:
            return explicit_count + 1 + n
        return 0

    if integer is None:
        suffix = "-start" if is_start else "-end"
        area_matches = name_index.get(ident + suffix)
        if area_matches:
            return area_matches[0]
        n = 1
    else:
        n = _clamp_int(_resolve_int(integer, 1), MIN_GRID_LINE, MAX_GRID_LINE)
        if n == 0:
            n = 1

    matches = name_index.get(ident) or ()
    if n > 0:
        if n <= len(matches):
            return matches[n - 1]
        return explicit_count + (n - len(matches))
    abs_n = -n
    if abs_n <= len(matches):
        return matches[len(matches) - abs_n]
    return -(abs_n - len(matches))


def _resolve_span_from_opposite(
    spec: values.GridLine,
    opp_line: int,
    explicit_count: int,
    name_index: dict[str, list[int]],
    *,
    search_endward: bool,
) -> int:
    """Resolve a ``span`` ``GridLine`` relative to a definite opposite line."""
    n = (
        _clamp_int(_resolve_int(spec.integer, 1), 1, MAX_GRID_TRACKS)
        if spec.integer is not None
        else 1
    )
    ident = spec.ident
    if ident is None:
        return opp_line + n if search_endward else opp_line - n

    matches = name_index.get(ident) or ()
    if search_endward:
        after = [m for m in matches if m > opp_line]
        if n <= len(after):
            return after[n - 1]
        rem = n - len(after)
        base = max(opp_line, explicit_count)
        return base + rem
    before = [m for m in matches if m < opp_line]
    if n <= len(before):
        return before[len(before) - n]
    rem = n - len(before)
    base = min(opp_line, 0)
    return base - rem


def _resolve_item_axis(
    start_val: Any,
    end_val: Any,
    explicit_count: int,
    name_index: dict[str, list[int]],
) -> tuple[int | None, int | None, int]:
    """Resolve one axis of a grid item's placement (§8.3).

    Returns ``(start_line, end_line, span)`` where lines are 0-based relative
    to explicit line 1, or ``None`` if the axis is auto-placed.
    """
    s_is_line = isinstance(start_val, values.GridLine)
    e_is_line = isinstance(end_val, values.GridLine)
    s_span = s_is_line and start_val.span
    e_span = e_is_line and end_val.span

    # Both span -> ignore end line (§8.3).
    if s_span and e_span:
        e_is_line = False
        e_span = False

    s_def = s_is_line and not s_span
    e_def = e_is_line and not e_span

    if s_def and e_def:
        s_idx = _resolve_definite_line(
            start_val, explicit_count, name_index, is_start=True
        )
        e_idx = _resolve_definite_line(
            end_val, explicit_count, name_index, is_start=False
        )
        if e_idx < s_idx:
            s_idx, e_idx = e_idx, s_idx
        elif e_idx == s_idx:
            e_idx = s_idx + 1
        span = min(MAX_GRID_TRACKS, e_idx - s_idx)
        return s_idx, s_idx + span, span

    if s_def:
        s_idx = _resolve_definite_line(
            start_val, explicit_count, name_index, is_start=True
        )
        if e_span:
            e_idx = _resolve_span_from_opposite(
                end_val, s_idx, explicit_count, name_index, search_endward=True
            )
            if e_idx <= s_idx:
                e_idx = s_idx + 1
        else:
            e_idx = s_idx + 1
        span = min(MAX_GRID_TRACKS, e_idx - s_idx)
        return s_idx, s_idx + span, span

    if e_def:
        e_idx = _resolve_definite_line(
            end_val, explicit_count, name_index, is_start=False
        )
        if s_span:
            s_idx = _resolve_span_from_opposite(
                start_val, e_idx, explicit_count, name_index, search_endward=False
            )
            if s_idx >= e_idx:
                s_idx = e_idx - 1
        else:
            s_idx = e_idx - 1
        span = min(MAX_GRID_TRACKS, e_idx - s_idx)
        return e_idx - span, e_idx, span

    # Neither line is definite -> auto-placed with span.
    span = 1
    if s_span and start_val.integer is not None:
        span = _clamp_int(_resolve_int(start_val.integer, 1), 1, MAX_GRID_TRACKS)
    elif e_span and end_val.integer is not None:
        span = _clamp_int(_resolve_int(end_val.integer, 1), 1, MAX_GRID_TRACKS)
    return None, None, span


class _OccupancyGrid:
    """Sparse occupancy structure for grid auto-placement (§8.5).

    The primary axis is stored as breakpoints: segment ``i`` covers primary
    lines ``[bp[i], bp[i + 1])`` and holds a sorted list of disjoint merged
    secondary intervals ``(s0, s1, p1)``, where ``p1`` is the smallest primary
    end of the rects merged into the interval. Every rect boundary is a
    breakpoint, so a rect covers whole segments. Memory is O(items) and a
    query or mark costs the number of segments in the primary range, not the
    span in lines (so ``grid-row: span 10000`` is as cheap as ``span 1``).
    ``p1`` lets a failed search jump past the area that blocked it.
    """

    __slots__ = ("_bp", "_first_free_def", "_first_free_p", "_first_free_s", "_segs")

    def __init__(self) -> None:
        self._bp: list[int] = [-(1 << 40)]
        self._segs: list[list[tuple[int, int, int]]] = [[]]
        self._first_free_p: dict[tuple[int, int], int] = {}
        self._first_free_s: dict[tuple[int, int, int], int] = {}
        self._first_free_def: dict[tuple[int, int, int], int] = {}

    def _split(self, x: int) -> int:
        bp = self._bp
        i = bisect_left(bp, x)
        if i < len(bp) and bp[i] == x:
            return i
        bp.insert(i, x)
        self._segs.insert(i, list(self._segs[i - 1]))
        return i

    def mark(self, p0: int, p1: int, s0: int, s1: int) -> None:
        i0 = self._split(p0)
        i1 = self._split(p1)
        segs = self._segs
        for i in range(i0, i1):
            lst = segs[i]
            lo = bisect_left(lst, s0, key=_BY_END)
            hi = bisect_right(lst, s1, key=_BY_START)
            a, b, e = s0, s1, p1
            if lo < hi:
                a = min(a, lst[lo][0])
                b = max(b, lst[hi - 1][1])
                for k in range(lo, hi):
                    e = min(e, lst[k][2])
            lst[lo:hi] = [(a, b, e)]

    def conflict(self, p0: int, p1: int, s0: int, s1: int) -> tuple[int, int] | None:
        """Return ``(max s end, min p end)`` of the occupied areas overlapping
        the candidate ``[p0, p1) x [s0, s1)``, or ``None`` if it is free."""
        bp = self._bp
        segs = self._segs
        i = bisect_right(bp, p0) - 1
        n = len(bp)
        max_end = -1
        min_p1 = 0
        found = False
        while i < n and bp[i] < p1:
            lst = segs[i]
            if lst:
                k = bisect_right(lst, s0, key=_BY_END)
                m = len(lst)
                while k < m and lst[k][0] < s1:
                    _, b, e = lst[k]
                    if not found:
                        found = True
                        max_end = b
                        min_p1 = e
                    else:
                        max_end = max(max_end, b)
                        min_p1 = min(min_p1, e)
                    k += 1
            i += 1
        return (max_end, min_p1) if found else None

    def find_fit_in_primary(
        self, p0: int, p_span: int, s_start: int, s_span: int, s_limit: int
    ) -> tuple[int | None, int]:
        """Find the smallest ``s >= s_start`` with ``s + s_span <= s_limit`` where
        the area is free. Returns ``(s or None, skip_p)``; when ``s`` is ``None``,
        no start line below ``skip_p`` can fit either (``skip_p`` is ``p0 + 1`` if
        nothing blocked the search)."""
        s = s_start
        p1 = p0 + p_span
        skip = None
        while s + s_span <= s_limit:
            c = self.conflict(p0, p1, s, s + s_span)
            if c is None:
                return s, p0 + 1
            s = c[0]
            if skip is None or c[1] < skip:
                skip = c[1]
        return None, max(p0 + 1, skip if skip is not None else 0)

    def find_next_fit(
        self,
        p_start: int,
        s_start: int,
        sec_min: int,
        p_span: int,
        s_span: int,
        s_limit: int,
        *,
        dense: bool,
    ) -> tuple[int, int]:
        """Find ``(p, s)`` starting from ``(p_start, s_start)``."""
        if dense:
            p = max(p_start, self._first_free_p.get((p_span, s_span), p_start))
            s = sec_min
        else:
            p = p_start
            s = s_start

        while True:
            found_s, skip = self.find_fit_in_primary(p, p_span, s, s_span, s_limit)
            if found_s is not None:
                if dense:
                    self._first_free_p[(p_span, s_span)] = p
                return p, found_s
            # A search that started at ``sec_min`` failed at every line below
            # ``skip``, since the areas that blocked it still overlap.
            p = skip if s == sec_min else p + 1
            s = sec_min

    def find_free_primary(self, p_start: int, p_span: int, s0: int, s1: int) -> int:
        """Smallest ``p >= p_start`` where ``[p, p + p_span) x [s0, s1)`` is free."""
        p = p_start
        while True:
            c = self.conflict(p, p + p_span, s0, s1)
            if c is None:
                return p
            p = max(p + 1, c[1])


def _auto_place_items(
    items: list[Box],
    explicit_rows: int,
    explicit_cols: int,
    row_name_idx: dict[str, list[int]],
    col_name_idx: dict[str, list[int]],
    auto_flow: str,
) -> tuple[list[_GridPlacement], int, int, int, int]:
    """Run CSS Grid §8.5 placement on ``items``.

    Returns ``(placements, min_row, max_row, min_col, max_col)`` where
    ``min_row``/``min_col`` <= 0 and ``max_row``/``max_col`` >= explicit count.
    """
    is_col_flow = auto_flow.startswith("column")
    dense = "dense" in auto_flow

    resolved: list[
        tuple[Box, int | None, int | None, int, int | None, int | None, int]
    ] = []
    for item in items:
        ist = item.style
        r0, r1, r_span = _resolve_item_axis(
            ist["grid-row-start"], ist["grid-row-end"], explicit_rows, row_name_idx
        )
        c0, c1, c_span = _resolve_item_axis(
            ist["grid-column-start"],
            ist["grid-column-end"],
            explicit_cols,
            col_name_idx,
        )
        resolved.append((item, r0, r1, r_span, c0, c1, c_span))

    occ = _OccupancyGrid()
    placed: list[_GridPlacement | None] = [None] * len(items)

    # Track min/max bounds seen so far.
    min_r = 0
    max_r = explicit_rows
    min_c = 0
    max_c = explicit_cols
    max_auto_sec_span = 1

    primary_locked: list[int] = []
    remaining: list[int] = []

    # Step 1: Items with definite positions on both axes.
    for idx, (item, r0, r1, r_span, c0, c1, c_span) in enumerate(resolved):
        if r0 is not None and c0 is not None:
            assert r1 is not None
            assert c1 is not None
            placed[idx] = _GridPlacement(item, r0, r1, c0, c1)
            if is_col_flow:
                occ.mark(c0, c1, r0, r1)
            else:
                occ.mark(r0, r1, c0, c1)
            min_r = min(min_r, r0)
            max_r = max(max_r, r1)
            min_c = min(min_c, c0)
            max_c = max(max_c, c1)
        else:
            is_prim_def = (c0 is not None) if is_col_flow else (r0 is not None)
            if is_prim_def:
                primary_locked.append(idx)
            else:
                remaining.append(idx)
                sec_span = r_span if is_col_flow else c_span
                max_auto_sec_span = max(max_auto_sec_span, sec_span)

    # Step 2: Items locked to a primary-axis position.
    prim_cursors: dict[int, int] = {}
    for idx in primary_locked:
        item, r0, r1, r_span, c0, c1, c_span = resolved[idx]
        if is_col_flow:
            assert c0 is not None
            assert c1 is not None
            p0, p_span, s_span = c0, c_span, r_span
        else:
            assert r0 is not None
            assert r1 is not None
            p0, p_span, s_span = r0, r_span, c_span
        hint_key = (p0, p_span, s_span)
        s_start = (
            occ._first_free_s.get(hint_key, 0) if dense else prim_cursors.get(p0, 0)
        )
        found_s, _ = occ.find_fit_in_primary(
            p0, p_span, s_start, s_span, MAX_GRID_TRACKS
        )
        if found_s is None:
            # The clamped grid is full: overlap at its last possible position.
            s0 = max(0, MAX_GRID_TRACKS - s_span)
        else:
            s0 = found_s
            if dense:
                occ._first_free_s[hint_key] = s0
        s1 = s0 + s_span
        occ.mark(p0, p0 + p_span, s0, s1)
        if not dense:
            prim_cursors[p0] = s1
        if is_col_flow:
            placed[idx] = _GridPlacement(item, s0, s1, p0, p0 + p_span)
            min_r = min(min_r, s0)
            max_r = max(max_r, s1)
            min_c = min(min_c, p0)
            max_c = max(max_c, p0 + p_span)
        else:
            placed[idx] = _GridPlacement(item, p0, p0 + p_span, s0, s1)
            min_r = min(min_r, p0)
            max_r = max(max_r, p0 + p_span)
            min_c = min(min_c, s0)
            max_c = max(max_c, s1)

    # Step 3: Determine implicit secondary-axis width.
    for idx in remaining:
        _, r0, r1, _, c0, c1, _ = resolved[idx]
        if is_col_flow and r0 is not None and r1 is not None:
            min_r = min(min_r, r0)
            max_r = max(max_r, r1)
        elif not is_col_flow and c0 is not None and c1 is not None:
            min_c = min(min_c, c0)
            max_c = max(max_c, c1)

    sec_min = min_r if is_col_flow else min_c
    sec_max = max_r if is_col_flow else max_c
    sec_limit = max(sec_max, sec_min + max_auto_sec_span)

    # Step 4: Place remaining items.
    cursor_p = 0
    cursor_s = sec_min
    for idx in remaining:
        item, r0, r1, r_span, c0, c1, c_span = resolved[idx]
        if is_col_flow:
            p_span = c_span
            s_def, s1_def, s_span = r0, r1, r_span
        else:
            p_span = r_span
            s_def, s1_def, s_span = c0, c1, c_span

        prim_lo = min_c if is_col_flow else min_r
        p_hi = max(prim_lo, prim_lo + MAX_GRID_TRACKS - p_span)
        if s_def is not None and s1_def is not None:
            if dense:
                def_key = (p_span, s_def, s1_def)
                p = occ.find_free_primary(
                    occ._first_free_def.get(def_key, 0), p_span, s_def, s1_def
                )
                occ._first_free_def[def_key] = p
            else:
                p = cursor_p + 1 if s_def < cursor_s else cursor_p
                p = occ.find_free_primary(p, p_span, s_def, s1_def)
            p = min(p, p_hi)
            occ.mark(p, p + p_span, s_def, s1_def)
            if not dense:
                cursor_p = p
                cursor_s = s1_def
            p0, p1, s0, s1 = p, p + p_span, s_def, s1_def
        else:
            p_start = 0 if dense else cursor_p
            s_start = sec_min if dense else cursor_s
            p, s0 = occ.find_next_fit(
                p_start, s_start, sec_min, p_span, s_span, sec_limit, dense=dense
            )
            p = min(p, p_hi)
            p0, p1 = p, p + p_span
            s1 = s0 + s_span
            occ.mark(p0, p1, s0, s1)
            if not dense:
                cursor_p = p0
                cursor_s = s1

        if is_col_flow:
            placed[idx] = _GridPlacement(item, s0, s1, p0, p1)
            min_r = min(min_r, s0)
            max_r = max(max_r, s1)
            min_c = min(min_c, p0)
            max_c = max(max_c, p1)
        else:
            placed[idx] = _GridPlacement(item, p0, p1, s0, s1)
            min_r = min(min_r, p0)
            max_r = max(max_r, p1)
            min_c = min(min_c, s0)
            max_c = max(max_c, s1)

    # Normalize coordinates to [0, MAX_GRID_TRACKS] and clamp.
    total_rows = min(MAX_GRID_TRACKS, max(explicit_rows, max_r) - min_r)
    total_cols = min(MAX_GRID_TRACKS, max(explicit_cols, max_c) - min_c)
    out: list[_GridPlacement] = []
    for p_item in placed:
        assert p_item is not None
        rs = _clamp_int(p_item.row_start - min_r, 0, max(0, total_rows - 1))
        re = _clamp_int(p_item.row_end - min_r, rs + 1, max(1, total_rows))
        cs = _clamp_int(p_item.col_start - min_c, 0, max(0, total_cols - 1))
        ce = _clamp_int(p_item.col_end - min_c, cs + 1, max(1, total_cols))
        out.append(_GridPlacement(p_item.item, rs, re, cs, ce))

    return out, min_r, min_r + total_rows, min_c, min_c + total_cols


def _build_full_track_list(
    explicit_tracks: list[_TrackDef],
    auto_tracks: tuple[Any, ...],
    min_idx: int,
    max_idx: int,
    placed: list[_GridPlacement],
    *,
    is_row: bool,
) -> list[_TrackDef]:
    """Assemble leading implicit + explicit + trailing implicit tracks and collapse empty auto-fit."""
    if not auto_tracks:
        auto_tracks = ("auto",)
    n_auto = len(auto_tracks)
    exp_len = len(explicit_tracks)

    lead_count = max(0, -min_idx)
    trail_count = max(0, max_idx - exp_len)
    total = min(MAX_GRID_TRACKS, lead_count + exp_len + trail_count)

    full: list[_TrackDef] = []
    # Leading implicit tracks cycle backwards from the end of grid-auto-*.
    for i in range(lead_count):
        if len(full) >= total:
            break
        dist_from_explicit = lead_count - i
        idx = (-dist_from_explicit) % n_auto
        full.append(_TrackDef(auto_tracks[idx]))

    for t in explicit_tracks:
        if len(full) >= total:
            break
        full.append(_TrackDef(t.size, is_auto_fit=t.is_auto_fit))

    for i in range(trail_count):
        if len(full) >= total:
            break
        full.append(_TrackDef(auto_tracks[i % n_auto]))

    # Mark empty auto-fit tracks.
    if any(t.is_auto_fit for t in full):
        occupied = [False] * len(full)
        for p in placed:
            s, e = (p.row_start, p.row_end) if is_row else (p.col_start, p.col_end)
            for k in range(s, min(e, len(full))):
                occupied[k] = True
        for k, t in enumerate(full):
            if t.is_auto_fit and not occupied[k]:
                t.size = "__collapsed__"

    return full


# ---------------------------------------------------------------------------
# Track sizing (§11)
# ---------------------------------------------------------------------------


def _sanitize_flex(val: Any) -> float:
    if not isinstance(val, (int, float)):
        return 0.0
    f = float(val)
    if not math.isfinite(f) or f <= 0.0:
        return 0.0
    return min(f, 1e100)


def _is_pct_fn(fn: Any) -> bool:
    return isinstance(fn, values.Percentage) or (
        isinstance(fn, values.Calc) and has_percentage(fn)
    )


def _resolve_fixed_fn(
    fn: Any,
    container_size: float | None,
    measurer: TextMeasurer,
    *,
    horizontal: bool,
) -> float | None:
    if isinstance(fn, (int, float)):
        px = max(0.0, _sanitize(float(fn)))
        return measurer.snap_inline(px) if horizontal else measurer.snap_block(px)
    if isinstance(fn, values.Percentage):
        if container_size is None:
            return None
        px = max(0.0, _sanitize(container_size * fn.value / 100.0))
        return measurer.snap_inline(px) if horizontal else measurer.snap_block(px)
    if isinstance(fn, values.Calc):
        if has_percentage(fn) and container_size is None:
            return None
        px = max(0.0, _sanitize(float(fn.resolve(container_size or 0.0))))
        return measurer.snap_inline(px) if horizontal else measurer.snap_block(px)
    return None


def _is_intrinsic_fn(fn: Any, container_size: float | None) -> bool:
    if fn in ("auto", "min-content", "max-content"):
        return True
    if isinstance(fn, values.TrackFitContent):
        return True
    return bool(_is_pct_fn(fn) and container_size is None)


@dataclass(slots=True)
class _Track:
    min_fn: Any
    max_fn: Any
    base_size: float
    growth_limit: float
    flex_factor: float
    collapsed: bool = False
    limit_finite: bool = False
    incurred: float = 0.0
    planned: float = 0.0


@dataclass(slots=True)
class _AxisContrib:
    start: int
    end: int
    min_contrib: float
    min_content: float
    max_content: float


def _make_tracks(
    defs: list[_TrackDef],
    container_size: float | None,
    measurer: TextMeasurer,
    *,
    horizontal: bool,
) -> list[_Track]:
    out: list[_Track] = []
    for td in defs:
        raw = td.size
        if raw == "__collapsed__":
            out.append(
                _Track(0.0, 0.0, 0.0, 0.0, 0.0, collapsed=True, limit_finite=True)
            )
            continue
        if isinstance(raw, values.TrackMinMax):
            min_fn = raw.min if not isinstance(raw.min, values.Flex) else "auto"
            max_fn = raw.max
        elif isinstance(raw, (values.TrackFitContent, values.Flex)):
            min_fn = "auto"
            max_fn = raw
        else:
            min_fn = raw
            max_fn = raw

        fixed_min = _resolve_fixed_fn(
            min_fn, container_size, measurer, horizontal=horizontal
        )
        base = fixed_min if fixed_min is not None else 0.0
        fixed_max = _resolve_fixed_fn(
            max_fn, container_size, measurer, horizontal=horizontal
        )
        if fixed_max is not None:
            limit = max(base, fixed_max)
            limit_finite = True
        else:
            limit = math.inf
            limit_finite = False
        flex = _sanitize_flex(max_fn.value) if isinstance(max_fn, values.Flex) else 0.0
        out.append(
            _Track(
                min_fn=min_fn,
                max_fn=max_fn,
                base_size=base,
                growth_limit=limit,
                flex_factor=flex,
                collapsed=False,
                limit_finite=limit_finite,
            )
        )
    return out


def _distribute_extra_space(
    tracks: list[_Track],
    affected: list[int],
    extra: float,
    *,
    to_growth_limit: bool,
    container_size: float | None,
    measurer: TextMeasurer,
    horizontal: bool,
) -> None:
    """Distribute ``extra`` px across ``affected`` track indices (§11.5.1)."""
    if extra <= 0.0 or not affected:
        return

    for k in affected:
        tracks[k].incurred = 0.0

    # 1. Water-fill up to cap (growth_limit for base_size, fit-content limit for growth_limit).
    caps: list[float] = []
    for k in affected:
        t = tracks[k]
        if to_growth_limit:
            if isinstance(t.max_fn, values.TrackFitContent):
                fc = _resolve_fixed_fn(
                    t.max_fn.limit, container_size, measurer, horizontal=horizontal
                )
                caps.append(max(t.base_size, fc) if fc is not None else math.inf)
            else:
                caps.append(math.inf)
        else:
            caps.append(t.growth_limit if t.limit_finite else math.inf)

    rem = extra
    active = list(range(len(affected)))
    while rem > 1e-9 and active:
        share = rem / len(active)
        next_active: list[int] = []
        spent = 0.0
        min_headroom = math.inf
        for pos in active:
            t = tracks[affected[pos]]
            cur = (
                (t.base_size if math.isinf(t.growth_limit) else t.growth_limit)
                if to_growth_limit
                else t.base_size
            ) + t.incurred
            headroom = max(0.0, caps[pos] - cur)
            min_headroom = min(min_headroom, headroom)
        if min_headroom <= share:
            for pos in active:
                t = tracks[affected[pos]]
                cur = (
                    (t.base_size if math.isinf(t.growth_limit) else t.growth_limit)
                    if to_growth_limit
                    else t.base_size
                ) + t.incurred
                headroom = max(0.0, caps[pos] - cur)
                add = min(headroom, share)
                t.incurred += add
                spent += add
                if headroom - add > 1e-9:
                    next_active.append(pos)
            rem -= spent
            active = next_active
            if spent <= 1e-12:
                break
        else:
            for pos in active:
                tracks[affected[pos]].incurred += share
            rem = 0.0
            break

    # 2. Any leftover past finite caps goes to growable tracks.
    if rem > 1e-9:
        if to_growth_limit:
            growable = [k for pos, k in enumerate(affected) if math.isinf(caps[pos])]
        else:
            growable = [
                k
                for k in affected
                if (
                    tracks[k].max_fn in ("auto", "max-content")
                    or isinstance(tracks[k].max_fn, values.Flex)
                    or (_is_pct_fn(tracks[k].max_fn) and container_size is None)
                )
            ]
            if not growable:
                growable = affected
        if growable:
            add = rem / len(growable)
            for k in growable:
                tracks[k].incurred += add

    for k in affected:
        t = tracks[k]
        if t.incurred <= 0.0:
            continue
        if to_growth_limit:
            cur = t.base_size if math.isinf(t.growth_limit) else t.growth_limit
            t.growth_limit = cur + t.incurred
            t.limit_finite = True
        else:
            t.base_size += t.incurred
            if t.limit_finite and t.growth_limit < t.base_size:
                t.growth_limit = t.base_size


def _find_size_of_fr(flex_tracks: list[_Track], space: float) -> float:
    """Compute the size of 1fr over ``flex_tracks`` for ``space`` (§11.7.1)."""
    if not flex_tracks or space <= 0.0:
        return 0.0
    unfrozen = list(flex_tracks)
    rem_space = space
    while unfrozen:
        flex_sum = sum(t.flex_factor for t in unfrozen)
        if flex_sum <= 0.0:
            return 0.0
        hyp = max(0.0, rem_space) / max(1.0, flex_sum)
        newly_frozen = False
        next_unfrozen: list[_Track] = []
        for t in unfrozen:
            if t.flex_factor * hyp < t.base_size:
                rem_space -= t.base_size
                newly_frozen = True
            else:
                next_unfrozen.append(t)
        if not newly_frozen:
            return hyp
        unfrozen = next_unfrozen
    return 0.0


def _size_tracks(
    defs: list[_TrackDef],
    contribs: list[_AxisContrib],
    container_size: float | None,
    min_size: float | None,
    max_size: float | None,
    gap: float,
    constraint: str,
    align_content: str,
    measurer: TextMeasurer,
    *,
    horizontal: bool,
) -> list[_Track]:
    """Run CSS Grid §11 track sizing for one axis."""
    tracks = _make_tracks(defs, container_size, measurer, horizontal=horizontal)
    n = len(tracks)
    if n == 0:
        return tracks

    # Prefix sum of non-collapsed track counts for O(1) gap count in any span.
    active_prefix = [0] * (n + 1)
    for i, t in enumerate(tracks):
        active_prefix[i + 1] = active_prefix[i] + (0 if t.collapsed else 1)

    def _span_gap(s: int, e: int) -> float:
        cnt = active_prefix[e] - active_prefix[s]
        return gap * max(0, cnt - 1)

    # §11.5 Step 2: Single-track items.
    multi_non_flex: dict[tuple[int, int], list[float]] = {}
    multi_flex: dict[tuple[int, int], list[float]] = {}

    for c in contribs:
        s, e = c.start, c.end
        if s >= n or e > n or s >= e:
            continue
        span = e - s
        if span == 1:
            t = tracks[s]
            if t.collapsed:
                continue
            mfn = t.min_fn
            if mfn == "min-content":
                t.base_size = max(t.base_size, c.min_content)
            elif mfn == "max-content":
                t.base_size = max(t.base_size, c.max_content)
            elif mfn == "auto" or (_is_pct_fn(mfn) and container_size is None):
                if constraint == "min-content":
                    t.base_size = max(t.base_size, c.min_content)
                elif constraint == "max-content":
                    t.base_size = max(t.base_size, c.max_content)
                else:
                    t.base_size = max(t.base_size, c.min_contrib)

            xfn = t.max_fn
            if xfn == "min-content":
                val = c.min_content
                t.growth_limit = val if not t.limit_finite else max(t.growth_limit, val)
                t.limit_finite = True
            elif (
                xfn == "max-content"
                or xfn == "auto"
                or (container_size is None and _is_pct_fn(xfn))
            ):
                # §11.1: ``auto`` as a maximum is ``max-content``; a percentage
                # against an indefinite size behaves as ``auto``.
                val = c.max_content
                t.growth_limit = val if not t.limit_finite else max(t.growth_limit, val)
                t.limit_finite = True
            elif isinstance(xfn, values.TrackFitContent):
                lim = _resolve_fixed_fn(
                    xfn.limit, container_size, measurer, horizontal=horizontal
                )
                val = min(c.max_content, lim) if lim is not None else c.max_content
                t.growth_limit = val if not t.limit_finite else max(t.growth_limit, val)
                t.limit_finite = True
            if t.limit_finite and t.growth_limit < t.base_size:
                t.growth_limit = t.base_size
        else:
            crosses_flex = any(tracks[k].flex_factor > 0.0 for k in range(s, e))
            bucket = multi_flex if crosses_flex else multi_non_flex
            key = (s, e)
            agg = bucket.get(key)
            if agg is None:
                bucket[key] = [c.min_contrib, c.min_content, c.max_content]
            else:
                agg[0] = max(agg[0], c.min_contrib)
                agg[1] = max(agg[1], c.min_content)
                agg[2] = max(agg[2], c.max_content)

    # §11.5 Step 3: Multi-span non-flex groups, sorted by span ascending.
    if multi_non_flex:
        groups = sorted(multi_non_flex.items(), key=lambda kv: kv[0][1] - kv[0][0])
        for (s, e), (g_min_c, g_min_cnt, g_max_cnt) in groups:
            sgap = _span_gap(s, e)
            min_needed = (
                g_min_cnt
                if constraint == "min-content"
                else (g_max_cnt if constraint == "max-content" else g_min_c)
            )
            # 3.1 Intrinsic min_fn -> base_size
            aff = [
                k
                for k in range(s, e)
                if not tracks[k].collapsed
                and _is_intrinsic_fn(tracks[k].min_fn, container_size)
            ]
            if aff:
                cur_sum = sum(tracks[k].base_size for k in range(s, e)) + sgap
                _distribute_extra_space(
                    tracks,
                    aff,
                    min_needed - cur_sum,
                    to_growth_limit=False,
                    container_size=container_size,
                    measurer=measurer,
                    horizontal=horizontal,
                )
            # 3.2 min-content or max-content min_fn -> base_size
            aff_mc = [
                k
                for k in range(s, e)
                if not tracks[k].collapsed
                and tracks[k].min_fn in ("min-content", "max-content")
            ]
            if aff_mc:
                cur_sum = sum(tracks[k].base_size for k in range(s, e)) + sgap
                _distribute_extra_space(
                    tracks,
                    aff_mc,
                    g_min_cnt - cur_sum,
                    to_growth_limit=False,
                    container_size=container_size,
                    measurer=measurer,
                    horizontal=horizontal,
                )
            # 3.3 max-content min_fn -> base_size
            aff_xc = [
                k
                for k in range(s, e)
                if not tracks[k].collapsed and tracks[k].min_fn == "max-content"
            ]
            if aff_xc:
                cur_sum = sum(tracks[k].base_size for k in range(s, e)) + sgap
                _distribute_extra_space(
                    tracks,
                    aff_xc,
                    g_max_cnt - cur_sum,
                    to_growth_limit=False,
                    container_size=container_size,
                    measurer=measurer,
                    horizontal=horizontal,
                )
            # 3.4 Ensure growth_limit >= base_size
            for k in range(s, e):
                t = tracks[k]
                if t.limit_finite and t.growth_limit < t.base_size:
                    t.growth_limit = t.base_size
            # 3.5 Intrinsic max_fn -> growth_limit (min-content)
            aff_imax = [
                k
                for k in range(s, e)
                if not tracks[k].collapsed
                and _is_intrinsic_fn(tracks[k].max_fn, container_size)
            ]
            if aff_imax:
                cur_lim = (
                    sum(
                        tracks[k].base_size
                        if math.isinf(tracks[k].growth_limit)
                        else tracks[k].growth_limit
                        for k in range(s, e)
                    )
                    + sgap
                )
                _distribute_extra_space(
                    tracks,
                    aff_imax,
                    g_min_cnt - cur_lim,
                    to_growth_limit=True,
                    container_size=container_size,
                    measurer=measurer,
                    horizontal=horizontal,
                )
            # 3.6 max-content / auto / fit-content max_fn -> growth_limit (max-content)
            aff_xmax = [
                k
                for k in range(s, e)
                if not tracks[k].collapsed
                and (
                    tracks[k].max_fn in ("max-content", "auto")
                    or isinstance(tracks[k].max_fn, values.TrackFitContent)
                    or (_is_pct_fn(tracks[k].max_fn) and container_size is None)
                )
            ]
            if aff_xmax:
                cur_lim = (
                    sum(
                        tracks[k].base_size
                        if math.isinf(tracks[k].growth_limit)
                        else tracks[k].growth_limit
                        for k in range(s, e)
                    )
                    + sgap
                )
                _distribute_extra_space(
                    tracks,
                    aff_xmax,
                    g_max_cnt - cur_lim,
                    to_growth_limit=True,
                    container_size=container_size,
                    measurer=measurer,
                    horizontal=horizontal,
                )

    # §11.5 Step 4: Items crossing flexible tracks.
    if multi_flex:
        fgroups = sorted(multi_flex.items(), key=lambda kv: kv[0][1] - kv[0][0])
        for (s, e), (g_min_c, g_min_cnt, g_max_cnt) in fgroups:
            sgap = _span_gap(s, e)
            needed = (
                g_min_cnt
                if constraint == "min-content"
                else (g_max_cnt if constraint == "max-content" else g_min_c)
            )
            aff = [
                k
                for k in range(s, e)
                if not tracks[k].collapsed and tracks[k].flex_factor > 0.0
            ]
            if aff:
                cur_sum = sum(tracks[k].base_size for k in range(s, e)) + sgap
                _distribute_extra_space(
                    tracks,
                    aff,
                    needed - cur_sum,
                    to_growth_limit=False,
                    container_size=container_size,
                    measurer=measurer,
                    horizontal=horizontal,
                )

    # §11.5 Step 5: Replace remaining infinite growth limits with base_size.
    for t in tracks:
        if not t.limit_finite or math.isinf(t.growth_limit):
            t.growth_limit = t.base_size
            t.limit_finite = True

    total_gaps = _span_gap(0, n)

    # §11.6 Maximize tracks.
    maximize_size: float | None = None
    if constraint == "definite" and container_size is not None:
        maximize_size = container_size
    elif constraint == "indefinite" and max_size is not None:
        # The free space is infinite, unless growing every track to its limit
        # would make the grid larger than its max size (``min-*`` wins over
        # ``max-*``): then redo with the available space at that max size.
        limit = max_size if min_size is None else max(max_size, min_size)
        grown = sum(
            t.base_size if t.collapsed else max(t.base_size, t.growth_limit)
            for t in tracks
        )
        if grown + total_gaps > limit:
            maximize_size = limit
    if maximize_size is not None:
        free = maximize_size - sum(t.base_size for t in tracks) - total_gaps
        if free > 1e-9:
            grow = [
                k
                for k, t in enumerate(tracks)
                if not t.collapsed and t.base_size < t.growth_limit
            ]
            if grow:
                # Water-fill up to growth_limit only.
                rem = free
                active = list(grow)
                while rem > 1e-9 and active:
                    share = rem / len(active)
                    next_active: list[int] = []
                    spent = 0.0
                    for k in active:
                        t = tracks[k]
                        headroom = max(0.0, t.growth_limit - t.base_size)
                        add = min(headroom, share)
                        t.base_size += add
                        spent += add
                        if headroom - add > 1e-9:
                            next_active.append(k)
                    rem -= spent
                    active = next_active
                    if spent <= 1e-12:
                        break
    elif constraint in ("max-content", "indefinite"):
        # Free space is infinite: every track reaches its growth limit.
        for t in tracks:
            if not t.collapsed and t.growth_limit > t.base_size:
                t.base_size = t.growth_limit

    # §11.7 Expand flexible tracks.
    flex_tracks = [t for t in tracks if not t.collapsed and t.flex_factor > 0.0]
    if flex_tracks:
        non_flex_sum = sum(t.base_size for t in tracks if t.flex_factor == 0.0)
        if constraint == "definite" and container_size is not None:
            fr_size = _find_size_of_fr(
                flex_tracks, container_size - total_gaps - non_flex_sum
            )
        else:
            fr_size = 0.0
            for t in flex_tracks:
                fr_size = max(fr_size, t.base_size / t.flex_factor)
            for c in contribs:
                s, e = c.start, c.end
                if s >= n or e > n or s >= e:
                    continue
                if e - s == 1:
                    t = tracks[s]
                    if t.flex_factor > 0.0:
                        val = (
                            c.min_content
                            if constraint == "min-content"
                            else c.max_content
                        )
                        fr_size = max(fr_size, val / t.flex_factor)
            for (s, e), (_, g_min_cnt, g_max_cnt) in multi_flex.items():
                sp_flex = [
                    tracks[k]
                    for k in range(s, e)
                    if not tracks[k].collapsed and tracks[k].flex_factor > 0.0
                ]
                if sp_flex:
                    val = g_min_cnt if constraint == "min-content" else g_max_cnt
                    sp_non_flex = sum(
                        tracks[k].base_size
                        for k in range(s, e)
                        if tracks[k].flex_factor == 0.0
                    )
                    fr_size = max(
                        fr_size,
                        _find_size_of_fr(sp_flex, val - sp_non_flex - _span_gap(s, e)),
                    )
            if constraint == "indefinite":
                # §11.7: if this flex fraction makes the grid smaller than the
                # container's min size (or larger than its max size), redo the
                # step with the free space taken as definite at that size.
                total = (
                    non_flex_sum
                    + total_gaps
                    + sum(
                        max(t.base_size, _sanitize(t.flex_factor * fr_size))
                        for t in flex_tracks
                    )
                )
                if min_size is not None and min_size > 0.0 and total < min_size:
                    fr_size = _find_size_of_fr(
                        flex_tracks, min_size - total_gaps - non_flex_sum
                    )
                elif max_size is not None and total > max_size:
                    fr_size = _find_size_of_fr(
                        flex_tracks, max_size - total_gaps - non_flex_sum
                    )

        for t in flex_tracks:
            t.base_size = max(t.base_size, _sanitize(t.flex_factor * fr_size))

    # §11.8 Stretch auto tracks.
    stretch_size: float | None = None
    if constraint == "definite" and container_size is not None:
        stretch_size = container_size
    elif constraint == "indefinite" and min_size is not None and min_size > 0.0:
        stretch_size = min_size
    if stretch_size is not None:
        free = stretch_size - sum(t.base_size for t in tracks) - total_gaps
        ac_kw, _ = _parse_alignment(align_content)
        if free > 1e-9 and ac_kw in ("normal", "stretch"):
            auto_t = [
                t
                for t in tracks
                if not t.collapsed
                and (
                    t.max_fn == "auto"
                    or (_is_pct_fn(t.max_fn) and container_size is None)
                )
            ]
            if auto_t:
                add = free / len(auto_t)
                for t in auto_t:
                    t.base_size += add

    return tracks


# ---------------------------------------------------------------------------
# Item sizing & contributions
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _GridItemState:
    box: Box
    row_start: int
    row_end: int
    col_start: int
    col_end: int
    pad_l: float = 0.0
    pad_r: float = 0.0
    pad_t: float = 0.0
    pad_b: float = 0.0
    bor_l: float = 0.0
    bor_r: float = 0.0
    bor_t: float = 0.0
    bor_b: float = 0.0
    mar_l: float | None = 0.0
    mar_r: float | None = 0.0
    mar_t: float | None = 0.0
    mar_b: float | None = 0.0
    h_chrome: float = 0.0
    v_chrome: float = 0.0
    is_bb: bool = False
    justify_self: str = "normal"
    align_self: str = "normal"
    used_w: float = 0.0
    # The limits of the width, and whether it fills the column area.
    min_w: float = 0.0
    max_w: float | None = None
    stretched_w: bool = False
    used_h: float = 0.0
    used_def_h: float | None = None
    frame: Any = None
    first_bl: float | None = None
    last_bl: float | None = None
    rel_x: float = 0.0
    rel_y: float = 0.0


def _normalize_justify_items(raw: str) -> str:
    if raw == "legacy":
        return "normal"
    if raw.startswith("legacy "):
        return raw[7:]
    return raw


def _resolve_item_self_align(raw_self: str, parent_items: str) -> str:
    if raw_self == "auto":
        return parent_items
    return raw_self


def _item_h_contrib(
    item: Box,
    container_w: float | None,
    measurer: TextMeasurer,
    intrinsic_cache: dict[int, IntrinsicSizes],
    crosses_flex: bool,
) -> tuple[float, float, float]:
    """Return ``(min_contrib, min_content, max_content)`` border+margin box widths."""
    ist = item.style
    basis = container_w or 0.0
    is_bb = ist["box-sizing"] == "border-box"
    pl = max(0.0, measurer.snap_inline(_resolve_length(ist["padding-left"], basis)))
    pr = max(0.0, measurer.snap_inline(_resolve_length(ist["padding-right"], basis)))
    bl = max(0.0, measurer.snap_inline(float(ist["border-left-width"])))
    br = max(0.0, measurer.snap_inline(float(ist["border-right-width"])))
    h_chrome = bl + pl + pr + br
    ml = (
        0.0
        if ist["margin-left"] == "auto"
        else measurer.snap_inline(_resolve_length(ist["margin-left"], basis))
    )
    mr = (
        0.0
        if ist["margin-right"] == "auto"
        else measurer.snap_inline(_resolve_length(ist["margin-right"], basis))
    )
    mar_sum = ml + mr

    if isinstance(item, ReplacedBox):
        rep_w, _ = compute_replaced_size(item, basis, None, measurer, 0.0)
        min_c = max_c = rep_w
    else:
        intr = compute_intrinsic_sizes(item, measurer, intrinsic_cache)
        min_c, max_c = intr.min_content, intr.max_content

    # A stretched size does not feed the track sizing (it is cyclic).
    stretched = getattr(ist, "stretched", ())
    spec_w = _resolve_size_kw_or_len(
        "auto" if "width" in stretched else ist["width"],
        container_w,
        h_chrome,
        is_bb,
        measurer,
        horizontal=True,
        item=item,
        cache=intrinsic_cache,
        avail=None if container_w is None else container_w - h_chrome - mar_sum,
    )
    min_w = _resolve_size_kw_or_len(
        "auto" if "min-width" in stretched else ist["min-width"],
        container_w,
        h_chrome,
        is_bb,
        measurer,
        horizontal=True,
        item=item,
        cache=intrinsic_cache,
        avail=None if container_w is None else container_w - h_chrome - mar_sum,
    ) or fieldset_min_width(item, ist["min-width"], measurer, intrinsic_cache)
    max_w = _resolve_size_kw_or_len(
        "none" if "max-width" in stretched else ist["max-width"],
        container_w,
        h_chrome,
        is_bb,
        measurer,
        horizontal=True,
        item=item,
        cache=intrinsic_cache,
        avail=None if container_w is None else container_w - h_chrome - mar_sum,
    )

    if spec_w is not None:
        outer_min = _clamp(spec_w, min_w or 0.0, max_w) + h_chrome + mar_sum
        outer_max = outer_min
    else:
        outer_min = _clamp(min_c, min_w or 0.0, max_w) + h_chrome + mar_sum
        outer_max = _clamp(max_c, min_w or 0.0, max_w) + h_chrome + mar_sum

    # §11.5 minimum contribution: a width that does not depend on the grid area
    # counts as it is, and only the others go down to the minimum size.
    raw_min_w = ist["min-width"]
    if isinstance(ist["width"], (int, float)):
        auto_min = outer_min
    # §6.6 Automatic minimum size.
    elif raw_min_w != "auto":
        if min_w is not None:
            auto_min = min_w + h_chrome + mar_sum
        else:
            auto_min = h_chrome + mar_sum
    elif crosses_flex or (
        ist["overflow-x"] in _SCROLL_OVERFLOWS or ist["overflow-y"] in _SCROLL_OVERFLOWS
    ):
        auto_min = h_chrome + mar_sum
    else:
        content_min = min(spec_w, min_c) if spec_w is not None else min_c
        if max_w is not None:
            content_min = min(content_min, max_w)
        auto_min = max(0.0, content_min) + h_chrome + mar_sum

    return (
        max(0.0, _sanitize(auto_min)),
        max(0.0, _sanitize(outer_min)),
        max(0.0, _sanitize(outer_max)),
    )


def _compute_track_positions(
    tracks: list[_Track],
    gap: float,
    container_size: float | None,
    align_content: str,
    *,
    is_reverse_axis: bool,
    is_horizontal: bool,
    writing_dir: str,
) -> tuple[list[float], list[float]]:
    """Compute ``(starts, ends)`` for ``tracks`` within ``[0, container_size]``."""
    n = len(tracks)
    if n == 0:
        return [], []

    non_collapsed = [i for i, t in enumerate(tracks) if not t.collapsed]
    active_count = len(non_collapsed)
    total_track_size = sum(t.base_size for t in tracks)
    total_gaps = gap * max(0, active_count - 1)
    used = total_track_size + total_gaps

    if container_size is not None:
        free = container_size - used
        init_off, extra_gap = distribute_alignment(
            align_content,
            free,
            active_count,
            is_horizontal=is_horizontal,
            writing_dir=writing_dir,
        )
    else:
        init_off, extra_gap = 0.0, 0.0

    starts = [0.0] * n
    ends = [0.0] * n
    cur = init_off
    seen_active = 0
    for i, t in enumerate(tracks):
        if t.collapsed:
            starts[i] = cur
            ends[i] = cur
        else:
            if seen_active > 0:
                cur += gap + extra_gap
            starts[i] = cur
            ends[i] = cur + t.base_size
            cur = ends[i]
            seen_active += 1

    if is_reverse_axis and container_size is not None:
        for i in range(n):
            ns = container_size - ends[i]
            ne = container_size - starts[i]
            starts[i] = ns
            ends[i] = ne

    return starts, ends


def _snap_tracks_cumulative(
    starts: list[float],
    ends: list[float],
    tracks: list[_Track],
    measurer: TextMeasurer,
    *,
    horizontal: bool,
) -> tuple[list[float], list[float]]:
    """Snap cumulative track edges in text mode so adjacent tracks have no rounding drift."""
    snap = measurer.snap_inline if horizontal else measurer.snap_block
    n = len(tracks)
    out_s = [0.0] * n
    out_e = [0.0] * n
    for i in range(n):
        s = snap(starts[i])
        e = max(s, snap(ends[i]))
        out_s[i] = s
        out_e[i] = e
    return out_s, out_e


# ---------------------------------------------------------------------------
# Intrinsic size entry point (Phase 4)
# ---------------------------------------------------------------------------


def compute_grid_intrinsic_sizes(
    box: BlockBox,
    measurer: TextMeasurer,
    cache: dict[int, IntrinsicSizes],
) -> IntrinsicSizes:
    """Compute min-content and max-content widths for a grid container (§12)."""
    style = box.style
    col_gap = _resolve_gap(style["column-gap"], None, measurer, horizontal=True)
    is_grid_measurer = measurer.snap_inline(0.1) != 0.1
    if is_grid_measurer and col_gap > 0.0:
        col_gap = max(measurer.snap_inline(measurer.measure_width("0", style)), col_gap)

    areas, area_rows, area_cols = _parse_grid_areas(style["grid-template-areas"])
    col_defs, col_names = _expand_track_list(
        style["grid-template-columns"],
        area_cols,
        areas,
        is_row=False,
        avail_for_repeat=None,
        gap=col_gap,
        measurer=measurer,
    )
    row_defs, row_names = _expand_track_list(
        style["grid-template-rows"],
        area_rows,
        areas,
        is_row=True,
        avail_for_repeat=None,
        gap=0.0,
        measurer=measurer,
    )
    x_cont = container_size_axes(box)[0]
    placed, _, _, min_c, max_c = _auto_place_items(
        () if x_cont else box.grid_items,
        len(row_defs),
        len(col_defs),
        _build_line_name_index(row_names),
        _build_line_name_index(col_names),
        style["grid-auto-flow"],
    )
    full_cols = _build_full_track_list(
        col_defs, style["grid-auto-columns"], min_c, max_c, placed, is_row=False
    )

    col_contribs: list[_AxisContrib] = []
    for p in placed:
        crosses_multi_flex = (p.col_end - p.col_start > 1) and any(
            isinstance(full_cols[k].size, values.Flex)
            for k in range(p.col_start, p.col_end)
            if k < len(full_cols)
        )
        mc, min_cnt, max_cnt = _item_h_contrib(
            p.item, None, measurer, cache, crosses_multi_flex
        )
        col_contribs.append(_AxisContrib(p.col_start, p.col_end, mc, min_cnt, max_cnt))

    active_cols = sum(1 for td in full_cols if td.size != "__collapsed__")
    total_gap = col_gap * max(0, active_cols - 1)

    min_tracks = _size_tracks(
        full_cols,
        col_contribs,
        None,
        None,
        None,
        col_gap,
        "min-content",
        style["justify-content"],
        measurer,
        horizontal=True,
    )
    max_tracks = _size_tracks(
        full_cols,
        col_contribs,
        None,
        None,
        None,
        col_gap,
        "max-content",
        style["justify-content"],
        measurer,
        horizontal=True,
    )
    min_w = sum(t.base_size for t in min_tracks) + total_gap
    max_w = sum(t.base_size for t in max_tracks) + total_gap
    return IntrinsicSizes(max(0.0, _sanitize(min_w)), max(0.0, _sanitize(max_w)))


# ---------------------------------------------------------------------------
# Absolutely positioned grid children (§9)
# ---------------------------------------------------------------------------


def compute_grid_contained_height(
    box: BlockBox, st: Any, measurer: TextMeasurer
) -> float:
    """Return content height of a ``size``-contained grid with ``height: auto``."""
    style = box.style
    row_gap = _resolve_gap(style["row-gap"], None, measurer, horizontal=False)
    is_grid_measurer = measurer.snap_inline(0.1) != 0.1
    if is_grid_measurer and row_gap > 0.0:
        row_gap = max(measurer.snap_block(measurer.line_height(style)), row_gap)
    areas, area_rows, _ = _parse_grid_areas(style["grid-template-areas"])
    row_defs, _ = _expand_track_list(
        style["grid-template-rows"],
        area_rows,
        areas,
        is_row=True,
        avail_for_repeat=None,
        gap=row_gap,
        measurer=measurer,
    )
    empty_rows = _size_tracks(
        row_defs,
        [],
        None,
        st.min_h,
        st.max_h,
        row_gap,
        "indefinite",
        style["align-content"],
        measurer,
        horizontal=False,
    )
    empty_active = sum(1 for t in empty_rows if not t.collapsed)
    auto_h = sum(t.base_size for t in empty_rows) + row_gap * max(0, empty_active - 1)
    return _clamp(auto_h, st.min_h, st.max_h)


def resolve_abspos_grid_area(grid_box: BlockBox, abox: Box) -> Rect:
    """Return the containing-block ``Rect`` for an abspos child of ``grid_box`` (§9)."""
    pb = grid_box.padding_box
    geom: _GridGeometry | None = grid_box.grid_geometry
    if geom is None:
        return pb

    cb = grid_box.content_box
    ist = abox.style
    col_idx = _build_line_name_index(geom.col_line_names)
    row_idx = _build_line_name_index(geom.row_line_names)

    def _resolve_edge(
        spec: Any,
        opp_spec: Any,
        explicit_count: int,
        name_idx: dict[str, list[int]],
        *,
        is_start: bool,
        explicit_offset: int,
        starts: list[float],
        ends: list[float],
        pb_start: float,
        pb_end: float,
        cb_origin: float,
    ) -> float | None:
        if spec == "auto" or not isinstance(spec, values.GridLine):
            return None
        if spec.span:
            if (
                opp_spec == "auto"
                or not isinstance(opp_spec, values.GridLine)
                or opp_spec.span
            ):
                return None
            opp_line = _resolve_definite_line(
                opp_spec, explicit_count, name_idx, is_start=not is_start
            )
            line = _resolve_span_from_opposite(
                spec, opp_line, explicit_count, name_idx, search_endward=not is_start
            )
        else:
            line = _resolve_definite_line(
                spec, explicit_count, name_idx, is_start=is_start
            )
        grid_line = line + explicit_offset
        num_tracks = len(starts)
        if grid_line < 0:
            return pb_start
        if grid_line > num_tracks:
            return pb_end
        if grid_line == 0:
            return cb_origin + (starts[0] if num_tracks > 0 else 0.0)
        if grid_line == num_tracks:
            return cb_origin + ends[num_tracks - 1]
        return cb_origin + starts[grid_line]

    cs_val = ist["grid-column-start"]
    ce_val = ist["grid-column-end"]
    rs_val = ist["grid-row-start"]
    re_val = ist["grid-row-end"]

    x0 = _resolve_edge(
        cs_val,
        ce_val,
        geom.explicit_col_count,
        col_idx,
        is_start=True,
        explicit_offset=geom.explicit_col_offset,
        starts=geom.col_starts,
        ends=geom.col_ends,
        pb_start=pb.x,
        pb_end=pb.right,
        cb_origin=cb.x,
    )
    x1 = _resolve_edge(
        ce_val,
        cs_val,
        geom.explicit_col_count,
        col_idx,
        is_start=False,
        explicit_offset=geom.explicit_col_offset,
        starts=geom.col_starts,
        ends=geom.col_ends,
        pb_start=pb.x,
        pb_end=pb.right,
        cb_origin=cb.x,
    )
    y0 = _resolve_edge(
        rs_val,
        re_val,
        geom.explicit_row_count,
        row_idx,
        is_start=True,
        explicit_offset=geom.explicit_row_offset,
        starts=geom.row_starts,
        ends=geom.row_ends,
        pb_start=pb.y,
        pb_end=pb.bottom,
        cb_origin=cb.y,
    )
    y1 = _resolve_edge(
        re_val,
        rs_val,
        geom.explicit_row_count,
        row_idx,
        is_start=False,
        explicit_offset=geom.explicit_row_offset,
        starts=geom.row_starts,
        ends=geom.row_ends,
        pb_start=pb.y,
        pb_end=pb.bottom,
        cb_origin=cb.y,
    )

    if geom.direction == "rtl" and x0 is not None and x1 is not None:
        if x1 < x0:
            x0, x1 = x1, x0
    elif x0 is not None and x1 is not None and x1 < x0:
        x0, x1 = x1, x0
    if y0 is not None and y1 is not None and y1 < y0:
        y0, y1 = y1, y0

    left = x0 if x0 is not None else pb.x
    right = x1 if x1 is not None else pb.right
    top = y0 if y0 is not None else pb.y
    bottom = y1 if y1 is not None else pb.bottom
    return Rect(left, top, max(0.0, right - left), max(0.0, bottom - top))


# ---------------------------------------------------------------------------
# Main grid layout job (§12)
# ---------------------------------------------------------------------------


def layout_grid_container(
    ctx: Any,
    box: BlockBox,
    st: Any,
    ox: float,
    oy: float,
    is_root: bool,
    frame_cls: Any,
    frame_fn: Any,
) -> Any:
    """Job: lay out a grid container ``box`` and return its ``_Frame``."""
    measurer: TextMeasurer = ctx.measurer
    style = box.style
    frame = frame_cls(box)
    items = box.grid_items
    writing_dir = style["direction"]
    is_rtl = writing_dir == "rtl"

    container_w = max(0.0, _sanitize(st.content_w))
    container_def_h = (
        max(0.0, _sanitize(st.definite_h)) if st.definite_h is not None else None
    )

    is_grid_measurer = measurer.snap_inline(0.1) != 0.1
    col_gap = _resolve_gap(style["column-gap"], container_w, measurer, horizontal=True)
    if is_grid_measurer and col_gap > 0.0:
        col_gap = max(measurer.snap_inline(measurer.measure_width("0", style)), col_gap)
    row_gap = _resolve_gap(
        style["row-gap"], container_def_h, measurer, horizontal=False
    )

    if ctx.record_pos and box.has_abs_pos:
        cx0 = ox + st.bor_l + st.pad_l
        cy0 = oy + st.bor_t + st.pad_t
        for child in box.children:
            if child.is_abs_pos:
                ctx.static_pos[id(child)] = (cx0, cy0)
                frame.abs_static.append(child)

    areas, area_rows, area_cols = _parse_grid_areas(style["grid-template-areas"])
    col_defs, col_names = _expand_track_list(
        style["grid-template-columns"],
        area_cols,
        areas,
        is_row=False,
        avail_for_repeat=container_w,
        gap=col_gap,
        measurer=measurer,
    )
    row_defs, row_names = _expand_track_list(
        style["grid-template-rows"],
        area_rows,
        areas,
        is_row=True,
        avail_for_repeat=container_def_h if container_def_h is not None else st.max_h,
        gap=row_gap,
        measurer=measurer,
    )

    if not items:
        st.content_h = (
            container_def_h
            if container_def_h is not None
            else _clamp(0.0, st.min_h, st.max_h)
        )
        if col_defs or row_defs:
            sized_cols = _size_tracks(
                col_defs,
                [],
                container_w,
                None,
                None,
                col_gap,
                "definite",
                style["justify-content"],
                measurer,
                horizontal=True,
            )
            col_starts, col_ends = _compute_track_positions(
                sized_cols,
                col_gap,
                container_w,
                style["justify-content"],
                is_reverse_axis=is_rtl,
                is_horizontal=True,
                writing_dir=writing_dir,
            )
            sized_rows = _size_tracks(
                row_defs,
                [],
                container_def_h,
                st.min_h,
                st.max_h,
                row_gap,
                "definite" if container_def_h is not None else "indefinite",
                style["align-content"],
                measurer,
                horizontal=False,
            )
            if container_def_h is None:
                active_rows = sum(1 for t in sized_rows if not t.collapsed)
                auto_h = sum(t.base_size for t in sized_rows) + row_gap * max(
                    0, active_rows - 1
                )
                st.content_h = _clamp(auto_h, st.min_h, st.max_h)
            row_starts, row_ends = _compute_track_positions(
                sized_rows,
                row_gap,
                st.content_h if container_def_h is not None else None,
                style["align-content"],
                is_reverse_axis=False,
                is_horizontal=False,
                writing_dir=writing_dir,
            )
            box.grid_geometry = _GridGeometry(
                col_starts=col_starts,
                col_ends=col_ends,
                row_starts=row_starts,
                row_ends=row_ends,
                explicit_col_offset=0,
                explicit_row_offset=0,
                explicit_col_count=len(col_defs),
                explicit_row_count=len(row_defs),
                col_line_names=col_names,
                row_line_names=row_names,
                areas=areas,
                direction=writing_dir,
            )
        st.self_collapsing = False
        st.top_group = (st.mar_t, 0.0) if st.mar_t >= 0.0 else (0.0, -st.mar_t)
        st.bottom_group = (st.mar_b, 0.0) if st.mar_b >= 0.0 else (0.0, -st.mar_b)
        border_w = st.bor_l + st.pad_l + st.content_w + st.pad_r + st.bor_r
        border_h = st.bor_t + st.pad_t + st.content_h + st.pad_b + st.bor_b
        box.border_box = Rect(ox, oy, border_w, border_h)
        if box.is_inline_block:
            ctx.ib_baselines[id(box)] = st.mar_t + border_h + st.mar_b
        ctx.states[id(box)] = st
        return frame

    # 1. Placement (§8).
    placed, min_r, max_r, min_c, max_c = _auto_place_items(
        items,
        len(row_defs),
        len(col_defs),
        _build_line_name_index(row_names),
        _build_line_name_index(col_names),
        style["grid-auto-flow"],
    )
    full_cols = _build_full_track_list(
        col_defs, style["grid-auto-columns"], min_c, max_c, placed, is_row=False
    )
    full_rows = _build_full_track_list(
        row_defs, style["grid-auto-rows"], min_r, max_r, placed, is_row=True
    )

    # 2. Column track sizing (§11).
    col_contribs: list[_AxisContrib] = []
    for p in placed:
        crosses_multi_flex = (p.col_end - p.col_start > 1) and any(
            isinstance(full_cols[k].size, values.Flex)
            for k in range(p.col_start, p.col_end)
            if k < len(full_cols)
        )
        mc, min_cnt, max_cnt = _item_h_contrib(
            p.item, container_w, measurer, ctx.intrinsic_cache, crosses_multi_flex
        )
        col_contribs.append(_AxisContrib(p.col_start, p.col_end, mc, min_cnt, max_cnt))

    sized_cols = _size_tracks(
        full_cols,
        col_contribs,
        container_w,
        None,
        None,
        col_gap,
        "definite",
        style["justify-content"],
        measurer,
        horizontal=True,
    )
    col_starts, col_ends = _compute_track_positions(
        sized_cols,
        col_gap,
        container_w,
        style["justify-content"],
        is_reverse_axis=is_rtl,
        is_horizontal=True,
        writing_dir=writing_dir,
    )
    if is_grid_measurer:
        col_starts, col_ends = _snap_tracks_cumulative(
            col_starts, col_ends, sized_cols, measurer, horizontal=True
        )

    # 3. Item horizontal sizing and initial measurement for row track sizing.
    justify_items = _normalize_justify_items(style["justify-items"])
    align_items = style["align-items"]
    item_states: list[_GridItemState] = []

    for p in placed:
        item = p.item
        istyle = item.style
        gs = _GridItemState(
            box=item,
            row_start=p.row_start,
            row_end=p.row_end,
            col_start=p.col_start,
            col_end=p.col_end,
        )
        gs.is_bb = istyle["box-sizing"] == "border-box"
        gs.justify_self = _resolve_item_self_align(
            istyle["justify-self"], justify_items
        )
        gs.align_self = _resolve_item_self_align(istyle["align-self"], align_items)

        c0 = col_starts[p.col_start]
        c1 = col_ends[p.col_end - 1]
        if is_rtl:
            c0, c1 = col_starts[p.col_end - 1], col_ends[p.col_start]
        col_area_w = max(0.0, c1 - c0)

        gs.pad_l = max(
            0.0,
            measurer.snap_inline(_resolve_length(istyle["padding-left"], col_area_w)),
        )
        gs.pad_r = max(
            0.0,
            measurer.snap_inline(_resolve_length(istyle["padding-right"], col_area_w)),
        )
        gs.pad_t = max(
            0.0, measurer.snap_block(_resolve_length(istyle["padding-top"], col_area_w))
        )
        gs.pad_b = max(
            0.0,
            measurer.snap_block(_resolve_length(istyle["padding-bottom"], col_area_w)),
        )
        gs.bor_l = max(0.0, measurer.snap_inline(float(istyle["border-left-width"])))
        gs.bor_r = max(0.0, measurer.snap_inline(float(istyle["border-right-width"])))
        gs.bor_t = max(0.0, measurer.snap_block(float(istyle["border-top-width"])))
        gs.bor_b = max(0.0, measurer.snap_block(float(istyle["border-bottom-width"])))
        gs.h_chrome = gs.bor_l + gs.pad_l + gs.pad_r + gs.bor_r
        gs.v_chrome = gs.bor_t + gs.pad_t + gs.pad_b + gs.bor_b

        raw_ml = istyle["margin-left"]
        raw_mr = istyle["margin-right"]
        raw_mt = istyle["margin-top"]
        raw_mb = istyle["margin-bottom"]
        gs.mar_l = (
            None
            if raw_ml == "auto"
            else measurer.snap_inline(_resolve_length(raw_ml, col_area_w))
        )
        gs.mar_r = (
            None
            if raw_mr == "auto"
            else measurer.snap_inline(_resolve_length(raw_mr, col_area_w))
        )
        gs.mar_t = (
            None
            if raw_mt == "auto"
            else measurer.snap_block(_resolve_length(raw_mt, col_area_w))
        )
        gs.mar_b = (
            None
            if raw_mb == "auto"
            else measurer.snap_block(_resolve_length(raw_mb, col_area_w))
        )

        item.padding = Edges(gs.pad_t, gs.pad_r, gs.pad_b, gs.pad_l)
        item.border = Edges(gs.bor_t, gs.bor_r, gs.bor_b, gs.bor_l)

        spec_w = _resolve_size_kw_or_len(
            istyle["width"],
            col_area_w,
            gs.h_chrome,
            gs.is_bb,
            measurer,
            horizontal=True,
            item=item,
            cache=ctx.intrinsic_cache,
            avail=col_area_w - gs.h_chrome - (gs.mar_l or 0.0) - (gs.mar_r or 0.0),
        )
        min_w = _resolve_size_kw_or_len(
            istyle["min-width"],
            col_area_w,
            gs.h_chrome,
            gs.is_bb,
            measurer,
            horizontal=True,
            item=item,
            cache=ctx.intrinsic_cache,
            avail=col_area_w - gs.h_chrome - (gs.mar_l or 0.0) - (gs.mar_r or 0.0),
        ) or fieldset_min_width(
            item, istyle["min-width"], measurer, ctx.intrinsic_cache
        )
        max_w = _resolve_size_kw_or_len(
            istyle["max-width"],
            col_area_w,
            gs.h_chrome,
            gs.is_bb,
            measurer,
            horizontal=True,
            item=item,
            cache=ctx.intrinsic_cache,
            avail=col_area_w - gs.h_chrome - (gs.mar_l or 0.0) - (gs.mar_r or 0.0),
        )
        mar_l_val = gs.mar_l or 0.0
        mar_r_val = gs.mar_r or 0.0
        j_kw, _ = _parse_alignment(gs.justify_self)
        can_stretch_h = (
            spec_w is None
            and gs.mar_l is not None
            and gs.mar_r is not None
            # An image keeps its size unless it is told to stretch (Grid §6.2).
            and (
                j_kw == "stretch"
                or (j_kw == "normal" and not isinstance(item, ReplacedBox))
            )
        )
        gs.stretched_w = can_stretch_h
        gs.min_w = min_w or 0.0
        gs.max_w = max_w
        if spec_w is not None:
            gs.used_w = _clamp(spec_w, min_w or 0.0, max_w)
        elif can_stretch_h:
            gs.used_w = _clamp(
                max(0.0, col_area_w - gs.h_chrome - mar_l_val - mar_r_val),
                min_w or 0.0,
                max_w,
            )
        else:
            if isinstance(item, ReplacedBox):
                rep_w, _ = compute_replaced_size(item, col_area_w, None, measurer)
                fit_w = rep_w
            else:
                intr = compute_intrinsic_sizes(item, measurer, ctx.intrinsic_cache)
                avail_intr = max(0.0, col_area_w - gs.h_chrome - mar_l_val - mar_r_val)
                fit_w = min(intr.max_content, max(intr.min_content, avail_intr))
            gs.used_w = _clamp(fit_w, min_w or 0.0, max_w)

        # Initial height measurement (may use definite height if specified on item).
        spec_h_init = _resolve_size_kw_or_len(
            istyle["height"], None, gs.v_chrome, gs.is_bb, measurer, horizontal=False
        )
        min_h_init = _resolve_size_kw_or_len(
            istyle["min-height"],
            None,
            gs.v_chrome,
            gs.is_bb,
            measurer,
            horizontal=False,
        )
        max_h_init = _resolve_size_kw_or_len(
            istyle["max-height"],
            None,
            gs.v_chrome,
            gs.is_bb,
            measurer,
            horizontal=False,
        )
        init_def_h = (
            _clamp(spec_h_init, min_h_init or 0.0, max_h_init)
            if spec_h_init is not None
            else None
        )
        fr, _, ch, f_bl, l_bl = yield from _measure_item(
            ctx,
            item,
            col_area_w,
            None,
            gs.used_w,
            init_def_h,
            frame_fn,
        )
        gs.frame = fr
        gs.used_h = ch
        gs.used_def_h = init_def_h
        gs.first_bl = f_bl
        gs.last_bl = l_bl
        item_states.append(gs)

    # 4. Row track sizing (§11).
    row_contribs: list[_AxisContrib] = []
    for gs in item_states:
        istyle = gs.box.style
        crosses_multi_flex = (gs.row_end - gs.row_start > 1) and any(
            isinstance(full_rows[k].size, values.Flex)
            for k in range(gs.row_start, gs.row_end)
            if k < len(full_rows)
        )
        mar_t_val = gs.mar_t or 0.0
        mar_b_val = gs.mar_b or 0.0
        mar_v = mar_t_val + mar_b_val
        spec_h = _resolve_size_kw_or_len(
            istyle["height"],
            container_def_h,
            gs.v_chrome,
            gs.is_bb,
            measurer,
            horizontal=False,
        )
        min_h = _resolve_size_kw_or_len(
            istyle["min-height"],
            container_def_h,
            gs.v_chrome,
            gs.is_bb,
            measurer,
            horizontal=False,
        )
        max_h = _resolve_size_kw_or_len(
            istyle["max-height"],
            container_def_h,
            gs.v_chrome,
            gs.is_bb,
            measurer,
            horizontal=False,
        )
        eff_h = (
            _clamp(spec_h, min_h or 0.0, max_h)
            if spec_h is not None
            else _clamp(gs.used_h, min_h or 0.0, max_h)
        )
        outer_h = max(0.0, eff_h + gs.v_chrome + mar_v)

        if istyle["min-height"] != "auto":
            auto_min_h = (min_h or 0.0) + gs.v_chrome + mar_v
        elif crosses_multi_flex or (
            istyle["overflow-x"] in _SCROLL_OVERFLOWS
            or istyle["overflow-y"] in _SCROLL_OVERFLOWS
        ):
            auto_min_h = gs.v_chrome + mar_v
        else:
            c_min_h = min(spec_h, gs.used_h) if spec_h is not None else gs.used_h
            if max_h is not None:
                c_min_h = min(c_min_h, max_h)
            auto_min_h = max(0.0, c_min_h) + gs.v_chrome + mar_v

        row_contribs.append(
            _AxisContrib(gs.row_start, gs.row_end, auto_min_h, outer_h, outer_h)
        )

    sized_rows = _size_tracks(
        full_rows,
        row_contribs,
        container_def_h,
        st.min_h,
        st.max_h,
        row_gap,
        "definite" if container_def_h is not None else "indefinite",
        style["align-content"],
        measurer,
        horizontal=False,
    )

    y_cont = container_size_axes(box)[1]
    if y_cont and container_def_h is None:
        used_container_h = compute_grid_contained_height(box, st, measurer)
    else:
        active_rows = sum(1 for t in sized_rows if not t.collapsed)
        auto_h = sum(t.base_size for t in sized_rows) + row_gap * max(
            0, active_rows - 1
        )
        used_container_h = (
            container_def_h
            if container_def_h is not None
            else _clamp(auto_h, st.min_h, st.max_h)
        )

    row_starts, row_ends = _compute_track_positions(
        sized_rows,
        row_gap,
        used_container_h if container_def_h is not None else None,
        style["align-content"],
        is_reverse_axis=False,
        is_horizontal=False,
        writing_dir=writing_dir,
    )
    if is_grid_measurer:
        row_starts, row_ends = _snap_tracks_cumulative(
            row_starts, row_ends, sized_rows, measurer, horizontal=False
        )
        if container_def_h is None and row_ends and not y_cont:
            used_container_h = _clamp(max(row_ends), st.min_h, st.max_h)

    # 5. Final item vertical sizing, re-layout only when stretched height changes
    #    definiteness or value, and baseline-sharing groups (§10.6).
    first_bl_group: dict[int, float] = {}
    last_bl_group: dict[int, float] = {}

    for gs in item_states:
        istyle = gs.box.style
        c0 = col_starts[gs.col_start]
        c1 = col_ends[gs.col_end - 1]
        if is_rtl:
            c0, c1 = col_starts[gs.col_end - 1], col_ends[gs.col_start]
        col_area_w = max(0.0, c1 - c0)
        row_area_h = max(0.0, row_ends[gs.row_end - 1] - row_starts[gs.row_start])

        spec_h = _resolve_size_kw_or_len(
            istyle["height"],
            row_area_h,
            gs.v_chrome,
            gs.is_bb,
            measurer,
            horizontal=False,
        )
        min_h = _resolve_size_kw_or_len(
            istyle["min-height"],
            row_area_h,
            gs.v_chrome,
            gs.is_bb,
            measurer,
            horizontal=False,
        )
        max_h = _resolve_size_kw_or_len(
            istyle["max-height"],
            row_area_h,
            gs.v_chrome,
            gs.is_bb,
            measurer,
            horizontal=False,
        )
        mar_t_val = gs.mar_t or 0.0
        mar_b_val = gs.mar_b or 0.0
        a_kw, _ = _parse_alignment(gs.align_self)
        can_stretch_v = (
            spec_h is None
            and gs.mar_t is not None
            and gs.mar_b is not None
            and (
                a_kw == "stretch"
                or (
                    a_kw == "normal"
                    and not isinstance(gs.box, ReplacedBox)
                    # An item with a ratio keeps the height its width gives it.
                    and (
                        istyle["aspect-ratio"] == "auto" or style_ratio(istyle) is None
                    )
                )
            )
        )
        if spec_h is not None:
            target_h = _clamp(spec_h, min_h or 0.0, max_h)
            target_def_h: float | None = target_h
        elif can_stretch_v:
            target_h = _clamp(
                max(0.0, row_area_h - gs.v_chrome - mar_t_val - mar_b_val),
                min_h or 0.0,
                max_h,
            )
            target_def_h = target_h
            if (
                isinstance(gs.box, ReplacedBox)
                and (eff_ratio := effective_replaced_natural(gs.box).ratio) is not None
                and istyle["width"] == "auto"
                and not gs.stretched_w
            ):
                # The width follows from the stretched height. The tracks were
                # sized before it was known and are not sized again.
                gs.used_w = _clamp(target_h * eff_ratio, gs.min_w, gs.max_w)
        else:
            target_h = _clamp(gs.used_h, min_h or 0.0, max_h)
            target_def_h = None

        row_is_definite = container_def_h is not None or all(
            _resolve_fixed_fn(
                sized_rows[k].min_fn, container_def_h, measurer, horizontal=False
            )
            is not None
            and _resolve_fixed_fn(
                sized_rows[k].max_fn, container_def_h, measurer, horizontal=False
            )
            is not None
            for k in range(gs.row_start, gs.row_end)
        )
        need_relayout = (target_def_h is not None and target_def_h != gs.used_h) or (
            target_def_h is not None and row_is_definite and gs.used_def_h is None
        )
        if need_relayout:
            fr, _, ch, f_bl, l_bl = yield from _measure_item(
                ctx,
                gs.box,
                col_area_w,
                row_area_h,
                gs.used_w,
                target_def_h,
                frame_fn,
            )
            gs.frame = fr
            gs.used_h = ch
            gs.used_def_h = target_def_h
            gs.first_bl = f_bl
            gs.last_bl = l_bl
        else:
            gs.used_h = target_h

        # Horizontal alignment & auto margins inside column area.
        item_bw = gs.h_chrome + gs.used_w
        h_free = col_area_w - item_bw - (gs.mar_l or 0.0) - (gs.mar_r or 0.0)
        # Auto margins absorb no overflow: the item spills over the end edge.
        auto_off = min(0.0, h_free) if is_rtl else 0.0
        if gs.mar_l is None and gs.mar_r is None:
            share = max(0.0, h_free / 2.0)
            gs.mar_l = share
            gs.mar_r = share
            h_off = auto_off
        elif gs.mar_l is None:
            gs.mar_l = max(0.0, h_free)
            h_off = auto_off
        elif gs.mar_r is None:
            gs.mar_r = max(0.0, h_free)
            h_off = auto_off
        else:
            h_off = compute_alignment_offset(
                gs.justify_self,
                h_free,
                is_horizontal=True,
                writing_dir=writing_dir,
            )
            if is_rtl:
                # The offset counts from the start, which is the right edge.
                h_off = h_free - h_off
        gs.rel_x = c0 + gs.mar_l + h_off

        if a_kw in ("baseline", "first baseline") and gs.first_bl is not None:
            ascent = (gs.mar_t or 0.0) + gs.first_bl
            if (
                gs.row_start not in first_bl_group
                or ascent > first_bl_group[gs.row_start]
            ):
                first_bl_group[gs.row_start] = ascent
        elif a_kw == "last baseline" and gs.last_bl is not None:
            row_idx_last = gs.row_end - 1
            item_bh = gs.v_chrome + gs.used_h
            descent = (gs.mar_b or 0.0) + max(0.0, item_bh - gs.last_bl)
            if (
                row_idx_last not in last_bl_group
                or descent > last_bl_group[row_idx_last]
            ):
                last_bl_group[row_idx_last] = descent

    # 6. Vertical placement & final geometry.
    content_x = ox + st.bor_l + st.pad_l
    content_y = oy + st.bor_t + st.pad_t
    container_first_bl: float | None = None
    container_last_bl: float | None = None

    for gs in item_states:
        r0 = row_starts[gs.row_start]
        r1 = row_ends[gs.row_end - 1]
        row_area_h = max(0.0, r1 - r0)
        item_bh = gs.v_chrome + gs.used_h
        v_free = row_area_h - item_bh - (gs.mar_t or 0.0) - (gs.mar_b or 0.0)

        a_kw, _ = _parse_alignment(gs.align_self)
        if gs.mar_t is None and gs.mar_b is None:
            share = max(0.0, v_free / 2.0)
            gs.mar_t = share
            gs.mar_b = share
            v_off = 0.0
        elif gs.mar_t is None:
            gs.mar_t = max(0.0, v_free)
            v_off = 0.0
        elif gs.mar_b is None:
            gs.mar_b = max(0.0, v_free)
            v_off = 0.0
        elif a_kw in ("baseline", "first baseline") and gs.first_bl is not None:
            max_asc = first_bl_group.get(gs.row_start, gs.mar_t + gs.first_bl)
            v_off = max(0.0, max_asc - (gs.mar_t + gs.first_bl))
        elif a_kw == "last baseline" and gs.last_bl is not None:
            row_idx_last = gs.row_end - 1
            max_desc = last_bl_group.get(
                row_idx_last, gs.mar_b + max(0.0, item_bh - gs.last_bl)
            )
            v_off = max(0.0, row_area_h - gs.mar_t - max_desc - gs.last_bl)
        else:
            v_off = compute_alignment_offset(
                gs.align_self,
                v_free,
                is_reverse_axis=False,
                is_horizontal=False,
                writing_dir=writing_dir,
            )
        gs.rel_y = r0 + gs.mar_t + v_off

        assert gs.mar_l is not None
        assert gs.mar_r is not None
        assert gs.mar_t is not None
        assert gs.mar_b is not None
        gs.box.margin = Edges(gs.mar_t, gs.mar_r, gs.mar_b, gs.mar_l)

        bx_raw = content_x + gs.rel_x
        by_raw = content_y + gs.rel_y
        bw_raw = gs.h_chrome + gs.used_w
        bh_raw = gs.v_chrome + gs.used_h

        if is_grid_measurer:
            bx = measurer.snap_inline(bx_raw)
            bx_end = max(bx, measurer.snap_inline(bx_raw + bw_raw))
            by = measurer.snap_block(by_raw)
            by_end = max(by, measurer.snap_block(by_raw + bh_raw))
            snapped_cw = max(0.0, (bx_end - bx) - gs.h_chrome)
            snapped_ch = max(0.0, (by_end - by) - gs.v_chrome)
            if snapped_cw != gs.used_w or (
                gs.used_def_h is not None and snapped_ch != gs.used_def_h
            ):
                new_def_h = snapped_ch if gs.used_def_h is not None else None
                fr, _, ch, f_bl, l_bl = yield from _measure_item(
                    ctx,
                    gs.box,
                    max(0.0, col_ends[gs.col_end - 1] - col_starts[gs.col_start]),
                    row_area_h,
                    snapped_cw,
                    new_def_h,
                    frame_fn,
                )
                gs.frame = fr
                gs.used_w = snapped_cw
                gs.used_h = ch
                gs.first_bl = f_bl
                gs.last_bl = l_bl
            bx_raw, by_raw = bx, by
            bw_raw = bx_end - bx
            bh_raw = (
                by_end - by
                if gs.used_def_h is not None
                else max(by_end - by, gs.v_chrome + gs.used_h)
            )

        if isinstance(gs.box, ReplacedBox):
            gs.box.border_box = Rect(bx_raw, by_raw, bw_raw, bh_raw)
            if not is_root:
                frame.members.append(gs.box)
        else:
            assert gs.frame is not None
            gs.box.border_box = Rect(0.0, 0.0, bw_raw, bh_raw)
            frame.subframes.append((gs.frame, bx_raw, by_raw))

        if ctx.record_pos and gs.box.style["position"] == "relative":
            c_area_w = max(
                0.0, abs(col_ends[gs.col_end - 1] - col_starts[gs.col_start])
            )
            ctx.cb_info[id(gs.box)] = (
                c_area_w,
                row_area_h if container_def_h is not None else None,
            )

        if box.overflow_clip == 0:
            if gs.row_start == 0 and gs.first_bl is not None:
                cand = st.bor_t + st.pad_t + gs.rel_y + gs.first_bl
                if container_first_bl is None:
                    container_first_bl = cand
            if gs.row_end == len(sized_rows) and gs.last_bl is not None:
                container_last_bl = st.bor_t + st.pad_t + gs.rel_y + gs.last_bl

    box.grid_geometry = _GridGeometry(
        col_starts=col_starts,
        col_ends=col_ends,
        row_starts=row_starts,
        row_ends=row_ends,
        explicit_col_offset=max(0, -min_c),
        explicit_row_offset=max(0, -min_r),
        explicit_col_count=len(col_defs),
        explicit_row_count=len(row_defs),
        col_line_names=col_names,
        row_line_names=row_names,
        areas=areas,
        direction=writing_dir,
    )

    st.content_h = used_container_h
    st.self_collapsing = False
    st.top_group = (st.mar_t, 0.0) if st.mar_t >= 0.0 else (0.0, -st.mar_t)
    st.bottom_group = (st.mar_b, 0.0) if st.mar_b >= 0.0 else (0.0, -st.mar_b)
    border_w = st.bor_l + st.pad_l + st.content_w + st.pad_r + st.bor_r
    border_h = st.bor_t + st.pad_t + st.content_h + st.pad_b + st.bor_b
    box.border_box = Rect(ox, oy, border_w, border_h)

    if container_first_bl is not None:
        ctx.first_baselines[id(box)] = container_first_bl
    if container_last_bl is not None:
        ctx.last_baselines[id(box)] = container_last_bl
    if box.is_inline_block:
        if container_last_bl is not None:
            ctx.ib_baselines[id(box)] = st.mar_t + container_last_bl
        else:
            ctx.ib_baselines[id(box)] = st.mar_t + border_h + st.mar_b

    ctx.states[id(box)] = st
    return frame
