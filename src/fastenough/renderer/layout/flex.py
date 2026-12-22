"""CSS Flexible Box Layout Module Level 1 and Box Alignment 3 for flex."""

from __future__ import annotations

import math
from typing import Any

from fastenough.css import values

from ..boxes import (
    BlockBox,
    Box,
    ReplacedBox,
    container_size_axes,
    effective_replaced_natural,
)
from ..fonts.metrics import TextMeasurer
from ..geometry import Edges, Rect
from ._lengths import has_percentage, resolve_non_pct_length
from ._ratio import h_to_w, ratio_border_box, style_ratio, w_to_h
from .intrinsic import (
    IntrinsicSizes,
    compute_intrinsic_sizes,
    fieldset_min_width,
    resolve_fit_content,
)
from .replaced import compute_replaced_size

_MAX_FINITE = 1e15
_SCROLL_OVERFLOWS = frozenset({"hidden", "scroll", "auto"})


def _sanitize(val: float, default: float = 0.0) -> float:
    """Clamp non-finite or extreme floats to a safe finite range."""
    if not math.isfinite(val):
        return default
    if val > _MAX_FINITE:
        return _MAX_FINITE
    if val < -_MAX_FINITE:
        return -_MAX_FINITE
    return val


def _clamp(val: float, min_val: float, max_val: float | None) -> float:
    if max_val is not None and val > max_val:
        val = max_val
    return max(val, min_val)


def _resolve_length(val: Any, basis: float) -> float:
    """Resolve a computed length, ``Percentage``, or ``Calc`` against ``basis``."""
    if isinstance(val, (int, float)):
        return _sanitize(float(val))
    if isinstance(val, values.Percentage):
        return _sanitize(basis * val.value / 100.0)
    if isinstance(val, values.Calc):
        return _sanitize(float(val.resolve(basis)))
    return 0.0


def _resolve_gap(
    val: Any,
    basis: float | None,
    measurer: TextMeasurer,
    *,
    horizontal: bool,
) -> float:
    """Resolve ``row-gap`` / ``column-gap`` (``normal`` -> 0 in flex)."""
    if val == "normal" or val is None:
        return 0.0
    if has_percentage(val):
        if basis is None:
            return 0.0
        raw = _resolve_length(val, basis)
    else:
        resolved = resolve_non_pct_length(val)
        if resolved is None:
            return 0.0
        raw = _sanitize(resolved)
    if raw <= 0.0:
        return 0.0
    snapped = measurer.snap_inline(raw) if horizontal else measurer.snap_block(raw)
    return max(0.0, _sanitize(snapped))


def _resolve_size_kw_or_len(
    raw: Any,
    basis: float | None,
    chrome: float,
    is_border_box: bool,
    measurer: TextMeasurer,
    *,
    horizontal: bool,
    item: Box | None = None,
    cache: dict[int, IntrinsicSizes] | None = None,
    avail: float | None = None,
) -> float | None:
    """Resolve a definite length/percentage size to content-box px, or ``None``.

    With ``item`` and ``cache`` a width keyword (``min-content``,
    ``max-content``, ``fit-content``) of the item resolves to its content size,
    ``fit-content`` against ``avail`` (the room left for the content, the
    item's own when ``None``); the block axis keywords behave as ``auto``.
    """
    if raw in ("min-content", "max-content", "fit-content"):
        if not horizontal or item is None or cache is None:
            return None
        if isinstance(item, ReplacedBox):
            return None
        intrinsic = compute_intrinsic_sizes(item, measurer, cache)
        if raw == "min-content":
            return intrinsic.min_content
        if raw == "max-content":
            return intrinsic.max_content
        if avail is None:
            return intrinsic.max_content
        return resolve_fit_content(intrinsic, max(0.0, avail))
    if raw in ("auto", "none", "content"):
        return None
    if has_percentage(raw):
        if basis is None:
            return None
        px = _resolve_length(raw, basis)
    else:
        resolved = resolve_non_pct_length(raw)
        if resolved is None:
            return None
        px = _sanitize(resolved)
    snapped = measurer.snap_inline(px) if horizontal else measurer.snap_block(px)
    if is_border_box:
        snapped -= chrome
    return max(0.0, _sanitize(snapped))


def _parse_alignment(raw: str) -> tuple[str, str | None]:
    """Split an alignment value into ``(keyword, overflow_mode)``."""
    if raw.startswith("safe "):
        return raw[5:], "safe"
    if raw.startswith("unsafe "):
        return raw[7:], "unsafe"
    return raw, None


def compute_alignment_offset(
    alignment: str,
    free_space: float,
    *,
    is_reverse_axis: bool = False,
    is_horizontal: bool = True,
    writing_dir: str = "ltr",
    is_content_align: bool = False,
) -> float:
    """Return the offset from axis-start for a single item or line.

    ``is_reverse_axis`` says that ``flex-direction`` or ``flex-wrap`` reverses
    the axis against the writing direction. A right-to-left direction alone is
    not a reversed axis: its start is the right edge, and the caller measures
    the offset from there.
    """
    kw, overflow = _parse_alignment(alignment)
    if free_space < 0.0 and overflow == "safe":
        # Overflowing safe alignment is start, not flex-start.
        return free_space if is_reverse_axis else 0.0

    if kw in ("normal", "stretch", "flex-start"):
        return 0.0
    if kw == "flex-end":
        return free_space
    if kw == "center":
        return free_space / 2.0
    if kw in ("start", "self-start"):
        return free_space if is_reverse_axis else 0.0
    if kw in ("end", "self-end"):
        return 0.0 if is_reverse_axis else free_space
    if kw == "left":
        if not is_horizontal:
            # On a vertical axis it behaves as start.
            return free_space if is_reverse_axis else 0.0
        # Physical left: axis-start when LTR & not reversed, or RTL & reversed.
        left_is_start = (writing_dir == "ltr") ^ is_reverse_axis
        return 0.0 if left_is_start else free_space
    if kw == "right":
        if not is_horizontal:
            # On a vertical axis it behaves as start.
            return free_space if is_reverse_axis else 0.0
        right_is_start = (writing_dir == "rtl") ^ is_reverse_axis
        return 0.0 if right_is_start else free_space
    if is_content_align:
        if kw == "space-between":
            return 0.0
        if kw in ("space-around", "space-evenly"):
            return free_space / 2.0
    return 0.0


def distribute_alignment(
    alignment: str,
    free_space: float,
    count: int,
    *,
    is_reverse_axis: bool = False,
    is_horizontal: bool = True,
    writing_dir: str = "ltr",
) -> tuple[float, float]:
    """Return ``(initial_offset, between_gap)`` for ``justify-content`` / ``align-content``."""
    if count <= 0:
        return 0.0, 0.0
    kw, overflow = _parse_alignment(alignment)
    if free_space < 0.0 and (
        overflow == "safe" or kw in ("space-around", "space-evenly")
    ):
        # Box Alignment 3 §4.3: the two fall back to "safe center".
        return (free_space if is_reverse_axis else 0.0), 0.0

    if kw == "space-between":
        if count == 1 or free_space <= 0.0:
            return 0.0, 0.0
        return 0.0, free_space / (count - 1)
    if kw == "space-around":
        step = free_space / count
        return step / 2.0, step
    if kw == "space-evenly":
        step = free_space / (count + 1)
        return step, step

    offset = compute_alignment_offset(
        alignment,
        free_space,
        is_reverse_axis=is_reverse_axis,
        is_horizontal=is_horizontal,
        writing_dir=writing_dir,
        is_content_align=True,
    )
    return offset, 0.0


class _FlexItemState:
    """Layout state for a single flex item during one container layout."""

    __slots__ = (
        "align_self",
        "base_size",
        "bor_b",
        "bor_l",
        "bor_r",
        "bor_t",
        "box",
        "can_stretch",
        "cross_chrome",
        "cross_pos",
        "cross_size",
        "definite_cross",
        "first_bl",
        "flex_factor",
        "frame",
        "frozen",
        "grow",
        "has_definite_basis",
        "hyp_cross",
        "hyp_main",
        "iy_cont",
        "last_bl",
        "main_chrome",
        "main_pos",
        "mar_b",
        "mar_l",
        "mar_r",
        "mar_t",
        "max_cross",
        "max_main",
        "measured_ch",
        "min_cross",
        "min_main",
        "outer_hyp_cross",
        "outer_hyp_main",
        "pad_b",
        "pad_l",
        "pad_r",
        "pad_t",
        "raw_align_self",
        "shrink",
        "spec_cross",
        "used_def_h",
        "used_h",
        "used_main",
        "used_w",
    )

    def __init__(self, box: Box) -> None:
        self.box = box
        self.pad_l = 0.0
        self.pad_r = 0.0
        self.pad_t = 0.0
        self.pad_b = 0.0
        self.bor_l = 0.0
        self.bor_r = 0.0
        self.bor_t = 0.0
        self.bor_b = 0.0
        self.mar_l: float | None = 0.0
        self.mar_r: float | None = 0.0
        self.mar_t: float | None = 0.0
        self.mar_b: float | None = 0.0
        self.main_chrome = 0.0
        self.cross_chrome = 0.0
        self.grow = 0.0
        self.shrink = 1.0
        self.base_size = 0.0
        self.min_main = 0.0
        self.max_main: float | None = None
        self.hyp_main = 0.0
        self.outer_hyp_main = 0.0
        self.used_main = 0.0
        self.frozen = False
        self.flex_factor = 0.0
        self.has_definite_basis = False
        self.iy_cont = False
        self.min_cross = 0.0
        self.max_cross: float | None = None
        self.spec_cross: float | None = None
        self.definite_cross: float | None = None
        self.can_stretch = False
        self.raw_align_self = "auto"
        self.align_self = "normal"
        self.hyp_cross = 0.0
        self.outer_hyp_cross = 0.0
        self.cross_size = 0.0
        self.used_w = 0.0
        self.used_h = 0.0
        self.used_def_h: float | None = None
        self.measured_ch: float | None = None
        self.frame: Any = None
        self.first_bl: float | None = None
        self.last_bl: float | None = None
        self.main_pos = 0.0
        self.cross_pos = 0.0


def _measure_item(
    ctx: Any,
    item: Box,
    container_w: float,
    container_def_h: float | None,
    content_w: float,
    definite_h: float | None,
    frame_fn: Any,
) -> Any:
    """Lay out or return cached ``(frame, cw, ch, first_bl, last_bl)`` for ``item``."""
    measurer: TextMeasurer = ctx.measurer
    content_w = max(0.0, _sanitize(content_w))
    if definite_h is not None:
        definite_h = max(0.0, _sanitize(definite_h))

    if isinstance(item, ReplacedBox):
        rep_w, rep_h = compute_replaced_size(
            item, container_w, container_def_h, measurer
        )
        if definite_h is not None:
            ch = definite_h
        elif (
            item.style["height"] == "auto"
            and item.natural.ratio is not None
            and content_w != rep_w
        ):
            ch = measurer.snap_block(content_w / item.natural.ratio)
        else:
            ch = rep_h
        return (None, content_w, max(0.0, _sanitize(ch)), None, None)

    key = (id(item), container_w, container_def_h, content_w, definite_h)
    cache = ctx.flex_measure_cache
    cached = cache.get(key)
    if cached is not None:
        if ctx.is_frame_live(cached[0]) and (
            ctx.deferred is None or ctx.ensure_frame_valid(cached[0])
        ):
            return cached
        del cache[key]

    fr = yield frame_fn(
        ctx,
        item,
        container_w,
        container_def_h,
        "start",
        item.style["direction"],
        False,
        abs_size=(content_w, definite_h),
    )
    ist = ctx.states[id(item)]
    ch = max(0.0, _sanitize(ist.content_h))
    f_bl = ctx.first_baselines.get(id(item))
    l_bl = ctx.last_baselines.get(id(item))
    res = (fr, content_w, ch, f_bl, l_bl)
    cache[key] = res
    return res


def _resolve_flexible_lengths(
    line: list[_FlexItemState],
    target_main: float,
    main_gap: float,
    is_row: bool,
) -> None:
    """CSS Flexbox 1 §9.7 flexible length resolution for one line."""
    n = len(line)
    if n == 0:
        return
    gaps_total = main_gap * (n - 1)
    hyp_sum = sum(it.outer_hyp_main for it in line) + gaps_total
    growing = hyp_sum < target_main

    for it in line:
        it.flex_factor = it.grow if growing else it.shrink
        it.frozen = False
        it.used_main = it.hyp_main
        if (
            it.flex_factor <= 0.0
            or (growing and it.base_size > it.hyp_main)
            or (not growing and it.base_size < it.hyp_main)
        ):
            it.frozen = True

    def _item_margin_sum(it: _FlexItemState) -> float:
        if is_row:
            return (it.mar_l or 0.0) + (it.mar_r or 0.0)
        return (it.mar_t or 0.0) + (it.mar_b or 0.0)

    initial_free = target_main - gaps_total
    for it in line:
        extra = it.main_chrome + _item_margin_sum(it)
        if it.frozen:
            initial_free -= it.used_main + extra
        else:
            initial_free -= it.base_size + extra
    initial_free = _sanitize(initial_free)

    for _ in range(n + 1):
        unfrozen = [it for it in line if not it.frozen]
        if not unfrozen:
            break

        remaining_free = target_main - gaps_total
        for it in line:
            extra = it.main_chrome + _item_margin_sum(it)
            if it.frozen:
                remaining_free -= it.used_main + extra
            else:
                remaining_free -= it.base_size + extra
        remaining_free = _sanitize(remaining_free)

        sum_factors = sum(it.flex_factor for it in unfrozen)
        if sum_factors < 1.0:
            scaled = _sanitize(initial_free * sum_factors)
            if abs(scaled) < abs(remaining_free):
                remaining_free = scaled

        if growing:
            weights = [_sanitize(it.grow) for it in unfrozen]
        else:
            weights = [_sanitize(it.shrink * it.base_size) for it in unfrozen]
        max_w = max(weights) if weights else 0.0
        if max_w <= 0.0 or remaining_free == 0.0:
            for it in unfrozen:
                it.used_main = _clamp(it.base_size, it.min_main, it.max_main)
                it.frozen = True
            break

        norm_w = [w / max_w for w in weights]
        total_w = sum(norm_w)
        if total_w <= 0.0:
            for it in unfrozen:
                it.used_main = _clamp(it.base_size, it.min_main, it.max_main)
                it.frozen = True
            break

        targets: list[float] = []
        clamped: list[float] = []
        violations: list[float] = []
        for it, nw in zip(unfrozen, norm_w, strict=False):
            t = _sanitize(it.base_size + remaining_free * (nw / total_w))
            c = _clamp(t, it.min_main, it.max_main)
            targets.append(t)
            clamped.append(c)
            violations.append(c - t)

        total_violation = sum(violations)
        if abs(total_violation) <= 1e-9:
            for it, c in zip(unfrozen, clamped, strict=False):
                it.used_main = c
                it.frozen = True
            break

        froze_any = False
        if total_violation > 0.0:
            for it, c, v in zip(unfrozen, clamped, violations, strict=False):
                if v > 0.0:
                    it.used_main = c
                    it.frozen = True
                    froze_any = True
        else:
            for it, c, v in zip(unfrozen, clamped, violations, strict=False):
                if v < 0.0:
                    it.used_main = c
                    it.frozen = True
                    froze_any = True
        if not froze_any:
            for it, c in zip(unfrozen, clamped, strict=False):
                it.used_main = c
                it.frozen = True
            break


def layout_flex_container(
    ctx: Any,
    box: BlockBox,
    st: Any,
    ox: float,
    oy: float,
    is_root: bool,
    frame_cls: Any,
    frame_fn: Any,
) -> Any:
    """Job: lay out a flex container ``box`` and return its ``_Frame``."""
    measurer: TextMeasurer = ctx.measurer
    style = box.style
    frame = frame_cls(box)
    items = box.flex_items

    flex_dir = style["flex-direction"]
    is_row = flex_dir in ("row", "row-reverse")
    is_reverse = flex_dir in ("row-reverse", "column-reverse")
    flex_wrap = style["flex-wrap"]
    is_single_line = flex_wrap == "nowrap"
    wrap_reverse = flex_wrap == "wrap-reverse"
    writing_dir = style["direction"]

    container_w = max(0.0, _sanitize(st.content_w))
    container_def_h = (
        max(0.0, _sanitize(st.definite_h)) if st.definite_h is not None else None
    )

    container_main_def = container_w if is_row else container_def_h
    container_cross_def = container_def_h if is_row else container_w

    col_gap = _resolve_gap(style["column-gap"], container_w, measurer, horizontal=True)
    row_gap = _resolve_gap(
        style["row-gap"], container_def_h, measurer, horizontal=False
    )
    main_gap = col_gap if is_row else row_gap
    cross_gap = row_gap if is_row else col_gap

    # Record static positions for direct abs-pos children (updated in position.py).
    if ctx.record_pos and box.has_abs_pos:
        cx0 = ox + st.bor_l + st.pad_l
        cy0 = oy + st.bor_t + st.pad_t
        for child in box.children:
            if child.is_abs_pos:
                ctx.static_pos[id(child)] = (cx0, cy0)
                frame.abs_static.append(child)

    if not items:
        raw_h = 0.0 if st.definite_h is None else max(0.0, _sanitize(st.definite_h))
        st.content_h = _clamp(raw_h, st.min_h, st.max_h)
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

    align_items = style["align-items"]
    item_states: list[_FlexItemState] = []

    # 1. Chrome, base sizes, automatic minimum sizes, and hypothetical main sizes (§9.2).
    for item in items:
        ist = _FlexItemState(item)
        istyle = item.style
        is_bb = istyle["box-sizing"] == "border-box"

        ist.pad_l = max(
            0.0,
            measurer.snap_inline(_resolve_length(istyle["padding-left"], container_w)),
        )
        ist.pad_r = max(
            0.0,
            measurer.snap_inline(_resolve_length(istyle["padding-right"], container_w)),
        )
        ist.pad_t = max(
            0.0,
            measurer.snap_block(_resolve_length(istyle["padding-top"], container_w)),
        )
        ist.pad_b = max(
            0.0,
            measurer.snap_block(_resolve_length(istyle["padding-bottom"], container_w)),
        )
        ist.bor_l = max(0.0, measurer.snap_inline(float(istyle["border-left-width"])))
        ist.bor_r = max(0.0, measurer.snap_inline(float(istyle["border-right-width"])))
        ist.bor_t = max(0.0, measurer.snap_block(float(istyle["border-top-width"])))
        ist.bor_b = max(0.0, measurer.snap_block(float(istyle["border-bottom-width"])))

        raw_ml = istyle["margin-left"]
        raw_mr = istyle["margin-right"]
        raw_mt = istyle["margin-top"]
        raw_mb = istyle["margin-bottom"]
        ist.mar_l = (
            None
            if raw_ml == "auto"
            else measurer.snap_inline(_resolve_length(raw_ml, container_w))
        )
        ist.mar_r = (
            None
            if raw_mr == "auto"
            else measurer.snap_inline(_resolve_length(raw_mr, container_w))
        )
        ist.mar_t = (
            None
            if raw_mt == "auto"
            else measurer.snap_block(_resolve_length(raw_mt, container_w))
        )
        ist.mar_b = (
            None
            if raw_mb == "auto"
            else measurer.snap_block(_resolve_length(raw_mb, container_w))
        )

        item.padding = Edges(ist.pad_t, ist.pad_r, ist.pad_b, ist.pad_l)
        item.border = Edges(ist.bor_t, ist.bor_r, ist.bor_b, ist.bor_l)
        item.margin = Edges(
            ist.mar_t or 0.0,
            ist.mar_r or 0.0,
            ist.mar_b or 0.0,
            ist.mar_l or 0.0,
        )

        horiz_chrome = ist.pad_l + ist.pad_r + ist.bor_l + ist.bor_r
        vert_chrome = ist.pad_t + ist.pad_b + ist.bor_t + ist.bor_b
        ist.main_chrome = horiz_chrome if is_row else vert_chrome
        ist.cross_chrome = vert_chrome if is_row else horiz_chrome
        main_mar_sum = (
            ((ist.mar_l or 0.0) + (ist.mar_r or 0.0))
            if is_row
            else ((ist.mar_t or 0.0) + (ist.mar_b or 0.0))
        )
        cross_mar_sum = (
            ((ist.mar_t or 0.0) + (ist.mar_b or 0.0))
            if is_row
            else ((ist.mar_l or 0.0) + (ist.mar_r or 0.0))
        )

        ist.grow = max(0.0, _sanitize(float(istyle["flex-grow"])))
        ist.shrink = max(0.0, _sanitize(float(istyle["flex-shrink"])))

        raw_align = istyle["align-self"]
        ist.raw_align_self = raw_align
        ist.align_self = align_items if raw_align == "auto" else raw_align
        align_kw, _ = _parse_alignment(ist.align_self)

        raw_cross_spec = istyle["height"] if is_row else istyle["width"]
        raw_min_cross = istyle["min-height"] if is_row else istyle["min-width"]
        raw_max_cross = istyle["max-height"] if is_row else istyle["max-width"]

        ist.min_cross = (
            _resolve_size_kw_or_len(
                raw_min_cross,
                container_cross_def,
                ist.cross_chrome,
                is_bb,
                measurer,
                horizontal=not is_row,
                item=item,
                cache=ctx.intrinsic_cache,
                avail=container_w - ist.cross_chrome - cross_mar_sum,
            )
            or (
                None
                if is_row
                else fieldset_min_width(
                    item, raw_min_cross, measurer, ctx.intrinsic_cache
                )
            )
            or 0.0
        )
        ist.max_cross = _resolve_size_kw_or_len(
            raw_max_cross,
            container_cross_def,
            ist.cross_chrome,
            is_bb,
            measurer,
            horizontal=not is_row,
            item=item,
            cache=ctx.intrinsic_cache,
            avail=container_w - ist.cross_chrome - cross_mar_sum,
        )
        spec_cross = _resolve_size_kw_or_len(
            raw_cross_spec,
            container_cross_def,
            ist.cross_chrome,
            is_bb,
            measurer,
            horizontal=not is_row,
            item=item,
            cache=ctx.intrinsic_cache,
            avail=container_w - ist.cross_chrome - cross_mar_sum,
        )
        ist.spec_cross = (
            _clamp(spec_cross, ist.min_cross, ist.max_cross)
            if spec_cross is not None
            else None
        )

        cross_margins_non_auto = (
            (ist.mar_t is not None and ist.mar_b is not None)
            if is_row
            else (ist.mar_l is not None and ist.mar_r is not None)
        )
        ist.can_stretch = (
            align_kw in ("stretch", "normal")
            and raw_cross_spec == "auto"
            and cross_margins_non_auto
        )

        # Main-axis constraints and flex base size.
        raw_basis = istyle["flex-basis"]
        raw_main_spec = istyle["width"] if is_row else istyle["height"]
        raw_min_main = istyle["min-width"] if is_row else istyle["min-height"]
        raw_max_main = istyle["max-width"] if is_row else istyle["max-height"]

        ist.max_main = _resolve_size_kw_or_len(
            raw_max_main,
            container_main_def,
            ist.main_chrome,
            is_bb,
            measurer,
            horizontal=is_row,
            item=item,
            cache=ctx.intrinsic_cache,
            avail=(
                None
                if container_main_def is None
                else container_main_def - ist.main_chrome - main_mar_sum
            ),
        )

        intr: IntrinsicSizes | None = None
        if is_row and not isinstance(item, ReplacedBox):
            intr = compute_intrinsic_sizes(item, measurer, ctx.intrinsic_cache)

        # Tentative cross width for column base/min measurement.
        tentative_col_w = 0.0
        if not is_row:
            if ist.spec_cross is not None:
                tentative_col_w = ist.spec_cross
            elif ist.can_stretch and (
                is_single_line or not isinstance(item, ReplacedBox)
            ):
                tentative_col_w = _clamp(
                    max(0.0, container_w - ist.cross_chrome - cross_mar_sum),
                    ist.min_cross,
                    ist.max_cross,
                )
            else:
                if isinstance(item, ReplacedBox):
                    rep_w, _ = compute_replaced_size(
                        item, container_w, container_def_h, measurer
                    )
                    tentative_col_w = _clamp(rep_w, ist.min_cross, ist.max_cross)
                else:
                    c_intr = compute_intrinsic_sizes(
                        item, measurer, ctx.intrinsic_cache
                    )
                    avail_cw = max(0.0, container_w - ist.cross_chrome - cross_mar_sum)
                    stf = min(c_intr.max_content, max(c_intr.min_content, avail_cw))
                    tentative_col_w = _clamp(stf, ist.min_cross, ist.max_cross)

        effective_basis = raw_main_spec if raw_basis == "auto" else raw_basis
        resolved_basis = _resolve_size_kw_or_len(
            effective_basis,
            container_main_def,
            ist.main_chrome,
            is_bb,
            measurer,
            horizontal=is_row,
        )
        _ix_cont, iy_cont = container_size_axes(item)
        ist.has_definite_basis = resolved_basis is not None
        ist.iy_cont = iy_cont
        rep_main = 0.0
        if is_row and isinstance(item, ReplacedBox):
            ratio = effective_replaced_natural(item).ratio
            if (
                is_single_line
                and container_def_h is not None
                and ist.can_stretch
                and ratio is not None
                and raw_main_spec == "auto"
            ):
                # The stretched height is definite (§9.8), so the width
                # follows from it and the image keeps its ratio.
                rep_main = ratio * _clamp(
                    max(0.0, container_def_h - ist.cross_chrome - cross_mar_sum),
                    ist.min_cross,
                    ist.max_cross,
                )
            else:
                rep_main, _ = compute_replaced_size(
                    item, container_w, container_def_h, measurer
                )
        if resolved_basis is not None:
            ist.base_size = resolved_basis
        elif is_row:
            if isinstance(item, ReplacedBox):
                ist.base_size = rep_main
            else:
                assert intr is not None
                ratio_main = None
                if effective_basis == "auto" and istyle["aspect-ratio"] != "auto":
                    # Flexbox 1 §9.2: a definite cross size and a ratio give
                    # the flex base size.
                    ratio = style_ratio(istyle)
                    cross: float | None = None
                    if ist.spec_cross is not None:
                        cross = ist.spec_cross
                    elif (
                        is_single_line
                        and container_def_h is not None
                        and ist.can_stretch
                    ):
                        cross = _clamp(
                            max(
                                0.0, container_def_h - ist.cross_chrome - cross_mar_sum
                            ),
                            ist.min_cross,
                            ist.max_cross,
                        )
                    if ratio is not None and cross is not None:
                        ratio_main = h_to_w(
                            ratio,
                            cross,
                            ist.main_chrome,
                            ist.cross_chrome,
                            ratio_border_box(istyle),
                        )
                if ratio_main is not None:
                    ist.base_size = measurer.snap_inline(ratio_main)
                elif effective_basis == "min-content":
                    ist.base_size = intr.min_content
                elif (
                    effective_basis == "fit-content" and container_main_def is not None
                ):
                    avail_m = max(
                        0.0, container_main_def - ist.main_chrome - main_mar_sum
                    )
                    ist.base_size = resolve_fit_content(intr, avail_m)
                else:
                    ist.base_size = intr.max_content
        else:
            # Column: measure content height at tentative width.
            if iy_cont and effective_basis in (
                "auto",
                "content",
                "min-content",
                "max-content",
                "fit-content",
            ):
                ist.measured_ch = None
                ratio_main = None
                if effective_basis == "auto" and istyle["aspect-ratio"] != "auto":
                    ratio = style_ratio(istyle)
                    if ratio is not None:
                        ratio_main = w_to_h(
                            ratio,
                            tentative_col_w,
                            ist.cross_chrome,
                            ist.main_chrome,
                            ratio_border_box(istyle),
                        )
                if ratio_main is not None:
                    ist.base_size = measurer.snap_block(ratio_main)
                    ist.has_definite_basis = True
                else:
                    ist.base_size = 0.0
            else:
                fr, _, ch, f_bl, l_bl = yield from _measure_item(
                    ctx,
                    item,
                    container_w,
                    container_def_h,
                    tentative_col_w,
                    None,
                    frame_fn,
                )
                ist.frame = fr
                ist.first_bl = f_bl
                ist.last_bl = l_bl
                ist.measured_ch = ch
                ist.base_size = ch

        # Minimum main size (§4.5 automatic minimum size when min-* is "auto").
        if raw_min_main != "auto":
            ist.min_main = (
                _resolve_size_kw_or_len(
                    raw_min_main,
                    container_main_def,
                    ist.main_chrome,
                    is_bb,
                    measurer,
                    horizontal=is_row,
                    item=item,
                    cache=ctx.intrinsic_cache,
                    avail=(
                        None
                        if container_main_def is None
                        else container_main_def - ist.main_chrome - main_mar_sum
                    ),
                )
                or (
                    fieldset_min_width(
                        item, raw_min_main, measurer, ctx.intrinsic_cache
                    )
                    if is_row
                    else None
                )
                or 0.0
            )
        elif not is_row and iy_cont:
            ist.min_main = 0.0
        else:
            overflow_main = istyle["overflow-x"] if is_row else istyle["overflow-y"]
            if overflow_main in _SCROLL_OVERFLOWS:
                ist.min_main = 0.0
            else:
                if is_row:
                    if isinstance(item, ReplacedBox):
                        content_sugg = rep_main
                        if raw_main_spec != "auto":
                            # The content's own width, not the ``width`` set.
                            natural = effective_replaced_natural(item)
                            if natural.ratio and ist.spec_cross is not None:
                                content_sugg = ist.spec_cross * natural.ratio
                            elif natural.width is not None:
                                content_sugg = natural.width
                    elif isinstance(item, BlockBox) and item.is_grid and iy_cont:
                        content_sugg = 0.0
                    else:
                        assert intr is not None
                        content_sugg = intr.min_content
                else:
                    if ist.frame is not None:
                        content_sugg = ist.base_size
                    else:
                        fr, _, ch, f_bl, l_bl = yield from _measure_item(
                            ctx,
                            item,
                            container_w,
                            container_def_h,
                            tentative_col_w,
                            None,
                            frame_fn,
                        )
                        ist.frame = fr
                        ist.first_bl = f_bl
                        ist.last_bl = l_bl
                        ist.measured_ch = ch
                        content_sugg = ch
                spec_sugg = _resolve_size_kw_or_len(
                    raw_main_spec,
                    container_main_def,
                    ist.main_chrome,
                    is_bb,
                    measurer,
                    horizontal=is_row,
                    item=item,
                    cache=ctx.intrinsic_cache,
                    avail=(
                        None
                        if container_main_def is None
                        else container_main_def - ist.main_chrome - main_mar_sum
                    ),
                )
                auto_min = (
                    content_sugg if spec_sugg is None else min(content_sugg, spec_sugg)
                )
                if ist.max_main is not None:
                    auto_min = min(auto_min, ist.max_main)
                ist.min_main = max(0.0, auto_min)

        ist.hyp_main = _clamp(ist.base_size, ist.min_main, ist.max_main)
        ist.outer_hyp_main = ist.hyp_main + ist.main_chrome + main_mar_sum
        item_states.append(ist)

    # 2. Collect flex items into flex lines (§9.3).
    lines: list[list[_FlexItemState]] = []
    if is_single_line:
        lines.append(item_states)
    else:
        avail_main = (
            container_main_def
            if container_main_def is not None
            else (st.max_h if (not is_row and st.max_h is not None) else math.inf)
        )
        cur_line: list[_FlexItemState] = []
        cur_sum = 0.0
        for ist in item_states:
            if not cur_line:
                cur_line.append(ist)
                cur_sum = ist.outer_hyp_main
            elif cur_sum + main_gap + ist.outer_hyp_main <= avail_main + 1e-6:
                cur_line.append(ist)
                cur_sum += main_gap + ist.outer_hyp_main
            else:
                lines.append(cur_line)
                cur_line = [ist]
                cur_sum = ist.outer_hyp_main
        if cur_line:
            lines.append(cur_line)

    # 3. Resolve flexible lengths (§9.7) and lay out / measure cross sizes (§9.4).
    line_target_mains: list[float] = []
    for line in lines:
        if container_main_def is not None:
            target_main = container_main_def
        else:
            natural = sum(it.outer_hyp_main for it in line) + main_gap * (len(line) - 1)
            if not is_row:
                target_main = _clamp(natural, st.min_h, st.max_h)
            else:
                target_main = max(0.0, natural)
        line_target_mains.append(target_main)
        _resolve_flexible_lengths(line, target_main, main_gap, is_row)

    for line in lines:
        for ist in line:
            cross_mar_sum = (
                ((ist.mar_t or 0.0) + (ist.mar_b or 0.0))
                if is_row
                else ((ist.mar_l or 0.0) + (ist.mar_r or 0.0))
            )
            if is_row:
                ist.used_w = ist.used_main
                if is_single_line and container_def_h is not None and ist.can_stretch:
                    stretched_h = _clamp(
                        max(0.0, container_def_h - ist.cross_chrome - cross_mar_sum),
                        ist.min_cross,
                        ist.max_cross,
                    )
                    fr, _, ch, f_bl, l_bl = yield from _measure_item(
                        ctx,
                        ist.box,
                        container_w,
                        container_def_h,
                        ist.used_w,
                        stretched_h,
                        frame_fn,
                    )
                    ist.frame = fr
                    ist.used_h = ch
                    ist.used_def_h = stretched_h
                    ist.first_bl = f_bl
                    ist.last_bl = l_bl
                    ist.hyp_cross = ch
                else:
                    fr, _, ch, f_bl, l_bl = yield from _measure_item(
                        ctx,
                        ist.box,
                        container_w,
                        container_def_h,
                        ist.used_w,
                        ist.spec_cross,
                        frame_fn,
                    )
                    ist.frame = fr
                    ist.used_h = ch
                    ist.used_def_h = ist.spec_cross
                    ist.first_bl = f_bl
                    ist.last_bl = l_bl
                    ist.hyp_cross = _clamp(ch, ist.min_cross, ist.max_cross)
            else:
                ist.used_h = ist.used_main
                if container_main_def is None and (
                    (
                        ist.measured_ch is not None
                        and abs(ist.used_main - ist.measured_ch) <= 1e-9
                    )
                    or (ist.iy_cont and not ist.has_definite_basis)
                ):
                    ist.used_def_h = None
                else:
                    ist.used_def_h = ist.used_main
                if is_single_line and ist.can_stretch:
                    stretched_w = _clamp(
                        max(0.0, container_w - ist.cross_chrome - cross_mar_sum),
                        ist.min_cross,
                        ist.max_cross,
                    )
                    ist.used_w = stretched_w
                elif ist.spec_cross is not None:
                    ist.used_w = ist.spec_cross
                else:
                    if isinstance(ist.box, ReplacedBox):
                        rep_w, _ = compute_replaced_size(
                            ist.box, container_w, container_def_h, measurer
                        )
                        ist.used_w = _clamp(rep_w, ist.min_cross, ist.max_cross)
                    else:
                        c_intr = compute_intrinsic_sizes(
                            ist.box, measurer, ctx.intrinsic_cache
                        )
                        avail_cw = max(
                            0.0, container_w - ist.cross_chrome - cross_mar_sum
                        )
                        stf = min(c_intr.max_content, max(c_intr.min_content, avail_cw))
                        ist.used_w = _clamp(stf, ist.min_cross, ist.max_cross)

                fr, _, ch, f_bl, l_bl = yield from _measure_item(
                    ctx,
                    ist.box,
                    container_w,
                    container_def_h,
                    ist.used_w,
                    ist.used_def_h,
                    frame_fn,
                )
                ist.frame = fr
                ist.first_bl = f_bl
                ist.last_bl = l_bl
                ist.hyp_cross = ist.used_w

            ist.cross_size = ist.hyp_cross
            ist.outer_hyp_cross = ist.hyp_cross + ist.cross_chrome + cross_mar_sum

    # 4. Line cross sizes (§9.4 steps 8-11 & 15) and align-content: stretch.
    line_cross_sizes: list[float] = []
    line_baselines: list[float] = []
    for line in lines:
        max_asc = 0.0
        max_desc = 0.0
        has_bl = False
        max_other = 0.0
        for ist in line:
            kw, _ = _parse_alignment(ist.align_self)
            if (
                is_row
                and kw in ("baseline", "last baseline")
                and ist.mar_t is not None
                and ist.mar_b is not None
            ):
                has_bl = True
                border_h = ist.bor_t + ist.pad_t + ist.hyp_cross + ist.pad_b + ist.bor_b
                bl = ist.last_bl if kw == "last baseline" else ist.first_bl
                if bl is None:
                    bl = border_h + ist.mar_b
                asc = ist.mar_t + bl
                desc = (border_h + ist.mar_b) - bl
                max_asc = max(max_asc, asc)
                max_desc = max(max_desc, desc)
            else:
                max_other = max(max_other, ist.outer_hyp_cross)
        line_cross = max(max_other, (max_asc + max_desc) if has_bl else 0.0)
        line_cross_sizes.append(line_cross)
        line_baselines.append(max_asc if has_bl else 0.0)

    if is_single_line:
        if container_cross_def is not None:
            line_cross_sizes[0] = container_cross_def
        elif is_row and container_size_axes(box)[1]:
            line_cross_sizes[0] = _clamp(0.0, st.min_h, st.max_h)

    align_content = style["align-content"]
    ac_kw, _ = _parse_alignment(align_content)
    if (
        not is_single_line
        and container_cross_def is not None
        and ac_kw in ("stretch", "normal")
        and lines
    ):
        total_lc = sum(line_cross_sizes) + cross_gap * (len(lines) - 1)
        free_cross_lines = container_cross_def - total_lc
        if free_cross_lines > 0.0:
            add = free_cross_lines / len(lines)
            line_cross_sizes = [lc + add for lc in line_cross_sizes]

    # 5. Stretch items whose cross size changed or became definite (§9.4 step 12).
    for line, line_cross in zip(lines, line_cross_sizes, strict=False):
        for ist in line:
            if not ist.can_stretch:
                continue
            cross_mar_sum = (
                ((ist.mar_t or 0.0) + (ist.mar_b or 0.0))
                if is_row
                else ((ist.mar_l or 0.0) + (ist.mar_r or 0.0))
            )
            stretched = _clamp(
                max(0.0, line_cross - ist.cross_chrome - cross_mar_sum),
                ist.min_cross,
                ist.max_cross,
            )
            ist.cross_size = stretched
            if is_row:
                need_relayout = (stretched != ist.used_h) or (
                    container_def_h is not None and ist.used_def_h is None
                )
                if need_relayout:
                    def_h = stretched
                    fr, _, ch, f_bl, l_bl = yield from _measure_item(
                        ctx,
                        ist.box,
                        container_w,
                        container_def_h,
                        ist.used_w,
                        def_h,
                        frame_fn,
                    )
                    ist.frame = fr
                    ist.used_h = ch
                    ist.used_def_h = def_h
                    ist.first_bl = f_bl
                    ist.last_bl = l_bl
            else:
                if stretched != ist.used_w:
                    ist.used_w = stretched
                    fr, _, ch, f_bl, l_bl = yield from _measure_item(
                        ctx,
                        ist.box,
                        container_w,
                        container_def_h,
                        ist.used_w,
                        ist.used_def_h,
                        frame_fn,
                    )
                    ist.frame = fr
                    ist.first_bl = f_bl
                    ist.last_bl = l_bl

    # 6. Final container height (§9.4 step 14-15).
    if container_size_axes(box)[1]:
        auto_h = 0.0
    elif is_row:
        auto_h = sum(line_cross_sizes) + cross_gap * max(0, len(lines) - 1)
    else:
        auto_h = max(
            (
                sum(
                    it.used_main
                    + it.main_chrome
                    + (it.mar_t or 0.0)
                    + (it.mar_b or 0.0)
                    for it in line
                )
                + main_gap * max(0, len(line) - 1)
                for line in lines
            ),
            default=0.0,
        )
    st.content_h = _clamp(
        auto_h if st.definite_h is None else st.definite_h, st.min_h, st.max_h
    )
    final_main_size = container_w if is_row else st.content_h
    final_cross_size = st.content_h if is_row else container_w

    # 7. Main-axis & cross-axis alignment (§9.5, §9.6, §8.1).
    justify_content = style["justify-content"]
    main_is_reverse = ((writing_dir == "rtl") ^ is_reverse) if is_row else is_reverse
    cross_is_reverse = (
        wrap_reverse if is_row else ((writing_dir == "rtl") ^ wrap_reverse)
    )

    total_cross_used = sum(line_cross_sizes) + cross_gap * max(0, len(lines) - 1)
    cross_free = final_cross_size - total_cross_used
    cross_init, cross_between = distribute_alignment(
        align_content,
        cross_free,
        len(lines),
        is_reverse_axis=wrap_reverse,
        is_horizontal=not is_row,
        writing_dir=writing_dir,
    )

    cur_cross = final_cross_size - cross_init if cross_is_reverse else cross_init
    ordered_lines = list(zip(lines, line_cross_sizes, line_baselines, strict=False))
    for line, line_cross, line_bl in ordered_lines:
        if cross_is_reverse:
            cur_cross -= line_cross
        line_cross_start = cur_cross

        # Auto margins on main axis (§8.1).
        main_used = main_gap * max(0, len(line) - 1)
        auto_main_count = 0
        for ist in line:
            if is_row:
                m0, m1 = ist.mar_l, ist.mar_r
            else:
                m0, m1 = ist.mar_t, ist.mar_b
            main_used += ist.used_main + ist.main_chrome + (m0 or 0.0) + (m1 or 0.0)
            if m0 is None:
                auto_main_count += 1
            if m1 is None:
                auto_main_count += 1

        free_main = final_main_size - main_used
        if auto_main_count > 0 and free_main > 0.0:
            auto_m = free_main / auto_main_count
            for ist in line:
                if is_row:
                    if ist.mar_l is None:
                        ist.mar_l = auto_m
                    if ist.mar_r is None:
                        ist.mar_r = auto_m
                else:
                    if ist.mar_t is None:
                        ist.mar_t = auto_m
                    if ist.mar_b is None:
                        ist.mar_b = auto_m
            free_main = 0.0
        else:
            for ist in line:
                if is_row:
                    if ist.mar_l is None:
                        ist.mar_l = 0.0
                    if ist.mar_r is None:
                        ist.mar_r = 0.0
                else:
                    if ist.mar_t is None:
                        ist.mar_t = 0.0
                    if ist.mar_b is None:
                        ist.mar_b = 0.0

        main_init, main_between = distribute_alignment(
            justify_content,
            free_main,
            len(line),
            is_reverse_axis=is_reverse,
            is_horizontal=is_row,
            writing_dir=writing_dir,
        )

        cur_main = final_main_size - main_init if main_is_reverse else main_init
        for idx, ist in enumerate(line):
            if idx > 0:
                step = main_gap + main_between
                cur_main += -step if main_is_reverse else step

            m_start = (
                (ist.mar_r if main_is_reverse else ist.mar_l)
                if is_row
                else (ist.mar_b if main_is_reverse else ist.mar_t)
            )
            m_end = (
                (ist.mar_l if main_is_reverse else ist.mar_r)
                if is_row
                else (ist.mar_t if main_is_reverse else ist.mar_b)
            )
            assert m_start is not None
            assert m_end is not None
            border_main = ist.used_main + ist.main_chrome
            outer_main = border_main + m_start + m_end

            if main_is_reverse:
                ist.main_pos = cur_main - m_start - border_main
                cur_main -= outer_main
            else:
                ist.main_pos = cur_main + m_start
                cur_main += outer_main

            # Cross axis auto margins and alignment (§9.6).
            if is_row:
                cm0, cm1 = ist.mar_t, ist.mar_b
                border_cross = (
                    ist.bor_t + ist.pad_t + ist.cross_size + ist.pad_b + ist.bor_b
                )
            else:
                cm0, cm1 = ist.mar_l, ist.mar_r
                border_cross = (
                    ist.bor_l + ist.pad_l + ist.cross_size + ist.pad_r + ist.bor_r
                )

            item_free_cross = line_cross - border_cross - (cm0 or 0.0) - (cm1 or 0.0)
            if cm0 is None or cm1 is None:
                if item_free_cross > 0.0:
                    if cm0 is None and cm1 is None:
                        cm0 = cm1 = item_free_cross / 2.0
                    elif cm0 is None:
                        cm0 = item_free_cross
                        cm1 = cm1 or 0.0
                    else:
                        cm1 = item_free_cross
                        cm0 = cm0 or 0.0
                else:
                    cm0 = cm0 or 0.0
                    cm1 = cm1 or 0.0
                if is_row:
                    ist.mar_t, ist.mar_b = cm0, cm1
                else:
                    ist.mar_l, ist.mar_r = cm0, cm1
                ist.cross_pos = line_cross_start + (
                    (line_cross - cm1 - border_cross) if cross_is_reverse else cm0
                )
            else:
                kw, _ = _parse_alignment(ist.align_self)
                if is_row and kw in ("baseline", "last baseline"):
                    bl = ist.last_bl if kw == "last baseline" else ist.first_bl
                    if bl is None:
                        bl = border_cross + cm1
                    ist.cross_pos = line_cross_start + (line_bl - bl)
                else:
                    c_off = compute_alignment_offset(
                        ist.align_self,
                        item_free_cross,
                        is_reverse_axis=wrap_reverse,
                        is_horizontal=not is_row,
                        writing_dir=writing_dir,
                    )
                    if cross_is_reverse:
                        ist.cross_pos = (
                            line_cross_start + line_cross - cm1 - border_cross - c_off
                        )
                    else:
                        ist.cross_pos = line_cross_start + cm0 + c_off

        if cross_is_reverse:
            cur_cross -= cross_gap + cross_between
        else:
            cur_cross += line_cross + cross_gap + cross_between

    # 8. Snap cumulative item edges on the cell grid (no-op on BitmapFontMeasurer)
    # and attach item frames/rects.
    content_x = ox + st.bor_l + st.pad_l
    content_y = oy + st.bor_t + st.pad_t
    is_grid_measurer = measurer.snap_inline(0.1) != 0.1

    for ist in item_states:
        assert ist.mar_l is not None
        assert ist.mar_r is not None
        assert ist.mar_t is not None
        assert ist.mar_b is not None
        ist.box.margin = Edges(ist.mar_t, ist.mar_r, ist.mar_b, ist.mar_l)

        bx_raw = content_x + (ist.main_pos if is_row else ist.cross_pos)
        by_raw = content_y + (ist.cross_pos if is_row else ist.main_pos)
        bw_raw = ist.bor_l + ist.pad_l + ist.used_w + ist.pad_r + ist.bor_r
        bh_raw = ist.bor_t + ist.pad_t + ist.cross_size + ist.pad_b + ist.bor_b

        if is_grid_measurer:
            bx = measurer.snap_inline(bx_raw)
            bx_end = max(bx, measurer.snap_inline(bx_raw + bw_raw))
            by = measurer.snap_block(by_raw)
            by_end = max(by, measurer.snap_block(by_raw + bh_raw))
            snapped_cw = max(
                0.0, (bx_end - bx) - ist.bor_l - ist.pad_l - ist.pad_r - ist.bor_r
            )
            snapped_ch = max(
                0.0, (by_end - by) - ist.bor_t - ist.pad_t - ist.pad_b - ist.bor_b
            )
            if snapped_cw != ist.used_w or (
                ist.used_def_h is not None and snapped_ch != ist.used_def_h
            ):
                new_def_h = snapped_ch if ist.used_def_h is not None else None
                fr, _, ch, f_bl, l_bl = yield from _measure_item(
                    ctx,
                    ist.box,
                    container_w,
                    container_def_h,
                    snapped_cw,
                    new_def_h,
                    frame_fn,
                )
                ist.frame = fr
                ist.used_w = snapped_cw
                ist.used_h = ch
                ist.first_bl = f_bl
                ist.last_bl = l_bl
                if new_def_h is not None:
                    ist.cross_size = snapped_ch
                    bh_raw = by_end - by
            bw_raw = bx_end - bx
            bx_raw, by_raw = bx, by
            if is_row and ist.used_def_h is None:
                bh_raw = max(
                    by_end - by,
                    ist.bor_t + ist.pad_t + ist.used_h + ist.pad_b + ist.bor_b,
                )
        else:
            if is_row:
                bh_raw = ist.bor_t + ist.pad_t + ist.cross_size + ist.pad_b + ist.bor_b
            else:
                bw_raw = ist.bor_l + ist.pad_l + ist.cross_size + ist.pad_r + ist.bor_r
                bh_raw = ist.bor_t + ist.pad_t + ist.used_h + ist.pad_b + ist.bor_b

        if isinstance(ist.box, ReplacedBox):
            ist.box.border_box = Rect(bx_raw, by_raw, bw_raw, bh_raw)
            if not is_root:
                frame.members.append(ist.box)
        else:
            assert ist.frame is not None
            ist.box.border_box = Rect(0.0, 0.0, bw_raw, bh_raw)
            frame.subframes.append((ist.frame, bx_raw, by_raw))

        if ctx.record_pos and ist.box.style["position"] == "relative":
            ctx.cb_info[id(ist.box)] = (container_w, container_def_h)

    # 9. Flex container baselines (§8.5).
    first_bl: float | None = None
    last_bl: float | None = None
    if lines and box.overflow_clip == 0:
        first_line = lines[0]
        last_line = lines[-1]
        if is_row:
            for it in first_line:
                kw, _ = _parse_alignment(it.align_self)
                if kw == "baseline" and it.first_bl is not None:
                    first_bl = st.bor_t + st.pad_t + it.cross_pos + it.first_bl
                    break
            if first_bl is None:
                for it in first_line:
                    if it.first_bl is not None:
                        first_bl = st.bor_t + st.pad_t + it.cross_pos + it.first_bl
                        break
            if first_bl is None:
                it0 = first_line[0]
                bh0 = (
                    it0.bor_t
                    + it0.pad_t
                    + (it0.cross_size if is_row else it0.used_h)
                    + it0.pad_b
                    + it0.bor_b
                )
                first_bl = (
                    st.bor_t + st.pad_t + it0.cross_pos + bh0 + (it0.mar_b or 0.0)
                )

            for it in last_line:
                kw, _ = _parse_alignment(it.align_self)
                if kw == "last baseline" and it.last_bl is not None:
                    last_bl = st.bor_t + st.pad_t + it.cross_pos + it.last_bl
                    break
            if last_bl is None:
                for it in reversed(last_line):
                    if it.last_bl is not None:
                        last_bl = st.bor_t + st.pad_t + it.cross_pos + it.last_bl
                        break
            if last_bl is None:
                it_last = last_line[-1]
                bh_l = (
                    it_last.bor_t
                    + it_last.pad_t
                    + it_last.cross_size
                    + it_last.pad_b
                    + it_last.bor_b
                )
                last_bl = (
                    st.bor_t
                    + st.pad_t
                    + it_last.cross_pos
                    + bh_l
                    + (it_last.mar_b or 0.0)
                )
        else:
            for it in first_line:
                if it.first_bl is not None:
                    first_bl = st.bor_t + st.pad_t + it.main_pos + it.first_bl
                    break
            for it in reversed(last_line):
                if it.last_bl is not None:
                    last_bl = st.bor_t + st.pad_t + it.main_pos + it.last_bl
                    break
            if first_bl is None:
                it0 = first_line[0]
                bh0 = it0.bor_t + it0.pad_t + it0.used_h + it0.pad_b + it0.bor_b
                first_bl = st.bor_t + st.pad_t + it0.main_pos + bh0 + (it0.mar_b or 0.0)
            if last_bl is None:
                it_last = last_line[-1]
                bh_l = (
                    it_last.bor_t
                    + it_last.pad_t
                    + it_last.used_h
                    + it_last.pad_b
                    + it_last.bor_b
                )
                last_bl = (
                    st.bor_t
                    + st.pad_t
                    + it_last.main_pos
                    + bh_l
                    + (it_last.mar_b or 0.0)
                )

    if first_bl is not None:
        ctx.first_baselines[id(box)] = first_bl
    if last_bl is not None:
        ctx.last_baselines[id(box)] = last_bl
    st.first_line_baseline = first_bl
    st.last_line_baseline = last_bl
    st.self_collapsing = False
    st.top_group = (st.mar_t, 0.0) if st.mar_t >= 0.0 else (0.0, -st.mar_t)
    st.bottom_group = (st.mar_b, 0.0) if st.mar_b >= 0.0 else (0.0, -st.mar_b)

    border_w = st.bor_l + st.pad_l + st.content_w + st.pad_r + st.bor_r
    border_h = st.bor_t + st.pad_t + st.content_h + st.pad_b + st.bor_b
    box.border_box = Rect(ox, oy, border_w, border_h)
    if box.is_inline_block:
        if box.overflow_clip == 0 and first_bl is not None:
            ctx.ib_baselines[id(box)] = st.mar_t + first_bl
        else:
            ctx.ib_baselines[id(box)] = st.mar_t + border_h + st.mar_b

    ctx.states[id(box)] = st
    return frame
