"""What a line with an ellipsis paints (``text-overflow``, line clamping).

An ellipsis changes painting only: layout leaves every fragment where it is
and records a :class:`~.boxes.LineEllipsis` on the line. Both backends paint
the fragments that :func:`painted_fragments` returns.
"""

from __future__ import annotations

from .boxes import (
    BlockBox,
    InlineFragment,
    LineBox,
    LineEllipsis,
    ReplacedBox,
    TextBox,
)
from .fonts.metrics import TextMeasurer
from .geometry import Rect
from .layout.text import measure_text, split_clusters

__all__ = ["painted_fragments"]

_EPSILON = 0.01


def painted_fragments(
    line: LineBox, measurer: TextMeasurer, *, ascii: bool = False
) -> list[InlineFragment]:
    """The fragments of ``line`` as they are painted.

    Without an ellipsis, or when everything fits, this is ``line.fragments``
    itself. Otherwise characters are dropped from the line's end until the
    rest and the ellipsis fit; the first character or atomic inline always
    stays. ``ascii`` writes the default ellipsis as three dots.
    """
    record = line.ellipsis
    if record is None:
        return line.fragments
    # Painting asks again after every inline-block of a line.
    key = (line.rect.x, line.rect.y, ascii, id(measurer))
    if record.cache is None or record.cache[0] != key:
        record.cache = key, _cut(line, record, measurer, ascii)
    return record.cache[1]


def _extent(frag: InlineFragment) -> tuple[float, float]:
    """The left and right edge ``frag`` takes on its line."""
    box = frag.box
    rect = frag.rect
    if not frag.text and isinstance(box, (BlockBox, ReplacedBox)):
        return rect.x - box.margin.left, rect.right + box.margin.right
    return rect.x, rect.right


def _cut(
    line: LineBox, record: LineEllipsis, measurer: TextMeasurer, ascii: bool
) -> list[InlineFragment]:
    frags = line.fragments
    rtl = record.rtl
    left, right = line.rect.x + record.room[0], line.rect.x + record.room[1]
    text = record.text
    if text is None:
        text = "..." if ascii else "…"
    width = measure_text(text, record.style, measurer)
    if record.clamped:
        # The ellipsis follows the text directly.
        end = len(frags)
        while end and _is_space(frags[end - 1]):
            end -= 1
        frags = frags[:end]
    elif (
        (line.rect.x >= left - _EPSILON)
        if rtl
        else (line.rect.right <= right + _EPSILON)
    ):
        return line.fragments
    # Walk from the line's start; in a right-to-left line that is its right.
    ordered = frags[::-1] if rtl else frags
    target = left + width if rtl else right - width
    kept: list[InlineFragment] = []
    for number, frag in enumerate(ordered):
        start, stop = _extent(frag)
        if (start >= target - _EPSILON) if rtl else (stop <= target + _EPSILON):
            kept.append(frag)
            continue
        if not frag.text:
            if number == 0:
                kept.append(frag)
            break
        part = _shorten(frag, target, rtl, number == 0, measurer)
        if part is not None:
            kept.append(part)
        break
    if kept:
        start, stop = _extent(kept[-1])
        edge = start if rtl else stop
    else:
        edge = line.rect.right if rtl else line.rect.x
    if rtl:
        edge -= width
        kept.reverse()
    source = TextBox(record.source, record.style, text)
    rect = Rect(edge, line.rect.y, width, line.rect.height)
    kept.append(
        InlineFragment(text, rect, record.style, source, (), baseline=line.baseline)
    )
    return kept


def _is_space(frag: InlineFragment) -> bool:
    return bool(frag.text) and not frag.text.strip(" \t")


def _shorten(
    frag: InlineFragment,
    target: float,
    rtl: bool,
    first: bool,
    measurer: TextMeasurer,
) -> InlineFragment | None:
    """``frag`` with the clusters that reach past ``target`` dropped."""
    clusters = split_clusters(frag.text)
    if rtl:
        clusters.reverse()
    room = frag.rect.right - target if rtl else target - frag.rect.x
    used = 0.0
    count = 0
    for cluster in clusters:
        advance = measure_text(cluster, frag.style, measurer)
        if used + advance > room + _EPSILON and (count or not first):
            break
        used += advance
        count += 1
    if not count:
        return None
    kept = clusters[:count]
    if rtl:
        kept.reverse()
    rect = frag.rect
    x = rect.right - used if rtl else rect.x
    return InlineFragment(
        "".join(kept),
        Rect(x, rect.y, used, rect.height),
        frag.style,
        frag.box,
        frag.ancestors,
        baseline=frag.baseline,
    )
