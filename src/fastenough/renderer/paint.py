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

import math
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
    DrawTiledImage,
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
from .images import Image
from .layout.replaced import compute_image_draw_rect

__all__ = ["paint_box_tree"]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
_NO_BORDER_STYLES = frozenset({"none", "hidden"})
_UNCLIPPED_BOUND = 1e9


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


def _has_bg_image(style: Mapping[str, Any]) -> bool:
    bg_imgs = style.get("background-image", ())
    return isinstance(bg_imgs, tuple) and any(item != "none" for item in bg_imgs)


def _resolve_canvas_background(
    root: BlockBox,
) -> tuple[RGBA | None, BlockBox | None]:
    """Resolve canvas background per CSS Backgrounds 3 §2.11.2."""
    bg = color_to_rgba(root.style["background-color"])
    if bg is not None or _has_bg_image(root.style):
        return bg, root
    for child in root.children:
        if isinstance(child, BlockBox) and child.element is not None:
            el = child.element
            ns = getattr(el, "namespace_uri", _HTML_NAMESPACE)
            if (ns is None or ns == _HTML_NAMESPACE) and el.local_name == "body":
                body_bg = color_to_rgba(child.style["background-color"])
                if body_bg is not None or _has_bg_image(child.style):
                    return body_bg, child
                break
    return None, None


def _box_area(box: Box, area_kw: str) -> Rect:
    if area_kw == "content-box":
        return box.content_box
    if area_kw == "padding-box":
        return box.padding_box
    return box.border_box


def _bg_color_clip_rect(box: Box, style: Mapping[str, Any]) -> Rect:
    clips = style.get("background-clip", ("border-box",))
    clip_kw = clips[-1] if isinstance(clips, tuple) and clips else "border-box"
    return _box_area(box, clip_kw)


def _resolve_bg_length(val: Any, basis: float) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, values.Percentage):
        return val.value / 100.0 * basis
    if isinstance(val, values.Calc):
        return float(val.resolve(basis))
    return 0.0


def _emit_background_layers(
    commands: list[DisplayCommand],
    box: Box,
    style: Mapping[str, Any],
    image_loader: Callable[[str, str | None], Image | None] | None,
    *,
    pos_box: Box | None = None,
    is_canvas: bool = False,
) -> None:
    """Emit ``DrawTiledImage`` commands for ``url()`` layers, bottom-to-top."""
    if image_loader is None:
        return
    bg_images = style.get("background-image", ())
    if not isinstance(bg_images, tuple) or not any(
        isinstance(it, values.URL) for it in bg_images
    ):
        return

    positions = style["background-position"]
    sizes = style["background-size"]
    repeats = style["background-repeat"]
    origins = style["background-origin"]
    clips = style["background-clip"]
    area_box = pos_box if pos_box is not None else box

    for i in range(len(bg_images) - 1, -1, -1):
        item = bg_images[i]
        if not isinstance(item, values.URL):
            continue
        img = image_loader(item.value, item.base)
        if img is None or img.width <= 0 or img.height <= 0:
            continue

        origin_kw = origins[i % len(origins)]
        clip_kw = clips[i % len(clips)]
        pos_area = _box_area(area_box, origin_kw)
        paint_area = None if is_canvas else _box_area(box, clip_kw)
        if paint_area is not None and (
            paint_area.width <= 0.0 or paint_area.height <= 0.0
        ):
            continue

        aw, ah = pos_area.width, pos_area.height
        iw, ih = float(img.width), float(img.height)
        size_spec = sizes[i % len(sizes)]
        sx_is_auto = False
        sy_is_auto = False

        if size_spec == "cover":
            if aw <= 0.0 or ah <= 0.0:
                continue
            s = max(aw / iw, ah / ih)
            tile_w, tile_h = iw * s, ih * s
        elif size_spec == "contain":
            if aw <= 0.0 or ah <= 0.0:
                continue
            s = min(aw / iw, ah / ih)
            tile_w, tile_h = iw * s, ih * s
        else:
            sx, sy = size_spec
            sx_is_auto = sx == "auto"
            sy_is_auto = sy == "auto"
            rw = None if sx_is_auto else max(0.0, _resolve_bg_length(sx, aw))
            rh = None if sy_is_auto else max(0.0, _resolve_bg_length(sy, ah))
            if rw is None and rh is None:
                tile_w, tile_h = iw, ih
            elif rw is not None and rh is None:
                tile_w = rw
                tile_h = rw * (ih / iw)
            elif rw is None and rh is not None:
                tile_h = rh
                tile_w = rh * (iw / ih)
            else:
                assert rw is not None
                assert rh is not None
                tile_w, tile_h = rw, rh

        rep_x, rep_y = repeats[i % len(repeats)]
        if rep_x == "round" and aw > 0.0 and tile_w > 0.0:
            nx = max(1, int(aw / tile_w + 0.5))
            new_w = aw / nx
            if rep_y != "round" and sy_is_auto:
                tile_h = tile_h * (new_w / tile_w)
            tile_w = new_w
        if rep_y == "round" and ah > 0.0 and tile_h > 0.0:
            ny = max(1, int(ah / tile_h + 0.5))
            new_h = ah / ny
            if rep_x != "round" and sx_is_auto:
                tile_w = tile_w * (new_h / tile_h)
            tile_h = new_h

        if tile_w <= 0.0 or tile_h <= 0.0:
            continue

        pos = positions[i % len(positions)]
        ox = pos_area.x + _resolve_bg_length(pos.x, aw - tile_w)
        oy = pos_area.y + _resolve_bg_length(pos.y, ah - tile_h)

        if rep_x == "no-repeat":
            repeat_x = False
            sp_x = 0.0
        elif rep_x == "space":
            n_fit = math.floor(aw / tile_w + 1e-9)
            if n_fit >= 2:
                ox = pos_area.x
                sp_x = (aw - n_fit * tile_w) / (n_fit - 1)
                repeat_x = True
            else:
                ox = pos_area.x + (aw - tile_w) * 0.5
                sp_x = 0.0
                repeat_x = False
        else:
            repeat_x = True
            sp_x = 0.0

        if rep_y == "no-repeat":
            repeat_y = False
            sp_y = 0.0
        elif rep_y == "space":
            n_fit = math.floor(ah / tile_h + 1e-9)
            if n_fit >= 2:
                oy = pos_area.y
                sp_y = (ah - n_fit * tile_h) / (n_fit - 1)
                repeat_y = True
            else:
                oy = pos_area.y + (ah - tile_h) * 0.5
                sp_y = 0.0
                repeat_y = False
        else:
            repeat_y = True
            sp_y = 0.0

        commands.append(
            DrawTiledImage(
                image=img,
                clip_rect=paint_area,
                origin=Point(ox, oy),
                tile_size=Size(tile_w, tile_h),
                spacing=Size(sp_x, sp_y),
                repeat_x=repeat_x,
                repeat_y=repeat_y,
            )
        )


def _overflow_clip_rect(box: BlockBox) -> Rect | None:
    """Return the padding-box clip rect when ``overflow-x`` or ``overflow-y`` clips."""
    style = box.style
    clip_x = style["overflow-x"] != "visible"
    clip_y = style["overflow-y"] != "visible"
    if not clip_x and not clip_y:
        return None
    pb = box.padding_box
    x = pb.x if clip_x else -_UNCLIPPED_BOUND
    w = pb.width if clip_x else 2.0 * _UNCLIPPED_BOUND
    y = pb.y if clip_y else -_UNCLIPPED_BOUND
    h = pb.height if clip_y else 2.0 * _UNCLIPPED_BOUND
    return Rect(x, y, w, h)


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
    image_loader: Callable[[str, str | None], Image | None] | None = None,
) -> None:
    rstyle = box.style
    if rstyle["visibility"] != "visible":
        return
    bg = color_to_rgba(rstyle["background-color"])
    if bg is not None:
        bg_rect = _bg_color_clip_rect(box, rstyle)
        if bg_rect.width > 0.0 and bg_rect.height > 0.0:
            commands.append(FillRect(bg_rect, bg))
    _emit_background_layers(commands, box, rstyle, image_loader)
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


def _paint_line_resume(
    commands: list[DisplayCommand],
    line: LineBox,
    box_decs: tuple[_ActiveDecoration, ...],
    measurer: TextMeasurer,
    cached_fg: Callable[[Mapping[str, Any]], RGBA | None],
    cached_font_spec: Callable[[Mapping[str, Any]], FontSpec],
    start_idx: int = 0,
    painted_inline: set[int] | None = None,
    ibf_by_id: dict[int, InlineBoxFragment] | None = None,
    image_loader: Callable[[str, str | None], Image | None] | None = None,
) -> tuple[int, set[int], dict[int, InlineBoxFragment]] | None:
    """Paint ``line`` from ``start_idx``; return resume state if an inline-block is hit."""
    if ibf_by_id is None:
        ibf_by_id = {id(ibf.box): ibf for ibf in line.inline_boxes}
    if painted_inline is None:
        painted_inline = set()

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

    frags = line.fragments
    for idx in range(start_idx, len(frags)):
        frag = frags[idx]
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
            _emit_replaced_box(commands, frag.box, image_loader)
            continue
        if isinstance(frag.box, BlockBox) and frag.box.is_inline_block:
            _flush_run()
            return idx, painted_inline, ibf_by_id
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
    return None


def paint_box_tree(
    root: BlockBox,
    canvas_size: Size,
    measurer: TextMeasurer,
    *,
    image_loader: Callable[[str, str | None], Image | None] | None = None,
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
    if skip_bg_box is not None:
        _emit_background_layers(
            commands,
            skip_bg_box,
            skip_bg_box.style,
            image_loader,
            pos_box=root,
            is_canvas=True,
        )

    # 2-3. Iterative work stack supporting atomic inline-blocks in Appendix E order.
    work_stack: list[Any] = [("subtree", root, skip_bg_box, ())]
    while work_stack:
        frame = work_stack.pop()
        kind = frame[0]

        if kind == "pop_clip":
            _pop_clip(commands)
            continue

        if kind == "subtree":
            _, sub_root, sub_skip, sub_decs = frame
            work_stack.append(("inline_enter", sub_root, sub_decs))
            work_stack.append(("block_enter", sub_root, sub_skip))
            continue

        if kind == "block_enter":
            _, box, cur_skip = frame
            if isinstance(box, ReplacedBox):
                _emit_replaced_box(commands, box, image_loader)
                continue
            assert isinstance(box, BlockBox)
            bstyle = box.style
            if bstyle["visibility"] == "visible":
                if box is not cur_skip:
                    bg = color_to_rgba(bstyle["background-color"])
                    if bg is not None:
                        bg_rect = _bg_color_clip_rect(box, bstyle)
                        if bg_rect.width > 0.0 and bg_rect.height > 0.0:
                            commands.append(FillRect(bg_rect, bg))
                    _emit_background_layers(commands, box, bstyle, image_loader)
                _emit_box_border(commands, box.border_box, box.border, bstyle)

            clip_rect = _overflow_clip_rect(box)
            if clip_rect is not None:
                _push_clip(commands, clip_rect)
                work_stack.append(("pop_clip",))
            for child in reversed(box.children):
                if (isinstance(child, BlockBox) and not child.is_inline_block) or (
                    isinstance(child, ReplacedBox) and child.is_block
                ):
                    work_stack.append(("block_enter", child, cur_skip))
            continue

        if kind == "inline_enter":
            _, box, parent_decs = frame
            assert isinstance(box, BlockBox)
            bstyle = box.style
            box_decs = _extend_decorations(parent_decs, bstyle, measurer)

            clip_rect = _overflow_clip_rect(box)
            if clip_rect is not None:
                _push_clip(commands, clip_rect)
                work_stack.append(("pop_clip",))

            # Outside ::marker.
            if box.marker is not None and box.marker.is_outside:
                m: MarkerBox = box.marker
                mstyle = m.style
                if mstyle["visibility"] == "visible":
                    m_fg = color_to_rgba(mstyle["color"])
                    m_spec, _ = _font_spec(mstyle)
                    m_fm = measurer.font_metrics(mstyle)
                    m_baseline = (
                        box.lines[0].baseline
                        if box.lines
                        else m.border_box.y + m_fm.ascent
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

            for child in reversed(box.children):
                if isinstance(child, BlockBox) and not child.is_inline_block:
                    work_stack.append(("inline_enter", child, box_decs))
            for line in reversed(box.lines):
                work_stack.append(("paint_line", line, box_decs, 0, None, None))
            continue

        if kind == "paint_line":
            _, line, box_decs, start_idx, painted_inline, ibf_by_id = frame
            paused = _paint_line_resume(
                commands,
                line,
                box_decs,
                measurer,
                _cached_fg,
                _cached_font_spec,
                start_idx=start_idx,
                painted_inline=painted_inline,
                ibf_by_id=ibf_by_id,
                image_loader=image_loader,
            )
            if paused is not None:
                ib_idx, next_painted, next_ibf_by_id = paused
                ib_box = line.fragments[ib_idx].box
                assert isinstance(ib_box, BlockBox)
                work_stack.append(
                    (
                        "paint_line",
                        line,
                        box_decs,
                        ib_idx + 1,
                        next_painted,
                        next_ibf_by_id,
                    )
                )
                work_stack.append(("subtree", ib_box, None, ()))

    return DisplayList(commands)
