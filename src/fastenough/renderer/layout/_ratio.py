"""``aspect-ratio`` (CSS Box Sizing 4 §5): the preferred ratio of a box and the
conversions between its two sizes.

The ratio applies to the box ``box-sizing`` names, so a conversion adds the
padding and borders of the content-box sizes before it and takes them off
after it. Results are capped at ``MAX_SIZE`` (the end of Chrome's layout
units), so a ratio of ``1e300/1`` cannot make a size infinite.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

__all__ = ["MAX_SIZE", "h_to_w", "ratio_border_box", "style_ratio", "w_to_h"]

MAX_SIZE = 33554432.0  # 2**25


def style_ratio(style: Mapping[str, Any]) -> float | None:
    """The width over height of the computed ``aspect-ratio``, or ``None``
    for ``auto`` and for a degenerate ratio (a zero or an infinity in it),
    which transfers no size.

    A ``auto && <ratio>`` value gives its ratio too: a replaced element
    prefers its natural one (see ``style_ratio_auto``).
    """
    value = style["aspect-ratio"]
    if value == "auto":
        return None
    _, a, b = value
    if not (a > 0.0 and b > 0.0) or math.isinf(a) or math.isinf(b):
        return None
    ratio = a / b
    return ratio if math.isfinite(ratio) and ratio > 0.0 else None


def style_ratio_is_auto(style: Mapping[str, Any]) -> bool:
    """Whether the computed ``aspect-ratio`` starts with ``auto``."""
    value = style["aspect-ratio"]
    return value != "auto" and bool(value[0])


def ratio_border_box(style: Mapping[str, Any]) -> bool:
    """Whether the ratio applies to the border box: ``box-sizing:
    border-box`` without ``auto``. An ``auto && <ratio>`` value sizes the
    content box of a non-replaced box whatever ``box-sizing`` says (CSS Box
    Sizing 4 §5.1), as Chrome does."""
    return style["box-sizing"] == "border-box" and not style_ratio_is_auto(style)


def w_to_h(
    ratio: float, content_w: float, chrome_h: float, chrome_v: float, border_box: bool
) -> float:
    """The content height a content width has through ``ratio``."""
    if border_box:
        height = (content_w + chrome_h) / ratio - chrome_v
    else:
        height = content_w / ratio
    return min(max(0.0, height), MAX_SIZE)


def h_to_w(
    ratio: float, content_h: float, chrome_h: float, chrome_v: float, border_box: bool
) -> float:
    """The content width a content height has through ``ratio``."""
    if border_box:
        width = (content_h + chrome_v) * ratio - chrome_h
    else:
        width = content_h * ratio
    return min(max(0.0, width), MAX_SIZE)
