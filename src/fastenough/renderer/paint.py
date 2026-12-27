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
- ``underline``: ``baseline + max(1.0, descent * 0.5)``, or with a
  ``text-underline-offset``, the top of the line at ``baseline + offset``
- ``line-through``: ``baseline - ascent * 0.35``

where ``thickness`` for ``auto`` is ``1.0 * scale`` (1 CSS px scaled by the
selected bitmap font's integer scale factor); any other
``text-decoration-thickness`` is used, at least 1px. ``from-font`` is
``auto``, percentages refer to the font size, and
``text-decoration-skip-ink`` and ``text-underline-position`` are not drawn.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from fastenough.css import values
from fastenough.utils.progress import _stride, _Work

from ._ellipsis import painted_fragments
from ._gradient_geometry import GRADIENT_TYPES, resolve_gradient
from ._marks import MarkList, mark
from ._masking import has_mask
from ._scrolling import BackgroundAnchor
from ._stacking import (
    StackingContext,
    build_stacking_tree,
    can_transform,
    creates_stacking_context,
    is_stacking_participant,
    is_transformed,
)
from ._transforms import HIDDEN, box_matrix, has_transform
from .boxes import (
    BlockBox,
    Box,
    ControlBox,
    InlineBox,
    InlineBoxFragment,
    LineBox,
    MarkerBox,
    ReplacedBox,
    any_table_part_visible,
)
from .display_list import (
    RGBA,
    DisplayCommand,
    DisplayList,
    DrawBorder,
    DrawGradient,
    DrawImage,
    DrawLine,
    DrawShadow,
    DrawText,
    DrawTextClip,
    DrawTiledImage,
    FillCanvas,
    FillRect,
    FontSpec,
    MaskLayer,
    PopClip,
    PopGroup,
    PopMask,
    PopPathClip,
    PopScrolling,
    PopTransform,
    PushClip,
    PushGroup,
    PushMask,
    PushScrolling,
    PushTransform,
    TextShadow,
    color_to_rgba,
)
from .fonts.bitmap import font_key, select_font_size
from .fonts.metrics import TextMeasurer
from .geometry import (
    Edges,
    Point,
    Radii,
    Rect,
    Size,
    fit_radii,
    grow_radii,
    shrink_radii,
)
from .images import Image
from .images.decoder import BUILTIN_MIME_TYPES
from .layout.position import ClipRect, clip_reference, overflow_clip_edge
from .layout.replaced import compute_image_draw_rect
from .layout.text import spacing_width, text_spacing
from .svg import SvgImage, paint_svg
from .svg._clips import emit_clip_path
from .svg._geometry import normalized_diagonal
from .svg._text import text_pass
from .vector.transform import Transform

__all__ = ["paint_box_tree"]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
_NO_BORDER_STYLES = frozenset({"none", "hidden"})
_UNCLIPPED_BOUND = 1e9
#: Most rounded clips of ancestors a positioned box pushes, innermost first.
_MAX_ROUNDED_OWNERS = 64
_NO_EDGES = Edges()


@dataclass(frozen=True, slots=True)
class _ActiveDecoration:
    kind: str  # "underline" | "overline" | "line-through"
    color: RGBA
    style: str
    thickness: float
    ascent: float
    descent: float
    offset: float | None = None  # text-underline-offset; None is "auto"
    # The decorating box's baseline where ``vertical-align`` moved the text
    # away from it; None follows the text's.
    baseline: float | None = None


def _font_spec(
    style: Mapping[str, Any], measurer: TextMeasurer | None = None
) -> tuple[FontSpec, float]:
    if measurer is not None:
        spec_fn = getattr(measurer, "font_spec", None)
        if spec_fn is not None:
            spec = spec_fn(style)
            thick_fn = getattr(measurer, "decoration_thickness", None)
            scale: float = (
                thick_fn(style) if thick_fn is not None else max(1.0, spec.size / 16.0)
            )
            return spec, scale
    raw_size = style["font-size"]
    size = float(raw_size) if isinstance(raw_size, (int, float)) else 16.0
    raw_weight = style["font-weight"]
    weight = int(raw_weight) if isinstance(raw_weight, (int, float)) else 400
    fstyle = str(style["font-style"])
    bundled_h, bmp_scale = select_font_size(size)
    return FontSpec(
        size=size, weight=weight, style=fstyle, key=font_key(bundled_h, bmp_scale)
    ), bmp_scale


def _emit_text_run(commands, command, style, measurer):
    """Split a command at face changes when the measurer supports matching."""
    runs = getattr(measurer, "runs", None)
    run_spec = getattr(measurer, "run_font_spec", None)
    run_width = getattr(measurer, "measure_run_width", None)
    if runs is None or run_spec is None or run_width is None:
        commands.append(command)
        return
    x = command.origin.x
    for text, match in runs(command.text, style):
        commands.append(
            replace(
                command,
                origin=Point(x, command.origin.y),
                text=text,
                font=run_spec(style, match),
            )
        )
        x += run_width(text, style, match)
        if command.letter_spacing:
            x += spacing_width(text, command.letter_spacing, 0.0)


#: Lines and boxes walked for ``background-clip: text`` in one paint, at most;
#: past it such backgrounds are left out.
_MAX_MASK_WORK = 200_000
_BLACK = (0, 0, 0, 255)
_CLEAR = (0, 0, 0, 0)


def _text_color(style: Mapping[str, Any]) -> RGBA | None:
    """What glyphs are filled with: ``-webkit-text-fill-color``."""
    fill = style["-webkit-text-fill-color"]
    return color_to_rgba(style["color"] if fill == "currentcolor" else fill)


def _text_shadows(style: Mapping[str, Any]) -> tuple[TextShadow, ...]:
    shadows = style["text-shadow"]
    if shadows == "none":
        return ()
    result = []
    for x, y, blur, color in shadows:
        rgba = color_to_rgba(color)
        if rgba is not None:
            result.append(TextShadow(Point(float(x), float(y)), float(blur), rgba))
    return tuple(result)


def _emit_box_shadows(
    commands: list[DisplayCommand],
    style: Mapping[str, Any],
    rect: Rect,
    radii: Radii | None,
    *,
    inset: bool,
) -> None:
    """The outer or ``inset`` shadows of a box, the last one first.

    ``rect`` is the border box for outer shadows and the padding box for
    inset ones, with ``radii`` to match.
    """
    shadows = style["box-shadow"]
    if shadows == "none" or rect.width <= 0.0 or rect.height <= 0.0:
        return
    for x, y, blur, spread, color, is_inset in reversed(shadows):
        rgba = color_to_rgba(color)
        if is_inset is inset and rgba is not None:
            commands.append(
                DrawShadow(
                    rect,
                    Point(float(x), float(y)),
                    float(blur),
                    float(spread),
                    rgba,
                    inset,
                    radii,
                )
            )


def _emit_inset_shadows(
    commands: list[DisplayCommand],
    style: Mapping[str, Any],
    border_box: Rect,
    border: Edges,
    padding: Edges,
    radii: Radii | None,
) -> None:
    if style["box-shadow"] != "none":
        _emit_box_shadows(
            commands,
            style,
            border_box.inset(border),
            _area_radii(radii, border, padding, "padding-box"),
            inset=True,
        )


def _clips_text(style: Mapping[str, Any]) -> bool:
    return "text" in style["background-clip"]


def _clip_to_text(
    commands: list[DisplayCommand],
    start: int,
    mask: Callable[[], tuple[DrawText | DrawLine, ...]],
) -> None:
    """Make the commands from ``start`` on show only through the glyphs."""
    if len(commands) == start:
        return
    glyphs = mask()
    content = tuple(commands[start:])
    del commands[start:]
    if glyphs:
        commands.append(DrawTextClip(content, glyphs))  # type: ignore[arg-type]


def _has_bg_image(style: Mapping[str, Any]) -> bool:
    bg_imgs = style.get("background-image", ())
    return isinstance(bg_imgs, tuple) and any(item != "none" for item in bg_imgs)


def _dark_canvas(color: RGBA | None) -> RGBA:
    """``color`` (or nothing) over the canvas of a dark used color scheme."""
    base = values.SYSTEM_COLORS["canvas"].dark
    under = (int(base.r), int(base.g), int(base.b))
    if color is None:
        return (*under, 255)
    alpha = color[3]
    r, g, b = (
        (top * alpha + bottom * (255 - alpha) + 127) // 255
        for top, bottom in zip(color[:3], under, strict=True)
    )
    return (r, g, b, 255)


def _resolve_canvas_background(
    root: BlockBox,
) -> tuple[RGBA | None, BlockBox | None]:
    """Resolve canvas background per CSS Backgrounds 3 §2.11.2."""
    # ``opacity: 0`` on the root hides the canvas too; on ``body`` it does not.
    if root.style["opacity"] == 0:
        return None, None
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


_SQUARE = (0.0, 0.0)
_RADIUS_PROPERTIES = (
    "border-top-left-radius",
    "border-top-right-radius",
    "border-bottom-right-radius",
    "border-bottom-left-radius",
)


def _specified_radii(style: Mapping[str, Any]) -> tuple[Any, ...] | None:
    """The four computed corner radii, or ``None`` when all are zero."""
    corners = (
        style["border-top-left-radius"],
        style["border-top-right-radius"],
        style["border-bottom-right-radius"],
        style["border-bottom-left-radius"],
    )
    if all(corner == _SQUARE for corner in corners):
        return None
    return corners


def _used_radii(corners: tuple[Any, ...] | None, rect: Rect) -> Radii | None:
    """``corners`` on the border box ``rect``: percentages and overlap applied."""
    if corners is None:
        return None
    radii = tuple(
        (_resolve_bg_length(h, rect.width), _resolve_bg_length(v, rect.height))
        for h, v in corners
    )
    return fit_radii(radii, rect.width, rect.height)  # type: ignore[arg-type]


def _box_radii(style: Mapping[str, Any], rect: Rect) -> Radii | None:
    return _used_radii(_specified_radii(style), rect)


def _area_radii(
    radii: Radii | None, border: Edges, padding: Edges, area_kw: str
) -> Radii | None:
    """The radii of the box ``area_kw`` inside a border box with ``radii``."""
    if radii is None or area_kw not in ("padding-box", "content-box"):
        return radii
    top, right, bottom, left = border.top, border.right, border.bottom, border.left
    if area_kw == "content-box":
        top += padding.top
        right += padding.right
        bottom += padding.bottom
        left += padding.left
    return shrink_radii(radii, top, right, bottom, left)


#: How far Chrome pulls a background in under a border side that hides it.
_BLEED_FRACTION = {
    "solid": 0.5,
    "groove": 0.5,
    "ridge": 0.5,
    "inset": 0.5,
    "outset": 0.5,
    "double": 1.0 / 6.0,
}


def _bleed_insets(style: Mapping[str, Any], border: Edges) -> Edges | None:
    """How far a rounded border-box background is pulled in, or ``None``.

    Chrome's background bleed avoidance: when every side of a rounded border is
    opaque and not dotted or dashed, the background stops half way under it
    (a sixth of the way under a ``double`` side), so that the anti-aliased
    outer edge of the border shows none of it.
    """
    insets = []
    for side in ("top", "right", "bottom", "left"):
        width = getattr(border, side)
        fraction = _BLEED_FRACTION.get(style[f"border-{side}-style"])
        color = color_to_rgba(style[f"border-{side}-color"])
        if width <= 0.0 or fraction is None or color is None or color[3] < 255:
            return None
        insets.append(width * fraction)
    return Edges(*insets)


def _clip_area(
    rect: Rect,
    radii: Radii | None,
    style: Mapping[str, Any],
    border: Edges,
    padding: Edges,
    area_kw: str,
) -> tuple[Rect, Radii | None]:
    """The background painting area ``rect`` of ``area_kw`` and its radii."""
    area_radii = _area_radii(radii, border, padding, area_kw)
    if area_radii is None or area_kw != "border-box":
        return rect, area_radii
    insets = _bleed_insets(style, border)
    if insets is None:
        return rect, area_radii
    return rect.inset(insets), shrink_radii(
        area_radii, insets.top, insets.right, insets.bottom, insets.left
    )


def _fill_box_color(
    commands: list[DisplayCommand],
    box: Box,
    style: Mapping[str, Any],
    color: RGBA,
    radii: Radii | None,
    text_mask: Callable[[], tuple[DrawText | DrawLine, ...]] | None = None,
) -> None:
    """The background colour of ``box``, clipped as ``background-clip`` says.

    ``text_mask`` gives the glyphs for ``background-clip: text``.
    """
    clips = style.get("background-clip", ("border-box",))
    clip_kw = clips[-1] if isinstance(clips, tuple) and clips else "border-box"
    rect, rect_radii = _clip_area(
        _box_area(box, clip_kw), radii, style, box.border, box.padding, clip_kw
    )
    if rect.width > 0.0 and rect.height > 0.0:
        start = len(commands)
        commands.append(FillRect(rect, color, rect_radii))
        if clip_kw == "text" and text_mask is not None:
            _clip_to_text(commands, start, text_mask)


def _outline_command(
    style: Mapping[str, Any], rect: Rect, radii: Radii | None
) -> DrawBorder | None:
    """The outline of a box with border box ``rect``, or ``None``.

    As Chrome 158 draws it: the outline is a border round the border box grown
    by ``outline-offset`` (which cannot shrink it past its own centre), and a
    rounded corner's outer radius is the box's radius plus offset and width.
    ``auto`` is a 2px ring centred on the offset edge, whatever the width, with
    at least a 3px radius at its middle, in the text colour unless
    ``outline-color`` names one, as Chrome draws an author's ``outline: auto``.
    (Chrome's own ``:focus-visible`` ring names its focus colour in its
    user-agent sheet; ours says ``auto``, and no element has focus yet.)
    """
    kind = style["outline-style"]
    if kind == "none" or style["visibility"] != "visible":
        return None
    auto = kind == "auto"
    value = style["outline-color"]
    color = color_to_rgba(style["color"] if value == "auto" else value)
    if color is None:
        return None
    width = 2.0
    if not auto:
        width = style["outline-width"]
        if width <= 0.0:
            return None
        width = max(1.0, math.floor(width))
    offset = style["outline-offset"]
    if isinstance(offset, values.Calc):
        offset = offset.resolve(0.0)
    offset = float(offset)
    dx = max(offset, -rect.width / 2.0)
    dy = max(offset, -rect.height / 2.0)
    reach = 1.0 if auto else width
    outer = Rect(
        rect.x - dx - reach,
        rect.y - dy - reach,
        rect.width + 2.0 * (dx + reach),
        rect.height + 2.0 * (dy + reach),
    )
    corners = []
    for h, v in radii or (_SQUARE,) * 4:
        rounded = h > 0.0
        if auto:
            h = max(3.0, h + offset if rounded else 0.0) + 1.0
            v = max(3.0, v + offset if rounded else 0.0) + 1.0
        elif rounded:
            h, v = max(0.0, h + offset + width), max(0.0, v + offset + width)
        corners.append((h, v))
    return DrawBorder(
        rect=outer,
        widths=Edges(width, width, width, width),
        colors=(color, color, color, color),
        styles=("solid",) * 4 if auto else (str(kind),) * 4,
        radii=fit_radii(tuple(corners), outer.width, outer.height),  # type: ignore[arg-type]
    )


class _Clip:
    """One open clip and those outside it, shared between outlines."""

    __slots__ = ("depth", "outer", "push")

    def __init__(self, push: PushClip, outer: _Clip | None) -> None:
        self.push = push
        self.outer = outer
        self.depth = 1 if outer is None else outer.depth + 1


class _Outlines:
    """Outlines waiting for the content of their stacking context (CSS 2.2 E).

    Each keeps the clips that were open when its box was painted. There is one
    bucket for each stacking context being painted.
    """

    def __init__(self, commands: list[DisplayCommand]) -> None:
        self.commands = commands
        self.buckets: list[list[tuple[_Clip | None, DrawBorder]]] = [[]]
        self._seen = 0
        self._clip: _Clip | None = None

    def add(
        self, style: Mapping[str, Any], rect: Rect, radii: Radii | None = None
    ) -> None:
        border = _outline_command(style, rect, radii)
        if border is None:
            return
        for cmd in self.commands[self._seen :]:
            if type(cmd) is PushClip:
                self._clip = _Clip(cmd, self._clip)
            elif type(cmd) is PopClip and self._clip is not None:
                self._clip = self._clip.outer
        self._seen = len(self.commands)
        self.buckets[-1].append((self._clip, border))

    def flush(self) -> None:
        """Paint the current bucket, each outline inside the clips of its box."""
        commands = self.commands
        now: _Clip | None = None
        for clip, border in self.buckets.pop():
            _move_clip(commands, now, clip)
            now = clip
            commands.append(border)
        _move_clip(commands, now, None)


def _move_clip(
    commands: list[DisplayCommand], now: _Clip | None, then: _Clip | None
) -> None:
    """Pop and push clips to get from the open clips ``now`` to ``then``."""
    pushes: list[PushClip] = []
    while now is not then:
        if now is not None and (then is None or now.depth >= then.depth):
            commands.append(PopClip())
            now = now.outer
        else:
            assert then is not None
            pushes.append(then.push)
            then = then.outer
    commands.extend(reversed(pushes))


def _rect_for_area(
    border_rect: Rect, border: Edges, padding: Edges, area_kw: str
) -> Rect:
    if area_kw == "content-box":
        return border_rect.inset(border).inset(padding)
    if area_kw == "padding-box":
        return border_rect.inset(border)
    return border_rect


def _compute_inline_slice_metrics(
    lines: list[LineBox],
) -> tuple[dict[int, float], dict[int, float]]:
    """Return ``(offset_by_frag_id, total_width_by_box_id)`` for ``box-decoration-break: slice``."""
    offsets: dict[int, float] = {}
    totals: dict[int, float] = {}
    for ln in lines:
        for ibf in ln.inline_boxes:
            bid = id(ibf.box)
            cur = totals.get(bid, 0.0)
            offsets[id(ibf)] = cur
            totals[bid] = cur + ibf.rect.width
    return offsets, totals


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


@dataclass(frozen=True, slots=True)
class _ImageSource:
    """The page's image loader and the MIME types it can decode."""

    load: Callable[[str, str | None], Image | None]
    types: Collection[str]
    resolution: float
    #: Gradients resolved so far, by value and tile size.
    gradients: dict[tuple[int, float, float], Any]
    #: The viewport at scroll 0, what ``background-attachment: fixed`` is
    #: positioned in; ``None`` draws it as ``scroll``.
    viewport: Rect | None = None
    #: How many transformed boxes are around the box being painted (a list so
    #: that it can change): under one it is drawn as ``scroll``.
    transformed: list[Box] = field(default_factory=list)


def _resolve_bg_length(val: Any, basis: float) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, values.Percentage):
        return val.value / 100.0 * basis
    if isinstance(val, values.Calc):
        return float(val.resolve(basis))
    return 0.0


def _resolved_gradient(
    gradient: Any,
    width: float,
    height: float,
    image_loader: _ImageSource | None,
) -> Any:
    """Resolve ``gradient`` at ``(width, height)``, caching on ``image_loader``."""
    if image_loader is None:
        return resolve_gradient(gradient, width, height)
    key = (id(gradient), width, height)
    resolved = image_loader.gradients.get(key)
    if resolved is None:
        resolved = image_loader.gradients[key] = resolve_gradient(
            gradient, width, height
        )
    return resolved


#: What a background or mask layer draws: a raster image, an SVG image or a
#: gradient, and the pixel density of the first two.
_LayerSource = tuple[Image | None, SvgImage | None, Any, float]


def _load_layer(item: Any, image_loader: _ImageSource) -> _LayerSource | None:
    """The image of one layer, or ``None`` when there is none to draw."""
    density = 1.0
    if isinstance(item, values.ImageSet):
        option = values.select_image_option(
            item, image_loader.resolution, image_loader.types
        )
        if option is None:
            return None
        item, density = option.image, option.dppx
    if isinstance(item, GRADIENT_TYPES):
        return None, None, item, density
    if not isinstance(item, values.URL):
        return None
    loaded = image_loader.load(item.value, item.base)
    if loaded is None:
        return None
    if isinstance(loaded, SvgImage):
        return None, loaded, None, density
    if loaded.width <= 0 or loaded.height <= 0:
        return None
    return loaded, None, None, density


def _place_tile(
    source: _LayerSource,
    pos_area: Rect,
    size_spec: Any,
    repeat_spec: tuple[str, str],
    pos: values.Position,
) -> tuple[float, float, float, float, float, float, bool, bool] | None:
    """Where the tiles of a layer go in ``pos_area`` (CSS Backgrounds 3 §3):
    ``(x, y, width, height, x spacing, y spacing, repeat x, repeat y)``, or
    ``None`` when there is nothing to draw."""
    img, svg_img, _, density = source
    aw, ah = pos_area.width, pos_area.height
    sx_is_auto = False
    sy_is_auto = False

    if img is not None:
        iw, ih = img.width / density, img.height / density
        if size_spec == "cover":
            if aw <= 0.0 or ah <= 0.0:
                return None
            s = max(aw / iw, ah / ih)
            tile_w, tile_h = iw * s, ih * s
        elif size_spec == "contain":
            if aw <= 0.0 or ah <= 0.0:
                return None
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
    elif svg_img is not None:
        snat = svg_img.natural
        nw = None if snat.width is None else snat.width / density
        nh = None if snat.height is None else snat.height / density
        sratio = snat.ratio
        if nw == 0.0 or nh == 0.0:
            return None
        if size_spec == "cover":
            if aw <= 0.0 or ah <= 0.0:
                return None
            if sratio is not None:
                tile_w, tile_h = (
                    (aw, aw / sratio) if aw / ah >= sratio else (ah * sratio, ah)
                )
            else:
                tile_w, tile_h = aw, ah
        elif size_spec == "contain":
            if aw <= 0.0 or ah <= 0.0:
                return None
            if sratio is not None:
                tile_w, tile_h = (
                    (aw, aw / sratio) if aw / ah <= sratio else (ah * sratio, ah)
                )
            else:
                tile_w, tile_h = aw, ah
        else:
            sx, sy = size_spec
            sx_is_auto = sx == "auto"
            sy_is_auto = sy == "auto"
            rw = None if sx_is_auto else max(0.0, _resolve_bg_length(sx, aw))
            rh = None if sy_is_auto else max(0.0, _resolve_bg_length(sy, ah))
            if rw is not None and rh is not None:
                tile_w, tile_h = rw, rh
            elif rw is not None:
                tile_w = rw
                if sratio is not None:
                    tile_h = rw / sratio
                elif nh is not None:
                    tile_h = nh
                else:
                    tile_h = ah
            elif rh is not None:
                tile_h = rh
                if sratio is not None:
                    tile_w = rh * sratio
                elif nw is not None:
                    tile_w = nw
                else:
                    tile_w = aw
            elif nw is not None and nh is not None:
                tile_w, tile_h = nw, nh
            elif nw is not None:
                tile_w = nw
                tile_h = (nw / sratio) if sratio is not None else ah
            elif nh is not None:
                tile_h = nh
                tile_w = (nh * sratio) if sratio is not None else aw
            elif sratio is not None:
                if aw <= 0.0 or ah <= 0.0:
                    return None
                tile_w, tile_h = (
                    (aw, aw / sratio) if aw / ah <= sratio else (ah * sratio, ah)
                )
            else:
                tile_w, tile_h = aw, ah
    elif aw > 0.0 and ah > 0.0:
        # A gradient has no natural size: it takes the area's.
        iw, ih = aw, ah
        if size_spec in ("cover", "contain"):
            tile_w, tile_h = iw, ih
        else:
            sx, sy = size_spec
            rw = aw if sx == "auto" else max(0.0, _resolve_bg_length(sx, aw))
            rh = ah if sy == "auto" else max(0.0, _resolve_bg_length(sy, ah))
            tile_w, tile_h = rw, rh
    else:
        return None

    rep_x, rep_y = repeat_spec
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
        return None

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
            # One tile or none fits: ``background-position`` places it.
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
            # One tile or none fits: ``background-position`` places it.
            sp_y = 0.0
            repeat_y = False
    else:
        repeat_y = True
        sp_y = 0.0
    return ox, oy, tile_w, tile_h, sp_x, sp_y, repeat_x, repeat_y


def _emit_background_layers(
    commands: list[DisplayCommand],
    box: Box | None,
    style: Mapping[str, Any],
    image_loader: _ImageSource | None,
    *,
    pos_box: Box | None = None,
    is_canvas: bool = False,
    pos_rects: tuple[Rect, Edges, Edges] | None = None,
    clip_rects: tuple[Rect, Edges, Edges] | None = None,
    radii: Radii | None = None,
    text_mask: Callable[[], tuple[DrawText | DrawLine, ...]] | None = None,
) -> None:
    """Emit ``DrawTiledImage`` and ``DrawGradient`` commands, bottom-to-top."""
    if image_loader is None:
        return
    bg_images = style.get("background-image", ())
    if not isinstance(bg_images, tuple) or not any(it != "none" for it in bg_images):
        return

    xs = style["background-position-x"]
    ys = style["background-position-y"]
    positions = [
        values.Position(xs[i % len(xs)], ys[i % len(ys)]) for i in range(len(bg_images))
    ]
    sizes = style["background-size"]
    repeats = style["background-repeat"]
    origins = style["background-origin"]
    clips = style["background-clip"]
    area_box = pos_box if pos_box is not None else box

    for i in range(len(bg_images) - 1, -1, -1):
        source = _load_layer(bg_images[i], image_loader)
        if source is None:
            continue
        img, svg_img, gradient, _ = source

        origin_kw = origins[i % len(origins)]
        clip_kw = clips[i % len(clips)]
        attachments = style["background-attachment"]
        # Under a transform it is as ``scroll``, as in Chrome, and text that
        # clips it moves with the box, so it does too.
        fixed = (
            image_loader.viewport is not None
            and attachments[i % len(attachments)] == "fixed"
            and clip_kw != "text"
            and not image_loader.transformed
        )
        if fixed:
            pos_area = image_loader.viewport
        elif pos_rects is not None:
            pos_area = _rect_for_area(
                pos_rects[0], pos_rects[1], pos_rects[2], origin_kw
            )
        else:
            assert area_box is not None
            pos_area = _box_area(area_box, origin_kw)
        if is_canvas:
            paint_area = None
        elif clip_rects is not None:
            paint_area = _rect_for_area(
                clip_rects[0], clip_rects[1], clip_rects[2], clip_kw
            )
        else:
            assert box is not None
            paint_area = _box_area(box, clip_kw)
        if paint_area is not None and (
            paint_area.width <= 0.0 or paint_area.height <= 0.0
        ):
            continue
        clipped = paint_area is not None

        layer_radii = None
        if radii is not None and paint_area is not None:
            if clip_rects is not None:
                edges = clip_rects[1], clip_rects[2]
            else:
                assert box is not None
                edges = box.border, box.padding
            paint_area, layer_radii = _clip_area(
                paint_area, radii, style, edges[0], edges[1], clip_kw
            )

        placed = _place_tile(
            source,
            pos_area,
            sizes[i % len(sizes)],
            repeats[i % len(repeats)],
            positions[i % len(positions)],
        )
        if placed is None:
            continue
        ox, oy, tile_w, tile_h, sp_x, sp_y, repeat_x, repeat_y = placed

        start = len(commands)
        if fixed:
            # The clip moves with the box, the image with the view.
            if paint_area is not None:
                commands.append(PushClip(paint_area, layer_radii))
            commands.append(PushScrolling(BackgroundAnchor(paint_area)))
            paint_area = layer_radii = None
        if gradient is None:
            tile_img = svg_img if svg_img is not None else img
            assert tile_img is not None
            commands.append(
                DrawTiledImage(
                    image=tile_img,
                    clip_rect=paint_area,
                    origin=Point(ox, oy),
                    tile_size=Size(tile_w, tile_h),
                    spacing=Size(sp_x, sp_y),
                    repeat_x=repeat_x,
                    repeat_y=repeat_y,
                    radii=layer_radii,
                )
            )
        else:
            resolved = _resolved_gradient(gradient, tile_w, tile_h, image_loader)
            commands.append(
                DrawGradient(
                    gradient=resolved,
                    clip_rect=paint_area,
                    origin=Point(ox, oy),
                    tile_size=Size(tile_w, tile_h),
                    spacing=Size(sp_x, sp_y),
                    repeat_x=repeat_x,
                    repeat_y=repeat_y,
                    radii=layer_radii,
                )
            )
        if fixed:
            commands.append(PopScrolling())
            if clipped:
                commands.append(PopClip())
        if clip_kw == "text" and text_mask is not None and not is_canvas:
            _clip_to_text(commands, start, text_mask)


def _overflow_clip(box: BlockBox) -> PushClip | None:
    """The clip ``box`` makes of its contents, or ``None`` when it does not clip.

    On an axis that does not clip it is very large. With both axes clipped and
    a ``border-radius`` it is the padding box with its inner radii (CSS
    Backgrounds 3 §5.4), or the box ``overflow-clip-margin`` names with its
    radii grown by the margin (Chrome 158 measured: ``overflow: clip`` only,
    a radius of 10px grown by 30px is about 31px, a square corner stays
    square). Chrome does not round a clip of one axis.
    """
    mask = box.overflow_clip
    if mask == 0:
        return None
    x0, y0, x1, y1 = overflow_clip_edge(box)
    x0 = -_UNCLIPPED_BOUND if x0 is None else x0
    y0 = -_UNCLIPPED_BOUND if y0 is None else y0
    x1 = _UNCLIPPED_BOUND if x1 is None else x1
    y1 = _UNCLIPPED_BOUND if y1 is None else y1
    rect = Rect(x0, y0, x1 - x0, y1 - y0)
    if mask == 3:
        radii = _clip_radii(box)
        if radii is not None:
            return PushClip(rect, radii)
    return PushClip(rect)


def _clip_radii(box: BlockBox) -> Radii | None:
    """The radii of the edge ``box`` clips to, or ``None`` for square corners."""
    style = box.style
    corners = _specified_radii(style)
    if corners is None:
        return None
    outer = _used_radii(corners, box.border_box)
    kw, grow_x, grow_y = clip_reference(box)
    if grow_x != grow_y:
        return None
    radii = _area_radii(outer, box.border, box.padding, kw)
    return grow_radii(radii, grow_x)


def _box_border_payload(
    rect: Rect,
    widths: Edges,
    style: Mapping[str, Any],
    radii: Radii | None = None,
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
            return DrawBorder(
                rect=rect, widths=widths, colors=c_vals, styles=s_vals, radii=radii
            )
    return None


def _emit_box_border(
    commands: list[DisplayCommand],
    rect: Rect,
    widths: Edges,
    style: Mapping[str, Any],
    radii: Radii | None = None,
) -> None:
    border_cmd = _box_border_payload(rect, widths, style, radii)
    if border_cmd is not None:
        commands.append(border_cmd)


def _emit_fieldset_box(
    commands: list[DisplayCommand],
    box: BlockBox,
    image_loader: _ImageSource | None,
    *,
    background: bool,
) -> None:
    """Background and border of a fieldset whose legend sits on its border.

    Both start ``offset`` below the top of the border box, so the border runs
    through the middle of the legend, and the border is not painted behind
    the legend. The legend itself is painted later, with the content.
    """
    info = box.fieldset
    assert info is not None
    assert info.gap is not None
    style = box.style
    outer = box.border_box
    painted = Rect(
        outer.x,
        outer.y + info.offset,
        outer.width,
        max(0.0, outer.height - info.offset),
    )
    radii = _box_radii(style, painted)
    _emit_box_shadows(commands, style, painted, radii, inset=False)
    if background:
        bg = color_to_rgba(style["background-color"])
        if bg is not None:
            clip = _bg_color_clip_rect(box, style)
            top = max(clip.y, painted.y)
            if clip.width > 0.0 and clip.bottom > top:
                rect = Rect(clip.x, top, clip.width, clip.bottom - top)
                clips = style.get("background-clip", ("border-box",))
                rect, inner = _clip_area(
                    rect, radii, style, box.border, box.padding, clips[-1]
                )
                commands.append(FillRect(rect, bg, inner))
        rects = (painted, box.border, box.padding)
        _emit_background_layers(
            commands,
            box,
            style,
            image_loader,
            pos_rects=rects,
            clip_rects=rects,
            radii=radii,
        )
    _emit_inset_shadows(commands, style, painted, box.border, box.padding, radii)
    border = _box_border_payload(painted, box.border, style, radii)
    if border is None:
        return
    left = max(painted.x, min(painted.right, outer.x + info.gap[0]))
    right = max(left, min(painted.right, outer.x + info.gap[1]))
    below = painted.y + box.border.top
    if right <= left or below <= painted.y:
        commands.append(border)
        return
    # Everything but the legend's strip of the top border.
    for x0, x1, y0 in (
        (painted.x, left, painted.y),
        (right, painted.right, painted.y),
        (left, right, below),
    ):
        if x1 > x0 and painted.bottom > y0:
            commands.append(PushClip(Rect(x0, y0, x1 - x0, painted.bottom - y0)))
            commands.append(border)
            commands.append(PopClip())


def _decoration_length(value: Any, font_size: float) -> float | None:
    """A computed thickness or offset in pixels, ``None`` for a keyword.
    Percentages refer to the font size (1em)."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, values.Percentage):
        return value.value / 100.0 * font_size
    if isinstance(value, values.Calc):
        return float(value.resolve(font_size))
    return None


def _resolve_thickness(
    style: Mapping[str, Any], font_size: float, scale: float
) -> float:
    length = _decoration_length(style.get("text-decoration-thickness"), font_size)
    return float(scale) if length is None else max(1.0, length)


def _extend_decorations(
    parent_decs: tuple[_ActiveDecoration, ...],
    style: Mapping[str, Any],
    measurer: TextMeasurer,
    mask: bool = False,
) -> tuple[_ActiveDecoration, ...]:
    lines = style["text-decoration-line"]
    if not lines:
        return parent_decs
    color = color_to_rgba(style["text-decoration-color"])
    fill = style["-webkit-text-fill-color"]
    if fill != "currentcolor" and color == color_to_rgba(style["color"]):
        # A decoration in ``currentcolor`` takes the fill colour, as in Chrome.
        color = color_to_rgba(fill)
    if mask:
        color = _BLACK
    if color is None:
        return parent_decs
    dec_style = str(style["text-decoration-style"])
    fm = measurer.font_metrics(style)
    spec, scale = _font_spec(style, measurer)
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
                    offset=_decoration_length(
                        style.get("text-underline-offset"), spec.size
                    ),
                )
            )
    if not added:
        return parent_decs
    return (*parent_decs, *added)


def _pin_decorations(
    decs: tuple[_ActiveDecoration, ...], baseline: float
) -> tuple[_ActiveDecoration, ...]:
    """Keep the decorations that have no baseline yet at ``baseline``."""
    return tuple(
        dec if dec.baseline is not None else replace(dec, baseline=baseline)
        for dec in decs
    )


def _paint_clip_commands(
    clip: ClipRect | None,
    in_force: ClipRect | None,
    rounded_of: Callable[[BlockBox], PushClip | None],
) -> list[PushClip]:
    """The clips that put ``clip`` in force inside ``in_force``, which already
    is: its rectangle, and the rounded corners of the boxes that made it.

    The rectangle of a rounded clip clips as a square one of the same
    rectangle would, so that square one is left out.
    """
    if clip is None:
        return []
    owners: list[BlockBox] = []
    link = getattr(clip, "chain", None)
    while link is not None and len(owners) < _MAX_ROUNDED_OWNERS:
        owners.append(link[0])
        link = link[1]
    if owners and in_force is not None:
        held = set()
        link = getattr(in_force, "chain", None)
        while link is not None and len(held) < _MAX_ROUNDED_OWNERS:
            held.add(id(link[0]))
            link = link[1]
        owners = [o for o in owners if id(o) not in held]
    rounded = []
    for owner in reversed(owners):
        cmd = rounded_of(owner)
        if cmd is not None and cmd.radii is not None:
            rounded.append(cmd)
    x0, y0, x1, y1 = clip
    if (x0 is None and y0 is None and x1 is None and y1 is None) or (
        in_force is not None and tuple(clip) == tuple(in_force)
    ):
        return rounded
    rx0 = -1e9 if x0 is None else x0
    ry0 = -1e9 if y0 is None else y0
    rx1 = 1e9 if x1 is None else x1
    ry1 = 1e9 if y1 is None else y1
    rect = Rect(rx0, ry0, max(0.0, rx1 - rx0), max(0.0, ry1 - ry0))
    if any(cmd.rect == rect for cmd in rounded):
        return rounded
    return [PushClip(rect), *rounded]


def _push_clip(commands: list[DisplayCommand], clip: Rect | PushClip) -> None:
    commands.append(PushClip(clip) if isinstance(clip, Rect) else clip)


def _pop_clip(commands: list[DisplayCommand]) -> None:
    if commands and isinstance(commands[-1], PushClip):
        commands.pop()
    else:
        commands.append(PopClip())


def _pop_transform(commands: list[DisplayCommand]) -> None:
    if commands and isinstance(commands[-1], PushTransform):
        commands.pop()
    else:
        commands.append(PopTransform())


def _pop_group(commands: list[DisplayCommand]) -> None:
    """End a group, or take it back if nothing was drawn in it."""
    if commands and isinstance(commands[-1], PushGroup):
        commands.pop()
    else:
        commands.append(PopGroup())


#: Mask layers past this many are not drawn: each costs the area of the box.
_MAX_MASK_LAYERS = 64

#: The box a ``mask-origin`` or ``mask-clip`` keyword means for an HTML box
#: (measured on Chrome 158; ``border-box`` for the others).
_MASK_AREAS = {
    "content-box": "content-box",
    "fill-box": "content-box",
    "padding-box": "padding-box",
}


def _mask_layers(
    style: Mapping[str, Any],
    images: _ImageSource,
    border_rect: Rect,
    border: Edges,
    padding: Edges,
    *,
    root: bool = False,
) -> tuple[MaskLayer, ...]:
    """The layers of the mask of a box with ``style``, top first.

    Measured on Chrome 158.0.8127.107:

    - A layer is placed and tiled as a background layer is. ``fill-box`` is
      the content box; ``stroke-box`` and ``view-box`` are the border box.
    - ``mask-clip`` follows ``border-radius``; only ``no-clip`` lets the box's
      shadow and outline (outside the border box) show.
    - A layer whose image cannot be had (an HTTP error, bytes that decode to
      nothing, ``url(#nothing)``) is transparent black, as is ``none`` next to
      an image. Nothing else is masked: ``none, none`` is no mask at all.
    - On the root element the mask covers the canvas too, and reaches no
      further than the root's border box, ``no-clip`` included.
    - A reference to an SVG ``<mask>`` element is not supported and is such a
      layer too (Chrome draws the mask).
    """
    found = style["mask-image"]
    positions = style["mask-position"]
    sizes = style["mask-size"]
    repeats = style["mask-repeat"]
    origins = style["mask-origin"]
    clips = style["mask-clip"]
    modes = style["mask-mode"]
    composites = style["mask-composite"]
    corners = _specified_radii(style)
    radii = None if corners is None else _used_radii(corners, border_rect)
    layers = []
    for i, item in enumerate(found[:_MAX_MASK_LAYERS]):
        drawn = None
        url = item.value if isinstance(item, values.URL) else None
        if item != "none" and not (url is not None and url.startswith("#")):
            source = _load_layer(item, images)
            if source is not None:
                origin_kw = _MASK_AREAS.get(origins[i % len(origins)], "border-box")
                placed = _place_tile(
                    source,
                    _rect_for_area(border_rect, border, padding, origin_kw),
                    sizes[i % len(sizes)],
                    repeats[i % len(repeats)],
                    positions[i % len(positions)],
                )
                if placed is not None:
                    drawn = _mask_tile(
                        source,
                        placed,
                        "border-box"
                        if root and clips[i % len(clips)] == "no-clip"
                        else clips[i % len(clips)],
                        images,
                        style,
                        radii,
                        border_rect,
                        border,
                        padding,
                    )
        mode = modes[i % len(modes)]
        layers.append(
            MaskLayer(
                drawn,
                "luminance" if mode == "luminance" else "alpha",
                composites[i % len(composites)],
            )
        )
    return tuple(layers)


def _mask_tile(
    source: _LayerSource,
    placed: tuple[float, float, float, float, float, float, bool, bool],
    clip_kw: str,
    images: _ImageSource,
    style: Mapping[str, Any],
    radii: Radii | None,
    border_rect: Rect,
    border: Edges,
    padding: Edges,
) -> DrawTiledImage | DrawGradient | None:
    """The command that draws a mask layer placed at ``placed``."""
    img, svg_img, gradient, _ = source
    ox, oy, tile_w, tile_h, sp_x, sp_y, repeat_x, repeat_y = placed
    area = None
    area_radii = None
    if clip_kw != "no-clip":
        clip_kw = _MASK_AREAS.get(clip_kw, "border-box")
        area = _rect_for_area(border_rect, border, padding, clip_kw)
        if area.width <= 0.0 or area.height <= 0.0:
            return None
        area_radii = _area_radii(radii, border, padding, clip_kw)
    if gradient is None:
        tile = svg_img if svg_img is not None else img
        assert tile is not None
        return DrawTiledImage(
            image=tile,
            clip_rect=area,
            origin=Point(ox, oy),
            tile_size=Size(tile_w, tile_h),
            spacing=Size(sp_x, sp_y),
            repeat_x=repeat_x,
            repeat_y=repeat_y,
            radii=area_radii,
        )
    return DrawGradient(
        gradient=_resolved_gradient(gradient, tile_w, tile_h, images),
        clip_rect=area,
        origin=Point(ox, oy),
        tile_size=Size(tile_w, tile_h),
        spacing=Size(sp_x, sp_y),
        repeat_x=repeat_x,
        repeat_y=repeat_y,
        radii=area_radii,
    )


def _pop_mask(commands: list[DisplayCommand]) -> None:
    """End a mask, or take it back if nothing was drawn under it."""
    if commands and isinstance(commands[-1], PushMask):
        commands.pop()
    else:
        commands.append(PopMask())


def _emit_decoration_lines(
    commands: list[DisplayCommand],
    decs: tuple[_ActiveDecoration, ...],
    x0: float,
    x1: float,
    baseline: float,
    *,
    kinds: tuple[str, ...],
    shadows: tuple[TextShadow, ...] = (),
) -> None:
    if x1 <= x0:
        return
    text_baseline = baseline
    for dec in decs:
        if dec.kind not in kinds:
            continue
        baseline = text_baseline if dec.baseline is None else dec.baseline
        if dec.kind == "overline":
            y = baseline - dec.ascent + dec.thickness * 0.5
        elif dec.kind == "underline":
            if dec.offset is None:
                y = baseline + max(1.0, dec.descent * 0.5)
            else:
                # The offset is from the baseline to the top of the line.
                y = baseline + dec.offset + dec.thickness * 0.5
        else:  # "line-through"
            y = baseline - dec.ascent * 0.35
        commands.append(
            DrawLine(
                start=Point(x0, y),
                end=Point(x1, y),
                thickness=dec.thickness,
                color=dec.color,
                style=dec.style,
                shadows=shadows,
            )
        )


def _emit_outside_marker_commands(
    commands: list[DisplayCommand],
    box: BlockBox,
    measurer: TextMeasurer,
    image_loader: _ImageSource | None,
) -> None:
    if box.marker is None or not box.marker.is_outside:
        return
    m: MarkerBox = box.marker
    mstyle = m.style
    if mstyle["visibility"] != "visible":
        return
    m_fg = _text_color(mstyle)
    m_spec, _ = _font_spec(mstyle, measurer)
    m_fm = measurer.font_metrics(mstyle)
    m_bg = color_to_rgba(mstyle["background-color"])
    if m_bg is not None and m.border_box.width > 0.0 and m.border_box.height > 0.0:
        commands.append(FillRect(m.border_box, m_bg))
    _emit_box_border(commands, m.border_box, m.border, mstyle)
    if m.items:
        if box.lines:
            m_baseline = box.lines[0].baseline
        else:
            above = 0.0
            for item in m.items:
                if isinstance(item, ReplacedBox):
                    above = max(above, item.border_box.height)
                elif isinstance(item, str) and item:
                    lh = measurer.line_height(mstyle)
                    half_leading = (lh - (m_fm.ascent + m_fm.descent)) / 2.0
                    above = max(above, m_fm.ascent + half_leading)
            m_baseline = m.border_box.y + above
        cx = m.border_box.x
        for item in m.items:
            if isinstance(item, str):
                if item:
                    if m_fg is not None:
                        _emit_text_run(
                            commands,
                            DrawText(
                                origin=Point(cx, m_baseline),
                                text=item,
                                font=m_spec,
                                color=m_fg,
                                shadows=_text_shadows(mstyle),
                            ),
                            mstyle,
                            measurer,
                        )
                    cx += measurer.measure_width(item, mstyle)
            elif isinstance(item, ReplacedBox):
                rw, rh = item.border_box.width, item.border_box.height
                if rw > 0.0 and rh > 0.0:
                    dest = Rect(cx, m_baseline - rh, rw, rh)
                    if item.gradient is not None:
                        resolved = _resolved_gradient(
                            item.gradient, rw, rh, image_loader
                        )
                        commands.append(
                            DrawGradient(
                                gradient=resolved,
                                clip_rect=None,
                                origin=Point(dest.x, dest.y),
                                tile_size=Size(rw, rh),
                                spacing=Size(0.0, 0.0),
                                repeat_x=False,
                                repeat_y=False,
                            )
                        )
                    elif item.svg_image is not None:
                        commands.append(DrawImage(dest, item.svg_image))
                    elif item.image is not None:
                        commands.append(DrawImage(dest, item.image))
                    elif item.alt:
                        _emit_alt_text(commands, item, dest, measurer)
                cx += rw
        return
    m_baseline = box.lines[0].baseline if box.lines else m.border_box.y + m_fm.ascent
    if m.text and m_fg is not None:
        _emit_text_run(
            commands,
            DrawText(
                origin=Point(m.border_box.x, m_baseline),
                text=m.text,
                font=m_spec,
                color=m_fg,
                shadows=_text_shadows(mstyle),
            ),
            mstyle,
            measurer,
        )


def _emit_replaced_box(
    commands: list[DisplayCommand],
    box: ReplacedBox,
    measurer: TextMeasurer,
    image_loader: _ImageSource | None = None,
    outlines: _Outlines | None = None,
    work: _Work | None = None,
) -> None:
    rstyle = box.style
    mark(commands, box, box.border_box)
    is_visible = rstyle["visibility"] == "visible"
    if not is_visible and box.svg is None:
        return
    if box.svg is not None and rstyle["opacity"] <= 0.0:
        return
    radii = _box_radii(rstyle, box.border_box)
    if is_visible:
        if outlines is not None and rstyle["outline-style"] != "none":
            outlines.add(rstyle, box.border_box, radii)
        _emit_box_shadows(commands, rstyle, box.border_box, radii, inset=False)
        bg = color_to_rgba(rstyle["background-color"])
        if bg is not None:
            _fill_box_color(commands, box, rstyle, bg, radii)
        _emit_background_layers(commands, box, rstyle, image_loader, radii=radii)
        _emit_inset_shadows(
            commands, rstyle, box.border_box, box.border, box.padding, radii
        )
        _emit_box_border(commands, box.border_box, box.border, rstyle, radii)
    cbox = box.content_box
    if cbox.width <= 0.0 or cbox.height <= 0.0:
        return
    if box.svg is not None:
        content_radii = _area_radii(radii, box.border, box.padding, "content-box")
        paint_svg(
            commands,
            box.svg,
            cbox,
            style=rstyle,
            content_radii=content_radii,
            measurer=measurer,
            work=work,
        )
        return
    if box.image is None and box.svg_image is None and box.gradient is None:
        _emit_alt_text(commands, box, cbox, measurer)
        return
    dest_rect, needs_clip = compute_image_draw_rect(cbox, box.natural, rstyle)
    if dest_rect.width <= 0.0 or dest_rect.height <= 0.0:
        return
    content_radii = _area_radii(radii, box.border, box.padding, "content-box")
    if box.gradient is not None:
        resolved = _resolved_gradient(
            box.gradient, dest_rect.width, dest_rect.height, image_loader
        )
        commands.append(
            DrawGradient(
                gradient=resolved,
                clip_rect=cbox if (needs_clip or content_radii is not None) else None,
                origin=Point(dest_rect.x, dest_rect.y),
                tile_size=Size(dest_rect.width, dest_rect.height),
                spacing=Size(0.0, 0.0),
                repeat_x=False,
                repeat_y=False,
                radii=content_radii,
            )
        )
        return
    img_payload = box.svg_image if box.svg_image is not None else box.image
    assert img_payload is not None
    if content_radii is not None:
        # The rounded content box clips what overflows it too.
        commands.append(
            DrawImage(dest_rect, img_payload, clip_rect=cbox, radii=content_radii)
        )
        return
    if needs_clip:
        _push_clip(commands, cbox)
    commands.append(DrawImage(dest_rect, img_payload))
    if needs_clip:
        _pop_clip(commands)


def _emit_alt_text(
    commands: list[DisplayCommand],
    box: ReplacedBox,
    area: Rect,
    measurer: TextMeasurer,
) -> None:
    """The ``alt`` text of an image that cannot be drawn, clipped to its box."""
    text = " ".join(box.alt.split())
    color = _text_color(box.style)
    shadows = _text_shadows(box.style)
    if color is None and shadows:
        color = _CLEAR
    if not text or color is None:
        return
    font, _ = _font_spec(box.style, measurer)
    baseline = area.y + measurer.font_metrics(box.style).ascent
    _push_clip(commands, area)
    _emit_text_run(
        commands,
        DrawText(Point(area.x, baseline), text, font, color, shadows=shadows),
        box.style,
        measurer,
    )
    _pop_clip(commands)


def _paint_line_resume(
    commands: list[DisplayCommand],
    line: LineBox,
    box_decs: tuple[_ActiveDecoration, ...],
    measurer: TextMeasurer,
    cached_fg: Callable[
        [Mapping[str, Any]], tuple[RGBA | None, tuple[TextShadow, ...]]
    ],
    cached_font_spec: Callable[[Mapping[str, Any]], FontSpec],
    start_idx: int = 0,
    painted_inline: set[int] | None = None,
    ibf_by_id: dict[int, InlineBoxFragment] | None = None,
    image_loader: _ImageSource | None = None,
    block_lines: list[LineBox] | None = None,
    slice_cache: list[tuple[dict[int, float], dict[int, float]] | None] | None = None,
    skip_stacking: bool = False,
    inline_owners: dict[int, InlineBox] | None = None,
    only_inline: InlineBox | None = None,
    outlines: _Outlines | None = None,
    mask: bool = False,
    text_mask: Callable[[LineBox, InlineBox], tuple] | None = None,
    work: _Work | None = None,
) -> tuple[int, set[int] | None, dict[int, InlineBoxFragment] | None] | None:
    """Paint ``line`` from ``start_idx``; return resume state if an inline-block is hit.

    With ``mask``, only the glyphs and lines are wanted, all drawn opaque.
    ``text_mask`` gives those of one inline box on a line.
    """
    has_inline_boxes = bool(line.inline_boxes) and not mask
    if has_inline_boxes:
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
    run_style: Mapping[str, Any] | None = None
    run_color: RGBA | None = None
    run_decs: tuple[_ActiveDecoration, ...] = ()
    run_spacing = 0.0
    run_shadows: tuple[TextShadow, ...] = ()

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
            shadows=run_shadows,
        )
        text = run_parts[0] if len(run_parts) == 1 else "".join(run_parts)
        assert run_style is not None
        _emit_text_run(
            commands,
            DrawText(
                origin=Point(run_x, run_baseline),
                text=text,
                font=run_font,
                color=run_color,
                letter_spacing=run_spacing,
                shadows=run_shadows,
            ),
            run_style,
            measurer,
        )
        _emit_decoration_lines(
            commands,
            run_decs,
            run_x,
            run_end_x,
            run_baseline,
            kinds=("line-through",),
            shadows=run_shadows,
        )
        run_parts.clear()
        run_font = None
        run_color = None

    def _paint_inline_box(ibf: InlineBoxFragment) -> None:
        anc = ibf.box
        astyle = anc.style
        mark(commands, anc, ibf.rect)
        if astyle["visibility"] != "visible":
            return
        shadowed = astyle["box-shadow"] != "none"
        abg = color_to_rgba(astyle["background-color"])
        has_bg = abg is not None and ibf.rect.width > 0.0 and ibf.rect.height > 0.0
        has_bg_img = (
            image_loader is not None
            and ibf.rect.width > 0.0
            and ibf.rect.height > 0.0
            and _has_bg_image(astyle)
        )
        widths = Edges(
            anc.border.top,
            anc.border.right if ibf.is_last else 0.0,
            anc.border.bottom,
            anc.border.left if ibf.is_first else 0.0,
        )
        radii = None
        corners = _specified_radii(astyle)
        if corners is not None:
            # ``slice``: only the box's real ends are rounded.
            tl, tr, br, bl = corners
            if not ibf.is_first:
                tl = bl = _SQUARE
            if not ibf.is_last:
                tr = br = _SQUARE
            radii = _used_radii((tl, tr, br, bl), ibf.rect)
        border_cmd = _box_border_payload(ibf.rect, widths, astyle, radii)
        if outlines is not None and astyle["outline-style"] != "none":
            _flush_run()
            outlines.add(astyle, ibf.rect, radii)
        if has_bg or has_bg_img or border_cmd is not None or shadowed:
            _flush_run()
            frag_padding = (
                Edges(
                    anc.padding.top,
                    anc.padding.right if ibf.is_last else 0.0,
                    anc.padding.bottom,
                    anc.padding.left if ibf.is_first else 0.0,
                )
                if (has_bg or has_bg_img or shadowed)
                else anc.padding
            )
            mask_of = None
            if text_mask is not None and _clips_text(astyle):

                def mask_of() -> tuple:
                    return text_mask(line, anc)

            _emit_box_shadows(commands, astyle, ibf.rect, radii, inset=False)
            if has_bg:
                assert abg is not None
                clips = astyle.get("background-clip", ("border-box",))
                clip_kw = (
                    clips[-1] if isinstance(clips, tuple) and clips else "border-box"
                )
                bg_rect = _rect_for_area(ibf.rect, widths, frag_padding, clip_kw)
                if bg_rect.width > 0.0 and bg_rect.height > 0.0:
                    start = len(commands)
                    commands.append(
                        FillRect(
                            bg_rect,
                            abg,
                            _area_radii(radii, widths, frag_padding, clip_kw),
                        )
                    )
                    if clip_kw == "text" and mask_of is not None:
                        _clip_to_text(commands, start, mask_of)
            if has_bg_img:
                sc = slice_cache
                if sc is None:
                    sc = [None]
                if sc[0] is None:
                    sc[0] = _compute_inline_slice_metrics(
                        block_lines if block_lines is not None else [line]
                    )
                offsets, totals = sc[0]
                offset = offsets.get(id(ibf), 0.0)
                total_w = totals.get(id(anc), ibf.rect.width)
                joined_border = Rect(
                    ibf.rect.x - offset, ibf.rect.y, total_w, ibf.rect.height
                )
                _emit_background_layers(
                    commands,
                    None,
                    astyle,
                    image_loader,
                    pos_rects=(joined_border, anc.border, anc.padding),
                    clip_rects=(ibf.rect, widths, frag_padding),
                    radii=radii,
                    text_mask=mask_of,
                )
            _emit_inset_shadows(commands, astyle, ibf.rect, widths, frag_padding, radii)
            if border_cmd is not None:
                commands.append(border_cmd)

    # The decorations of the line's block, and of each inline box met: an
    # ancestor chain is walked up only to a box already known.
    line_decs = _pin_decorations(box_decs, line.baseline) if line.shifted else box_decs
    chain_decs: dict[int, tuple[_ActiveDecoration, ...]] = {}

    def _chain(ancestors: tuple[InlineBox, ...]) -> tuple[_ActiveDecoration, ...]:
        start = len(ancestors) - 1
        while start > 0 and id(ancestors[start - 1]) not in chain_decs:
            start -= 1
        decs = chain_decs[id(ancestors[start - 1])] if start else line_decs
        for anc in ancestors[start:]:
            aid = id(anc)
            if has_inline_boxes:
                assert painted_inline is not None
                assert ibf_by_id is not None
                if aid not in painted_inline:
                    painted_inline.add(aid)
                    if not skip_stacking or (
                        (inline_owners.get(aid) if inline_owners else None)
                        is only_inline
                    ):
                        ibf = ibf_by_id.get(aid)
                        if ibf is not None:
                            _paint_inline_box(ibf)
            astyle = anc.style
            if astyle["text-decoration-line"]:
                before = len(decs)
                decs = _extend_decorations(decs, astyle, measurer, mask)
                if line.shifted and ibf_by_id is not None:
                    ibf = ibf_by_id.get(aid)
                    if ibf is not None:
                        decs = decs[:before] + _pin_decorations(
                            decs[before:], ibf.baseline
                        )
            chain_decs[aid] = decs
        return decs

    frags = (
        line.fragments if line.ellipsis is None else painted_fragments(line, measurer)
    )
    for idx in range(start_idx, len(frags)):
        frag = frags[idx]
        if skip_stacking:
            frag_owner = (
                inline_owners.get(id(frag.ancestors[-1]))
                if (inline_owners and frag.ancestors)
                else None
            )
            if frag_owner is not only_inline:
                _flush_run()
                continue
        fr = frag.rect
        if frag.ancestors:
            known = chain_decs.get(id(frag.ancestors[-1]))
            frag_decs = _chain(frag.ancestors) if known is None else known
        else:
            frag_decs = line_decs
        # After the inline boxes around it, so the text is found first.
        if not isinstance(frag.box, (ReplacedBox, BlockBox)):
            mark(commands, frag.box, fr, frag)
        fstyle = frag.style
        if fstyle["text-decoration-line"]:
            frag_decs = _extend_decorations(frag_decs, fstyle, measurer, mask)
        if isinstance(frag.box, ReplacedBox):
            _flush_run()
            if not (skip_stacking and is_stacking_participant(frag.box)):
                _emit_replaced_box(
                    commands, frag.box, measurer, image_loader, outlines, work=work
                )
            continue
        if isinstance(frag.box, BlockBox) and frag.box.is_inline_block:
            _flush_run()
            if skip_stacking and is_stacking_participant(frag.box):
                continue
            return idx, painted_inline, ibf_by_id
        if fstyle["visibility"] != "visible":
            _flush_run()
            continue

        shadows: tuple[TextShadow, ...] = ()
        if frag.text and frag.text != "\t":
            fg, shadows = cached_fg(fstyle)
            if mask:
                shadows = ()
            if fg is None and shadows:
                fg = _CLEAR
            if fg is not None:
                spec = cached_font_spec(fstyle)
                adv = measurer.measure_width(frag.text, fstyle)
                # Word spacing is not in the advance, so the run ends at a
                # widened space, as at a justified one.
                letter = text_spacing(fstyle, measurer)[0]
                if letter:
                    adv += spacing_width(frag.text, letter, 0.0)
                if (
                    run_parts
                    and run_font == spec
                    and (not hasattr(measurer, "runs") or run_style is fstyle)
                    and run_color == fg
                    and run_decs == frag_decs
                    and run_spacing == letter
                    and run_shadows == shadows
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
                run_style = fstyle
                run_color = fg
                run_decs = frag_decs
                run_spacing = letter
                run_shadows = shadows
                continue

        _flush_run()
        _emit_decoration_lines(
            commands,
            frag_decs,
            fr.x,
            fr.right,
            frag.baseline,
            kinds=("overline", "underline"),
            shadows=shadows,
        )
        _emit_decoration_lines(
            commands,
            frag_decs,
            fr.x,
            fr.right,
            frag.baseline,
            kinds=("line-through",),
            shadows=shadows,
        )

    _flush_run()
    if has_inline_boxes:
        assert painted_inline is not None
        for ibf in line.inline_boxes:
            aid = id(ibf.box)
            if aid not in painted_inline:
                painted_inline.add(aid)
                if not skip_stacking or (
                    (inline_owners.get(aid) if inline_owners else None) is only_inline
                ):
                    _paint_inline_box(ibf)
    return None


_TABLE_INTERNAL_BG_ROLES = frozenset(
    {
        "row-group",
        "header-group",
        "footer-group",
        "row",
        "cell",
        "column-group",
        "column",
    }
)


_ZERO_EDGES = Edges()
#: CSS 2.2 §17.6.2: what ``inset`` and ``outset`` mean in a collapsed table.
_COLLAPSED_STYLES = {"inset": "ridge", "outset": "groove"}


def _intersect_rects(a: Rect, b: Rect) -> Rect | None:
    x0 = max(a.x, b.x)
    y0 = max(a.y, b.y)
    x1 = min(a.right, b.right)
    y1 = min(a.bottom, b.bottom)
    if x1 <= x0 or y1 <= y0:
        return None
    return Rect(x0, y0, x1 - x0, y1 - y0)


_TABLE_PART_ROLES = frozenset(
    {"cell", "row", "row-group", "header-group", "footer-group"}
)


def _is_own_part(box: BlockBox) -> bool:
    """Whether a table cell, row or row group paints its own backgrounds."""
    return box.table_role in _TABLE_PART_ROLES and creates_stacking_context(box)


def _own_parts(table_box: BlockBox) -> frozenset[int]:
    """``id`` of every part of the table that the table does not paint: the
    stacking contexts and everything inside them."""
    own: set[int] = set()
    pending = [(c, False) for c in table_box.children if isinstance(c, BlockBox)]
    while pending:
        part, inside = pending.pop()
        inside = inside or _is_own_part(part)
        if inside:
            own.add(id(part))
        if part.table_role != "cell":
            pending.extend(
                (c, inside) for c in part.children if isinstance(c, BlockBox)
            )
    return frozenset(own)


def _emit_table_layer(
    commands: list[DisplayCommand],
    table_box: BlockBox,
    layer: Any,
    cells: list[Any],
    image_loader: _ImageSource | None,
    inside_borders: bool,
) -> None:
    """The background of a column, column group, row or row group, where its
    visible cells are; ``inside_borders`` keeps off their collapsed borders."""
    tdata = table_box.table_data
    lstyle = layer.style
    lbg = color_to_rgba(lstyle["background-color"])
    has_limg = image_loader is not None and _has_bg_image(lstyle)
    if lbg is None and not has_limg:
        return
    lr = layer.rect
    lrect = Rect(
        table_box.border_box.x + lr.x,
        table_box.border_box.y + lr.y,
        lr.width,
        lr.height,
    )
    is_col = layer.kind in ("colgroup", "col")
    for cell in cells:
        if cell.row in tdata.collapsed_rows or cell.col in tdata.collapsed_cols:
            continue
        if (
            id(cell.box) in tdata.empty_hidden_cells
            or cell.box.style["visibility"] != "visible"
        ):
            continue
        if is_col:
            if cell.col + cell.colspan <= layer.idx0 or cell.col >= layer.idx1:
                continue
        elif cell.row + cell.rowspan <= layer.idx0 or cell.row >= layer.idx1:
            continue
        area = (
            _inside_borders(table_box, cell) if inside_borders else cell.box.border_box
        )
        inter = _intersect_rects(lrect, area)
        if inter is None:
            continue
        if lbg is not None:
            commands.append(FillRect(inter, lbg))
        if has_limg:
            _emit_background_layers(
                commands,
                None,
                lstyle,
                image_loader,
                pos_rects=(lrect, _ZERO_EDGES, _ZERO_EDGES),
                clip_rects=(inter, _ZERO_EDGES, _ZERO_EDGES),
            )


def _inside_borders(table_box: BlockBox, cell: Any) -> Rect:
    """The part of a cell that no collapsed border is drawn on.

    A line between two cells is centred on their edge, so it reaches the
    padding box. The table's outer lines are centred half its border width in
    from its edge.
    """
    tdata = table_box.table_data
    box, border = cell.box.border_box, cell.box.border
    table, outer = table_box.border_box, table_box.border
    left, top, right, bottom = border.left, border.top, border.right, border.bottom
    if cell.col == 0:
        left = max(0.0, outer.left * 0.5 + left - (box.x - table.x))
    if cell.row == 0:
        top = max(0.0, outer.top * 0.5 + top - (box.y - table.y))
    if cell.col + cell.colspan >= tdata.num_cols:
        right = max(0.0, outer.right * 0.5 + right - (table.right - box.right))
    if cell.row + cell.rowspan >= tdata.num_rows:
        bottom = max(0.0, outer.bottom * 0.5 + bottom - (table.bottom - box.bottom))
    return Rect(
        box.x + left,
        box.y + top,
        max(0.0, box.width - left - right),
        max(0.0, box.height - top - bottom),
    )


def _emit_table_cell(
    commands: list[DisplayCommand],
    table_box: BlockBox,
    cell: Any,
    image_loader: _ImageSource | None,
    mask_of: Callable[[BlockBox], Callable[[], tuple] | None],
    inside_borders: bool,
) -> None:
    """A cell's background, shadows and (separate borders model) border."""
    tdata = table_box.table_data
    cbox = cell.box
    if cell.row in tdata.collapsed_rows or cell.col in tdata.collapsed_cols:
        return
    if id(cbox) in tdata.empty_hidden_cells or cbox.style["visibility"] != "visible":
        return
    is_separate = tdata.border_collapse == "separate"
    cstyle = cbox.style
    radii = _box_radii(cstyle, cbox.border_box) if is_separate else None
    if inside_borders:
        commands.append(PushClip(_inside_borders(table_box, cell)))
    _emit_box_shadows(commands, cstyle, cbox.border_box, radii, inset=False)
    bg = color_to_rgba(cstyle["background-color"])
    mask = mask_of(cbox)
    if bg is not None:
        _fill_box_color(commands, cbox, cstyle, bg, radii, mask)
    if image_loader is not None:
        _emit_background_layers(
            commands, cbox, cstyle, image_loader, radii=radii, text_mask=mask
        )
    _emit_inset_shadows(
        commands, cstyle, cbox.border_box, cbox.border, cbox.padding, radii
    )
    if is_separate:
        _emit_box_border(commands, cbox.border_box, cbox.border, cstyle, radii)
    if inside_borders:
        _pop_clip(commands)


def _emit_table_part(
    commands: list[DisplayCommand],
    table_box: BlockBox,
    part: BlockBox,
    image_loader: _ImageSource | None,
    mask_of: Callable[[BlockBox], Callable[[], tuple] | None],
) -> None:
    """What the table leaves to a cell, row or row group that is a stacking
    context (Chrome 158: its group holds its background, its rows' and cells'
    backgrounds and separate borders; collapsed borders stay the table's,
    unfaded and on top, so the backgrounds stay inside them)."""
    tdata = table_box.table_data
    if tdata is None:
        return
    inside = tdata.border_collapse != "separate"
    if part.table_role == "cell":
        for cell in tdata.cells:
            if cell.box is part:
                _emit_table_cell(
                    commands, table_box, cell, image_loader, mask_of, inside
                )
        return
    if part.table_role == "row":
        rows = [part]
    else:
        rows = [c for c in part.children if isinstance(c, BlockBox)]
    mine = {id(c) for row in rows for c in row.children}
    cells = [c for c in tdata.cells if id(c.box) in mine]
    kept = [part] if part.table_role != "row" else []
    kept += [row for row in rows if row is part or not _is_own_part(row)]
    for box in kept:
        for layer in tdata.bg_layers:
            if layer.box is box:
                _emit_table_layer(
                    commands, table_box, layer, cells, image_loader, inside
                )
    theirs = {
        id(c)
        for row in rows
        if row is part or not _is_own_part(row)
        for c in row.children
        if not (isinstance(c, BlockBox) and _is_own_part(c))
    }
    for cell in cells:
        if id(cell.box) in theirs:
            _emit_table_cell(commands, table_box, cell, image_loader, mask_of, inside)


def _emit_table_backgrounds_and_borders(
    commands: list[DisplayCommand],
    table_box: BlockBox,
    cur_skip: BlockBox | None,
    image_loader: _ImageSource | None,
    mask_of: Callable[[BlockBox], Callable[[], tuple] | None],
) -> None:
    """Paint table layers 1-6 (CSS 2.2 §17.5.1) and collapsed borders (§17.6.2)."""
    tdata = table_box.table_data
    if tdata is None:
        return
    tstyle = table_box.style
    is_separate = tdata.border_collapse == "separate"
    if tstyle["visibility"] == "visible":
        # ``border-radius`` does not apply in the collapsing border model.
        radii = _box_radii(tstyle, table_box.border_box) if is_separate else None
        _emit_box_shadows(commands, tstyle, table_box.border_box, radii, inset=False)
        if table_box is not cur_skip:
            mask = mask_of(table_box)
            bg = color_to_rgba(tstyle["background-color"])
            if bg is not None:
                _fill_box_color(commands, table_box, tstyle, bg, radii, mask)
            if image_loader is not None:
                _emit_background_layers(
                    commands,
                    table_box,
                    tstyle,
                    image_loader,
                    radii=radii,
                    text_mask=mask,
                )
        _emit_inset_shadows(
            commands,
            tstyle,
            table_box.border_box,
            table_box.border,
            table_box.padding,
            radii,
        )
        if is_separate:
            _emit_box_border(
                commands, table_box.border_box, table_box.border, tstyle, radii
            )

    pushed_clip = False
    if table_box.overflow_clip:
        clip_cmd = _overflow_clip(table_box)
        if clip_cmd is not None:
            _push_clip(commands, clip_cmd)
            pushed_clip = True

    tx = table_box.border_box.x
    ty = table_box.border_box.y

    # Rows, row groups and cells that are stacking contexts paint their own
    # backgrounds and borders, inside their own groups and transforms.
    own = _own_parts(table_box) if table_box.has_stacking else frozenset()

    # Layers 2-5: colgroup, col, rowgroup, row backgrounds clipped to visible cells.
    if tdata.bg_layers and tdata.cells:
        for layer in tdata.bg_layers:
            if id(layer.box) not in own:
                _emit_table_layer(
                    commands, table_box, layer, tdata.cells, image_loader, False
                )

    # Layer 6: cell backgrounds and separate-model cell borders.
    for cell in tdata.cells:
        if id(cell.box) not in own:
            _emit_table_cell(commands, table_box, cell, image_loader, mask_of, False)

    # Collapsed borders painted after all cell backgrounds and before cell contents.
    if (
        not is_separate
        and tdata.collapsed_borders
        and any_table_part_visible(table_box, tdata)
    ):
        for seg in tdata.collapsed_borders:
            if seg.color is None or seg.width <= 0.0:
                continue
            hw = seg.width * 0.5
            if seg.is_horizontal:
                rect = Rect(
                    tx + seg.x0 - hw,
                    ty + seg.y0 - hw,
                    (seg.x1 - seg.x0) + seg.width,
                    seg.width,
                )
            else:
                rect = Rect(
                    tx + seg.x0 - hw,
                    ty + seg.y0 - hw,
                    seg.width,
                    (seg.y1 - seg.y0) + seg.width,
                )
            style = _COLLAPSED_STYLES.get(seg.style, seg.style)
            if style == "solid":
                commands.append(FillRect(rect, seg.color))
                continue
            # A segment is the top or left side of a border of its own.
            w = seg.width
            widths = Edges(w, 0, 0, 0) if seg.is_horizontal else Edges(0, 0, 0, w)
            commands.append(DrawBorder(rect, widths, (seg.color,) * 4, (style,) * 4))

    if pushed_clip:
        _pop_clip(commands)


def _enter_child(
    stack: list[Any],
    child: StackingContext,
    in_force: ClipRect | None,
    around: Sequence[PushClip],
) -> None:
    """Push the frame of a child context. ``around`` are the clips of a parent
    that does not keep them around its children; a child with no clip of its
    own that could not escape them gets them back."""
    if around and child.paint_clip is None and not child.box.is_abs_pos:
        stack.extend((("pop_clip",),) * len(around))
        stack.append(("sc_enter", child, None, (), in_force))
        stack.append(("push_clips", around))
    else:
        stack.append(("sc_enter", child, None, (), in_force))


def paint_box_tree(
    root: BlockBox,
    canvas_size: Size,
    measurer: TextMeasurer,
    *,
    image_loader: Callable[[str, str | None], Image | None] | None = None,
    image_types: Collection[str] = BUILTIN_MIME_TYPES,
    resolution: float = 1.0,
    work: _Work | None = None,
    marks: bool = False,
    control_spans: dict[int, tuple[int, int, Any]] | None = None,
    viewport: Size | None = None,
) -> DisplayList:
    """Paint the laid-out box tree rooted at ``root`` into a :class:`DisplayList`.

    ``image_types`` are the MIME types ``image_loader`` can decode, which
    decide between the ``type()`` options of an ``image-set()``, and
    ``resolution`` in dppx between its resolutions. ``work``
    counts the boxes painted, and lines say that it is still working. With
    ``marks``, the list also holds the private marks ``renderer.hit`` reads,
    which no backend draws. ``control_spans`` is filled, by the ``id`` of each
    text field's box, with where its text is in the list and what
    :func:`paint_control_lines` needs to paint it again. ``viewport`` is the
    size of the view, where ``background-attachment: fixed`` images are placed;
    without it they are drawn as ``scroll``.
    """
    # One pass, so that a <clipPath> with text that many elements refer to is
    # laid out once.
    with text_pass(work):
        return _paint_box_tree(
            root,
            canvas_size,
            measurer,
            image_loader=image_loader,
            image_types=image_types,
            resolution=resolution,
            work=work,
            marks=marks,
            control_spans=control_spans,
            viewport=viewport,
        )


def paint_control_lines(
    box: BlockBox, measurer: TextMeasurer, decorations: Any
) -> list[DisplayCommand]:
    """The commands for the lines of a text field, as :func:`paint_box_tree`
    wrote them at the place ``control_spans`` names."""
    commands: list[DisplayCommand] = []
    for line in box.lines:
        _paint_line_resume(
            commands,
            line,
            decorations,
            measurer,
            lambda style: (_text_color(style), _text_shadows(style)),
            lambda style: _font_spec(style, measurer)[0],
        )
    return commands


def _paint_box_tree(
    root: BlockBox,
    canvas_size: Size,
    measurer: TextMeasurer,
    *,
    image_loader: Callable[[str, str | None], Image | None] | None = None,
    image_types: Collection[str] = BUILTIN_MIME_TYPES,
    resolution: float = 1.0,
    work: _Work | None = None,
    marks: bool = False,
    control_spans: dict[int, tuple[int, int, Any]] | None = None,
    viewport: Size | None = None,
) -> DisplayList:
    """:func:`paint_box_tree` inside its SVG text pass."""
    images = _ImageSource(
        image_loader or (lambda url, base: None),
        image_types,
        resolution,
        {},
        None if viewport is None else Rect(0.0, 0.0, viewport.width, viewport.height),
    )
    # Boxes painted, counted in line: a call for each would cost too much.
    painted = 0
    every = _stride(64)
    commands: list[DisplayCommand] = MarkList() if marks else []
    font_spec_cache: dict[int, tuple[FontSpec, float]] = {}
    fg_cache: dict[int, tuple[RGBA | None, tuple[TextShadow, ...]]] = {}

    def _cached_font_spec(style: Mapping[str, Any]) -> FontSpec:
        sid = id(style)
        entry = font_spec_cache.get(sid)
        if entry is None:
            entry = _font_spec(style, measurer)
            font_spec_cache[sid] = entry
        return entry[0]

    def _cached_fg(
        style: Mapping[str, Any],
    ) -> tuple[RGBA | None, tuple[TextShadow, ...]]:
        """The fill colour and the ``text-shadow``s of ``style``, once each."""
        sid = id(style)
        if sid not in fg_cache:
            fg_cache[sid] = (_text_color(style), _text_shadows(style))
        return fg_cache[sid]

    mask_work = _MAX_MASK_WORK

    def _glyphs(
        box: BlockBox | None, lines: list[LineBox]
    ) -> tuple[DrawText | DrawLine, ...]:
        """The glyphs and decoration lines of ``lines``, or of ``box`` and its
        in-flow descendants, for ``background-clip: text``."""
        nonlocal mask_work
        found: list[DisplayCommand] = []
        pending: list[tuple[BlockBox | None, list[LineBox], tuple]] = [(box, lines, ())]
        while pending and mask_work > 0:
            current, rows, decs = pending.pop()
            mask_work -= 1
            if current is not None:
                decs = _extend_decorations(decs, current.style, measurer, mask=True)
                rows = current.lines
                if not rows:
                    pending.extend(
                        (child, [], decs)
                        for child in reversed(current.children)
                        if isinstance(child, BlockBox)
                        and not (child.is_float or child.is_abs_pos)
                    )
                    continue
            for line in rows:
                mask_work -= 1 + len(line.fragments)
                start = 0
                while True:
                    paused = _paint_line_resume(
                        found,
                        line,
                        decs,
                        measurer,
                        lambda style: (_BLACK, ()),
                        _cached_font_spec,
                        start_idx=start,
                        mask=True,
                    )
                    if paused is None:
                        break
                    inner = line.fragments[paused[0]].box
                    assert isinstance(inner, BlockBox)
                    pending.append((inner, [], decs))
                    start = paused[0] + 1
                if mask_work <= 0:
                    break
        if mask_work <= 0:
            return ()
        return tuple(c for c in found if isinstance(c, DrawText | DrawLine))

    flags_cache: dict[int, tuple[bool, bool, bool]] = {}

    def _flags(style: Mapping[str, Any]) -> tuple[bool, bool, bool]:
        """Whether ``style`` clips its background to text, has a box shadow
        and has a background image."""
        sid = id(style)
        if sid not in flags_cache:
            flags_cache[sid] = (
                _clips_text(style),
                style["box-shadow"] != "none",
                _has_bg_image(style),
            )
        return flags_cache[sid]

    def _box_mask(box: BlockBox) -> Callable[[], tuple] | None:
        if not _flags(box.style)[0]:
            return None
        cached: list[tuple] = []

        def glyphs() -> tuple:
            if not cached:
                cached.append(_glyphs(box, []))
            return cached[0]

        return glyphs

    def _inline_glyphs(line: LineBox, ib: InlineBox) -> tuple:
        part = [f for f in line.fragments if ib in f.ancestors]
        narrowed = copy.copy(line)
        narrowed.fragments = part
        narrowed.ellipsis = None
        return _glyphs(None, [narrowed])

    # 1. Canvas background (CSS Backgrounds 3 §2.11.2).
    # A mask on the root masks the canvas too, as in Chrome.
    root_masked = has_mask(root.style)
    if root_masked:
        commands.append(
            PushMask(
                _mask_layers(
                    root.style,
                    images,
                    root.border_box,
                    root.border,
                    root.padding,
                    root=True,
                )
            )
        )
    canvas_bg, skip_bg_box = _resolve_canvas_background(root)
    if root.dark:
        # One opaque fill: a page canvas is white wherever nothing is drawn.
        canvas_bg = _dark_canvas(canvas_bg)
    if canvas_bg is not None:
        commands.append(FillCanvas(canvas_bg))
    if skip_bg_box is not None and images is not None:
        _emit_background_layers(
            commands,
            skip_bg_box,
            skip_bg_box.style,
            images,
            pos_box=root,
            is_canvas=True,
        )

    outlines = _Outlines(commands)
    radius_cache: dict[int, tuple[Any, ...] | None] = {}

    def _corners(style: Mapping[str, Any]) -> tuple[Any, ...] | None:
        sid = id(style)
        if sid not in radius_cache:
            radius_cache[sid] = _specified_radii(style)
        return radius_cache[sid]

    def _queue_outline(box: Box) -> None:
        style = box.style
        if style["outline-style"] != "none":
            rect = box.border_box
            outlines.add(style, rect, _used_radii(_corners(style), rect))

    def _emit_block_bg_and_border(box: BlockBox, cur_skip: BlockBox | None) -> None:
        bstyle = box.style
        if bstyle["visibility"] == "visible":
            info = box.fieldset
            if info is not None and info.gap is not None:
                _emit_fieldset_box(
                    commands, box, images, background=box is not cur_skip
                )
                return
            corners = _corners(bstyle)
            radii = None if corners is None else _used_radii(corners, box.border_box)
            clips, shadowed, has_image = _flags(bstyle)
            if shadowed:
                _emit_box_shadows(commands, bstyle, box.border_box, radii, inset=False)
            if box is not cur_skip:
                mask = _box_mask(box) if clips else None
                bg = color_to_rgba(bstyle["background-color"])
                if bg is not None:
                    _fill_box_color(commands, box, bstyle, bg, radii, mask)
                if images is not None and has_image:
                    _emit_background_layers(
                        commands, box, bstyle, images, radii=radii, text_mask=mask
                    )
            if shadowed:
                _emit_inset_shadows(
                    commands, bstyle, box.border_box, box.border, box.padding, radii
                )
            _emit_box_border(commands, box.border_box, box.border, bstyle, radii)

    def _emit_outside_marker(box: BlockBox) -> None:
        _emit_outside_marker_commands(commands, box, measurer, images)

    def _paint_lines_from(
        box: BlockBox,
        lines: list[LineBox],
        line_idx: int,
        start_idx: int,
        box_decs: tuple[_ActiveDecoration, ...],
        painted_inline: set[int] | None,
        ibf_by_id: dict[int, InlineBoxFragment] | None,
        slice_cache: list[tuple[dict[int, float], dict[int, float]] | None],
        *,
        skip_stacking: bool = False,
        target_stack: list[Any] | None = None,
        inline_owners: dict[int, InlineBox] | None = None,
        only_inline: InlineBox | None = None,
        line_indices: list[int] | None = None,
    ) -> None:
        n_lines = len(line_indices) if line_indices is not None else len(lines)
        field_start = -1
        if (
            control_spans is not None
            and box.__class__ is ControlBox
            and box.kind in ("text", "password", "textarea")
            # An invisible field has no text to paint again.
            and box.style["visibility"] == "visible"
        ):
            field_start = len(commands)
        while line_idx < n_lines:
            if work is not None:
                work.tick()
            actual_line_idx = (
                line_indices[line_idx] if line_indices is not None else line_idx
            )
            line = lines[actual_line_idx]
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
                image_loader=images,
                block_lines=lines,
                slice_cache=slice_cache,
                skip_stacking=skip_stacking,
                inline_owners=inline_owners,
                only_inline=only_inline,
                outlines=outlines,
                text_mask=_inline_glyphs,
                work=work,
            )
            if paused is not None:
                ib_idx, next_painted, next_ibf_by_id = paused
                ib_box = line.fragments[ib_idx].box
                assert isinstance(ib_box, BlockBox)
                stack_ref = work_stack if target_stack is None else target_stack
                stack_ref.append(
                    (
                        "resume_lines",
                        box,
                        line_idx,
                        ib_idx + 1,
                        box_decs,
                        next_painted,
                        next_ibf_by_id,
                        slice_cache,
                        only_inline,
                        line_indices,
                    )
                )
                stack_ref.append(("subtree", ib_box, None, ()))
                return
            line_idx += 1
            start_idx = 0
            painted_inline = None
            ibf_by_id = None
        if field_start >= 0:
            if len(commands) == field_start:
                # A clip or transform with nothing in it is taken back, and the
                # field's text must stay inside them once there is some.
                commands.extend((PushClip(box.border_box), PopClip()))
            control_spans[id(box)] = (field_start, len(commands), box_decs)

    if (
        root.has_stacking
        or root.style["position"] != "static"
        or has_transform(root.style)
    ):
        root_sc = build_stacking_tree(root)
        inline_owners = root_sc.inline_owners or {}
        inline_line_index: dict[int, dict[int, list[int]]] = {}

        def _lines_for_inline(owner_block: BlockBox, ib: InlineBox) -> list[int]:
            bid = id(owner_block)
            by_ib = inline_line_index.get(bid)
            if by_ib is None:
                by_ib = {}
                for li, ln in enumerate(owner_block.lines):
                    seen_in_line: set[int] = set()
                    for ibf in ln.inline_boxes:
                        own = inline_owners.get(id(ibf.box))
                        if own is not None:
                            oid = id(own)
                            if oid not in seen_in_line:
                                seen_in_line.add(oid)
                                by_ib.setdefault(oid, []).append(li)
                    for frag in ln.fragments:
                        if frag.ancestors:
                            own = inline_owners.get(id(frag.ancestors[-1]))
                            if own is not None:
                                oid = id(own)
                                if oid not in seen_in_line:
                                    seen_in_line.add(oid)
                                    by_ib.setdefault(oid, []).append(li)
                inline_line_index[bid] = by_ib
            return by_ib.get(id(ib), [])

        table_of = root_sc.table_of or {}
        clip_cache: dict[int, PushClip | None] = {}
        html_clip_paths = root.clip_paths
        root_font_size = float(root.style["font-size"])

        def _html_ref_box(
            box: Box, box_kw: str | None, owner_block: BlockBox | None
        ) -> Rect:
            if isinstance(box, InlineBox):
                if owner_block is None:
                    return Rect(0.0, 0.0, 0.0, 0.0)
                idxs = _lines_for_inline(owner_block, box)
                if not idxs:
                    return Rect(0.0, 0.0, 0.0, 0.0)
                x0 = y0 = math.inf
                x1 = y1 = -math.inf
                for li in idxs:
                    ln = owner_block.lines[li]
                    for ibf in ln.inline_boxes:
                        if ibf.box is box:
                            r = ibf.rect
                            x0 = min(x0, r.x)
                            y0 = min(y0, r.y)
                            x1 = max(x1, r.right)
                            y1 = max(y1, r.bottom)
                    for frag in ln.fragments:
                        if frag.ancestors and box in frag.ancestors:
                            r = frag.rect
                            x0 = min(x0, r.x)
                            y0 = min(y0, r.y)
                            x1 = max(x1, r.right)
                            y1 = max(y1, r.bottom)
                return (
                    Rect(x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0))
                    if math.isfinite(x0)
                    else Rect(0.0, 0.0, 0.0, 0.0)
                )
            if box_kw == "margin-box":
                bb = box.border_box
                m = box.margin
                return Rect(
                    bb.x - m.left,
                    bb.y - m.top,
                    bb.width + m.left + m.right,
                    bb.height + m.top + m.bottom,
                )
            if box_kw in ("padding-box", "content-box"):
                return _box_area(box, box_kw)
            return box.border_box

        def _rounded_of(owner: BlockBox) -> PushClip | None:
            key = id(owner)
            if key not in clip_cache:
                clip_cache[key] = _overflow_clip(owner)
            return clip_cache[key]

        def _box_mask_push(sc: StackingContext) -> PushMask:
            sbox = sc.box
            return PushMask(
                _mask_layers(
                    sbox.style,
                    images,
                    _html_ref_box(sbox, "border-box", sc.owner_block),
                    getattr(sbox, "border", _NO_EDGES),
                    getattr(sbox, "padding", _NO_EDGES),
                )
            )

        sc_stack: list[Any] = [("sc_enter", root_sc, skip_bg_box, (), None)]
        while sc_stack:
            frame = sc_stack.pop()
            kind = frame[0]

            if kind == "pop_clip":
                _pop_clip(commands)
                continue

            if kind == "pop_transformed":
                images.transformed.pop()
                continue

            if kind == "pop_scrolling":
                if commands[-1].__class__ is PushScrolling:
                    del commands[-1]  # nothing to move
                else:
                    commands.append(PopScrolling())
                continue

            if kind == "pop_path_clip":
                commands.append(PopPathClip())
                continue

            if kind == "pop_group":
                _pop_group(commands)
                continue

            if kind == "pop_mask":
                _pop_mask(commands)
                continue

            if kind == "pop_transform":
                _pop_transform(commands)
                continue

            if kind == "push_clips":
                for cmd in frame[1]:
                    _push_clip(commands, cmd)
                continue

            if kind == "sc_enter":
                _, sc, sub_skip, sub_decs, in_force = frame
                assert isinstance(sc, StackingContext)
                sbox = sc.box
                matrix = box_matrix(sbox) if is_transformed(sbox) else None
                if matrix is HIDDEN:
                    continue  # nothing of it, or in it, is seen
                if matrix is not None or (
                    has_transform(sbox.style) and can_transform(sbox)
                ):
                    images.transformed.append(sbox)
                    sc_stack.append(("pop_transformed",))
                own = (
                    []
                    if sc.paint_clip is None
                    else _paint_clip_commands(sc.paint_clip, in_force, _rounded_of)
                )
                # A clip goes around the whole context, unless something in
                # it is positioned beyond that clip: then around what this
                # box paints itself, each child context bringing its own.
                escapes = sc.escapes
                if matrix is not None:
                    child_force = None  # a new coordinate space inside
                elif escapes or sc.paint_clip is None:
                    child_force = in_force
                else:
                    child_force = sc.paint_clip
                if not escapes:
                    for cmd in own:
                        _push_clip(commands, cmd)
                    sc_stack.extend((("pop_clip",),) * len(own))
                # What holds the box in the view is inside the clips around it.
                anchor = sbox.scroll_anchor
                if anchor is not None and not escapes:
                    commands.append(PushScrolling(anchor))
                    sc_stack.append(("pop_scrolling",))
                if sc.is_real_sc and 0.0 < sbox.style["opacity"] < 1.0:
                    # Everything of the stacking context is one group.
                    commands.append(PushGroup(float(sbox.style["opacity"])))
                    sc_stack.append(("pop_group",))
                masked = sbox is not root and has_mask(sbox.style)
                if escapes:
                    # A child context escapes the clips, which are pushed and
                    # popped around each part: the mask goes outside them all.
                    if masked:
                        if anchor is not None:
                            commands.append(PushScrolling(anchor))
                        commands.append(_box_mask_push(sc))
                        if anchor is not None:
                            commands.append(PopScrolling())
                        sc_stack.append(("pop_mask",))
                    for cmd in own:
                        _push_clip(commands, cmd)
                    if anchor is not None:
                        commands.append(PushScrolling(anchor))
                        sc_stack.append(("pop_scrolling",))
                if matrix is not None:
                    # Inside the group, whose opacity is that of the result.
                    commands.append(PushTransform(matrix))
                    sc_stack.append(("pop_transform",))
                cp_val = sbox.style["clip-path"]
                if cp_val != "none":
                    box_kw = (
                        cp_val.box
                        if isinstance(cp_val, values.BasicShapeBox)
                        else (cp_val if isinstance(cp_val, str) else None)
                    )
                    ref_r = _html_ref_box(sbox, box_kw, sc.owner_block)
                    if isinstance(cp_val, values.URL):
                        cp_ctm = Transform.translate(ref_r.x, ref_r.y)
                        cp_box = Rect(0.0, 0.0, ref_r.width, ref_r.height)
                    else:
                        cp_ctm = Transform()
                        cp_box = ref_r
                    n_cp = emit_clip_path(
                        commands,
                        cp_val,
                        html_clip_paths,
                        cp_ctm,
                        sbox.style,
                        lambda b=cp_box: b,
                        lambda b=cp_box: b,
                        cp_box,
                        cp_box.width,
                        cp_box.height,
                        normalized_diagonal(cp_box.width, cp_box.height),
                        root_font_size,
                        measurer=measurer,
                    )
                    for _ in range(n_cp):
                        sc_stack.append(("pop_path_clip",))
                if masked and not escapes:
                    commands.append(_box_mask_push(sc))
                    sc_stack.append(("pop_mask",))
                if work is not None:
                    painted += 1
                    if not painted % every:
                        work.step(painted)
                if isinstance(sbox, ReplacedBox):
                    _emit_replaced_box(
                        commands, sbox, measurer, images, outlines, work=work
                    )
                    continue
                if sc.is_real_sc:
                    for c in reversed(sc.pos_children):
                        _enter_child(sc_stack, c, child_force, own if escapes else ())
                    for c in reversed(sc.zero_children):
                        _enter_child(sc_stack, c, child_force, own if escapes else ())
                if escapes:
                    sc_stack.extend((("pop_clip",),) * len(own))
                # Outlines come after this box's content, below positioned boxes.
                outlines.buckets.append([])
                sc_stack.append(("outlines",))
                if isinstance(sbox, BlockBox):
                    sc_stack.append(("inline_enter", sbox, sub_decs))
                    if sbox.has_paint_float:
                        sc_stack.append(("float_enter", sbox))
                    sc_stack.append(("block_children_enter", sbox, sub_skip))
                elif isinstance(sbox, InlineBox):
                    if sc.owner_block is not None:
                        idxs = _lines_for_inline(sc.owner_block, sbox)
                        if idxs:
                            sc_stack.append(
                                ("inline_box_enter", sc.owner_block, sbox, idxs)
                            )
                    if sbox.has_paint_float:
                        sc_stack.append(("float_enter", sbox))
                if sc.is_real_sc and sc.neg_children:
                    if escapes:
                        sc_stack.append(("push_clips", own))
                    for c in reversed(sc.neg_children):
                        _enter_child(sc_stack, c, child_force, own if escapes else ())
                    if escapes:
                        sc_stack.extend((("pop_clip",),) * len(own))
                if isinstance(sbox, BlockBox):
                    mark(commands, sbox, sbox.border_box)
                    table = table_of.get(id(sbox))
                    if table is not None and _is_own_part(sbox):
                        _emit_table_part(commands, table, sbox, images, _box_mask)
                    else:
                        _emit_block_bg_and_border(sbox, sub_skip)
                    _queue_outline(sbox)
                continue

            if kind == "outlines":
                outlines.flush()
                continue

            if kind == "subtree":
                _, sub_root, sub_skip, sub_decs = frame
                if isinstance(sub_root, ReplacedBox):
                    _emit_replaced_box(
                        commands, sub_root, measurer, images, outlines, work=work
                    )
                    continue
                sc_stack.append(("inline_enter", sub_root, sub_decs))
                if sub_root.has_paint_float:
                    sc_stack.append(("float_enter", sub_root))
                sc_stack.append(("block_enter", sub_root, sub_skip))
                continue

            if kind == "block_children_enter":
                _, box, cur_skip = frame
                assert isinstance(box, BlockBox)
                if box.overflow_clip:
                    clip_cmd = _overflow_clip(box)
                    if clip_cmd is not None:
                        _push_clip(commands, clip_cmd)
                        sc_stack.append(("pop_clip",))
                if not (box.is_flex or box.is_grid):
                    for child in reversed(box.children):
                        if (
                            not child.out_of_flow
                            and not is_stacking_participant(child)
                            and (
                                (
                                    isinstance(child, BlockBox)
                                    and not child.is_inline_block
                                )
                                or (isinstance(child, ReplacedBox) and child.is_block)
                            )
                        ):
                            sc_stack.append(("block_enter", child, cur_skip))
                continue

            if kind == "block_enter":
                _, box, cur_skip = frame
                if isinstance(box, ReplacedBox):
                    _emit_replaced_box(
                        commands, box, measurer, images, outlines, work=work
                    )
                    continue
                assert isinstance(box, BlockBox)
                mark(commands, box, box.border_box)
                if box.table_role == "table" and box.table_data is not None:
                    _emit_table_backgrounds_and_borders(
                        commands, box, cur_skip, images, _box_mask
                    )
                elif box.table_role not in _TABLE_INTERNAL_BG_ROLES:
                    _emit_block_bg_and_border(box, cur_skip)
                _queue_outline(box)
                if (
                    box.table_role
                    in ("row", "row-group", "header-group", "footer-group")
                    and box.style["visibility"] == "collapse"
                ):
                    continue
                if box.table_role == "cell" and (
                    box.border_box.width <= 0.0 or box.border_box.height <= 0.0
                ):
                    continue
                if box.overflow_clip:
                    clip_cmd = _overflow_clip(box)
                    if clip_cmd is not None:
                        _push_clip(commands, clip_cmd)
                        sc_stack.append(("pop_clip",))
                if not (box.is_flex or box.is_grid):
                    for child in reversed(box.children):
                        if (
                            not child.out_of_flow
                            and not is_stacking_participant(child)
                            and (
                                (
                                    isinstance(child, BlockBox)
                                    and not child.is_inline_block
                                )
                                or (isinstance(child, ReplacedBox) and child.is_block)
                            )
                        ):
                            sc_stack.append(("block_enter", child, cur_skip))
                continue

            if kind == "float_enter":
                _, box = frame
                if isinstance(box, BlockBox) and box.overflow_clip:
                    clip_cmd = _overflow_clip(box)
                    if clip_cmd is not None:
                        _push_clip(commands, clip_cmd)
                        sc_stack.append(("pop_clip",))
                if not (isinstance(box, BlockBox) and (box.is_flex or box.is_grid)):
                    for child in reversed(box.children):
                        if child.is_float:
                            if not is_stacking_participant(child):
                                sc_stack.append(("subtree", child, None, ()))
                        elif (
                            not child.is_abs_pos
                            and not is_stacking_participant(child)
                            and (
                                isinstance(child, InlineBox)
                                or (
                                    isinstance(child, BlockBox)
                                    and not child.is_inline_block
                                )
                            )
                            and child.has_paint_float
                        ):
                            sc_stack.append(("float_enter", child))
                continue

            if kind == "inline_box_enter":
                _, oblock, sbox, idxs = frame
                assert isinstance(oblock, BlockBox)
                bstyle = oblock.style
                box_decs = (
                    _extend_decorations((), bstyle, measurer)
                    if bstyle["text-decoration-line"]
                    else ()
                )
                if oblock.overflow_clip:
                    clip_cmd = _overflow_clip(oblock)
                    if clip_cmd is not None:
                        _push_clip(commands, clip_cmd)
                        sc_stack.append(("pop_clip",))
                _paint_lines_from(
                    oblock,
                    oblock.lines,
                    0,
                    0,
                    box_decs,
                    None,
                    None,
                    [None],
                    skip_stacking=True,
                    target_stack=sc_stack,
                    inline_owners=inline_owners,
                    only_inline=sbox,
                    line_indices=idxs,
                )
                continue

            if kind == "inline_enter":
                _, box, parent_decs = frame
                assert isinstance(box, BlockBox)
                bstyle = box.style
                box_decs = (
                    _extend_decorations(parent_decs, bstyle, measurer)
                    if bstyle["text-decoration-line"]
                    else parent_decs
                )
                if (
                    box.table_role
                    in ("row", "row-group", "header-group", "footer-group")
                    and box.style["visibility"] == "collapse"
                ):
                    continue
                if box.table_role == "cell" and (
                    box.border_box.width <= 0.0 or box.border_box.height <= 0.0
                ):
                    continue
                if box.overflow_clip:
                    clip_cmd = _overflow_clip(box)
                    if clip_cmd is not None:
                        _push_clip(commands, clip_cmd)
                        sc_stack.append(("pop_clip",))
                _emit_outside_marker(box)
                if box.is_flex or box.is_grid:
                    items = box.grid_items if box.is_grid else box.flex_items
                    for item in reversed(items):
                        if not is_stacking_participant(item):
                            sc_stack.append(("subtree", item, None, ()))
                else:
                    for child in reversed(box.children):
                        if (
                            not child.out_of_flow
                            and not is_stacking_participant(child)
                            and isinstance(child, BlockBox)
                            and not child.is_inline_block
                        ):
                            sc_stack.append(("inline_enter", child, box_decs))
                if box.lines:
                    _paint_lines_from(
                        box,
                        box.lines,
                        0,
                        0,
                        box_decs,
                        None,
                        None,
                        [None],
                        skip_stacking=True,
                        target_stack=sc_stack,
                        inline_owners=inline_owners,
                    )
                continue

            if kind == "resume_lines":
                (
                    _,
                    box,
                    line_idx,
                    start_idx,
                    box_decs,
                    painted_inline,
                    ibf_by_id,
                    slice_cache,
                    only_inline,
                    line_indices,
                ) = frame
                _paint_lines_from(
                    box,
                    box.lines,
                    line_idx,
                    start_idx,
                    box_decs,
                    painted_inline,
                    ibf_by_id,
                    slice_cache,
                    skip_stacking=True,
                    target_stack=sc_stack,
                    inline_owners=inline_owners,
                    only_inline=only_inline,
                    line_indices=line_indices,
                )
        outlines.flush()
        if root_masked:
            _pop_mask(commands)
        return DisplayList(commands)

    # 2-3. Iterative work stack supporting atomic inline-blocks in Appendix E order.
    work_stack: list[Any] = [("subtree", root, skip_bg_box, ())]
    while work_stack:
        frame = work_stack.pop()
        kind = frame[0]
        if work is not None and kind == "block_enter":
            painted += 1
            if not painted % every:
                work.step(painted)

        if kind == "pop_clip":
            _pop_clip(commands)
            continue

        if kind == "subtree":
            _, sub_root, sub_skip, sub_decs = frame
            if isinstance(sub_root, ReplacedBox):
                _emit_replaced_box(
                    commands, sub_root, measurer, images, outlines, work=work
                )
                continue
            work_stack.append(("inline_enter", sub_root, sub_decs))
            if sub_root.has_paint_float:
                work_stack.append(("float_enter", sub_root))
            work_stack.append(("block_enter", sub_root, sub_skip))
            continue

        if kind == "float_enter":
            _, box = frame
            if isinstance(box, BlockBox) and box.overflow_clip:
                clip_cmd = _overflow_clip(box)
                if clip_cmd is not None:
                    _push_clip(commands, clip_cmd)
                    work_stack.append(("pop_clip",))
            if not (isinstance(box, BlockBox) and (box.is_flex or box.is_grid)):
                for child in reversed(box.children):
                    if child.is_float:
                        work_stack.append(("subtree", child, None, ()))
                    elif (
                        isinstance(child, InlineBox)
                        or (isinstance(child, BlockBox) and not child.is_inline_block)
                    ) and child.has_paint_float:
                        work_stack.append(("float_enter", child))
            continue

        if kind == "block_enter":
            _, box, cur_skip = frame
            if isinstance(box, ReplacedBox):
                _emit_replaced_box(commands, box, measurer, images, outlines, work=work)
                continue
            assert isinstance(box, BlockBox)
            mark(commands, box, box.border_box)
            if box.table_role == "table" and box.table_data is not None:
                _emit_table_backgrounds_and_borders(
                    commands, box, cur_skip, images, _box_mask
                )
            elif box.table_role not in _TABLE_INTERNAL_BG_ROLES:
                _emit_block_bg_and_border(box, cur_skip)
            _queue_outline(box)
            if (
                box.table_role in ("row", "row-group", "header-group", "footer-group")
                and box.style["visibility"] == "collapse"
            ):
                continue
            if box.table_role == "cell" and (
                box.border_box.width <= 0.0 or box.border_box.height <= 0.0
            ):
                continue

            if box.overflow_clip:
                clip_cmd = _overflow_clip(box)
                if clip_cmd is not None:
                    _push_clip(commands, clip_cmd)
                    work_stack.append(("pop_clip",))
            if not (box.is_flex or box.is_grid):
                for child in reversed(box.children):
                    if not child.is_float and (
                        (isinstance(child, BlockBox) and not child.is_inline_block)
                        or (isinstance(child, ReplacedBox) and child.is_block)
                    ):
                        work_stack.append(("block_enter", child, cur_skip))
            continue

        if kind == "inline_enter":
            _, box, parent_decs = frame
            assert isinstance(box, BlockBox)
            bstyle = box.style
            box_decs = (
                _extend_decorations(parent_decs, bstyle, measurer)
                if bstyle["text-decoration-line"]
                else parent_decs
            )

            if (
                box.table_role in ("row", "row-group", "header-group", "footer-group")
                and box.style["visibility"] == "collapse"
            ):
                continue
            if box.table_role == "cell" and (
                box.border_box.width <= 0.0 or box.border_box.height <= 0.0
            ):
                continue

            if box.overflow_clip:
                clip_cmd = _overflow_clip(box)
                if clip_cmd is not None:
                    _push_clip(commands, clip_cmd)
                    work_stack.append(("pop_clip",))

            # Outside ::marker.
            _emit_outside_marker_commands(commands, box, measurer, images)

            if box.is_flex or box.is_grid:
                items = box.grid_items if box.is_grid else box.flex_items
                for item in reversed(items):
                    work_stack.append(("subtree", item, None, ()))
            else:
                for child in reversed(box.children):
                    if (
                        not child.is_float
                        and isinstance(child, BlockBox)
                        and not child.is_inline_block
                    ):
                        work_stack.append(("inline_enter", child, box_decs))
            if box.lines:
                _paint_lines_from(box, box.lines, 0, 0, box_decs, None, None, [None])
            continue

        if kind == "resume_lines":
            (
                _,
                box,
                line_idx,
                start_idx,
                box_decs,
                painted_inline,
                ibf_by_id,
                slice_cache,
                _only_inline,
                _line_indices,
            ) = frame
            _paint_lines_from(
                box,
                box.lines,
                line_idx,
                start_idx,
                box_decs,
                painted_inline,
                ibf_by_id,
                slice_cache,
            )

    outlines.flush()
    if root_masked:
        _pop_mask(commands)
    return DisplayList(commands)
