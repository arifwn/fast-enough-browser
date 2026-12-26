"""Changing what one text field shows, without laying the page out again.

The size of a text field does not depend on its value (ADR 0043, "Keeping
interaction fast"): :func:`edit_control` builds the inside of a laid-out
``ControlBox`` again from the element's state, places the caret and scrolls
the field's content so that it shows. ``Page.edit_control`` then puts the new
text into the display lists, and ``TextGrid`` cells are rewritten by
``backends.text``.
"""

from __future__ import annotations

from typing import Any

from . import forms
from .boxes import BlockBox, ControlBox, InlineFragment, LineBox, _fill_control
from .fonts.metrics import TextMeasurer
from .geometry import Rect
from .layout import control
from .layout.block import _resolve_text_align
from .layout.inline import layout_inline
from .layout.text import measure_text

__all__ = [
    "EDITABLE_KINDS",
    "control_boxes",
    "edit_control",
    "field_index_at",
    "field_rects",
]

EDITABLE_KINDS = frozenset({"text", "password", "textarea"})


def control_boxes(root: BlockBox) -> dict[int, ControlBox]:
    """The text fields of a box tree, by the ``id`` of their element."""
    found: dict[int, ControlBox] = {}
    stack: list[Any] = [root]
    while stack:
        box = stack.pop()
        if isinstance(box, ControlBox) and box.kind in EDITABLE_KINDS:
            found[id(box.element)] = box
            continue
        stack.extend(getattr(box, "children", ()))
    return found


def edit_control(
    box: ControlBox,
    resolver: Any,
    measurer: TextMeasurer,
    caret: int,
    scroll: tuple[float, float],
    *,
    force_wrap: bool = False,
) -> tuple[Rect, tuple[float, float]]:
    """Show the element's current value in ``box``.

    ``caret`` is an index into the value and ``scroll`` how far the content
    was moved. Returns the caret, as a rectangle in page coordinates, and the
    new scroll position that keeps it in view.
    """
    box.children = []
    box.parts = None
    _fill_control(box, resolver)
    content = box.content_box
    style = box.style
    align = _resolve_text_align(style["text-align"], style["direction"], "left", "ltr")
    box.lines = []
    height = layout_inline(
        box,
        content.width,
        measurer,
        align,
        force_wrap=force_wrap,
        containing_height=content.height,
    )
    line_height = measurer.line_height(style)
    if not box.lines:
        box.lines = [control._empty_line(box, content.width, measurer)]
        height = line_height
    index, x = _caret(box, measurer, caret, align, content.width)
    lines = box.lines
    parts = _lines(box)
    if index == len(lines):  # after a final newline
        lines.append(_blank_line(lines[-1], lines[-1].rect.y + lines[-1].rect.height))
        height += lines[-1].rect.height

    cell = measurer.measure_width("0", style) if box.cells else 1.0
    sx, sy = scroll
    top = 0.0
    if box.kind == "textarea":
        rows = max(1, int(content.height // line_height))
        first = round(sy / line_height)
        first = max(min(first, index, len(lines) - 1), index - rows + 1, 0)
        sy = first * line_height
        sx = 0.0
        top = lines[first].rect.y
        del lines[:first]
        del lines[rows + 1 :]
        parts = parts[first : first + rows + 1]
        index -= first
        for line in lines:
            _shift(line, 0.0, -top)
    else:
        sy = 0.0
        right = max((f.rect.right for line in lines for f in line.fragments), default=0)
        widest = max(right, x + cell)
        sx = min(sx, x, max(0.0, widest - content.width))
        sx = max(sx, x + cell - content.width, 0.0)
        if box.cells:
            sx = round(sx / cell) * cell
        for line in lines:
            _shift(line, -sx, 0.0)
    if box.cells:
        cut: dict[int, int] = {}
        for line in lines:
            _trim(line, measurer, content.width, cut)
        kept = {id(f) for line in lines for f in line.fragments}
        parts = [
            (
                line,
                start,
                [(at + cut.get(id(f), 0), f) for at, f in found if id(f) in kept],
            )
            for line, start, found in parts
        ]
    box.parts = parts

    offset = control.center_offset(box, content.height, height, measurer)
    line = lines[min(index, len(lines) - 1)]
    rect = Rect(
        content.x + max(0.0, min(x - sx, content.width)),
        content.y + offset + line.rect.y,
        cell,
        line.rect.height,
    )
    if box.cells:
        control._decorate_cells(box, content.width, content.height, measurer)
    control._move(box, content.x, content.y + offset)
    return rect, (sx, sy)


def _blank_line(previous: LineBox, top: float) -> LineBox:
    rect = previous.rect
    return LineBox(
        Rect(rect.x, top, rect.width, rect.height),
        [],
        baseline=previous.baseline + (top - rect.y),
    )


def _caret(
    box: ControlBox,
    measurer: TextMeasurer,
    caret: int,
    align: str,
    width: float,
) -> tuple[int, float]:
    """The line the caret is on and how far from the content's left edge."""
    empty = width if align == "right" else width / 2.0 if align == "center" else 0.0
    value = box.element.control_value()
    if value == "" or not box.children:
        return 0, empty
    shown = box.children[0].text
    lines = _lines(box)
    if caret >= len(shown) and shown.endswith("\n") and lines[-1][1] < len(shown):
        return len(lines), empty
    index = 0
    for number, (_, start, _parts) in enumerate(lines):
        if start <= caret:
            index = number
    _, start, parts = lines[index]
    x, end = empty, start
    for at, fragment in parts:
        if caret < at:
            break
        length = len(fragment.text)
        if caret <= at + length:
            prefix = fragment.text[: caret - at]
            return index, fragment.rect.x + measure_text(
                prefix, fragment.style, measurer
            )
        x, end = fragment.rect.right, at + length
    rest = shown[end:caret].replace("\n", "")
    if rest:
        x += measure_text(rest, box.style, measurer)
    return index, x


def _lines(
    box: ControlBox,
) -> list[tuple[LineBox, int, list[tuple[int, InlineFragment]]]]:
    """Each line of a field with the index in the value where it starts, and
    that of each of its fragments."""
    if box.parts is not None:
        return box.parts
    if not box.children:
        return [(line, 0, []) for line in box.lines]
    shown = box.children[0].text
    position = 0
    lines = []
    for line in box.lines:
        start, parts = position, []
        for fragment in line.fragments:
            if fragment.box is not box.children[0]:  # a decoration of the cells
                continue
            found = shown.find(fragment.text, position)
            at = position if found < 0 else found
            parts.append((at, fragment))
            position = at + len(fragment.text)
        if shown.startswith("\n", position):
            position += 1
        lines.append((line, start, parts))
    return lines


def field_index_at(
    box: ControlBox,
    measurer: TextMeasurer,
    x: float,
    y: float,
    under: bool = False,
) -> int:
    """The index in a text field's value that is nearest to a point of the
    page: where a click puts the caret. With ``under``, the index of the
    character there."""
    read = forms.text_area_value if box.kind == "textarea" else forms.shown_value
    value, is_placeholder = read(box.element)
    lines = _lines(box)
    if is_placeholder or not lines:
        return 0
    _, start, parts = next(
        (item for item in lines if y < item[0].rect.y + item[0].rect.height),
        lines[-1],
    )
    end = start
    for at, fragment in parts:
        rect = fragment.rect
        if x < rect.x:
            return at
        if x < rect.right:
            left = 0.0
            for count in range(len(fragment.text)):
                right = measure_text(
                    fragment.text[: count + 1], fragment.style, measurer
                )
                if x - rect.x < (right if under else (left + right) / 2.0):
                    return at + count
                left = right
            return at + len(fragment.text)
        end = at + len(fragment.text)
    return min(end, len(value))


def field_rects(
    box: ControlBox, measurer: TextMeasurer, start: int, end: int
) -> list[Rect]:
    """Where the characters from ``start`` to ``end`` of a text field's value
    show, in page coordinates, cut to the field's content."""
    content = box.content_box
    found = []
    for line, _, parts in _lines(box):
        left = right = None
        for at, fragment in parts:
            first = max(start - at, 0)
            last = min(end - at, len(fragment.text))
            if first >= last:
                continue
            if left is None:
                left = fragment.rect.x + measure_text(
                    fragment.text[:first], fragment.style, measurer
                )
            right = fragment.rect.x + measure_text(
                fragment.text[:last], fragment.style, measurer
            )
        if left is None or right is None:
            continue
        left, right = max(left, content.x), min(right, content.right)
        top = max(line.rect.y, content.y)
        bottom = min(line.rect.y + line.rect.height, content.bottom)
        if right > left and bottom > top:
            found.append(Rect(left, top, right - left, bottom - top))
    return found


def _shift(line: LineBox, dx: float, dy: float) -> None:
    r = line.rect
    line.rect = Rect(r.x, r.y + dy, r.width, r.height)
    line.baseline += dy
    for part in (*line.inline_boxes, *line.fragments):
        r = part.rect
        part.rect = Rect(r.x + dx, r.y + dy, r.width, r.height)
        part.baseline += dy


def _trim(
    line: LineBox, measurer: TextMeasurer, width: float, cut: dict[int, int]
) -> None:
    """Cut the text of a character grid to the field's cells, so that it
    cannot cover the brackets. ``cut`` gets how many characters each fragment
    lost at its start, by its ``id``."""
    kept = []
    for fragment in line.fragments:
        x, text = fragment.rect.x, []
        start = None
        for number, ch in enumerate(fragment.text):
            w = measure_text(ch, fragment.style, measurer)
            if x >= -0.01 and x + w <= width + 0.01:
                if start is None:
                    start = x
                    cut[id(fragment)] = number
                text.append(ch)
            x += w
        if start is None:
            continue
        fragment.text = "".join(text)
        r = fragment.rect
        fragment.rect = Rect(
            start,
            r.y,
            measure_text(fragment.text, fragment.style, measurer),
            r.height,
        )
        kept.append(fragment)
    line.fragments = kept
