"""Form control layout: intrinsic size and the inside of the box (6c-2, 6c-3).

A control is a :class:`~..boxes.ControlBox`, a block container whose content
``boxes.py`` builds from the control's state. Block, float, flex, grid, table
and positioned layout treat it like any other box; what differs is here:

- its auto width and height come from the control, not from its content;
- the text of a single-line control and the content of a button are centred
  vertically;
- check marks, radio dots and the arrow of a ``<select>`` are images, and so
  are the rectangles and the thumb of a range, color, progress or meter;
- in text mode (``CellMeasurer``) brackets and other ASCII decorations are
  added around the content, in the padding cells ``boxes.py`` reserved.

All coordinates are relative to the content box, as ``layout_inline`` leaves
them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .. import widgets
from ..boxes import (
    BlockBox,
    ControlBox,
    InlineFragment,
    LineBox,
    ReplacedBox,
    TextBox,
    control_part_style,
)
from ..display_list import color_to_rgba
from ..fonts.metrics import TextMeasurer
from ..geometry import Rect
from .inline import layout_inline
from .text import measure_text

__all__ = [
    "center_offset",
    "control_baseline",
    "decorate_block_button",
    "layout_content",
    "natural_size",
]

# Raster pixels, from Chrome: the room a select keeps for its arrow, the space
# before its label, the height it adds to its line, the padding and bottom
# padding of a list box row, and the side of a check box or radio button.
_SELECT_ARROW = 16.0
_SELECT_START = 4.0
_SELECT_EXTRA_HEIGHT = 2.0
_ROW_PADDING = 4.0
_ROW_BOTTOM = 1.0
_TOGGLE = 13.0
# Raster pixels, from Chrome: a range input and its parts, the file input's
# smallest width in "0" characters and the colours of bars and swatches.
_RANGE_SIZE = (129.0, 16.0)
_TRACK = 8.0
_THUMB = 16.0
_FILE_CHARS = 34
_COLOR_HEIGHT = 8.0
_SWATCH_X = 2.0
_SWATCH_Y = 4.0
_COLOR_BASELINE = 3.0
_TRACK_FILL = (239, 239, 239, 255)
_TRACK_EDGE = (178, 178, 178, 255)
_METER_EDGE = (203, 203, 203, 255)
_SWATCH_EDGE = (119, 119, 119, 255)
_DISABLED_TRACK = (250, 250, 250, 255)
_DISABLED_TRACK_EDGE = (217, 217, 217, 255)
_DISABLED_BAR = (203, 203, 203, 255)
_NO_APPEARANCE_TRACK = (128, 128, 128, 255)
# Under a dark used color scheme, sampled from Chrome 158 (docs/modules/css.md).
_DARK_ACCENT = (153, 200, 255, 255)
_DARK_TRACK_FILL = (59, 59, 59, 255)
_DARK_TRACK_EDGE = (133, 133, 133, 255)
_DARK_DISABLED_TRACK = (54, 54, 54, 255)
_DARK_DISABLED_TRACK_EDGE = (98, 98, 98, 255)
_DARK_DISABLED_BAR = (117, 117, 117, 255)
# Optimum, suboptimal, even less good.
_METER_COLORS = ((16, 124, 16, 255), (255, 185, 0, 255), (216, 59, 1, 255))
_DARK_METER_COLORS = ((116, 179, 116, 255), (242, 200, 18, 255), (233, 143, 109, 255))
# The most dashes of an indeterminate progress bar.
_MAX_DASHES = 100
# Cells inside the brackets of a text-mode gauge.
_BAR_CELLS = 10
_HEX_CELLS = 7
_GAUGES = frozenset({"range", "color", "progress", "meter"})
# A CSS height or width can ask for any number of text-mode rows or cells.
_MAX_DECORATED_ROWS = 1000
_MAX_FILL_CELLS = 10_000

_CENTERED = frozenset(
    {"text", "password", "button", "select", "checkbox", "radio", "button-element"}
)


def natural_size(
    box: ControlBox, measurer: TextMeasurer
) -> tuple[float | None, float | None]:
    """The control's own content ``(width, height)``.

    ``None`` means the content decides, as for any block.
    """
    cached = box.natural
    if cached is None or cached[0] is not measurer:
        cached = box.natural = (measurer, _natural_size(box, measurer))
    return cached[1]


def _natural_size(
    box: ControlBox, measurer: TextMeasurer
) -> tuple[float | None, float | None]:
    kind = box.kind
    if kind == "button-element":
        return None, None
    style = box.style
    line = measurer.line_height(style)
    cells = box.cells
    if kind == "button":
        return None, None if box.children else line
    if kind == "option":
        return None, None if box.children else line
    char = measurer.measure_width("0", style)
    if kind == "file":
        return _file_width(box, measurer), None
    if kind in _GAUGES:
        if cells:
            count = _HEX_CELLS if kind == "color" else _BAR_CELLS
            return count * char, line
        if kind == "range":
            return _RANGE_SIZE
        # The user-agent sheet sizes these; with ``auto`` they are empty.
        return 0.0, _COLOR_HEIGHT if kind == "color" else 0.0
    if kind in ("text", "password"):
        return box.columns * char, line
    if kind == "textarea":
        return box.columns * char, box.rows * line
    if kind in ("checkbox", "radio"):
        if cells:
            return 3 * char, line
        side = 0.0 if style["appearance"] == "none" else _TOGGLE
        return side, side
    widest = 0.0
    for label, indent, bold in box.labels:
        label_style = control_part_style(style, {"font-weight": 700}) if bold else style
        widest = max(widest, measure_text(label, label_style, measurer) + indent)
    if kind == "list":
        row = line + measurer.snap_block(_ROW_BOTTOM)
        width = widest if cells else widest + _ROW_PADDING
        return width, box.rows * row
    if cells:
        return widest + 2 * char, line
    if style["appearance"] == "none":
        return widest, line
    return widest + _SELECT_START + _SELECT_ARROW, line + _SELECT_EXTRA_HEIGHT


def _file_width(box: ControlBox, measurer: TextMeasurer) -> float:
    """The button and the file name, and at least 34 characters."""
    button, button_text, label = box.state
    width = measure_text(label, box.style, measurer)
    if button is not None:
        style = button.style
        width += measurer.snap_inline(measure_text(button_text, style, measurer))
        for name in ("margin", "padding"):
            for side in ("left", "right"):
                value = style[f"{name}-{side}"]
                if isinstance(value, float):
                    width += measurer.snap_inline(value)
        for side in ("left", "right"):
            width += measurer.snap_inline(float(style[f"border-{side}-width"]))
    return max(width, _FILE_CHARS * measurer.measure_width("0", box.style))


def center_offset(
    box: BlockBox, content_h: float, inner_h: float, measurer: TextMeasurer
) -> float:
    """How far the content moves down to sit in the middle of the control."""
    if not isinstance(box, ControlBox) or box.kind not in _CENTERED:
        return 0.0
    if box.is_flex or box.is_grid:
        return 0.0
    offset = (content_h - inner_h) / 2.0
    if not box.cells:
        return offset
    # Text mode: whole rows, the extra one below.
    row = measurer.line_height(box.style)
    return float(int(offset // row) * row) if offset > 0.0 else 0.0


def layout_content(
    box: BlockBox,
    st: Any,
    measurer: TextMeasurer,
    *,
    force_wrap: bool = False,
    **inline_args: Any,
) -> float:
    """Lay out the inline content of ``box`` and return its auto height.

    For anything but a control this is ``layout_inline``. ``st`` is the block
    layout state: its width, height limits and alignment.
    """
    inner_h = layout_inline(
        box,
        st.content_w,
        measurer,
        st.resolved_align,
        force_wrap=force_wrap,
        containing_height=st.definite_h if st.box is box else None,
        **inline_args,
    )
    if not isinstance(box, ControlBox):
        return inner_h

    if box.cells and box.kind != "option":
        # A control never snaps away: it keeps at least one row.
        st.min_h = max(st.min_h, measurer.line_height(box.style))
    _, natural_h = natural_size(box, measurer)
    auto_h = inner_h if natural_h is None else natural_h
    content_h = auto_h if st.definite_h is None else st.definite_h
    if st.max_h is not None:
        content_h = min(content_h, st.max_h)
    content_h = max(0.0, content_h, st.min_h)

    if box.kind in ("checkbox", "radio") and not box.cells:
        _add_toggle(box, st.content_w, content_h, measurer)
        return auto_h
    if box.kind in _GAUGES:
        if box.cells:
            _add_cell_gauge(box, st.content_w, measurer)
        else:
            _add_gauge(box, st.content_w, content_h)
        return auto_h

    line_h = measurer.line_height(box.style)
    if not box.lines and box.kind != "button-element" and box.kind != "list":
        # An empty control still has a line, for its baseline and brackets.
        box.lines = [_empty_line(box, st.content_w, measurer)]
        inner_h = line_h

    if box.kind == "select":
        _fit_select_label(box, st.content_w, measurer)

    offset = center_offset(box, content_h, inner_h, measurer)
    if offset:
        _move(box, 0.0, offset)

    if box.cells:
        _decorate_cells(box, st.content_w, content_h, measurer)
    elif box.kind == "select" and box.style["appearance"] != "none":
        _add_arrow(box, st.content_w, content_h, measurer)
    return auto_h


def decorate_block_button(box: ControlBox, measurer: TextMeasurer) -> None:
    """Text-mode brackets for a ``<button>`` that holds blocks or is flex.

    Runs once the box has its final place in page coordinates.
    """
    content = box.content_box
    box.lines = [_empty_line(box, content.width, measurer)]
    offset = center_offset(
        box, content.height, measurer.line_height(box.style), measurer
    )
    if box.is_flex or box.is_grid:
        row = measurer.line_height(box.style)
        offset = max(0.0, (content.height - row) // (2 * row) * row)
    _decorate_cells(box, content.width, content.height, measurer)
    _move(box, content.x, content.y + offset)


def control_baseline(box: BlockBox, st: Any) -> None:
    """Replace the baselines in ``st`` where a control does not use its text.

    Chrome puts a check box on the baseline with its border box, and a list
    box by its margin box (``None`` here). A text area sits in a line by its
    margin box, but aligns by its first line in flex and grid layout.
    """
    if not isinstance(box, ControlBox):
        return
    edges = st.bor_t + st.pad_t
    if box.kind == "textarea":
        st.last_line_baseline = None
    elif box.kind == "list":
        st.first_line_baseline = st.last_line_baseline = None
    elif box.kind in ("checkbox", "radio", "range", "progress", "meter") and (
        not box.cells
    ):
        baseline = edges + st.content_h + st.pad_b + st.bor_b
        st.first_line_baseline = st.last_line_baseline = baseline
    elif box.kind == "color" and not box.cells:
        baseline = edges + max(0.0, st.content_h - _COLOR_BASELINE)
        st.first_line_baseline = st.last_line_baseline = baseline
    elif box.kind == "button-element" and not box.lines and not box.children:
        st.first_line_baseline = st.last_line_baseline = edges + st.content_h


def _empty_line(box: BlockBox, width: float, measurer: TextMeasurer) -> LineBox:
    metrics = measurer.font_metrics(box.style)
    line_h = measurer.line_height(box.style)
    half_leading = (line_h - (metrics.ascent + metrics.descent)) / 2.0
    return LineBox(
        Rect(0.0, 0.0, width, line_h), [], baseline=metrics.ascent + half_leading
    )


def _move(box: BlockBox, dx: float, dy: float) -> None:
    for line in box.lines:
        r = line.rect
        line.rect = Rect(r.x + dx, r.y + dy, r.width, r.height)
        line.baseline += dy
        for part in (*line.inline_boxes, *line.fragments):
            r = part.rect
            part.rect = Rect(r.x + dx, r.y + dy, r.width, r.height)
            part.baseline += dy
        for frag in line.fragments:
            inner = frag.box
            if isinstance(inner, ReplacedBox) or (
                isinstance(inner, BlockBox) and inner.is_inline_block
            ):
                r = inner.border_box
                inner.border_box = Rect(r.x + dx, r.y + dy, r.width, r.height)


def _image_fragment(
    box: ControlBox, image: Any, rect: Rect, baseline: float
) -> InlineFragment:
    style = control_part_style(box.style, {"object-fit": "fill"})
    part = ReplacedBox(box.element, style, image)
    part.border_box = rect
    return InlineFragment("", rect, style, part, (), baseline=baseline)


def _accent(style: Mapping[str, Any], dark: bool) -> widgets.RGBA:
    rgba = color_to_rgba(style["accent-color"])
    if rgba is None:  # ``auto``, or fully transparent
        return _DARK_ACCENT if dark else (0, 120, 215, 255)
    return (*rgba[:3], 255)


def _add_toggle(
    box: ControlBox, width: float, height: float, measurer: TextMeasurer
) -> None:
    box.lines = []
    if box.style["appearance"] == "none":
        return
    side = min(width, height)
    if side <= 0.0:
        return
    draw = widgets.check_box_image if box.kind == "checkbox" else widgets.radio_image
    image = draw(
        max(1, round(side)),
        box.checked,
        box.disabled,
        _accent(box.style, box.dark),
        box.dark,
    )
    rect = Rect((width - side) / 2.0, (height - side) / 2.0, side, side)
    line = LineBox(Rect(0.0, 0.0, width, height), [], baseline=rect.bottom)
    line.fragments.append(_image_fragment(box, image, rect, line.baseline))
    box.lines = [line]


def _add_gauge(
    box: ControlBox,
    width: float,
    height: float,
) -> None:
    """Draw a range, color swatch, progress bar or meter as rectangles."""
    style = box.style
    kind = box.kind
    plain = style["appearance"] == "none"
    rtl = style["direction"] == "rtl"
    line = LineBox(Rect(0.0, 0.0, width, height), [], baseline=height)
    box.lines = [line]

    def image(picture: Any, rect: Rect) -> None:
        line.fragments.append(_image_fragment(box, picture, rect, line.baseline))

    def fill(x: float, y: float, w: float, h: float, color: widgets.RGBA) -> None:
        if w > 0.0 and h > 0.0:
            image(widgets.solid_image(color), Rect(x, y, w, h))

    def framed(
        x: float,
        y: float,
        w: float,
        h: float,
        inner: widgets.RGBA,
        edge: widgets.RGBA,
    ) -> None:
        fill(x, y, w, h, edge)
        fill(x + 1.0, y + 1.0, w - 2.0, h - 2.0, inner)

    if kind == "color":
        swatch = (*box.state, 255)
        framed(
            _SWATCH_X,
            _SWATCH_Y,
            width - 2 * _SWATCH_X,
            height - 2 * _SWATCH_Y,
            swatch,
            _SWATCH_EDGE,
        )
        return

    def part(start: float, length: float, y: float, h: float, color: Any) -> None:
        """A part of a bar, counted from the side the text starts on."""
        x = width - start - length if rtl else start
        fill(x, y, length, h, color)

    dark = box.dark
    accent = _accent(style, dark)
    track, edge = _TRACK_FILL, _TRACK_EDGE
    if dark:
        track, edge = _DARK_TRACK_FILL, _DARK_TRACK_EDGE
    if box.disabled:
        track, edge = _DISABLED_TRACK, _DISABLED_TRACK_EDGE
        accent = _DISABLED_BAR
        if dark:
            track, edge = _DARK_DISABLED_TRACK, _DARK_DISABLED_TRACK_EDGE
            accent = _DARK_DISABLED_BAR
    if kind == "range":
        thumb = min(_THUMB, width)
        if thumb <= 0.0:
            return
        center = thumb / 2.0 + box.state * (width - thumb)
        if not plain:
            y = (height - _TRACK) / 2.0
            framed(0.0, y, width, _TRACK, track, edge)
            part(0.0, center, y, _TRACK, accent)
        side = max(1, round(thumb))
        x = width - center if rtl else center
        rect = Rect(x - thumb / 2.0, (height - thumb) / 2.0, thumb, thumb)
        image(widgets.thumb_image(side, accent), rect)
        return

    bar_h = height / 2.0
    y = (height - bar_h) / 2.0
    if kind == "meter":
        edge = _DARK_TRACK_EDGE if dark else _METER_EDGE
        position, region = box.state
        accent = (_DARK_METER_COLORS if dark else _METER_COLORS)[region]
    else:
        position = box.state
    if plain and kind == "progress":
        y, bar_h = 0.0, height
        fill(0.0, y, width, bar_h, _NO_APPEARANCE_TRACK)
    else:
        framed(0.0, y, width, bar_h, track, edge)
    if position is not None:
        part(0.0, width * position, y, bar_h, accent)
        return
    if plain:
        return
    # Indeterminate: even dashes along the whole bar, which no value looks like.
    dash = max(bar_h, width / (2 * _MAX_DASHES))
    start = 0.0
    while dash > 0.0 and start < width:
        part(start, min(dash, width - start), y, bar_h, accent)
        start += 2 * dash


def _add_cell_gauge(box: ControlBox, width: float, measurer: TextMeasurer) -> None:
    """The text-mode picture between the brackets."""
    cell = measurer.measure_width("0", box.style)
    count = min(_MAX_FILL_CELLS, int(width // cell)) if cell > 0.0 else 0
    kind = box.kind
    if kind == "color":
        r, g, b = box.state
        text = f"#{r:02x}{g:02x}{b:02x}"[:count]
    elif kind == "range":
        text = ""
        if count:
            position = box.state
            index = round(position * (count - 1))
            # The ends are for the lowest and the highest value only.
            if position < 1.0:
                index = min(index, count - 2)
            if position > 0.0:
                index = max(index, 1)
            index = max(0, min(index, count - 1))
            text = "-" * index + "o" + "-" * (count - index - 1)
    else:
        position = box.state[0] if kind == "meter" else box.state
        mark = "=" if kind == "meter" else "#"
        # Only a full value fills every cell.
        filled = 0 if position is None else int(position * count)
        text = mark * filled + "." * (count - filled)
    if box.style["direction"] == "rtl" and kind != "color":
        text = text[::-1]
    line = _empty_line(box, width, measurer)
    box.lines = [line]
    if text:
        line.fragments.append(_text_fragment(box, line, 0.0, text, cell))
    line.fragments.append(_text_fragment(box, line, -cell, "[", cell))
    line.fragments.append(_text_fragment(box, line, width, "]", cell))


def _fit_select_label(box: ControlBox, width: float, measurer: TextMeasurer) -> None:
    """Indent the label and cut it off before the arrow."""
    if box.cells:
        start, end = 0.0, 2 * measurer.measure_width("0", box.style)
    elif box.style["appearance"] == "none":
        start, end = 0.0, 0.0
    else:
        start, end = _SELECT_START, _SELECT_ARROW
    limit = max(0.0, width - end)
    if start:
        _move(box, start, 0.0)
    for line in box.lines:
        kept: list[InlineFragment] = []
        for frag in line.fragments:
            room = limit - frag.rect.x
            if frag.rect.width > room + 0.01:
                text = frag.text
                used = 0.0
                count = 0
                for ch in text:
                    used += measure_text(ch, frag.style, measurer)
                    if used > room + 0.01:
                        break
                    count += 1
                if not count:
                    break
                frag.text = text[:count]
                r = frag.rect
                frag.rect = Rect(
                    r.x,
                    r.y,
                    measure_text(frag.text, frag.style, measurer),
                    r.height,
                )
                kept.append(frag)
                break
            kept.append(frag)
        line.fragments = kept


def _add_arrow(
    box: ControlBox, width: float, height: float, measurer: TextMeasurer
) -> None:
    rgba = color_to_rgba(box.style["color"])
    if rgba is None:  # fully transparent
        return
    line = box.lines[0]
    size = max(5, round(measurer.line_height(box.style) * 0.6))
    image = widgets.arrow_image(size, rgba)
    rect = Rect(
        width - _SELECT_ARROW + (_SELECT_ARROW - image.width) / 2.0,
        (height - image.height) / 2.0,
        float(image.width),
        float(image.height),
    )
    line.fragments.append(_image_fragment(box, image, rect, line.baseline))


def _text_fragment(
    box: ControlBox, line: LineBox, x: float, text: str, cell: float
) -> InlineFragment:
    rect = Rect(x, line.rect.y, len(text) * cell, line.rect.height)
    style = control_part_style(box.style, {})
    # The fragment's box must not be the control itself: positioning follows
    # inline-block fragment boxes.
    source = TextBox(box.element, style, text)
    return InlineFragment(text, rect, style, source, (), baseline=line.baseline)


def _decorate_cells(
    box: ControlBox, width: float, content_h: float, measurer: TextMeasurer
) -> None:
    kind = box.kind
    if kind in ("checkbox", "radio", "list") or not box.lines:
        return
    cell = measurer.measure_width("0", box.style)
    line = box.lines[0]
    if kind == "option":
        left = -box.padding.left - cell
        line.fragments.append(_text_fragment(box, line, left, "[", cell))
        line.fragments.append(_text_fragment(box, line, width, "]", cell))
        return
    if kind == "textarea":
        row = measurer.line_height(box.style)
        rows = min(_MAX_DECORATED_ROWS, max(1, int(content_h // row)))
        lines = box.lines
        while len(lines) < rows:
            top = len(lines) * row
            previous = lines[-1]
            lines.append(
                LineBox(
                    Rect(0.0, top, width, row),
                    [],
                    baseline=previous.baseline + (top - previous.rect.y),
                )
            )
        for line in lines[:rows]:
            line.fragments.append(_text_fragment(box, line, -cell, "[", cell))
            line.fragments.append(_text_fragment(box, line, width, "]", cell))
        return
    if kind in ("text", "password"):
        frags = line.fragments
        start = min((f.rect.x for f in frags), default=0.0)
        end = max((f.rect.right for f in frags), default=0.0)
        before = min(_MAX_FILL_CELLS, int(max(0.0, min(start, width)) // cell))
        after_from = max(0.0, end)
        after = min(_MAX_FILL_CELLS, int(max(0.0, width - after_from) // cell))
        if before:
            frags.append(_text_fragment(box, line, 0.0, "_" * before, cell))
        if after:
            frags.append(_text_fragment(box, line, after_from, "_" * after, cell))
    if kind == "select" and box.style["appearance"] != "none" and width >= cell:
        line.fragments.append(_text_fragment(box, line, width - cell, "v", cell))
    reach = 2 * cell if kind in ("button", "button-element") else cell
    line.fragments.append(_text_fragment(box, line, -reach, "[", cell))
    line.fragments.append(_text_fragment(box, line, width + reach - cell, "]", cell))
