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

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fastenough.css import values

from .boxes import BlockBox, MarkerBox
from .display_list import (
    RGBA,
    DisplayCommand,
    DisplayList,
    DrawBorder,
    DrawLine,
    DrawText,
    FillRect,
    FontSpec,
    PopClip,
    PushClip,
    color_to_rgba,
)
from .fonts.bitmap import select_font_size
from .fonts.metrics import TextMeasurer
from .geometry import Edges, Point, Rect, Size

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
        size=size, weight=weight, style=fstyle, key=f"spleen-{bundled_h}x{scale}"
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


def _emit_box_border(
    commands: list[DisplayCommand],
    rect: Rect,
    widths: Edges,
    style: Mapping[str, Any],
) -> None:
    if rect.width <= 0.0 or rect.height <= 0.0:
        return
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
    has_any = False
    for w, st, col in zip(w_vals, s_vals, c_vals, strict=True):
        if w > 0.0 and st not in _NO_BORDER_STYLES and col is not None:
            has_any = True
            break
    if has_any:
        commands.append(
            DrawBorder(rect=rect, widths=widths, colors=c_vals, styles=s_vals)
        )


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


def paint_box_tree(
    root: BlockBox,
    canvas_size: Size,
    measurer: TextMeasurer,
) -> DisplayList:
    """Paint the laid-out box tree rooted at ``root`` into a :class:`DisplayList`."""
    commands: list[DisplayCommand] = []

    # 1. Canvas background (CSS Backgrounds 3 §2.11.2).
    canvas_bg, skip_bg_box = _resolve_canvas_background(root)
    if canvas_bg is not None and canvas_size.width > 0.0 and canvas_size.height > 0.0:
        commands.append(
            FillRect(
                Rect(0.0, 0.0, canvas_size.width, canvas_size.height),
                canvas_bg,
            )
        )

    # 2. Block backgrounds and borders (iterative pre-order, with overflow clips).
    # Stack frame: ("enter", box) | ("pop_clip",)
    block_stack: list[tuple[str, BlockBox | None]] = [("enter", root)]
    while block_stack:
        kind, box = block_stack.pop()
        if kind == "pop_clip":
            _pop_clip(commands)
            continue
        assert box is not None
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
            if isinstance(child, BlockBox):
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
            for frag in line.fragments:
                fr = frag.rect
                frag_decs = box_decs
                for anc in frag.ancestors:
                    astyle = anc.style
                    if astyle["visibility"] == "visible":
                        afm = measurer.font_metrics(astyle)
                        anc_rect = Rect(
                            fr.x,
                            frag.baseline - afm.ascent,
                            fr.width,
                            afm.ascent + afm.descent,
                        )
                        abg = color_to_rgba(astyle["background-color"])
                        if (
                            abg is not None
                            and anc_rect.width > 0.0
                            and anc_rect.height > 0.0
                        ):
                            commands.append(FillRect(anc_rect, abg))
                        _emit_box_border(commands, anc_rect, anc.border, astyle)
                    frag_decs = _extend_decorations(frag_decs, astyle, measurer)

                fstyle = frag.style
                frag_decs = _extend_decorations(frag_decs, fstyle, measurer)
                if fstyle["visibility"] != "visible":
                    continue

                x0 = fr.x
                x1 = fr.x + fr.width
                _emit_decoration_lines(
                    commands,
                    frag_decs,
                    x0,
                    x1,
                    frag.baseline,
                    kinds=("overline", "underline"),
                )
                if frag.text and frag.text != "\t":
                    fg = color_to_rgba(fstyle["color"])
                    if fg is not None:
                        spec, _ = _font_spec(fstyle)
                        commands.append(
                            DrawText(
                                origin=Point(fr.x, frag.baseline),
                                text=frag.text,
                                font=spec,
                                color=fg,
                            )
                        )
                _emit_decoration_lines(
                    commands,
                    frag_decs,
                    x0,
                    x1,
                    frag.baseline,
                    kinds=("line-through",),
                )

        for child in reversed(box.children):
            if isinstance(child, BlockBox):
                inline_stack.append(("enter", child, box_decs))

    return DisplayList(commands)
