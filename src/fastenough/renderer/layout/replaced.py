"""Replaced elements (``<img>`` and ``content: <image>``) and image markers.

Implements CSS 2.2 §10.3.2 / §10.6.2 intrinsic sizing, the §10.4 min/max
constraint table, CSS Images 3 default sizing and ``object-fit`` /
``object-position`` placement.

Where the specifications leave room, these rules were measured on headless
Google Chrome 158.0.8127.107:

- ``content`` on an element replaces the element only when the computed value
  is a single ``<image>`` (ignoring ``/ <alt-text>``); strings, multiple items
  and mixed lists are ignored and the element's normal children lay out.
  A gradient on an element uses a ``(0, 0)`` default object size (so both
  dimensions must be definite, or transferred through ``aspect-ratio``, to be
  visible), and a failed ``url()`` without ``alt`` yields a ``(0, 0)`` box
  whose normal children remain suppressed.
- ``content`` on ``::before`` and ``::after`` puts each image into an
  anonymous inline replaced child inside the pseudo-element, so ``width`` and
  ``height`` on the pseudo-element do not resize a bitmap or SVG child. A
  gradient child takes the pseudo-element's (or parent's when inline) content
  width and definite content height as its default object size (``0`` when
  height is ``auto``). An SVG without dimensions defaults to ``300 x 150``.
- ``list-style-image`` uses a square default object size of
  ``floor(ascent / 2)`` (for gradients and SVGs without dimensions), resolves
  ratio-only SVGs with a ``contain`` constraint against that square, aligns the
  bottom of the image to the first line's baseline (expanding the first line's
  ascent if taller), and places a constant ``7px`` gap after the image for
  both ``outside`` and ``inside``. Failed loads and empty ``image-set()``s
  fall back to ``list-style-type``.
- ``::marker { content: <image> }`` aligns the bottom of the image to the first
  line's baseline with ``0px`` gap, does not fall back to ``list-style-type``
  on failure, uses ``300 x 150`` for an unsized SVG, and uses the marker
  container's content size (``0 x 0`` for ``outside``) for a gradient.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastenough.css import values

from ..boxes import MarkerBox, ReplacedBox, effective_replaced_natural
from ..fonts.metrics import TextMeasurer
from ..geometry import NaturalSize, Rect
from ..images import Image
from ._lengths import has_percentage as _has_percentage

__all__ = [
    "compute_image_draw_rect",
    "compute_replaced_size",
    "layout_marker_box",
]

_SIZING_KEYWORDS = frozenset({"min-content", "max-content", "fit-content"})


def _resolve_length(val: Any, basis: float) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, values.Percentage):
        return val.value / 100.0 * basis
    if isinstance(val, values.Calc):
        return float(val.resolve(basis))
    return 0.0


def _resolve_dim(
    css_val: Any,
    basis: float | None,
    chrome: float,
    is_border_box: bool,
) -> float | None:
    raw = css_val
    if raw is None or raw == "auto" or raw in _SIZING_KEYWORDS:
        return None
    if _has_percentage(raw) and basis is None:
        return None
    v = _resolve_length(raw, basis if basis is not None else 0.0)
    if is_border_box:
        v -= chrome
    return max(0.0, v)


def _natural_content_size(
    natural: NaturalSize,
    width: float | None,
    height: float | None,
    available: float,
    default_size: tuple[float, float] = (300.0, 150.0),
    contain_default: bool = False,
) -> tuple[float, float]:
    """The content size before ``min-*`` and ``max-*`` (CSS 2.2 §10.3.2, §10.6.2).

    ``width`` and ``height`` are the specified ones and ``available`` is what an
    image with only a ratio stretches to (unless ``contain_default`` is set,
    in which case it is contained inside ``default_size`` per CSS Images 3).
    """
    dw, dh = default_size
    ratio = natural.ratio
    if width is not None:
        if height is None:
            if ratio is not None:
                height = width / ratio
            else:
                height = dh if natural.height is None else natural.height
        return width, height
    if height is not None:
        if ratio is not None:
            return height * ratio, height
        return (dw if natural.width is None else natural.width), height
    nw, nh = natural.width, natural.height
    if nw is not None:
        if nh is None:
            nh = dh if ratio is None else nw / ratio
        return nw, nh
    if nh is not None:
        return (dw if ratio is None else nh * ratio), nh
    if ratio is not None:
        if contain_default:
            if dw <= 0.0 or dh <= 0.0:
                return 0.0, 0.0
            if dw / dh <= ratio:
                return dw, dw / ratio
            return dh * ratio, dh
        return available, available / ratio
    return dw, dh


def compute_replaced_size(
    box: ReplacedBox,
    containing_width: float,
    containing_height: float | None,
    measurer: TextMeasurer,
    available_width: float | None = None,
    default_size: tuple[float, float] | None = None,
    contain_default: bool = False,
) -> tuple[float, float]:
    """Compute ``(content_width, content_height)`` for a :class:`ReplacedBox`.

    ``available_width`` is the room for the margin box of an image that has a
    ratio and no size, ``containing_width`` by default. A min-content or
    max-content contribution passes 0.
    """
    style = box.style
    natural = effective_replaced_natural(box)
    ratio = natural.ratio
    if default_size is None:
        default_size = (0.0, 0.0) if box.gradient is not None else (300.0, 150.0)

    pad_l = max(
        0.0,
        measurer.snap_inline(_resolve_length(style["padding-left"], containing_width)),
    )
    pad_r = max(
        0.0,
        measurer.snap_inline(_resolve_length(style["padding-right"], containing_width)),
    )
    pad_t = max(
        0.0,
        measurer.snap_block(_resolve_length(style["padding-top"], containing_width)),
    )
    pad_b = max(
        0.0,
        measurer.snap_block(_resolve_length(style["padding-bottom"], containing_width)),
    )
    bor_l = max(0.0, measurer.snap_inline(float(style["border-left-width"])))
    bor_r = max(0.0, measurer.snap_inline(float(style["border-right-width"])))
    bor_t = max(0.0, measurer.snap_block(float(style["border-top-width"])))
    bor_b = max(0.0, measurer.snap_block(float(style["border-bottom-width"])))

    chrome_h = pad_l + pad_r + bor_l + bor_r
    chrome_v = pad_t + pad_b + bor_t + bor_b
    is_border_box = style["box-sizing"] == "border-box"

    spec_w = _resolve_dim(style["width"], containing_width, chrome_h, is_border_box)
    spec_h = _resolve_dim(style["height"], containing_height, chrome_v, is_border_box)

    available = 0.0
    if natural.width is None and natural.height is None:
        available = containing_width if available_width is None else available_width
        for side in ("margin-left", "margin-right"):
            if style[side] != "auto":
                available -= _resolve_length(style[side], containing_width)
        available = max(0.0, available - chrome_h)
    w, h = _natural_content_size(
        natural, spec_w, spec_h, available, default_size, contain_default
    )
    # The size the content has by itself, for the intrinsic keywords.
    own_w = _natural_content_size(
        natural, None, None, available, default_size, contain_default
    )[0]

    raw_min_w = style["min-width"]
    if raw_min_w == "auto":
        min_w = 0.0
    elif raw_min_w in _SIZING_KEYWORDS:
        min_w = own_w
    else:
        min_w = max(
            0.0,
            _resolve_length(raw_min_w, containing_width)
            - (chrome_h if is_border_box else 0.0),
        )
    raw_max_w = style["max-width"]
    if raw_max_w == "none":
        max_w: float | None = None
    elif raw_max_w in _SIZING_KEYWORDS:
        max_w = own_w
    else:
        max_w = max(
            0.0,
            _resolve_length(raw_max_w, containing_width)
            - (chrome_h if is_border_box else 0.0),
        )

    raw_min_h = style["min-height"]
    if (
        raw_min_h == "auto"
        or raw_min_h in _SIZING_KEYWORDS
        or (_has_percentage(raw_min_h) and containing_height is None)
    ):
        min_h = 0.0
    else:
        min_h = max(
            0.0,
            _resolve_length(
                raw_min_h, containing_height if containing_height is not None else 0.0
            )
            - (chrome_v if is_border_box else 0.0),
        )

    raw_max_h = style["max-height"]
    if (
        raw_max_h == "none"
        or raw_max_h in _SIZING_KEYWORDS
        or (_has_percentage(raw_max_h) and containing_height is None)
    ):
        max_h: float | None = None
    else:
        max_h = max(
            0.0,
            _resolve_length(
                raw_max_h, containing_height if containing_height is not None else 0.0
            )
            - (chrome_v if is_border_box else 0.0),
        )

    # A minimum above the maximum wins (CSS 2.2 §10.4).
    if max_w is not None:
        max_w = max(max_w, min_w)
    if max_h is not None:
        max_h = max(max_h, min_h)

    # A dimension that follows from the other through the ratio follows from
    # the other after its own ``min-*`` and ``max-*``.
    if ratio is not None and spec_w is not None and spec_h is None:
        w = max(min_w, w if max_w is None else min(w, max_w))
        h = w / ratio
    elif ratio is not None and spec_h is not None and spec_w is None:
        h = max(min_h, h if max_h is None else min(h, max_h))
        w = h * ratio
    elif ratio is not None and spec_w is None and spec_h is None:
        # CSS 2.2 §10.4 min/max constraint table preserving aspect ratio.
        over_w = max_w is not None and w > max_w
        over_h = max_h is not None and h > max_h
        under_w = w < min_w
        under_h = h < min_h

        if over_w and over_h:
            assert max_w is not None
            assert max_h is not None
            if (max_w / w if w > 0 else 0.0) <= (max_h / h if h > 0 else 0.0):
                w = max_w
                h = max(min_h, w / ratio)
            else:
                h = max_h
                w = max(min_w, h * ratio)
        elif under_w and under_h:
            if (min_w / w if w > 0 else float("inf")) <= (
                min_h / h if h > 0 else float("inf")
            ):
                h = min_h
                w = min(max_w, h * ratio) if max_w is not None else h * ratio
            else:
                w = min_w
                h = min(max_h, w / ratio) if max_h is not None else w / ratio
        elif over_w:
            assert max_w is not None
            w = max_w
            h = max(min_h, w / ratio)
        elif under_w:
            w = min_w
            h = min(max_h, w / ratio) if max_h is not None else w / ratio
        elif over_h:
            assert max_h is not None
            h = max_h
            w = max(min_w, h * ratio)
        elif under_h:
            h = min_h
            w = min(max_w, h * ratio) if max_w is not None else h * ratio

    if max_w is not None:
        w = min(w, max_w)
    w = max(w, min_w)
    if max_h is not None:
        h = min(h, max_h)
    h = max(h, min_h)

    return max(0.0, measurer.snap_inline(w)), max(0.0, measurer.snap_block(h))


def _resolve_pos_coord(val: Any, space: float) -> float:
    if isinstance(val, values.Percentage):
        return space * (val.value / 100.0)
    if isinstance(val, values.Calc):
        return float(val.resolve(space))
    if isinstance(val, (int, float)):
        return float(val)
    return space * 0.5


def compute_image_draw_rect(
    content_rect: Rect, image: Image | NaturalSize, style: Mapping[str, Any]
) -> tuple[Rect, bool]:
    """Compute ``(dest_rect, needs_clip)`` for ``object-fit`` and ``object-position``.

    ``image`` gives the natural size: a box's ``natural``, or an image.
    """
    cw = content_rect.width
    ch = content_rect.height
    if cw <= 0.0 or ch <= 0.0:
        return Rect(content_rect.x, content_rect.y, 0.0, 0.0), False

    fit = style["object-fit"]
    if fit == "fill":
        return content_rect, False

    raw_w = getattr(image, "width", None)
    raw_h = getattr(image, "height", None)
    ratio = getattr(image, "ratio", None)
    if raw_w is not None and raw_h is not None:
        iw, ih = float(raw_w), float(raw_h)
    elif raw_w is not None and ratio is not None:
        iw = float(raw_w)
        ih = iw / ratio if ratio > 0.0 else 0.0
    elif raw_h is not None and ratio is not None:
        ih = float(raw_h)
        iw = ih * ratio
    elif ratio is not None:
        if cw / ch <= ratio:
            iw, ih = cw, cw / ratio
        else:
            iw, ih = ch * ratio, ch
    else:
        return content_rect, False
    if iw <= 0.0 or ih <= 0.0:
        return content_rect, False
    if fit == "contain":
        s = min(cw / iw, ch / ih)
        dw, dh = iw * s, ih * s
    elif fit == "cover":
        s = max(cw / iw, ch / ih)
        dw, dh = iw * s, ih * s
    elif fit == "none":
        dw, dh = iw, ih
    elif fit == "scale-down":
        s = min(1.0, cw / iw, ch / ih)
        dw, dh = iw * s, ih * s
    else:
        return content_rect, False

    pos = style["object-position"]
    if isinstance(pos, values.Position):
        ox = _resolve_pos_coord(pos.x, cw - dw)
        oy = _resolve_pos_coord(pos.y, ch - dh)
    else:
        ox = (cw - dw) * 0.5
        oy = (ch - dh) * 0.5

    dest = Rect(content_rect.x + ox, content_rect.y + oy, dw, dh)
    needs_clip = (
        dest.x < content_rect.x - 1e-6
        or dest.y < content_rect.y - 1e-6
        or dest.right > content_rect.right + 1e-6
        or dest.bottom > content_rect.bottom + 1e-6
    )
    return dest, needs_clip


def layout_marker_box(
    marker: MarkerBox,
    content_width: float,
    containing_height: float | None,
    measurer: TextMeasurer,
) -> tuple[float, float, float]:
    """Size each item of a :class:`MarkerBox` holding images.

    Sets ``border_box`` on each :class:`ReplacedBox` item (at ``(0, 0)``) and
    returns ``(items_width, above_baseline, below_baseline)``.
    """
    mstyle = marker.style
    fm = measurer.font_metrics(mstyle)
    lh = measurer.line_height(mstyle)
    half_leading = (lh - (fm.ascent + fm.descent)) / 2.0
    total_w = 0.0
    max_above = 0.0
    max_below = 0.0

    if marker.is_list_style_image:
        side = max(1.0, float(int(fm.ascent) // 2))
        default_size: tuple[float, float] = (side, side)
        contain_default = True
        avail_w = 0.0
    elif marker.is_outside:
        default_size = (0.0, 0.0)
        contain_default = False
        avail_w = 0.0
    else:
        default_size = (content_width, containing_height or 0.0)
        contain_default = False
        avail_w = content_width

    for item in marker.items:
        if isinstance(item, str):
            if item:
                total_w += measurer.measure_width(item, mstyle)
                max_above = max(max_above, fm.ascent + half_leading)
                max_below = max(max_below, fm.descent + half_leading)
        elif isinstance(item, ReplacedBox):
            use_default = (
                marker.is_list_style_image
                and (item.gradient is not None or item.image is None)
            ) or item.gradient is not None
            rep_w, rep_h = compute_replaced_size(
                item,
                content_width,
                containing_height,
                measurer,
                available_width=avail_w,
                default_size=default_size if use_default else None,
                contain_default=contain_default and marker.is_list_style_image,
            )
            item.border_box = Rect(0.0, 0.0, rep_w, rep_h)
            total_w += rep_w
            max_above = max(max_above, rep_h)

    return total_w, max_above, max_below
