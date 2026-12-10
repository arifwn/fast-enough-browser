"""Replaced elements, starting with ``<img>`` (step 1c).

Implements CSS 2.2 §10.3.2 / §10.6.2 intrinsic sizing, the §10.4 min/max constraint
table, and CSS Images 3 ``object-fit`` / ``object-position`` placement.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastenough.css import values

from ..boxes import ReplacedBox
from ..fonts.metrics import TextMeasurer
from ..geometry import Rect
from ..images import Image

__all__ = [
    "compute_image_draw_rect",
    "compute_replaced_size",
]

_SIZING_KEYWORDS = frozenset({"min-content", "max-content", "fit-content"})


def _has_percentage(val: Any) -> bool:
    if isinstance(val, values.Percentage):
        return True
    if isinstance(val, values.Calc):
        stack: list[Any] = [val.expression]
        while stack:
            node = stack.pop()
            if isinstance(node, values.Percentage):
                return True
            if isinstance(node, tuple):
                for item in node:
                    if isinstance(item, (values.Percentage, tuple)):
                        stack.append(item)
    return False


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


def compute_replaced_size(
    box: ReplacedBox,
    containing_width: float,
    containing_height: float | None,
    measurer: TextMeasurer,
) -> tuple[float, float]:
    """Compute ``(content_width, content_height)`` for a :class:`ReplacedBox`."""
    style = box.style
    iw = float(max(1, box.image.width))
    ih = float(max(1, box.image.height))
    ratio = iw / ih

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

    if spec_w is None and spec_h is None:
        w, h = iw, ih
    elif spec_w is not None and spec_h is None:
        w = spec_w
        h = w / ratio
    elif spec_w is None and spec_h is not None:
        h = spec_h
        w = h * ratio
    else:
        assert spec_w is not None
        assert spec_h is not None
        w, h = spec_w, spec_h

    raw_min_w = style["min-width"]
    if raw_min_w == "auto":
        min_w = 0.0
    elif raw_min_w in _SIZING_KEYWORDS:
        min_w = iw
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
        max_w = iw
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

    if spec_w is None or spec_h is None:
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
    content_rect: Rect, image: Image, style: Mapping[str, Any]
) -> tuple[Rect, bool]:
    """Compute ``(dest_rect, needs_clip)`` for ``object-fit`` and ``object-position``."""
    cw = content_rect.width
    ch = content_rect.height
    if cw <= 0.0 or ch <= 0.0:
        return Rect(content_rect.x, content_rect.y, 0.0, 0.0), False

    fit = style["object-fit"]
    if fit == "fill":
        return content_rect, False

    iw = float(max(1, image.width))
    ih = float(max(1, image.height))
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
