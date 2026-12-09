"""Painting: box tree to display list (step 1b, CSS 2.2 Appendix E).

Produces a :class:`~fastenough.renderer.display_list.DisplayList` in simplified
CSS 2.2 Appendix E painting order for the layout features supported today:

1. Canvas background (root element, or ``<body>`` when the root background is
   transparent, CSS Backgrounds 3 §2.11.2), filling the canvas and not repeated
   on that box.
2. Block backgrounds and solid borders in tree order (with ``overflow``
   clips pushed around descendants).
3. Inline content in tree order: inline box backgrounds and borders per
   fragment, ``overline`` and ``underline`` decorations before text,
   ``DrawText`` at the fragment baseline, and ``line-through`` decorations
   after text (CSS Text Decoration 3).

Decoration line positions are derived from the declaring box's font metrics:

- ``overline``: ``baseline - ascent + thickness / 2``
- ``underline``: ``baseline + max(1.0, descent * 0.5)``
- ``line-through``: ``baseline - ascent * 0.35``

where ``thickness`` for ``auto`` is ``1.0 * scale`` (1 CSS px scaled by the
selected bitmap font's integer scale factor).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from fastenough.css import values

from .boxes import BlockBox, Box, InlineBoxFragment, LineBox, MarkerBox, ReplacedBox
from .display_list import (
    RGBA,
    DisplayCommand,
    DisplayList,
    DrawBorder,
    DrawImage,
    DrawLine,
    DrawText,
    FillCanvas,
    FillRect,
    FontSpec,
    PopClip,
    PushClip,
    color_to_rgba,
)
from .fonts.bitmap import font_key, select_font_size
from .fonts.metrics import TextMeasurer
from .geometry import Edges, Point, Rect, Size
from .layout.replaced import compute_image_draw_rect

__all__ = ["paint_box_tree"]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
_NO_BORDER_STYLES = frozenset({"none", "hidden"})


@dataclass(frozen=True, slots=True)
class _ActiveDecoration:
    kind: str  # "underline" | "overline" | "line-through"
    color: RGBA
    style: str
    thickness: float
    ascent: float
    descent: float


def _font_spec(style: Mapping[str, Any]) -> tuple[FontSpec, int]:
    raw_size = style["font-size"]
    size = float(raw_size) if isinstance(raw_size, (int, float)) else 16.0
    raw_weight = style["font-weight"]
    weight = int(raw_weight) if isinstance(raw_weight, (int, float)) else 400
    fstyle = str(style["font-style"])
    bundled_h, scale = select_font_size(size)
    return FontSpec(
        size=size, weight=weight, style=fstyle, key=font_key(bundled_h, scale)
    ), scale


def _resolve_canvas_background(
    root: BlockBox,
) -> tuple[RGBA | None, BlockBox | None]:
    """Resolve canvas background per CSS Backgrounds 3 §2.11.2."""
    bg = color_to_rgba(root.style["background-color"])
    if bg is not None:
        return bg, root
    for child in root.children:
        if isinstance(child, BlockBox) and child.element is not None:
            el = child.element
            ns = getattr(el, "namespace_uri", _HTML_NAMESPACE)
            if (ns is None or ns == _HTML_NAMESPACE) and el.local_name == "body":
                body_bg = color_to_rgba(child.style["background-color"])
                if body_bg is not None:
                    return body_bg, child
                break
    return None, None


def _has_overflow_clip(style: Mapping[str, Any]) -> bool:
    return style["overflow-x"] != "visible" or style["overflow-y"] != "visible"


def _box_border_payload(
    rect: Rect,
    widths: Edges,
    style: Mapping[str, Any],
) -> DrawBorder | None:
    if rect.width <= 0.0 or rect.height <= 0.0:
        return None
    w_vals = (widths.top, widths.right, widths.bottom, widths.left)
    s_vals = (
        str(style["border-top-style"]),
        str(style["border-right-style"]),
        str(style["border-bottom-style"]),
        str(style["border-left-style"]),
    )
    c_vals = (
        color_to_rgba(style["border-top-color"]),
        color_to_rgba(style["border-right-color"]),
        color_to_rgba(style["border-bottom-color"]),
        color_to_rgba(style["border-left-color"]),
    )
    for w, st, col in zip(w_vals, s_vals, c_vals, strict=True):
        if w > 0.0 and st not in _NO_BORDER_STYLES and col is not None:
            return DrawBorder(rect=rect, widths=widths, colors=c_vals, styles=s_vals)
    return None


def _emit_box_border(
    commands: list[DisplayCommand],
    rect: Rect,
    widths: Edges,
    style: Mapping[str, Any],
) -> None:
    border_cmd = _box_border_payload(rect, widths, style)
    if border_cmd is not None:
        commands.append(border_cmd)


def _resolve_thickness(style: Mapping[str, Any], font_size: float, scale: int) -> float:
    raw = style.get("text-decoration-thickness", "auto")
    if raw in ("auto", "from-font", None):
        return float(scale)
    if isinstance(raw, (int, float)):
        return max(1.0, float(raw))
    if isinstance(raw, values.Percentage):
        return max(1.0, raw.value / 100.0 * font_size)
    if isinstance(raw, values.Calc):
        return max(1.0, float(raw.resolve(font_size)))
    return float(scale)


def _extend_decorations(
    parent_decs: tuple[_ActiveDecoration, ...],
    style: Mapping[str, Any],
    measurer: TextMeasurer,
) -> tuple[_ActiveDecoration, ...]:
    lines = style["text-decoration-line"]
    if not lines:
        return parent_decs
    color = color_to_rgba(style["text-decoration-color"])
    if color is None:
        return parent_decs
    dec_style = str(style["text-decoration-style"])
    fm = measurer.font_metrics(style)
    spec, scale = _font_spec(style)
    thickness = _resolve_thickness(style, spec.size, scale)

    added: list[_ActiveDecoration] = []
    for kind in ("overline", "underline", "line-through"):
        if kind in lines:
            added.append(
                _ActiveDecoration(
                    kind=kind,
                    color=color,
                    style=dec_style,
                    thickness=thickness,
                    ascent=fm.ascent,
                    descent=fm.descent,
                )
            )
    if not added:
        return parent_decs
    return (*parent_decs, *added)


def _push_clip(commands: list[DisplayCommand], rect: Rect) -> None:
    commands.append(PushClip(rect))


def _pop_clip(commands: list[DisplayCommand]) -> None:
    if commands and isinstance(commands[-1], PushClip):
        commands.pop()
    else:
        commands.append(PopClip())


def _emit_decoration_lines(
    commands: list[DisplayCommand],
    decs: tuple[_ActiveDecoration, ...],
    x0: float,
    x1: float,
    baseline: float,
    *,
    kinds: tuple[str, ...],
) -> None:
    if x1 <= x0:
        return
    for dec in decs:
        if dec.kind not in kinds:
            continue
        if dec.kind == "overline":
            y = baseline - dec.ascent + dec.thickness * 0.5
        elif dec.kind == "underline":
            y = baseline + max(1.0, dec.descent * 0.5)
        else:  # "line-through"
            y = baseline - dec.ascent * 0.35
        commands.append(
            DrawLine(
                start=Point(x0, y),
                end=Point(x1, y),
                thickness=dec.thickness,
                color=dec.color,
                style=dec.style,
            )
        )


def _emit_replaced_box(
    commands: list[DisplayCommand],
    box: ReplacedBox,
) -> None:
    rstyle = box.style
    if rstyle["visibility"] != "visible":
        return
    bg = color_to_rgba(rstyle["background-color"])
    if bg is not None and box.border_box.width > 0.0 and box.border_box.height > 0.0:
        commands.append(FillRect(box.border_box, bg))
    _emit_box_border(commands, box.border_box, box.border, rstyle)
    cbox = box.content_box
    if cbox.width <= 0.0 or cbox.height <= 0.0:
        return
    dest_rect, needs_clip = compute_image_draw_rect(cbox, box.image, rstyle)
    if dest_rect.width <= 0.0 or dest_rect.height <= 0.0:
        return
    if needs_clip:
        _push_clip(commands, cbox)
    commands.append(DrawImage(dest_rect, box.image))
    if needs_clip:
        _pop_clip(commands)


def _paint_line(
    commands: list[DisplayCommand],
    line: LineBox,
    box_decs: tuple[_ActiveDecoration, ...],
    measurer: TextMeasurer,
    cached_fg: Callable[[Mapping[str, Any]], RGBA | None],
    cached_font_spec: Callable[[Mapping[str, Any]], FontSpec],
) -> None:
    ibf_by_id: dict[int, InlineBoxFragment] = {
        id(ibf.box): ibf for ibf in line.inline_boxes
    }
    painted_inline: set[int] = set()

    run_parts: list[str] = []
    run_x = 0.0
    run_end_x = 0.0
    run_expected_x = 0.0
    run_baseline = 0.0
    run_font: FontSpec | None = None
    run_color: RGBA | None = None
    run_decs: tuple[_ActiveDecoration, ...] = ()

    def _flush_run() -> None:
        nonlocal run_font, run_color
        if not run_parts:
            return
        assert run_font is not None
        assert run_color is not None
        _emit_decoration_lines(
            commands,
            run_decs,
            run_x,
            run_end_x,
            run_baseline,
            kinds=("overline", "underline"),
        )
        text = run_parts[0] if len(run_parts) == 1 else "".join(run_parts)
        commands.append(
            DrawText(
                origin=Point(run_x, run_baseline),
                text=text,
                font=run_font,
                color=run_color,
            )
        )
        _emit_decoration_lines(
            commands,
            run_decs,
            run_x,
            run_end_x,
            run_baseline,
            kinds=("line-through",),
        )
        run_parts.clear()
        run_font = None
        run_color = None

    def _paint_inline_box(ibf: InlineBoxFragment) -> None:
        anc = ibf.box
        astyle = anc.style
        if astyle["visibility"] != "visible":
            return
        abg = color_to_rgba(astyle["background-color"])
        has_bg = abg is not None and ibf.rect.width > 0.0 and ibf.rect.height > 0.0
        widths = Edges(
            anc.border.top,
            anc.border.right if ibf.is_last else 0.0,
            anc.border.bottom,
            anc.border.left if ibf.is_first else 0.0,
        )
        border_cmd = _box_border_payload(ibf.rect, widths, astyle)
        if has_bg or border_cmd is not None:
            _flush_run()
            if has_bg:
                assert abg is not None
                commands.append(FillRect(ibf.rect, abg))
            if border_cmd is not None:
                commands.append(border_cmd)

    for frag in line.fragments:
        fr = frag.rect
        frag_decs = box_decs
        for anc in frag.ancestors:
            aid = id(anc)
            if aid not in painted_inline:
                painted_inline.add(aid)
                ibf = ibf_by_id.get(aid)
                if ibf is not None:
                    _paint_inline_box(ibf)
            frag_decs = _extend_decorations(frag_decs, anc.style, measurer)

        fstyle = frag.style
        frag_decs = _extend_decorations(frag_decs, fstyle, measurer)
        if isinstance(frag.box, ReplacedBox):
            _flush_run()
            _emit_replaced_box(commands, frag.box)
            continue
        if fstyle["visibility"] != "visible":
            _flush_run()
            continue

        if frag.text and frag.text != "\t":
            fg = cached_fg(fstyle)
            if fg is not None:
                spec = cached_font_spec(fstyle)
                adv = measurer.measure_width(frag.text, fstyle)
                if (
                    run_parts
                    and run_font == spec
                    and run_color == fg
                    and run_decs == frag_decs
                    and abs(frag.baseline - run_baseline) <= 1e-4
                    and abs(fr.x - run_expected_x) <= 1e-4
                ):
                    run_parts.append(frag.text)
                    run_end_x = fr.right
                    run_expected_x += adv
                    continue
                _flush_run()
                run_parts.append(frag.text)
                run_x = fr.x
                run_end_x = fr.right
                run_expected_x = fr.x + adv
                run_baseline = frag.baseline
                run_font = spec
                run_color = fg
                run_decs = frag_decs
                continue

        _flush_run()
        _emit_decoration_lines(
            commands,
            frag_decs,
            fr.x,
            fr.right,
            frag.baseline,
            kinds=("overline", "underline"),
        )
        _emit_decoration_lines(
            commands,
            frag_decs,
            fr.x,
            fr.right,
            frag.baseline,
            kinds=("line-through",),
        )

    _flush_run()
    for ibf in line.inline_boxes:
        aid = id(ibf.box)
        if aid not in painted_inline:
            painted_inline.add(aid)
            _paint_inline_box(ibf)


def paint_box_tree(
    root: BlockBox,
    canvas_size: Size,
    measurer: TextMeasurer,
) -> DisplayList:
    """Paint the laid-out box tree rooted at ``root`` into a :class:`DisplayList`."""
    commands: list[DisplayCommand] = []
    font_spec_cache: dict[int, tuple[FontSpec, int]] = {}
    fg_cache: dict[int, RGBA | None] = {}

    def _cached_font_spec(style: Mapping[str, Any]) -> FontSpec:
        sid = id(style)
        entry = font_spec_cache.get(sid)
        if entry is None:
            entry = _font_spec(style)
            font_spec_cache[sid] = entry
        return entry[0]

    def _cached_fg(style: Mapping[str, Any]) -> RGBA | None:
        sid = id(style)
        if sid not in fg_cache:
            fg_cache[sid] = color_to_rgba(style["color"])
        return fg_cache[sid]

    # 1. Canvas background (CSS Backgrounds 3 §2.11.2).
    canvas_bg, skip_bg_box = _resolve_canvas_background(root)
    if canvas_bg is not None:
        commands.append(FillCanvas(canvas_bg))

    # 2. Block backgrounds, borders, and block-level replaced boxes (iterative pre-order).
    # Stack frame: ("enter", box) | ("pop_clip",)
    block_stack: list[tuple[str, Box | None]] = [("enter", root)]
    while block_stack:
        kind, box = block_stack.pop()
        if kind == "pop_clip":
            _pop_clip(commands)
            continue
        assert box is not None
        if isinstance(box, ReplacedBox):
            _emit_replaced_box(commands, box)
            continue
        assert isinstance(box, BlockBox)
        bstyle = box.style
        if bstyle["visibility"] == "visible":
            if box is not skip_bg_box:
                bg = color_to_rgba(bstyle["background-color"])
                if (
                    bg is not None
                    and box.border_box.width > 0.0
                    and box.border_box.height > 0.0
                ):
                    commands.append(FillRect(box.border_box, bg))
            _emit_box_border(commands, box.border_box, box.border, bstyle)

        clipped = _has_overflow_clip(bstyle)
        if clipped:
            _push_clip(commands, box.padding_box)
            block_stack.append(("pop_clip", None))
        for child in reversed(box.children):
            if isinstance(child, BlockBox) or (
                isinstance(child, ReplacedBox) and child.is_block
            ):
                block_stack.append(("enter", child))

    # 3. Inline content, markers, and propagated text decorations (iterative pre-order).
    # Stack frame: ("enter", box, inherited_decs) | ("pop_clip",)
    inline_stack: list[tuple[str, BlockBox | None, tuple[_ActiveDecoration, ...]]] = [
        ("enter", root, ())
    ]
    while inline_stack:
        kind, box, parent_decs = inline_stack.pop()
        if kind == "pop_clip":
            _pop_clip(commands)
            continue
        assert box is not None
        bstyle = box.style
        box_decs = _extend_decorations(parent_decs, bstyle, measurer)

        clipped = _has_overflow_clip(bstyle)
        if clipped:
            _push_clip(commands, box.padding_box)
            inline_stack.append(("pop_clip", None, ()))

        # Outside ::marker.
        if box.marker is not None and box.marker.is_outside:
            m: MarkerBox = box.marker
            mstyle = m.style
            if mstyle["visibility"] == "visible":
                m_fg = color_to_rgba(mstyle["color"])
                m_spec, _ = _font_spec(mstyle)
                m_fm = measurer.font_metrics(mstyle)
                m_baseline = (
                    box.lines[0].baseline if box.lines else m.border_box.y + m_fm.ascent
                )
                m_bg = color_to_rgba(mstyle["background-color"])
                if (
                    m_bg is not None
                    and m.border_box.width > 0.0
                    and m.border_box.height > 0.0
                ):
                    commands.append(FillRect(m.border_box, m_bg))
                _emit_box_border(commands, m.border_box, m.border, mstyle)
                if m.text and m_fg is not None:
                    commands.append(
                        DrawText(
                            origin=Point(m.border_box.x, m_baseline),
                            text=m.text,
                            font=m_spec,
                            color=m_fg,
                        )
                    )

        # Lines and fragments.
        for line in box.lines:
            _paint_line(
                commands, line, box_decs, measurer, _cached_fg, _cached_font_spec
            )

        for child in reversed(box.children):
            if isinstance(child, BlockBox):
                inline_stack.append(("enter", child, box_decs))

    return DisplayList(commands)
