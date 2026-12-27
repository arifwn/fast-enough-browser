"""``TextBackend``: render a laid-out ``Page`` into a grid of styled cells.

Works from the layout tree rather than a display list (ADR 0006 point 3),
producing a :class:`TextGrid` of immutable :class:`Cell` objects. Supports
plain text (with optional lynx-style link references) and SGR ANSI output at
``"truecolor"``, ``"256"``, ``"16"``, and ``"none"`` color depths (ADR 0017).

Special case: ``<hr>`` elements whose 1px border snaps to zero in text mode
are drawn across their content box using ``─`` (or ``-`` when ``ascii=True``).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from fastenough.css import values
from fastenough.utils.progress import _Work
from fastenough.utils.url import resolve_url

from .._edit import EDITABLE_KINDS
from .._ellipsis import painted_fragments
from .._gradient_geometry import GRADIENT_TYPES, resolve_gradient
from .._masking import has_mask
from .._stacking import (
    StackingContext,
    build_stacking_tree,
    is_stacking_participant,
    is_transformed,
)
from .._transforms import HIDDEN, box_matrix, has_transform
from ..boxes import (
    BlockBox,
    Box,
    ControlBox,
    InlineBox,
    MarkerBox,
    ReplacedBox,
    any_table_part_visible,
)
from ..display_list import color_to_rgba
from ..fonts.metrics import CellMeasurer, char_cell_width
from ..geometry import Rect
from ..grid import (
    DEFAULT_CELL,
    AnimatedCells,
    Cell,
    ImagePlacement,
    TextGrid,
    reverse_cells,
)
from ..images import AnimatedImage
from ..layout.replaced import compute_image_draw_rect
from ..layout.text import split_clusters, text_spacing
from ..page import Page, _work
from ..vector.transform import Transform
from ._text_backgrounds import Backgrounds
from ._text_images import PixelBudget, SvgRasters

__all__ = [
    "Cell",
    "ImagePlacement",
    "TextBackend",
    "TextGrid",
    "edit_grid_control",
    "reverse_cells",
]

_VALID_OVERFLOWS = frozenset({"grow", "wrap"})
_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
_ASCII_QUOTES_TRANS = str.maketrans(
    {"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"}
)

_ASCII_BULLETS = {
    "disc": "* ",
    "circle": "o ",
    "square": "+ ",
}


def _raw_fg_color(style: Mapping[str, Any]) -> tuple[int, int, int] | None:
    """The RGB glyphs are filled with, or ``None`` if transparent."""
    fill = style["-webkit-text-fill-color"]
    rgba = color_to_rgba(style["color"] if fill == "currentcolor" else fill)
    if rgba is None:
        return None
    return (rgba[0], rgba[1], rgba[2])


def _fg_color(
    style: Mapping[str, Any], bg: tuple[int, int, int] | None = None
) -> tuple[int, int, int] | None:
    """Extract foreground RGB, suppressing default black only when ``bg is None``."""
    rgb = _raw_fg_color(style)
    if rgb == (0, 0, 0) and bg is None:
        return None
    return rgb


def _clips_text(style: Mapping[str, Any]) -> bool:
    return "text" in style["background-clip"]


def _clipped_text_color(style: Mapping[str, Any]) -> tuple[int, int, int]:
    """The colour that stands for a background clipped to transparent text:
    the middle of the first gradient, else ``background-color``. Black, which
    is the terminal's own colour, when the background is an image."""
    for item in style["background-image"]:
        if isinstance(item, GRADIENT_TYPES):
            gradient = resolve_gradient(item, 100.0, 100.0)
            first, last = gradient.stops[0].offset, gradient.stops[-1].offset
            pixel = color_at(gradient, (first + last) / 2.0)
            if pixel[3]:
                return (pixel[0], pixel[1], pixel[2])
    rgba = color_to_rgba(style["background-color"])
    return (0, 0, 0) if rgba is None else (rgba[0], rgba[1], rgba[2])


def _clipped_text_colors(root: BlockBox) -> dict[int, tuple[int, int, int]]:
    """The colour for transparent text, by the id of each line and inline box
    inside a box with ``background-clip: text``."""
    found: dict[int, tuple[int, int, int]] = {}
    stack: list[tuple[Any, tuple[int, int, int] | None]] = [(root, None)]
    while stack:
        box, color = stack.pop()
        if _clips_text(box.style):
            color = _clipped_text_color(box.style)
        if isinstance(box, BlockBox):
            for line in box.lines:
                if color is not None:
                    found[id(line)] = color
                for ibf in line.inline_boxes:
                    if _clips_text(ibf.box.style):
                        found[id(ibf.box)] = _clipped_text_color(ibf.box.style)
                    elif color is not None:
                        found[id(ibf.box)] = color
                for frag in line.fragments:
                    if isinstance(frag.box, BlockBox):
                        stack.append((frag.box, color))
        stack.extend(
            (child, color)
            for child in getattr(box, "children", ())
            if isinstance(child, BlockBox)
        )
    return found


def _bg_color(style: Mapping[str, Any]) -> tuple[int, int, int] | None:
    """Extract background RGB, suppressing transparent, default Canvas white
    and a background clipped to text."""
    if style["background-clip"][-1] == "text":
        return None
    rgba = color_to_rgba(style["background-color"])
    if rgba is None:
        return None
    rgb = (rgba[0], rgba[1], rgba[2])
    if rgb == (255, 255, 255):
        return None
    return rgb


from ._gradients import color_at
from .cellart import VALID_IMAGE_METHODS, render_image_cells


def _format_text_for_marker(marker: MarkerBox, ascii_mode: bool) -> str:
    if ascii_mode and not marker.custom_content:
        replacement = _ASCII_BULLETS.get(marker.list_style_type)
        if replacement is not None:
            return replacement
    return marker.text


def _spaced_cells(text: str, letter: float, word: float, limit: int) -> str:
    """``text`` with ``letter`` empty cells after every cluster and ``word``
    more after every space; negative spacing adds none.

    Stops once the result is ``limit`` cells long: what lies past the grid's
    edge is never drawn, and a huge spacing must not build a huge string.
    """
    letter = int(min(max(0.0, letter), limit))
    word = int(min(max(0.0, word), limit))
    parts: list[str] = []
    length = 0
    for cluster in split_clusters(text):
        gap = letter + (word if cluster in (" ", "\xa0") else 0)
        parts.append(cluster + " " * gap)
        length += len(cluster) + gap
        if length >= limit:
            break
    return "".join(parts)


def _format_marker_fragment_text(
    frag_text: str, marker: MarkerBox, ascii_mode: bool
) -> str:
    if ascii_mode and not marker.custom_content:
        if marker.list_style_type == "disc":
            return frag_text.replace("•", "*")
        if marker.list_style_type == "circle":
            return frag_text.replace("◦", "o")
        if marker.list_style_type == "square":
            return frag_text.replace("▪", "+")
    return frag_text


def _has_quote_keyword(content: Any) -> bool:
    if isinstance(content, values.ContentWithAlt):
        content = content.items
    if not isinstance(content, tuple):
        return False
    for item in content:
        if isinstance(item, values.QuoteKeyword):
            return True
    return False


def _resolve_canvas_background(
    root: BlockBox, *, images: bool = False
) -> tuple[tuple[int, int, int] | None, BlockBox | None]:
    """Resolve canvas background per CSS Backgrounds 3 §2.11.2."""
    # ``opacity: 0`` on the root hides the canvas too; on ``body`` it does not.
    if root.style["opacity"] == 0:
        return None, None
    # With images drawn, an image on the root makes it the canvas's box too,
    # so that the colour of ``body`` stays on ``body``.
    image = images and any(
        item != "none" for item in root.style.get("background-image") or ()
    )
    if image or color_to_rgba(root.style["background-color"]) is not None:
        return _bg_color(root.style), root
    for child in root.children:
        if isinstance(child, BlockBox) and child.element is not None:
            el = child.element
            ns = getattr(el, "namespace_uri", _HTML_NAMESPACE)
            if (ns is None or ns == _HTML_NAMESPACE) and el.local_name == "body":
                if color_to_rgba(child.style["background-color"]) is not None:
                    return _bg_color(child.style), child
                break
    return None, None


def _dark_canvas_bg(box: BlockBox | None) -> tuple[int, int, int] | None:
    """The canvas of a dark used color scheme, under ``box``'s background.

    ``None`` is white here as everywhere: an author's white canvas stays it.
    """
    base = values.SYSTEM_COLORS["canvas"].dark
    under = (int(base.r), int(base.g), int(base.b))
    rgba = None if box is None else color_to_rgba(box.style["background-color"])
    if rgba is None:
        return under
    alpha = rgba[3]
    r, g, b = (
        (top * alpha + bottom * (255 - alpha) + 127) // 255
        for top, bottom in zip(rgba[:3], under, strict=True)
    )
    return None if (r, g, b) == (255, 255, 255) else (r, g, b)


def _is_blank_overflow(cell: Cell, fill: Cell) -> bool:
    """Whether ``cell`` past the requested width shows nothing but ``fill``."""
    return cell == fill or (
        cell.char == " "
        and cell.bg == fill.bg
        and not cell.underline
        and not cell.strike
        and not cell.reverse
    )


class _CellBudget:
    """The cells a grid may still allocate (``None`` for unlimited)."""

    __slots__ = ("remaining", "truncated")

    def __init__(self, remaining: int | None) -> None:
        self.remaining = remaining
        self.truncated = False


def _extend_row(
    row: list[Cell],
    krow: list[int],
    length: int,
    fill: Cell,
    budget: _CellBudget | None = None,
) -> int:
    """Pad ``row`` and its link keys with ``fill`` towards ``length``.

    Returns the row's new length, which is short of ``length`` when the
    budget ran out (the budget is then marked truncated).
    """
    missing = length - len(row)
    if missing > 0:
        if budget is not None and budget.remaining is not None:
            if missing > budget.remaining:
                missing = budget.remaining
                budget.truncated = True
            budget.remaining -= missing
        if missing > 0:
            row.extend([fill] * missing)
            krow.extend([0] * missing)
    return len(row)


def _is_wide(cell: Cell) -> bool:
    """Whether ``cell`` holds a wide character, with or without combining marks."""
    return cell.char != "" and char_cell_width(cell.char[0]) == 2


def _clear_wide_half(row: list[Cell], krow: list[int], idx: int) -> None:
    """If ``idx`` hits either half of a wide character, clear the partner half."""
    n = len(row)
    if idx < 0 or idx >= n:
        return
    if row[idx].char == "" and idx > 0 and _is_wide(row[idx - 1]):
        p = row[idx - 1]
        row[idx - 1] = Cell(" ", bg=p.bg)
        krow[idx - 1] = 0
    elif _is_wide(row[idx]) and idx + 1 < n and row[idx + 1].char == "":
        p = row[idx + 1]
        row[idx + 1] = Cell(" ", bg=p.bg)
        krow[idx + 1] = 0


def _draw_text(
    rows: list[list[Cell]],
    link_keys: list[list[int]],
    columns: int,
    row_idx: int,
    col_idx: int,
    text: str,
    fg_raw: tuple[int, int, int] | None,
    bg_override: tuple[int, int, int] | None,
    bold: bool,
    italic: bool,
    underline: bool,
    strike: bool,
    link_url: str | None,
    link_key: int,
    fill: Cell = DEFAULT_CELL,
    budget: _CellBudget | None = None,
    clip: tuple[int, int, int, int] | None = None,
) -> None:
    """Write ``text`` onto ``rows[row_idx]`` starting at ``col_idx``.

    ``columns`` is the grid's maximum width. A row shorter than the text
    grows on demand, padded with ``fill``, so only rows with overflowing
    content become wider than the requested width.
    """
    if row_idx < 0 or row_idx >= len(rows):
        return
    if clip is not None:
        clip_c0, clip_r0, clip_c1, clip_r1 = clip
        if row_idx < clip_r0 or row_idx >= clip_r1:
            return
        clip_c0 = max(clip_c0, 0)
        clip_c1 = min(clip_c1, columns)
    else:
        clip_c0, clip_c1 = 0, columns
    row = rows[row_idx]
    krow = link_keys[row_idx]
    c = col_idx
    for ch in text:
        w = char_cell_width(ch)
        if w == 0:
            # Combining mark attaches to previous non-continuation cell.
            prev_c = c - 1
            while prev_c >= 0 and prev_c < len(row) and row[prev_c].char == "":
                prev_c -= 1
            if clip_c0 <= prev_c < clip_c1 and 0 <= prev_c < len(row):
                prev = row[prev_c]
                row[prev_c] = Cell(
                    prev.char + ch,
                    prev.fg,
                    prev.bg,
                    prev.bold,
                    prev.italic,
                    prev.underline,
                    prev.strike,
                    prev.link,
                )
            continue

        if c >= clip_c1:
            break
        if w == 2 and c + 1 >= clip_c1:
            break

        if c >= clip_c0:
            if _extend_row(row, krow, c + w, fill, budget) < c + w:
                break
            if row[c].char == "" and c > 0:
                p = row[c - 1]
                row[c - 1] = Cell(" ", bg=p.bg)
                krow[c - 1] = 0
            if c + w < len(row) and row[c + w].char == "":
                p = row[c + w]
                row[c + w] = Cell(" ", bg=p.bg)
                krow[c + w] = 0
            cell_bg = bg_override if bg_override is not None else row[c].bg
            cell_fg = None if (fg_raw == (0, 0, 0) and cell_bg is None) else fg_raw
            row[c] = Cell(
                ch, cell_fg, cell_bg, bold, italic, underline, strike, link_url
            )
            krow[c] = link_key
            if w == 2:
                cell_bg2 = bg_override if bg_override is not None else row[c + 1].bg
                cell_fg2 = (
                    None if (fg_raw == (0, 0, 0) and cell_bg2 is None) else fg_raw
                )
                row[c + 1] = Cell(
                    "", cell_fg2, cell_bg2, bold, italic, underline, strike, link_url
                )
                krow[c + 1] = link_key
        c += w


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

_BOX_DRAW_MAP: dict[tuple[int, int, int, int], str] = {
    (0, 1, 0, 1): "─",
    (0, 1, 0, 0): "─",
    (0, 0, 0, 1): "─",
    (0, 2, 0, 2): "═",
    (0, 2, 0, 0): "═",
    (0, 0, 0, 2): "═",
    (1, 0, 1, 0): "│",
    (1, 0, 0, 0): "│",
    (0, 0, 1, 0): "│",
    (2, 0, 2, 0): "║",
    (2, 0, 0, 0): "║",
    (0, 0, 2, 0): "║",
    (0, 1, 1, 0): "┌",
    (0, 2, 2, 0): "╔",
    (0, 2, 1, 0): "╒",
    (0, 1, 2, 0): "╓",
    (0, 0, 1, 1): "┐",
    (0, 0, 2, 2): "╗",
    (0, 0, 1, 2): "╕",
    (0, 0, 2, 1): "╖",
    (1, 1, 0, 0): "└",
    (2, 2, 0, 0): "╚",
    (1, 2, 0, 0): "╘",
    (2, 1, 0, 0): "╙",
    (1, 0, 0, 1): "┘",
    (2, 0, 0, 2): "╝",
    (1, 0, 0, 2): "╛",
    (2, 0, 0, 1): "╜",
    (1, 1, 1, 0): "├",
    (2, 2, 2, 0): "╠",
    (1, 2, 1, 0): "╞",
    (2, 1, 2, 0): "╟",
    (1, 0, 1, 1): "┤",
    (2, 0, 2, 2): "╣",
    (1, 0, 1, 2): "╡",
    (2, 0, 2, 1): "╢",
    (0, 1, 1, 1): "┬",
    (0, 2, 2, 2): "╦",
    (0, 2, 1, 2): "╤",
    (0, 1, 2, 1): "╥",
    (1, 1, 0, 1): "┴",
    (2, 2, 0, 2): "╩",
    (1, 2, 0, 2): "╧",
    (2, 1, 0, 1): "╨",
    (1, 1, 1, 1): "┼",
    (2, 2, 2, 2): "╬",
    (1, 2, 1, 2): "╪",
    (2, 1, 2, 1): "╫",
}


def _cell_shift(matrix: Transform, box: Box, cw: int, ch: int) -> tuple[int, int]:
    """How many columns and rows ``matrix`` moves the centre of ``box``.

    Text mode moves a transformed box and never rotates or scales it.
    """
    rect = box.border_box
    x, y = rect.x + rect.width * 0.5, rect.y + rect.height * 0.5
    nx, ny = matrix.apply(x, y)
    return math.floor((nx - x) / cw + 0.5), math.floor((ny - y) / ch + 0.5)


def _moved_extent(
    root: StackingContext, cw: int, ch: int, work: _Work | None
) -> tuple[float, float]:
    """The right and bottom edges of the boxes that transforms move."""
    max_x = max_y = 0.0
    pending = [(root, 0, 0)]
    while pending:
        sc, dc, dr = pending.pop()
        if work is not None:
            work.tick()
        box = sc.box
        if is_transformed(box):
            matrix = box_matrix(box)
            if matrix is HIDDEN:
                continue
            if matrix is not None:
                more_c, more_r = _cell_shift(matrix, box, cw, ch)
                dc, dr = dc + more_c, dr + more_r
        if dc > 0 or dr > 0:
            rect = box.border_box
            max_x = max(max_x, rect.right + dc * cw)
            max_y = max(max_y, rect.bottom + dr * ch)
        for children in (sc.neg_children, sc.zero_children, sc.pos_children):
            pending.extend((child, dc, dr) for child in children)
    return max_x, max_y


def _box_draw_char(u: int, r: int, d: int, l: int, *, ascii_mode: bool) -> str:
    """Select the box-drawing glyph for arms ``(up, right, down, left)`` in ``{0, 1, 2}``."""
    if ascii_mode:
        if (u or d) and (r or l):
            return "+"
        if r or l:
            return "-"
        return "|"
    ch = _BOX_DRAW_MAP.get((u, r, d, l))
    if ch is not None:
        return ch
    # Normalize mixed single/double along the same axis to the dominant/light style.
    v = (
        2
        if (u == 2 and d == 2) or (u == 2 and d == 0) or (u == 0 and d == 2)
        else (1 if (u or d) else 0)
    )
    h = (
        2
        if (l == 2 and r == 2) or (l == 2 and r == 0) or (l == 0 and r == 2)
        else (1 if (l or r) else 0)
    )
    nu = v if u else 0
    nd = v if d else 0
    nl = h if l else 0
    nr = h if r else 0
    return _BOX_DRAW_MAP.get((nu, nr, nd, nl), "┼")


class TextBackend:
    """Render a :class:`~fastenough.renderer.page.Page` to a :class:`TextGrid`.

    ``overflow`` controls how lines that exceed ``columns`` are handled:

    - ``"grow"`` (default): widen the rows that need it to fit overflowing
      text and boxes (``grid.width >= grid.columns``).
    - ``"wrap"``: force-wrap overflowing text runs between grapheme clusters
      (including ``white-space: nowrap`` and ``pre``) so text stays within
      ``columns``; boxes with explicit widths wider than ``columns`` still
      widen the grid.

    Content left of column 0 (negative margins) is always clipped.

    ``max_rows``, ``max_width`` and ``max_cells`` bound the grid against
    hostile pages (a box declared ``1e9px`` tall or wide): rows past
    ``max_rows``, cells right of ``max_width`` and cells beyond a total of
    ``max_cells`` are not allocated, their content is dropped, and
    ``TextGrid.truncated`` is set. ``None`` lifts a limit.
    ``max_image_pixels`` bounds the pixels one render rasterizes (SVG
    images and background images); an SVG image past it stays blank, a
    background shows its colour only, and ``truncated`` is set.
    ``max_image_cells`` bounds the cells drawn as image art in one render
    (art costs far more per cell than text): image cells past it stay
    blank, still covered by their ``ImagePlacement``, and ``truncated`` is
    set.
    """

    __slots__ = (
        "_measurer",
        "ascii",
        "columns",
        "images",
        "max_cells",
        "max_image_cells",
        "max_image_pixels",
        "max_rows",
        "max_width",
        "overflow",
    )

    def __init__(
        self,
        columns: int = 80,
        ascii: bool = False,
        overflow: str = "grow",
        *,
        images: str | None = None,
        max_rows: int | None = 100_000,
        max_width: int | None = 10_000,
        max_cells: int | None = 10_000_000,
        max_image_cells: int | None = 100_000,
        max_image_pixels: int | None = 8_000_000,
    ) -> None:
        if overflow not in _VALID_OVERFLOWS:
            raise ValueError(
                f"Unknown overflow mode: {overflow!r} (expected 'grow' or 'wrap')"
            )
        img_method = ("ascii" if ascii else "halfblocks") if images is None else images
        if img_method not in VALID_IMAGE_METHODS:
            raise ValueError(f"Unknown images mode: {img_method!r}")
        if max_rows is not None and max_rows < 1:
            raise ValueError(f"max_rows must be >= 1 or None, got {max_rows!r}")
        if max_width is not None and max_width < 1:
            raise ValueError(f"max_width must be >= 1 or None, got {max_width!r}")
        if max_cells is not None and max_cells < 1:
            raise ValueError(f"max_cells must be >= 1 or None, got {max_cells!r}")
        self.columns = columns
        self.ascii = ascii
        self.overflow = overflow
        self.images = img_method
        self.max_rows = max_rows
        self.max_width = max_width
        if max_image_cells is not None and max_image_cells < 0:
            raise ValueError(
                f"max_image_cells must be >= 0 or None, got {max_image_cells!r}"
            )
        if max_image_pixels is not None and max_image_pixels < 0:
            raise ValueError(
                f"max_image_pixels must be >= 0 or None, got {max_image_pixels!r}"
            )
        self.max_image_pixels = max_image_pixels
        self.max_cells = max_cells
        self.max_image_cells = max_image_cells
        self._measurer = CellMeasurer(ascii=ascii)

    def render(self, page: Page, *, detach: bool = False) -> TextGrid:
        """Lay out ``page`` at ``columns * 8`` CSS px and build a :class:`TextGrid`.

        ``position: fixed`` and ``sticky`` boxes are where they are at scroll 0.
        With ``detach`` they are left out of the rows of a grid that has any,
        and its ``scrolled(scroll_x, scroll_y, start, stop)`` gives the grid
        with rows ``start`` to ``stop`` as they are at that scroll position
        (CSS pixels), those boxes over everything else.
        """
        cw = self._measurer.cell_width
        root = page._layout_internal(
            width=self.columns * cw,
            measurer=self._measurer,
            force_wrap=(self.overflow == "wrap"),
            load_images=(self.images != "alt"),
        )
        with _work(page._reporter, "paint", page.url) as work:
            return self._draw_grid(page, root, work, detach)

    def _draw_grid(
        self, page: Page, root: BlockBox, work: _Work | None, detach: bool = False
    ) -> TextGrid:
        """Draw the laid-out ``root``: what :meth:`render` reports as ``paint``."""
        cw = self._measurer.cell_width
        ch = self._measurer.cell_height

        # Iterative pre-order pass 1: find total row count and actual grid width.
        max_y = 0.0
        max_x = 0.0
        if not root.has_stacking and not root.has_abs_pos:
            stack: list[Any] = [root]
            while stack:
                entry = stack.pop()
                if work is not None:
                    work.tick()
                if type(entry) is tuple:
                    box, cx0, cy0, cx1, cy1 = entry
                    if isinstance(box, InlineBox):
                        for child in box.children:
                            if child.is_float or (
                                isinstance(child, InlineBox) and child.has_paint_float
                            ):
                                stack.append((child, cx0, cy0, cx1, cy1))
                        continue
                    bb = box.border_box
                    if not (
                        (cx0 is not None and bb.right <= cx0)
                        or (cx1 is not None and bb.x >= cx1)
                        or (cy0 is not None and bb.bottom <= cy0)
                        or (cy1 is not None and bb.y >= cy1)
                    ):
                        max_x = max(
                            max_x, min(bb.right, cx1) if cx1 is not None else bb.right
                        )
                        max_y = max(
                            max_y, min(bb.bottom, cy1) if cy1 is not None else bb.bottom
                        )
                    if isinstance(box, BlockBox):
                        mask = box.overflow_clip
                        ncx0, ncy0, ncx1, ncy1 = cx0, cy0, cx1, cy1
                        if mask:
                            pb = box.padding_box
                            if mask & 1:
                                ncx0 = pb.x if ncx0 is None else max(ncx0, pb.x)
                                ncx1 = pb.right if ncx1 is None else min(ncx1, pb.right)
                            if mask & 2:
                                ncy0 = pb.y if ncy0 is None else max(ncy0, pb.y)
                                ncy1 = (
                                    pb.bottom if ncy1 is None else min(ncy1, pb.bottom)
                                )

                        for line in box.lines:
                            if work is not None:
                                work.tick()
                            lr = line.rect
                            if not (
                                (ncx0 is not None and lr.right <= ncx0)
                                or (ncx1 is not None and lr.x >= ncx1)
                                or (ncy0 is not None and lr.bottom <= ncy0)
                                or (ncy1 is not None and lr.y >= ncy1)
                            ):
                                max_x = max(
                                    max_x,
                                    min(lr.right, ncx1)
                                    if ncx1 is not None
                                    else lr.right,
                                )
                                max_y = max(
                                    max_y,
                                    min(lr.bottom, ncy1)
                                    if ncy1 is not None
                                    else lr.bottom,
                                )
                            for frag in line.fragments:
                                fr = frag.rect
                                if not (
                                    (ncx0 is not None and fr.right <= ncx0)
                                    or (ncx1 is not None and fr.x >= ncx1)
                                    or (ncy0 is not None and fr.bottom <= ncy0)
                                    or (ncy1 is not None and fr.y >= ncy1)
                                ):
                                    max_x = max(
                                        max_x,
                                        min(fr.right, ncx1)
                                        if ncx1 is not None
                                        else fr.right,
                                    )
                                if (
                                    isinstance(frag.box, BlockBox)
                                    and frag.box.is_inline_block
                                ):
                                    stack.append((frag.box, ncx0, ncy0, ncx1, ncy1))
                        if box.marker is not None and box.marker.is_outside:
                            mb = box.marker.border_box
                            if not (
                                (ncx0 is not None and mb.right <= ncx0)
                                or (ncx1 is not None and mb.x >= ncx1)
                                or (ncy0 is not None and mb.bottom <= ncy0)
                                or (ncy1 is not None and mb.y >= ncy1)
                            ):
                                max_x = max(
                                    max_x,
                                    min(mb.right, ncx1)
                                    if ncx1 is not None
                                    else mb.right,
                                )
                                max_y = max(
                                    max_y,
                                    min(mb.bottom, ncy1)
                                    if ncy1 is not None
                                    else mb.bottom,
                                )
                        for child in box.children:
                            if (
                                (
                                    isinstance(child, BlockBox)
                                    and not child.is_inline_block
                                )
                                or (isinstance(child, ReplacedBox) and child.is_block)
                                or (
                                    isinstance(child, InlineBox)
                                    and child.has_paint_float
                                )
                            ):
                                stack.append((child, ncx0, ncy0, ncx1, ncy1))
                else:
                    box = entry
                    if isinstance(box, InlineBox):
                        for child in box.children:
                            if child.is_float or (
                                isinstance(child, InlineBox) and child.has_paint_float
                            ):
                                stack.append(child)
                        continue
                    if isinstance(box, BlockBox) and box.overflow_clip:
                        stack.append((box, None, None, None, None))
                        continue
                    bb = box.border_box
                    max_x = max(max_x, bb.right)
                    max_y = max(max_y, bb.bottom)
                    if isinstance(box, BlockBox):
                        for line in box.lines:
                            if work is not None:
                                work.tick()
                            lr = line.rect
                            max_x = max(max_x, lr.right)
                            max_y = max(max_y, lr.bottom)
                            for frag in line.fragments:
                                fr = frag.rect
                                max_x = max(max_x, fr.right)
                                if (
                                    isinstance(frag.box, BlockBox)
                                    and frag.box.is_inline_block
                                ):
                                    stack.append(frag.box)
                        if box.marker is not None and box.marker.is_outside:
                            mb = box.marker.border_box
                            max_x = max(max_x, mb.right)
                            max_y = max(max_y, mb.bottom)
                        for child in box.children:
                            if (
                                (
                                    isinstance(child, BlockBox)
                                    and not child.is_inline_block
                                )
                                or (isinstance(child, ReplacedBox) and child.is_block)
                                or (
                                    isinstance(child, InlineBox)
                                    and child.has_paint_float
                                )
                            ):
                                stack.append(child)
        else:
            vp_w = self.columns * cw
            vp_h = self._measurer.snap_block(page.viewport_height)
            pstack: list[
                tuple[Box, float | None, float | None, float | None, float | None]
            ] = [(root, None, None, None, None)]
            while pstack:
                if work is not None:
                    work.tick()
                box, cx0, cy0, cx1, cy1 = pstack.pop()
                if box.is_abs_pos:
                    pc = box.paint_clip
                    cx0, cy0, cx1, cy1 = (
                        pc if pc is not None else (None, None, None, None)
                    )
                    if box.style["position"] == "fixed":
                        cx0 = 0.0 if cx0 is None else max(cx0, 0.0)
                        cy0 = 0.0 if cy0 is None else max(cy0, 0.0)
                        cx1 = vp_w if cx1 is None else min(cx1, vp_w)
                        cy1 = vp_h if cy1 is None else min(cy1, vp_h)
                if isinstance(box, InlineBox):
                    for child in box.children:
                        if child.out_of_flow or (
                            isinstance(child, InlineBox)
                            and (child.has_paint_float or child.has_abs_pos)
                        ):
                            pstack.append((child, cx0, cy0, cx1, cy1))
                    continue
                bb = box.border_box
                if (
                    bb.right > 0.0
                    and bb.bottom > 0.0
                    and not (
                        (cx0 is not None and bb.right <= cx0)
                        or (cx1 is not None and bb.x >= cx1)
                        or (cy0 is not None and bb.bottom <= cy0)
                        or (cy1 is not None and bb.y >= cy1)
                    )
                ):
                    max_x = max(
                        max_x, min(bb.right, cx1) if cx1 is not None else bb.right
                    )
                    max_y = max(
                        max_y, min(bb.bottom, cy1) if cy1 is not None else bb.bottom
                    )
                if isinstance(box, BlockBox):
                    ncx0, ncy0, ncx1, ncy1 = cx0, cy0, cx1, cy1
                    mask = box.overflow_clip
                    if mask:
                        pb = box.padding_box
                        if mask & 1:
                            ncx0 = pb.x if ncx0 is None else max(ncx0, pb.x)
                            ncx1 = pb.right if ncx1 is None else min(ncx1, pb.right)
                        if mask & 2:
                            ncy0 = pb.y if ncy0 is None else max(ncy0, pb.y)
                            ncy1 = pb.bottom if ncy1 is None else min(ncy1, pb.bottom)
                    for line in box.lines:
                        if work is not None:
                            work.tick()
                        lr = line.rect
                        if (
                            lr.right > 0.0
                            and lr.bottom > 0.0
                            and not (
                                (ncx0 is not None and lr.right <= ncx0)
                                or (ncx1 is not None and lr.x >= ncx1)
                                or (ncy0 is not None and lr.bottom <= ncy0)
                                or (ncy1 is not None and lr.y >= ncy1)
                            )
                        ):
                            max_x = max(
                                max_x,
                                min(lr.right, ncx1) if ncx1 is not None else lr.right,
                            )
                            max_y = max(
                                max_y,
                                min(lr.bottom, ncy1) if ncy1 is not None else lr.bottom,
                            )
                        for frag in line.fragments:
                            fr = frag.rect
                            if (
                                fr.right > 0.0
                                and fr.bottom > 0.0
                                and not (
                                    (ncx0 is not None and fr.right <= ncx0)
                                    or (ncx1 is not None and fr.x >= ncx1)
                                    or (ncy0 is not None and fr.bottom <= ncy0)
                                    or (ncy1 is not None and fr.y >= ncy1)
                                )
                            ):
                                max_x = max(
                                    max_x,
                                    min(fr.right, ncx1)
                                    if ncx1 is not None
                                    else fr.right,
                                )
                                max_y = max(
                                    max_y,
                                    min(fr.bottom, ncy1)
                                    if ncy1 is not None
                                    else fr.bottom,
                                )
                            if (
                                isinstance(frag.box, BlockBox)
                                and frag.box.is_inline_block
                            ):
                                pstack.append((frag.box, ncx0, ncy0, ncx1, ncy1))
                            elif isinstance(frag.box, ReplacedBox):
                                rbb = frag.box.border_box
                                if (
                                    rbb.right > 0.0
                                    and rbb.bottom > 0.0
                                    and not (
                                        (ncx0 is not None and rbb.right <= ncx0)
                                        or (ncx1 is not None and rbb.x >= ncx1)
                                        or (ncy0 is not None and rbb.bottom <= ncy0)
                                        or (ncy1 is not None and rbb.y >= ncy1)
                                    )
                                ):
                                    max_x = max(
                                        max_x,
                                        min(rbb.right, ncx1)
                                        if ncx1 is not None
                                        else rbb.right,
                                    )
                                    max_y = max(
                                        max_y,
                                        min(rbb.bottom, ncy1)
                                        if ncy1 is not None
                                        else rbb.bottom,
                                    )
                        for ibf in line.inline_boxes:
                            ir = ibf.rect
                            if (
                                ir.right > 0.0
                                and ir.bottom > 0.0
                                and not (
                                    (ncx0 is not None and ir.right <= ncx0)
                                    or (ncx1 is not None and ir.x >= ncx1)
                                    or (ncy0 is not None and ir.bottom <= ncy0)
                                    or (ncy1 is not None and ir.y >= ncy1)
                                )
                            ):
                                max_x = max(
                                    max_x,
                                    min(ir.right, ncx1)
                                    if ncx1 is not None
                                    else ir.right,
                                )
                                max_y = max(
                                    max_y,
                                    min(ir.bottom, ncy1)
                                    if ncy1 is not None
                                    else ir.bottom,
                                )
                    if box.marker is not None and box.marker.is_outside:
                        mb = box.marker.border_box
                        if (
                            mb.right > 0.0
                            and mb.bottom > 0.0
                            and not (
                                (ncx0 is not None and mb.right <= ncx0)
                                or (ncx1 is not None and mb.x >= ncx1)
                                or (ncy0 is not None and mb.bottom <= ncy0)
                                or (ncy1 is not None and mb.y >= ncy1)
                            )
                        ):
                            max_x = max(
                                max_x,
                                min(mb.right, ncx1) if ncx1 is not None else mb.right,
                            )
                            max_y = max(
                                max_y,
                                min(mb.bottom, ncy1) if ncy1 is not None else mb.bottom,
                            )
                    for child in box.children:
                        if (
                            (isinstance(child, BlockBox) and not child.is_inline_block)
                            or (isinstance(child, ReplacedBox) and child.is_block)
                            or (
                                isinstance(child, InlineBox)
                                and (child.has_paint_float or child.has_abs_pos)
                            )
                        ):
                            pstack.append((child, ncx0, ncy0, ncx1, ncy1))

        root_sc = None
        if (
            root.has_stacking
            or root.style["position"] != "static"
            or has_transform(root.style)
        ):
            root_sc = build_stacking_tree(root)
            moved_x, moved_y = _moved_extent(root_sc, cw, ch, work)
            max_x, max_y = max(max_x, moved_x), max(max_y, moved_y)

        raw_rows = max(1, int((max_y + ch - 1e-6) // ch))
        raw_width = max(self.columns, int((max_x + cw - 1e-6) // cw))
        num_rows = (
            min(raw_rows, self.max_rows) if self.max_rows is not None else raw_rows
        )
        grid_width = (
            min(raw_width, self.max_width) if self.max_width is not None else raw_width
        )
        truncated = (
            raw_rows > num_rows
            or raw_width > grid_width
            or (self.max_width is not None and self.columns > self.max_width)
        )
        canvas_bg, skip_bg_box = _resolve_canvas_background(
            root, images=self.images not in ("alt", "none")
        )
        if root.dark:
            canvas_bg = _dark_canvas_bg(skip_bg_box)
        default_cell = Cell(bg=canvas_bg) if canvas_bg is not None else DEFAULT_CELL
        # Rows start at the requested width and grow only where content
        # overflows (``_extend_row``), so one wide line does not make every
        # row wide: memory stays proportional to the content, not to
        # rows x widest line.
        cols = min(self.columns, grid_width)
        # The row and width limits multiply (100,000 rows of 10,000 cells is
        # a billion cells), so a total cell budget bounds the grid as well:
        # the rows allocated up front come out of it first, and rows that
        # grow past ``columns`` take the rest.
        budget = _CellBudget(self.max_cells)
        if self.max_cells is not None:
            fitting_rows = max(1, self.max_cells // max(1, cols))
            if num_rows > fitting_rows:
                num_rows = fitting_rows
                truncated = True
            budget.remaining = max(0, self.max_cells - num_rows * cols)
        rows: list[list[Cell]] = [[default_cell] * cols for _ in range(num_rows)]
        link_keys: list[list[int]] = [[0] * cols for _ in range(num_rows)]
        touched_rows = bytearray(num_rows)
        link_urls: dict[int, str] = {}
        link_key_map: dict[int, int] = {}
        placements: list[ImagePlacement] = []
        animated: list[AnimatedCells] = []
        image_budget = _CellBudget(self.max_image_cells)
        pixel_budget = PixelBudget(self.max_image_pixels)
        svg_rasters = SvgRasters(pixel_budget, work)
        art_method = (
            "ascii"
            if (self.ascii and self.images not in ("ascii", "alt", "none"))
            else self.images
        )

        # What transforms move the box being painted by, in cells.
        sdc = sdr = 0

        backgrounds = None
        if self.images not in ("alt", "none"):
            backgrounds = Backgrounds(
                page, root, cols, (cw, ch), art_method, pixel_budget, work
            )

        def _paint_background(
            box: BlockBox,
            clip: tuple[int, int, int, int],
            *,
            opaque_over: bool = False,
            canvas: bool = False,
        ) -> None:
            assert backgrounds is not None
            backgrounds.paint(
                box,
                clip,
                (sdc, sdr),
                rows,
                link_keys,
                lambda r, end: _extend_row(
                    rows[r], link_keys[r], end, default_cell, budget
                ),
                opaque_over=opaque_over,
                canvas=canvas,
            )

        if backgrounds is not None and backgrounds.canvas_box is not None:
            _paint_background(
                backgrounds.canvas_box, (0, 0, cols, num_rows), canvas=True
            )

        def _link_for_element(
            el: Any,
            inherited_key: int,
            inherited_url: str | None,
        ) -> tuple[int, str | None]:
            if el is not None and getattr(el, "local_name", None) == "a":
                href = el.get_attribute("href")
                if href is not None:
                    eid = id(el)
                    lkey = link_key_map.get(eid)
                    if lkey is None:
                        lkey = len(link_key_map) + 1
                        link_key_map[eid] = lkey
                        link_urls[lkey] = resolve_url(page.base_url, href)
                    return lkey, link_urls[lkey]
            return inherited_key, inherited_url

        def _draw_replaced(
            rbox: ReplacedBox,
            lkey: int,
            lurl: str | None,
            clip: tuple[int, int, int, int],
        ) -> None:
            if rbox.style["visibility"] != "visible":
                return
            if self.images in ("alt", "none"):
                return
            image = rbox.image
            svg = rbox.svg_image
            if image is None and svg is None:
                return
            cbox = rbox.content_box
            # object-fit / object-position, as the raster backend paints it.
            dest, needs_clip = compute_image_draw_rect(cbox, rbox.natural, rbox.style)
            # The image's full cell box, which may extend far past the grid.
            fc0 = round(dest.x / cw) + sdc
            fr0 = round(dest.y / ch) + sdr
            full_cols = (round(dest.right / cw) + sdc) - fc0
            full_rows = (round(dest.bottom / ch) + sdr) - fr0
            if full_cols <= 0 or full_rows <= 0:
                return
            # Visible cells: clipped to the content box when object-fit
            # overflows it, to the active overflow clip, and to the grid.
            c0 = max(clip[0], fc0)
            r0 = max(clip[1], fr0)
            c1 = min(clip[2], fc0 + full_cols)
            r1 = min(clip[3], fr0 + full_rows)
            if needs_clip:
                c0 = max(c0, (round(cbox.x / cw) + sdc))
                r0 = max(r0, (round(cbox.y / ch) + sdr))
                c1 = min(c1, (round(cbox.right / cw) + sdc))
                r1 = min(r1, (round(cbox.bottom / ch) + sdr))
            if c1 <= c0 or r1 <= r0:
                return
            for rr in range(r0, r1):
                reached = _extend_row(rows[rr], link_keys[rr], c1, default_cell, budget)
                c1 = min(c1, reached)
            vis_cols = c1 - c0
            vis_rows = r1 - r0
            if vis_cols <= 0:
                return
            off_c, off_r = c0 - fc0, r0 - fr0
            if image is None:
                drawn = svg_rasters.raster(
                    svg,
                    dest,
                    (full_cols, full_rows),
                    (off_c, off_r, vis_cols, vis_rows),
                )
                if drawn is None:
                    return
                image, (full_cols, full_rows), (off_c, off_r) = drawn
            # The part of the image those cells show, in image pixels.
            sx = image.width / full_cols
            sy = image.height / full_rows
            source = Rect(off_c * sx, off_r * sy, vis_cols * sx, vis_rows * sy)
            placements.append(ImagePlacement(r0, c0, vis_rows, vis_cols, image, source))
            animating = isinstance(image, AnimatedImage) and art_method not in (
                "alt",
                "none",
            )
            for rr in range(r0, r1):
                touched_rows[rr] = 1
            # Art costs far more per cell than text: draw at most the image
            # budget's worth of rows, leaving the rest blank.
            art_rows_n = vis_rows
            if image_budget.remaining is not None:
                art_rows_n = min(vis_rows, image_budget.remaining // vis_cols)
                image_budget.remaining -= art_rows_n * vis_cols
                if art_rows_n < vis_rows:
                    image_budget.truncated = True
            if art_rows_n <= 0:
                return
            art_rows = render_image_cells(
                image,
                full_cols,
                full_rows,
                method=art_method,
                background=canvas_bg if root.dark else None,
                color=True,
                link=lurl,
                window=(off_c, off_r, vis_cols, art_rows_n),
                tick=None if work is None else work.step,
            )
            if animating:
                under = [
                    [rows[r0 + dr][c0 + dc].bg for dc in range(len(art_row))]
                    for dr, art_row in enumerate(art_rows)
                ]
            for dr, art_row in enumerate(art_rows):
                rr = r0 + dr
                grid_row = rows[rr]
                key_row = link_keys[rr]
                for dc, cell in enumerate(art_row):
                    cc = c0 + dc
                    prev = grid_row[cc]
                    bg = cell.bg if cell.bg is not None else prev.bg
                    grid_row[cc] = Cell(
                        cell.char,
                        cell.fg,
                        bg,
                        cell.bold,
                        cell.italic,
                        cell.underline,
                        cell.strike,
                        cell.link,
                    )
                    key_row[cc] = lkey
            if animating:
                animated.append(
                    AnimatedCells(
                        image,
                        r0,
                        c0,
                        (full_cols, full_rows),
                        (c0 - fc0, r0 - fr0, vis_cols, art_rows_n),
                        art_method,
                        lurl,
                        under,
                        [
                            rows[r0 + dr][c0 : c0 + vis_cols]
                            for dr in range(len(art_rows))
                        ],
                        image.shown,
                    )
                )

        def _intersect_cell_clip(
            clip: tuple[int, int, int, int], box: BlockBox
        ) -> tuple[int, int, int, int]:
            mask = box.overflow_clip
            if mask == 0:
                return clip
            pb = box.padding_box
            c0, r0, c1, r1 = clip
            if mask & 1:
                c0 = max(c0, (round(pb.x / cw) + sdc))
                c1 = min(c1, (round(pb.right / cw) + sdc))
            if mask & 2:
                r0 = max(r0, (round(pb.y / ch) + sdr))
                r1 = min(r1, (round(pb.bottom / ch) + sdr))
            return (c0, r0, max(c0, c1), max(r0, r1))

        fg_cache: dict[int, tuple[int, int, int] | None] = {}
        bg_cache: dict[int, tuple[int, int, int] | None] = {}

        def _cached_fg(style: Mapping[str, Any]) -> tuple[int, int, int] | None:
            sid = id(style)
            if sid not in fg_cache:
                fg_cache[sid] = _raw_fg_color(style)
            return fg_cache[sid]

        clipped: dict[int, tuple[int, int, int]] | None = None

        def _transparent_text_color(line: Any, frag: Any) -> tuple | None:
            """For transparent text on a background clipped to it."""
            nonlocal clipped
            if clipped is None:
                clipped = _clipped_text_colors(root)
            for anc in reversed(frag.ancestors):
                color = clipped.get(id(anc))
                if color is not None:
                    return color
            return clipped.get(id(line))

        def _cached_bg(style: Mapping[str, Any]) -> tuple[int, int, int] | None:
            sid = id(style)
            if sid not in bg_cache:
                bg_cache[sid] = _bg_color(style)
            return bg_cache[sid]

        control_areas: dict[int, tuple[int, int, int, int, int, int]] = {}

        def _paint_box_lines(
            box: BlockBox,
            line_idx: int,
            frag_idx: int,
            cur_ul: bool,
            cur_st: bool,
            cur_lkey: int,
            cur_lurl: str | None,
            child_clip: tuple[int, int, int, int],
            *,
            skip_stacking: bool = False,
            only_inline: InlineBox | None = None,
            line_indices: list[int] | None = None,
        ) -> None:
            lines = box.lines
            n_lines = len(line_indices) if line_indices is not None else len(lines)
            clip_c0, clip_r0, clip_c1, clip_r1 = child_clip
            if (
                box.__class__ is ControlBox
                and box.kind in EDITABLE_KINDS
                and box.style["visibility"] == "visible"
            ):
                content = box.content_box
                control_areas[id(box)] = (
                    max(clip_c0, round(content.x / cw) + sdc),
                    max(clip_r0, round(content.y / ch) + sdr),
                    min(clip_c1, round(content.right / cw) + sdc),
                    min(clip_r1, round(content.bottom / ch) + sdr),
                    sdc,
                    sdr,
                )
            while line_idx < n_lines:
                if work is not None:
                    work.tick()
                actual_line_idx = (
                    line_indices[line_idx] if line_indices is not None else line_idx
                )
                line = lines[actual_line_idx]
                if frag_idx == 0 and line.inline_boxes:
                    for ibf in line.inline_boxes:
                        if (
                            skip_stacking
                            and inline_owners.get(id(ibf.box)) is not only_inline
                        ):
                            continue
                        if ibf.rect.width <= 0 or ibf.rect.height <= 0:
                            continue
                        r = (round(ibf.baseline / ch) + sdr) - 1
                        c0 = max(clip_c0, (round(ibf.rect.x / cw) + sdc))
                        c1 = min(clip_c1, (round(ibf.rect.right / cw) + sdc))
                        if not (clip_r0 <= r < clip_r1 and c1 > c0):
                            continue
                        if skip_stacking:
                            rgba = color_to_rgba(ibf.box.style["background-color"])
                            if (
                                rgba is None
                                or ibf.box.style["background-clip"][-1] == "text"
                            ):
                                continue
                            if rgba[3] == 255:
                                rgb = (rgba[0], rgba[1], rgba[2])
                                ib_bg_cell = Cell(
                                    bg=None if rgb == (255, 255, 255) else rgb
                                )
                                row = rows[r]
                                krow = link_keys[r]
                                c1 = min(
                                    c1,
                                    _extend_row(row, krow, c1, default_cell, budget),
                                )
                                if c1 > c0:
                                    if touched_rows[r]:
                                        _clear_wide_half(row, krow, c0)
                                        _clear_wide_half(row, krow, c1 - 1)
                                        row[c0:c1] = [ib_bg_cell] * (c1 - c0)
                                        krow[c0:c1] = [0] * (c1 - c0)
                                    else:
                                        row[c0:c1] = [ib_bg_cell] * (c1 - c0)
                                continue
                        ib_bg = _cached_bg(ibf.box.style)
                        if ib_bg is None:
                            continue
                        touched_rows[r] = 1
                        row = rows[r]
                        c1 = min(
                            c1,
                            _extend_row(row, link_keys[r], c1, default_cell, budget),
                        )
                        for c in range(c0, c1):
                            prev = row[c]
                            row[c] = Cell(
                                prev.char,
                                prev.fg,
                                ib_bg,
                                prev.bold,
                                prev.italic,
                                prev.underline,
                                prev.strike,
                                prev.link,
                            )

                frags = (
                    line.fragments
                    if line.ellipsis is None
                    else painted_fragments(line, self._measurer, ascii=self.ascii)
                )
                n_frags = len(frags)
                while frag_idx < n_frags:
                    frag = frags[frag_idx]
                    if skip_stacking:
                        frag_owner = (
                            inline_owners.get(id(frag.ancestors[-1]))
                            if frag.ancestors
                            else None
                        )
                        if frag_owner is not only_inline:
                            frag_idx += 1
                            continue
                    fr = frag.rect
                    r = (round(frag.baseline / ch) + sdr) - 1
                    c = round(fr.x / cw) + sdc
                    fstyle = frag.style
                    fg_raw = _cached_fg(fstyle)
                    if fg_raw is None:
                        fg_raw = _transparent_text_color(line, frag)
                    bold = fstyle["font-weight"] >= 600
                    italic = fstyle["font-style"] in ("italic", "oblique")
                    frag_ul = cur_ul
                    frag_st = cur_st
                    frag_lkey = cur_lkey
                    frag_lurl = cur_lurl
                    frag_bg: tuple[int, int, int] | None = None

                    if frag.ancestors:
                        for anc in frag.ancestors:
                            astyle = anc.style
                            adecor = astyle["text-decoration-line"]
                            if adecor:
                                if "underline" in adecor:
                                    frag_ul = True
                                if "line-through" in adecor:
                                    frag_st = True
                            abg = _cached_bg(astyle)
                            if abg is not None and astyle["visibility"] == "visible":
                                frag_bg = abg
                            ael = anc.element
                            if ael is not None:
                                frag_lkey, frag_lurl = _link_for_element(
                                    ael, frag_lkey, frag_lurl
                                )

                    fdecor = fstyle["text-decoration-line"]
                    if fdecor:
                        if "underline" in fdecor:
                            frag_ul = True
                        if "line-through" in fdecor:
                            frag_st = True
                    fbg = _cached_bg(fstyle)
                    if fbg is not None:
                        frag_bg = fbg
                    fel = frag.box.element
                    if fel is not None:
                        frag_lkey, frag_lurl = _link_for_element(
                            fel, frag_lkey, frag_lurl
                        )

                    fbox = frag.box
                    if isinstance(fbox, ReplacedBox):
                        if not (skip_stacking and is_stacking_participant(fbox)):
                            _draw_replaced(fbox, frag_lkey, frag_lurl, child_clip)
                        frag_idx += 1
                        continue

                    if isinstance(fbox, BlockBox) and fbox.is_inline_block:
                        if skip_stacking and is_stacking_participant(fbox):
                            frag_idx += 1
                            continue
                        paint_stack.append(
                            (
                                "lines",
                                box,
                                line_idx,
                                frag_idx + 1,
                                cur_ul,
                                cur_st,
                                cur_lkey,
                                cur_lurl,
                                child_clip,
                                only_inline,
                                line_indices,
                            )
                        )
                        paint_stack.append(
                            (
                                "subtree",
                                fbox,
                                False,
                                False,
                                frag_lkey,
                                frag_lurl,
                                child_clip,
                            )
                        )
                        return

                    if fstyle["visibility"] != "visible":
                        frag_idx += 1
                        continue

                    if clip_r0 <= r < clip_r1:
                        touched_rows[r] = 1
                    if frag.text == "\t":
                        tab_cols = max(0, round(fr.width / cw))
                        text = " " * tab_cols
                    elif isinstance(fbox, MarkerBox):
                        text = _format_marker_fragment_text(frag.text, fbox, self.ascii)
                    else:
                        text = frag.text
                        if (
                            self.ascii
                            and fstyle["quotes"] == "auto"
                            and _has_quote_keyword(fstyle["content"])
                        ):
                            text = text.translate(_ASCII_QUOTES_TRANS)
                        letter, word = text_spacing(fstyle, self._measurer)
                        if letter or word:
                            text = _spaced_cells(
                                text, letter // cw, word // cw, max(0, grid_width - c)
                            )

                    _draw_text(
                        rows,
                        link_keys,
                        grid_width,
                        r,
                        c,
                        text,
                        fg_raw,
                        frag_bg,
                        bold,
                        italic,
                        frag_ul,
                        frag_st,
                        frag_lurl,
                        frag_lkey,
                        fill=default_cell,
                        budget=budget,
                        clip=child_clip,
                    )
                    frag_idx += 1

                line_idx += 1
                frag_idx = 0

        def _fill_block_bg(
            box: BlockBox,
            clip: tuple[int, int, int, int],
            *,
            overlap_opaque: bool = False,
        ) -> None:
            # Text mode draws no mask: a masked box with nothing in it is an
            # icon, and its background without the shape would be a block.
            if has_mask(box.style) and not box.children:
                return
            if box is not skip_bg_box:
                _fill_block_color(box, clip, overlap_opaque=overlap_opaque)
                if backgrounds is not None:
                    backgrounds.cover(box, clip, (sdc, sdr), rows)
            if backgrounds is not None:
                _paint_background(box, clip, opaque_over=overlap_opaque)

        def _fill_block_color(
            box: BlockBox,
            clip: tuple[int, int, int, int],
            *,
            overlap_opaque: bool = False,
        ) -> None:
            if overlap_opaque:
                rgba = color_to_rgba(box.style["background-color"])
                if rgba is None or box.style["background-clip"][-1] == "text":
                    return
                if rgba[3] == 255:
                    pb = box.padding_box
                    if pb.width <= 0 or pb.height <= 0:
                        return
                    c0 = max(clip[0], (round(pb.x / cw) + sdc))
                    c1 = min(clip[2], (round(pb.right / cw) + sdc))
                    r0 = max(clip[1], (round(pb.y / ch) + sdr))
                    r1 = min(clip[3], (round(pb.bottom / ch) + sdr))
                    if c1 > c0 and r1 > r0:
                        rgb = (rgba[0], rgba[1], rgba[2])
                        bg = None if rgb == (255, 255, 255) else rgb
                        bg_cell = Cell(bg=bg)
                        for r in range(r0, r1):
                            row = rows[r]
                            krow = link_keys[r]
                            c1 = min(
                                c1,
                                _extend_row(row, krow, c1, default_cell, budget),
                            )
                            if c1 <= c0:
                                continue
                            if touched_rows[r]:
                                _clear_wide_half(row, krow, c0)
                                _clear_wide_half(row, krow, c1 - 1)
                                row[c0:c1] = [bg_cell] * (c1 - c0)
                                krow[c0:c1] = [0] * (c1 - c0)
                            else:
                                row[c0:c1] = [bg_cell] * (c1 - c0)
                    return

            bg = _cached_bg(box.style)
            if (
                bg is not None
                and box.border_box.width > 0
                and box.border_box.height > 0
            ):
                c0 = max(clip[0], (round(box.border_box.x / cw) + sdc))
                c1 = min(clip[2], (round(box.border_box.right / cw) + sdc))
                r0 = max(clip[1], (round(box.border_box.y / ch) + sdr))
                r1 = min(clip[3], (round(box.border_box.bottom / ch) + sdr))
                if c1 > c0 and r1 > r0:
                    bg_cell = Cell(bg=bg)
                    for r in range(r0, r1):
                        row = rows[r]
                        c1 = min(
                            c1,
                            _extend_row(row, link_keys[r], c1, default_cell, budget),
                        )
                        if c1 <= c0:
                            continue
                        if not touched_rows[r]:
                            row[c0:c1] = [bg_cell] * (c1 - c0)
                        else:
                            for c in range(c0, c1):
                                prev = row[c]
                                row[c] = Cell(
                                    prev.char,
                                    prev.fg,
                                    bg,
                                    prev.bold,
                                    prev.italic,
                                    prev.underline,
                                    prev.strike,
                                    prev.link,
                                )

        def _fill_rect_bg(
            rx0: float,
            ry0: float,
            rx1: float,
            ry1: float,
            bg: tuple[int, int, int] | None,
            clip: tuple[int, int, int, int],
        ) -> None:
            if bg is None or rx1 <= rx0 or ry1 <= ry0:
                return
            c0 = max(clip[0], (round(rx0 / cw) + sdc))
            c1 = min(clip[2], (round(rx1 / cw) + sdc))
            r0 = max(clip[1], (round(ry0 / ch) + sdr))
            r1 = min(clip[3], (round(ry1 / ch) + sdr))
            if c1 <= c0 or r1 <= r0:
                return
            bg_cell = Cell(bg=bg)
            for r in range(r0, r1):
                row = rows[r]
                c1_r = min(c1, _extend_row(row, link_keys[r], c1, default_cell, budget))
                if c1_r <= c0:
                    continue
                if not touched_rows[r]:
                    row[c0:c1_r] = [bg_cell] * (c1_r - c0)
                else:
                    for c in range(c0, c1_r):
                        prev = row[c]
                        row[c] = Cell(
                            prev.char,
                            prev.fg,
                            bg,
                            prev.bold,
                            prev.italic,
                            prev.underline,
                            prev.strike,
                            prev.link,
                        )

        def _paint_table_bg_and_borders(
            table_box: BlockBox,
            clip: tuple[int, int, int, int],
            *,
            overlap_opaque: bool = False,
        ) -> None:
            tdata = table_box.table_data
            if tdata is None:
                return
            # Layer 1: table background
            if table_box.style["visibility"] == "visible":
                _fill_block_bg(table_box, clip, overlap_opaque=overlap_opaque)

            inner_clip = (
                _intersect_cell_clip(clip, table_box)
                if table_box.overflow_clip
                else clip
            )
            tx = table_box.border_box.x
            ty = table_box.border_box.y
            collapsed_rows = tdata.collapsed_rows
            collapsed_cols = tdata.collapsed_cols
            empty_hidden = tdata.empty_hidden_cells

            # Layers 2-5: colgroup, col, rowgroup, row backgrounds clipped to visible cells.
            if tdata.bg_layers and tdata.cells:
                for layer in tdata.bg_layers:
                    lbg = _cached_bg(layer.style)
                    if lbg is None:
                        continue
                    lr = layer.rect
                    lx0, ly0, lx1, ly1 = (
                        tx + lr.x,
                        ty + lr.y,
                        tx + lr.right,
                        ty + lr.bottom,
                    )
                    is_col = layer.kind in ("colgroup", "col")
                    for cell in tdata.cells:
                        if cell.row in collapsed_rows or cell.col in collapsed_cols:
                            continue
                        if (
                            id(cell.box) in empty_hidden
                            or cell.box.style["visibility"] != "visible"
                        ):
                            continue
                        if is_col:
                            if (
                                cell.col + cell.colspan <= layer.idx0
                                or cell.col >= layer.idx1
                            ):
                                continue
                        else:
                            if (
                                cell.row + cell.rowspan <= layer.idx0
                                or cell.row >= layer.idx1
                            ):
                                continue
                        cbb = cell.box.border_box
                        ix0 = max(lx0, cbb.x)
                        iy0 = max(ly0, cbb.y)
                        ix1 = min(lx1, cbb.right)
                        iy1 = min(ly1, cbb.bottom)
                        _fill_rect_bg(ix0, iy0, ix1, iy1, lbg, inner_clip)

            # Layer 6: cell backgrounds.
            for cell in tdata.cells:
                cbox = cell.box
                if cell.row in collapsed_rows or cell.col in collapsed_cols:
                    continue
                if id(cbox) in empty_hidden or cbox.style["visibility"] != "visible":
                    continue
                if is_transformed(cbox):
                    continue  # painted with its own stacking context
                cbg = _cached_bg(cbox.style)
                if cbg is not None:
                    cbb = cbox.border_box
                    _fill_rect_bg(cbb.x, cbb.y, cbb.right, cbb.bottom, cbg, inner_clip)
                # A cell that is a stacking context is painted again with it.
                if backgrounds is not None and not (
                    is_stacking_tree and is_stacking_participant(cbox)
                ):
                    backgrounds.cover(cbox, inner_clip, (sdc, sdr), rows)
                    _paint_background(cbox, inner_clip)

            # Box-drawing borders (collapsed or outer table border).
            if tdata.collapsed_borders and any_table_part_visible(table_box, tdata):
                base_r = round(ty / ch) + sdr
                base_c = round(tx / cw) + sdc
                # (r, c) -> [up, right, down, left, color_rgb]
                junctions: dict[tuple[int, int], list[Any]] = {}
                for seg in tdata.collapsed_borders:
                    w_arm = 2 if seg.style == "double" else 1
                    seg_rgb: tuple[int, int, int] | None = None
                    if seg.color is not None:
                        rgb = (seg.color[0], seg.color[1], seg.color[2])
                        if rgb != (0, 0, 0):
                            seg_rgb = rgb
                    if seg.is_horizontal:
                        r = base_r + seg.r0
                        if r < inner_clip[1] or r >= inner_clip[3]:
                            continue
                        c_a = base_c + seg.c0
                        c_b = base_c + seg.c1
                        c_start = max(inner_clip[0], c_a)
                        c_end = min(inner_clip[2] - 1, c_b)
                        for c in range(c_start, c_end + 1):
                            j = junctions.get((r, c))
                            if j is None:
                                j = [0, 0, 0, 0, seg_rgb]
                                junctions[(r, c)] = j
                            elif seg_rgb is not None:
                                j[4] = seg_rgb
                            if c_a == c_b:
                                j[1] = max(j[1], w_arm)
                                j[3] = max(j[3], w_arm)
                            else:
                                if c > c_a and w_arm > j[3]:
                                    j[3] = w_arm
                                if c < c_b and w_arm > j[1]:
                                    j[1] = w_arm
                    else:
                        c = base_c + seg.c0
                        if c < inner_clip[0] or c >= inner_clip[2]:
                            continue
                        r_a = base_r + seg.r0
                        r_b = base_r + seg.r1
                        r_start = max(inner_clip[1], r_a)
                        r_end = min(inner_clip[3] - 1, r_b)
                        for r in range(r_start, r_end + 1):
                            j = junctions.get((r, c))
                            if j is None:
                                j = [0, 0, 0, 0, seg_rgb]
                                junctions[(r, c)] = j
                            elif seg_rgb is not None:
                                j[4] = seg_rgb
                            if r_a == r_b:
                                j[0] = max(j[0], w_arm)
                                j[2] = max(j[2], w_arm)
                            else:
                                if r > r_a and w_arm > j[0]:
                                    j[0] = w_arm
                                if r < r_b and w_arm > j[2]:
                                    j[2] = w_arm

                for (r, c), j in junctions.items():
                    if r < 0 or r >= num_rows or c < 0:
                        continue
                    row = rows[r]
                    krow = link_keys[r]
                    avail_c = _extend_row(row, krow, c + 1, default_cell, budget)
                    if c >= avail_c:
                        continue
                    touched_rows[r] = 1
                    _clear_wide_half(row, krow, c)
                    prev = row[c]
                    glyph = _box_draw_char(
                        j[0], j[1], j[2], j[3], ascii_mode=self.ascii
                    )
                    fg = j[4]
                    if fg is None and prev.bg is not None:
                        fg = (0, 0, 0)
                    row[c] = Cell(
                        char=glyph,
                        fg=fg,
                        bg=prev.bg,
                        link=prev.link,
                    )

        def _draw_hr_and_marker(
            box: BlockBox,
            cur_ul: bool,
            cur_st: bool,
            cur_lkey: int,
            cur_lurl: str | None,
            child_clip: tuple[int, int, int, int],
        ) -> None:
            bel = box.element
            bstyle = box.style
            if (
                bel is not None
                and getattr(bel, "local_name", None) == "hr"
                and bstyle["visibility"] == "visible"
            ):
                r = round(box.border_box.y / ch) + sdr
                cb = box.content_box
                c0 = max(child_clip[0], (round(cb.x / cw) + sdc))
                c1 = min(child_clip[2], (round(cb.right / cw) + sdc))
                if child_clip[1] <= r < child_clip[3] and c1 > c0:
                    touched_rows[r] = 1
                    hr_char = "-" if self.ascii else "─"
                    hr_fg = _cached_fg(bstyle)
                    _draw_text(
                        rows,
                        link_keys,
                        grid_width,
                        r,
                        c0,
                        hr_char * (c1 - c0),
                        hr_fg,
                        None,
                        False,
                        False,
                        False,
                        False,
                        cur_lurl,
                        cur_lkey,
                        fill=default_cell,
                        budget=budget,
                        clip=child_clip,
                    )

            if (
                box.marker is not None
                and box.marker.is_outside
                and box.marker.style["visibility"] == "visible"
            ):
                m = box.marker
                mr = round(m.border_box.y / ch) + sdr
                mc = round(m.border_box.x / cw) + sdc
                if child_clip[1] <= mr < child_clip[3]:
                    touched_rows[mr] = 1
                m_text = _format_text_for_marker(m, self.ascii)
                mstyle = m.style
                _draw_text(
                    rows,
                    link_keys,
                    grid_width,
                    mr,
                    mc,
                    m_text,
                    _cached_fg(mstyle),
                    _cached_bg(mstyle),
                    mstyle["font-weight"] >= 600,
                    mstyle["font-style"] in ("italic", "oblique"),
                    cur_ul,
                    cur_st,
                    cur_lurl,
                    cur_lkey,
                    fill=default_cell,
                    budget=budget,
                    clip=child_clip,
                )

        # Iterative pre-order pass 2: paint backgrounds, <hr>, markers, and lines.
        # Frames:
        #   ("subtree", box, anc_ul, anc_st, anc_lkey, anc_lurl, clip)
        #   ("block_enter", box, anc_lkey, anc_lurl, clip)
        #   ("float_enter", box, anc_lkey, anc_lurl, clip)
        #   ("inline_enter", box, anc_ul, anc_st, anc_lkey, anc_lurl, clip)
        #   ("lines", box, line_idx, frag_idx, cur_ul, cur_st, cur_lkey, cur_lurl, clip)
        full_clip = (0, 0, grid_width, num_rows)
        is_stacking_tree = root_sc is not None
        if root_sc is None:
            paint_stack: list[Any] = [
                ("subtree", root, False, False, 0, None, full_clip)
            ]
        else:

            def _clip_to_cells(
                pc: tuple[float | None, float | None, float | None, float | None]
                | None,
                base: tuple[int, int, int, int],
            ) -> tuple[int, int, int, int]:
                if pc is None:
                    return base
                x0, y0, x1, y1 = pc
                c0, r0, c1, r1 = base
                if x0 is not None:
                    c0 = max(c0, (round(x0 / cw) + sdc))
                if y0 is not None:
                    r0 = max(r0, (round(y0 / ch) + sdr))
                if x1 is not None:
                    c1 = min(c1, (round(x1 / cw) + sdc))
                if y1 is not None:
                    r1 = min(r1, (round(y1 / ch) + sdr))
                return (c0, r0, max(c0, c1), max(r0, r1))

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

            paint_stack = [("sc_enter", root_sc, False, False, 0, None, full_clip)]

        #: What stays in the view and is left out of the grid, to be drawn
        #: over the rows of a scroll position: ``TextGrid.scrolled``.
        detached: list[tuple] = []
        #: The scroll position the moving boxes are drawn for (``None``: they
        #: are left out), and the shift, in CSS pixels, of what holds them.
        at: tuple[float, float] | None = None if detach else (0.0, 0.0)
        held = (0.0, 0.0)

        def run() -> None:
            nonlocal sdc, sdr, held
            while paint_stack:
                frame = paint_stack.pop()
                kind = frame[0]
                if work is not None:
                    if kind == "block_enter":
                        work.visit(id(frame[1]))
                    elif kind == "sc_enter":
                        work.visit(id(frame[1].box))
                    else:
                        work.tick()
                if kind == "shift":
                    _, sdc, sdr, held = frame
                    continue

                if kind == "sc_enter":
                    _, sc, anc_ul, anc_st, anc_lkey, anc_lurl, base_clip = frame
                    assert isinstance(sc, StackingContext)
                    sbox = sc.box
                    anchor = sbox.scroll_anchor
                    if anchor is not None and at is None:
                        detached.append((frame, sdc, sdr, held))
                        continue
                    matrix = box_matrix(sbox) if is_transformed(sbox) else None
                    if matrix is HIDDEN:
                        continue
                    # The clips around the box are where it is not transformed.
                    clip = _clip_to_cells(sc.paint_clip, base_clip)
                    child_base = base_clip
                    if anchor is not None or matrix is not None:
                        paint_stack.append(("shift", sdc, sdr, held))
                    if anchor is not None:
                        # What is around it does not clip what stays in view.
                        before = held
                        held = anchor.shift(*at, held)
                        sdc += round((held[0] - before[0]) / cw)
                        sdr += round((held[1] - before[1]) / ch)
                    if matrix is not None:
                        dc, dr = _cell_shift(matrix, sbox, cw, ch)
                        sdc += dc
                        sdr += dr
                        child_base = clip
                    bel = sbox.element
                    cur_lkey, cur_lurl = (
                        _link_for_element(bel, anc_lkey, anc_lurl)
                        if bel is not None
                        else (anc_lkey, anc_lurl)
                    )
                    if isinstance(sbox, ReplacedBox):
                        _draw_replaced(sbox, cur_lkey, cur_lurl, clip)
                        continue
                    if sc.is_real_sc:
                        for c in reversed(sc.pos_children):
                            paint_stack.append(
                                (
                                    "sc_enter",
                                    c,
                                    anc_ul,
                                    anc_st,
                                    cur_lkey,
                                    cur_lurl,
                                    child_base,
                                )
                            )
                        for c in reversed(sc.zero_children):
                            paint_stack.append(
                                (
                                    "sc_enter",
                                    c,
                                    anc_ul,
                                    anc_st,
                                    cur_lkey,
                                    cur_lurl,
                                    child_base,
                                )
                            )
                    if isinstance(sbox, BlockBox):
                        paint_stack.append(
                            (
                                "inline_enter",
                                sbox,
                                anc_ul,
                                anc_st,
                                anc_lkey,
                                anc_lurl,
                                clip,
                            )
                        )
                        if sbox.has_paint_float:
                            paint_stack.append(
                                ("float_enter", sbox, anc_lkey, anc_lurl, clip)
                            )
                        paint_stack.append(
                            ("block_children_enter", sbox, cur_lkey, cur_lurl, clip)
                        )
                    elif isinstance(sbox, InlineBox):
                        if sc.owner_block is not None:
                            oblock = sc.owner_block
                            bdecor = oblock.style["text-decoration-line"]
                            ib_ul = anc_ul or ("underline" in bdecor)
                            ib_st = anc_st or ("line-through" in bdecor)
                            line_clip = (
                                _intersect_cell_clip(clip, oblock)
                                if oblock.overflow_clip
                                else clip
                            )
                            idxs = _lines_for_inline(oblock, sbox)
                            if idxs:
                                paint_stack.append(
                                    (
                                        "lines",
                                        oblock,
                                        0,
                                        0,
                                        ib_ul,
                                        ib_st,
                                        anc_lkey,
                                        anc_lurl,
                                        line_clip,
                                        sbox,
                                        idxs,
                                    )
                                )
                        if sbox.has_paint_float:
                            paint_stack.append(
                                ("float_enter", sbox, cur_lkey, cur_lurl, clip)
                            )
                    if sc.is_real_sc:
                        for c in reversed(sc.neg_children):
                            paint_stack.append(
                                (
                                    "sc_enter",
                                    c,
                                    anc_ul,
                                    anc_st,
                                    cur_lkey,
                                    cur_lurl,
                                    child_base,
                                )
                            )
                    if isinstance(sbox, BlockBox):
                        _fill_block_bg(sbox, clip, overlap_opaque=True)
                    continue

                if kind == "block_children_enter":
                    _, box, cur_lkey, cur_lurl, clip = frame
                    assert isinstance(box, BlockBox)
                    child_clip = (
                        _intersect_cell_clip(clip, box) if box.overflow_clip else clip
                    )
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
                                    or (
                                        isinstance(child, ReplacedBox)
                                        and child.is_block
                                    )
                                )
                            ):
                                paint_stack.append(
                                    (
                                        "block_enter",
                                        child,
                                        cur_lkey,
                                        cur_lurl,
                                        child_clip,
                                    )
                                )
                    continue

                if kind == "lines":
                    (
                        _,
                        box,
                        line_idx,
                        frag_idx,
                        cur_ul,
                        cur_st,
                        cur_lkey,
                        cur_lurl,
                        child_clip,
                        only_inline,
                        line_indices,
                    ) = frame
                    _paint_box_lines(
                        box,
                        line_idx,
                        frag_idx,
                        cur_ul,
                        cur_st,
                        cur_lkey,
                        cur_lurl,
                        child_clip,
                        skip_stacking=is_stacking_tree,
                        only_inline=only_inline,
                        line_indices=line_indices,
                    )
                    continue

                if kind == "block_enter":
                    _, box, anc_lkey, anc_lurl, clip = frame
                    bel = box.element
                    cur_lkey, cur_lurl = (
                        _link_for_element(bel, anc_lkey, anc_lurl)
                        if bel is not None
                        else (anc_lkey, anc_lurl)
                    )
                    if isinstance(box, ReplacedBox):
                        _draw_replaced(box, cur_lkey, cur_lurl, clip)
                        continue
                    assert isinstance(box, BlockBox)
                    if box.table_role == "table" and box.table_data is not None:
                        _paint_table_bg_and_borders(
                            box, clip, overlap_opaque=is_stacking_tree
                        )
                    elif box.table_role not in _TABLE_INTERNAL_BG_ROLES:
                        _fill_block_bg(box, clip, overlap_opaque=is_stacking_tree)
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
                    child_clip = (
                        _intersect_cell_clip(clip, box) if box.overflow_clip else clip
                    )
                    if not (box.is_flex or box.is_grid):
                        for child in reversed(box.children):
                            if (
                                not child.out_of_flow
                                and not (
                                    is_stacking_tree and is_stacking_participant(child)
                                )
                                and (
                                    (
                                        isinstance(child, BlockBox)
                                        and not child.is_inline_block
                                    )
                                    or (
                                        isinstance(child, ReplacedBox)
                                        and child.is_block
                                    )
                                )
                            ):
                                paint_stack.append(
                                    (
                                        "block_enter",
                                        child,
                                        cur_lkey,
                                        cur_lurl,
                                        child_clip,
                                    )
                                )
                    continue

                if kind == "float_enter":
                    _, box, anc_lkey, anc_lurl, clip = frame
                    bel = box.element
                    cur_lkey, cur_lurl = (
                        _link_for_element(bel, anc_lkey, anc_lurl)
                        if bel is not None
                        else (anc_lkey, anc_lurl)
                    )
                    child_clip = (
                        _intersect_cell_clip(clip, box)
                        if isinstance(box, BlockBox) and box.overflow_clip
                        else clip
                    )
                    if not (isinstance(box, BlockBox) and (box.is_flex or box.is_grid)):
                        for child in reversed(box.children):
                            if child.is_float:
                                if not (
                                    is_stacking_tree and is_stacking_participant(child)
                                ):
                                    paint_stack.append(
                                        (
                                            "subtree",
                                            child,
                                            False,
                                            False,
                                            cur_lkey,
                                            cur_lurl,
                                            child_clip,
                                        )
                                    )
                            elif (
                                not child.is_abs_pos
                                and not (
                                    is_stacking_tree and is_stacking_participant(child)
                                )
                                and (
                                    isinstance(child, InlineBox)
                                    or (
                                        isinstance(child, BlockBox)
                                        and not child.is_inline_block
                                    )
                                )
                                and child.has_paint_float
                            ):
                                paint_stack.append(
                                    (
                                        "float_enter",
                                        child,
                                        cur_lkey,
                                        cur_lurl,
                                        child_clip,
                                    )
                                )
                    continue

                if kind == "inline_enter":
                    _, box, anc_ul, anc_st, anc_lkey, anc_lurl, clip = frame
                    assert isinstance(box, BlockBox)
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
                    decor = box.style["text-decoration-line"]
                    cur_ul = anc_ul or ("underline" in decor)
                    cur_st = anc_st or ("line-through" in decor)
                    bel = box.element
                    cur_lkey, cur_lurl = (
                        _link_for_element(bel, anc_lkey, anc_lurl)
                        if bel is not None
                        else (anc_lkey, anc_lurl)
                    )
                    child_clip = (
                        _intersect_cell_clip(clip, box) if box.overflow_clip else clip
                    )
                    _draw_hr_and_marker(
                        box, cur_ul, cur_st, cur_lkey, cur_lurl, child_clip
                    )
                    if box.is_flex or box.is_grid:
                        items = box.grid_items if box.is_grid else box.flex_items
                        for item in reversed(items):
                            if not (is_stacking_tree and is_stacking_participant(item)):
                                paint_stack.append(
                                    (
                                        "subtree",
                                        item,
                                        False,
                                        False,
                                        cur_lkey,
                                        cur_lurl,
                                        child_clip,
                                    )
                                )
                    else:
                        for child in reversed(box.children):
                            if (
                                not child.out_of_flow
                                and not (
                                    is_stacking_tree and is_stacking_participant(child)
                                )
                                and isinstance(child, BlockBox)
                                and not child.is_inline_block
                            ):
                                paint_stack.append(
                                    (
                                        "inline_enter",
                                        child,
                                        cur_ul,
                                        cur_st,
                                        cur_lkey,
                                        cur_lurl,
                                        child_clip,
                                    )
                                )
                    if box.lines:
                        _paint_box_lines(
                            box,
                            0,
                            0,
                            cur_ul,
                            cur_st,
                            cur_lkey,
                            cur_lurl,
                            child_clip,
                            skip_stacking=is_stacking_tree,
                        )
                    continue

                # kind == "subtree" (fast path when subtree has no floats).
                _, box, anc_ul, anc_st, anc_lkey, anc_lurl, clip = frame
                bstyle = box.style
                decor = bstyle["text-decoration-line"]
                cur_ul = anc_ul or ("underline" in decor)
                cur_st = anc_st or ("line-through" in decor)
                bel = box.element
                if bel is not None:
                    cur_lkey, cur_lurl = _link_for_element(bel, anc_lkey, anc_lurl)
                else:
                    cur_lkey, cur_lurl = anc_lkey, anc_lurl

                if isinstance(box, ReplacedBox):
                    _draw_replaced(box, cur_lkey, cur_lurl, clip)
                    continue
                assert isinstance(box, BlockBox)

                if box.has_paint_float or (
                    box.table_role == "table" and box.table_data is not None
                ):
                    paint_stack.append(
                        ("inline_enter", box, anc_ul, anc_st, anc_lkey, anc_lurl, clip)
                    )
                    if box.has_paint_float:
                        paint_stack.append(
                            ("float_enter", box, anc_lkey, anc_lurl, clip)
                        )
                    paint_stack.append(("block_enter", box, anc_lkey, anc_lurl, clip))
                    continue

                _fill_block_bg(box, clip, overlap_opaque=is_stacking_tree)
                child_clip = (
                    _intersect_cell_clip(clip, box) if box.overflow_clip else clip
                )
                _draw_hr_and_marker(box, cur_ul, cur_st, cur_lkey, cur_lurl, child_clip)

                if box.is_flex or box.is_grid:
                    items = box.grid_items if box.is_grid else box.flex_items
                    for item in reversed(items):
                        if not (is_stacking_tree and is_stacking_participant(item)):
                            paint_stack.append(
                                (
                                    "subtree",
                                    item,
                                    False,
                                    False,
                                    cur_lkey,
                                    cur_lurl,
                                    child_clip,
                                )
                            )
                elif box.children:
                    for child in reversed(box.children):
                        if (
                            not child.out_of_flow
                            and not (
                                is_stacking_tree and is_stacking_participant(child)
                            )
                            and (
                                (
                                    isinstance(child, BlockBox)
                                    and not child.is_inline_block
                                )
                                or (isinstance(child, ReplacedBox) and child.is_block)
                            )
                        ):
                            paint_stack.append(
                                (
                                    "subtree",
                                    child,
                                    cur_ul,
                                    cur_st,
                                    cur_lkey,
                                    cur_lurl,
                                    child_clip,
                                )
                            )
                if box.lines:
                    _paint_box_lines(
                        box,
                        0,
                        0,
                        cur_ul,
                        cur_st,
                        cur_lkey,
                        cur_lurl,
                        child_clip,
                        skip_stacking=is_stacking_tree,
                    )

        run()

        if backgrounds is not None:
            placements = backgrounds.finish(
                rows, placements, control_areas, image_budget
            )
        # Spaces that hang past the requested width (preserved trailing
        # spaces of a pre-wrap line, CSS Text 3 section 4.1.3) are invisible
        # unless styled, so they do not widen a row.
        for r, row in enumerate(rows):
            if len(row) > cols:
                end = len(row)
                while end > cols and _is_blank_overflow(row[end - 1], default_cell):
                    end -= 1
                if end < len(row):
                    del row[end:]
                    del link_keys[r][end:]
        width = max((len(row) for row in rows), default=cols)
        grid = TextGrid(
            rows,
            self.columns,
            link_keys,
            link_urls,
            width=width,
            truncated=(
                truncated
                or budget.truncated
                or image_budget.truncated
                or pixel_budget.truncated
            ),
            canvas=canvas_bg,
            images=placements,
        )
        grid.control_areas = control_areas
        grid.animated = animated
        if not detached:
            return grid

        def scrolled(
            scroll_x: float, scroll_y: float, start: int, stop: int
        ) -> TextGrid:
            """``grid`` with rows ``start`` to ``stop`` as they are at the
            scroll position: the moving boxes drawn over copies of them."""
            nonlocal at, held, sdc, sdr, placements, animated, control_areas
            nonlocal backgrounds, paint_stack
            start = max(0, min(start, num_rows))
            stop = max(start, min(stop, num_rows))
            kept_rows, kept_keys = rows[start:stop], link_keys[start:stop]
            kept = placements, animated, control_areas, backgrounds
            rows[start:stop] = [list(row) for row in kept_rows]
            link_keys[start:stop] = [list(row) for row in kept_keys]
            placements, animated, control_areas = [], [], {}
            if backgrounds is not None:
                backgrounds = Backgrounds(
                    page, root, cols, (cw, ch), art_method, pixel_budget, work
                )
            at = scroll_x, scroll_y
            try:
                for frame, dc, dr, shift in detached:
                    sdc, sdr, held = dc, dr, shift
                    # The view is all that is drawn.
                    base = (
                        frame[6][0],
                        max(start, frame[6][1]),
                        frame[6][2],
                        max(start, min(stop, frame[6][3])),
                    )
                    paint_stack = [(*frame[:6], base)]
                    run()
                if backgrounds is not None:
                    placements = backgrounds.finish(
                        rows, placements, control_areas, image_budget
                    )
                view = TextGrid(
                    list(rows),
                    self.columns,
                    list(link_keys),
                    link_urls,
                    width=max((len(row) for row in rows[start:stop]), default=width),
                    truncated=grid.truncated,
                    canvas=canvas_bg,
                    images=[*grid.images, *placements],
                )
                view.width = max(width, view.width)
                view.control_areas = {**grid.control_areas, **control_areas}
                view.animated = [*grid.animated, *animated]
                return view
            finally:
                rows[start:stop], link_keys[start:stop] = kept_rows, kept_keys
                placements, animated, control_areas, backgrounds = kept
                at, held, sdc, sdr = None, (0.0, 0.0), 0, 0

        grid.scrolled = scrolled
        return grid


def refresh_animated_cells(
    grid: TextGrid,
    record: AnimatedCells,
    tick: Callable[..., object] | None = None,
) -> list[tuple[int, int, int]]:
    """Draw the frame ``record.image`` shows now into the cells it wrote.

    Returns the runs of cells that changed, as ``(row, column, length)``.
    """
    image = record.image
    if record.shown == image.shown:
        return []
    record.shown = image.shown
    art = render_image_cells(
        image,
        *record.full,
        method=record.method,
        background=None,
        color=True,
        link=record.link,
        window=record.window,
        tick=tick,
    )
    changed = []
    for dr, art_row in enumerate(art):
        row = record.row + dr
        grid_row = grid.rows[row]
        written = record.cells[dr]
        start = None
        for dc, cell in enumerate(art_row):
            column = record.column + dc
            fresh = None
            if column < len(grid_row) and grid_row[column] is written[dc]:
                old = written[dc]
                fresh = Cell(
                    cell.char,
                    cell.fg,
                    cell.bg if cell.bg is not None else record.under[dr][dc],
                    cell.bold,
                    cell.italic,
                    cell.underline,
                    cell.strike,
                    cell.link,
                )
                if fresh == old:
                    fresh = None
                else:
                    grid_row[column] = written[dc] = fresh
            if fresh is not None and start is None:
                start = column
            elif fresh is None and start is not None:
                changed.append((row, start, column - start))
                start = None
        if start is not None:
            changed.append((row, start, record.column + len(art_row) - start))
    return changed


def edit_grid_control(grid: TextGrid, box: ControlBox, measurer: CellMeasurer) -> bool:
    """Write the lines of a text field again, after ``Page.edit_control``.

    ``False`` when the field was not drawn (clipped away or hidden). Only the
    cells of its content box change: brackets and background stay.
    """
    area = grid.control_areas.get(id(box))
    if area is None:
        return False
    c0, r0, c1, r1, dc, dr = area
    link = None
    for row in grid.rows[max(0, r0) : max(0, r1)]:
        for column in range(max(0, c0), min(c1, len(row))):
            old = row[column]
            link = link or old.link
            row[column] = Cell(" ", bg=old.bg, link=old.link)
    cw, ch = measurer.cell_width, measurer.cell_height
    keys = [[0] * len(row) for row in grid.rows[: max(0, r1)]]
    for line in box.lines:
        for frag in line.fragments:
            r = (round(frag.baseline / ch) + dr) - 1
            if not (r0 <= r < r1) or frag.style["visibility"] != "visible":
                continue
            # The key row is scratch: a field is not part of a link.
            _draw_text(
                grid.rows,
                keys,
                grid.columns,
                r,
                round(frag.rect.x / cw) + dc,
                frag.text,
                _raw_fg_color(frag.style),
                _bg_color(frag.style),
                frag.style["font-weight"] >= 600,
                frag.style["font-style"] in ("italic", "oblique"),
                False,
                False,
                link,
                0,
                clip=(c0, r0, c1, r1),
            )
    return True
