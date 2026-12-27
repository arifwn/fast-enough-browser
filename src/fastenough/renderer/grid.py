"""The grid of styled character cells and its text and ANSI forms.

:class:`TextGrid` is what :class:`~fastenough.renderer.backends.text.TextBackend`
produces, and what the browser process rebuilds from the engine's plain data
(ADR 0043), so this module loads no part of the engine: no ``dom``, ``css``,
layout or painting.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from .colors import DEPTHS, nearest_16, nearest_256
from .geometry import Rect
from .images import AnimatedImage, Image
from .terminal_safe import safe_text, safe_url

__all__ = [
    "Cell",
    "ImagePlacement",
    "TextGrid",
    "render_ansi_row",
    "reverse_cells",
]


@dataclass(frozen=True, slots=True)
class Cell:
    """One immutable character cell in a :class:`TextGrid`."""

    char: str = " "
    fg: tuple[int, int, int] | None = None
    bg: tuple[int, int, int] | None = None
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    link: str | None = None
    reverse: bool = False


DEFAULT_CELL = Cell()


@dataclass(frozen=True, slots=True)
class ImagePlacement:
    """Cell-grid placement of a decoded image for terminal graphics overlays.

    ``row``, ``column``, ``rows`` and ``columns`` are the cells the image
    covers in the grid; ``source`` is the part of ``image`` shown there, in
    image pixels (the whole image unless the image is clipped by its content
    box, by ``object-fit``, by the grid's edges or by the image cell budget).
    A graphics protocol draws ``source`` scaled into those cells.
    """

    row: int
    column: int
    rows: int
    columns: int
    image: Image
    source: Rect


@dataclass(slots=True)
class AnimatedCells:
    """The cells an animated image was drawn into, to draw its next frame
    without drawing the page (:func:`~.backends.text.refresh_animated_cells`).

    ``cells`` are the objects the image wrote, by row of its window; one that
    something drew over since is no longer in the grid and stays untouched.
    ``under`` are the backgrounds the image was drawn over.
    """

    image: AnimatedImage
    row: int
    column: int
    full: tuple[int, int]
    window: tuple[int, int, int, int]
    method: str
    link: str | None
    under: list[list[tuple[int, int, int] | None]]
    cells: list[list[Cell]]
    shown: int


def _cell_data(cell: Cell, link: int) -> list[Any]:
    return [
        cell.char,
        None if cell.fg is None else list(cell.fg),
        None if cell.bg is None else list(cell.bg),
        cell.bold
        | cell.italic << 1
        | cell.underline << 2
        | cell.strike << 3
        | cell.reverse << 4,
        link,
    ]


def _cell_is_trimmable_space(cell: Cell, use_color: bool) -> bool:
    if cell.char != " " or cell.bold or cell.italic or cell.underline or cell.strike:
        return False
    if cell.reverse:
        return False
    return not (use_color and (cell.fg is not None or cell.bg is not None))


def render_ansi_row(
    row: list[Cell],
    depth: str,
    skip_cols: frozenset[int] | None = None,
) -> str:
    """Render one ``TextGrid`` row with SGR escape sequences at ``depth``."""
    use_color = depth != "none"
    end = len(row)
    while end > 0 and (
        (skip_cols is not None and (end - 1) in skip_cols)
        or _cell_is_trimmable_space(row[end - 1], use_color)
    ):
        end -= 1
    if end == 0:
        return ""

    parts: list[str] = []
    cur_fg: tuple[int, int, int] | None = None
    cur_bg: tuple[int, int, int] | None = None
    cur_bold = False
    cur_italic = False
    cur_underline = False
    cur_strike = False
    cur_reverse = False
    line_styled = False

    c = 0
    while c < end:
        if skip_cols is not None and c in skip_cols:
            run = 1
            while c + run < end and (c + run) in skip_cols:
                run += 1
            parts.append(f"\x1b[{run}C")
            c += run
            continue

        cell = row[c]
        c += 1
        if not cell.char:
            continue

        fg = cell.fg if use_color else None
        bg = cell.bg if use_color else None
        bold = cell.bold
        italic = cell.italic
        underline = cell.underline
        strike = cell.strike
        reverse = cell.reverse

        need_reset = (
            (cur_bold and not bold)
            or (cur_italic and not italic)
            or (cur_underline and not underline)
            or (cur_strike and not strike)
            or (cur_reverse and not reverse)
            or (cur_fg is not None and fg is None)
            or (cur_bg is not None and bg is None)
        )

        codes: list[str] = []
        if need_reset:
            codes.append("0")
            cur_fg = None
            cur_bg = None
            cur_bold = False
            cur_italic = False
            cur_underline = False
            cur_strike = False
            cur_reverse = False

        if bold and not cur_bold:
            codes.append("1")
        if italic and not cur_italic:
            codes.append("3")
        if underline and not cur_underline:
            codes.append("4")
        if strike and not cur_strike:
            codes.append("9")
        if reverse and not cur_reverse:
            codes.append("7")

        if fg is not None and fg != cur_fg:
            if depth == "truecolor":
                codes.append(f"38;2;{fg[0]};{fg[1]};{fg[2]}")
            elif depth == "256":
                codes.append(f"38;5;{nearest_256(fg)}")
            else:
                codes.append(str(nearest_16(fg)[0]))

        if bg is not None and bg != cur_bg:
            if depth == "truecolor":
                codes.append(f"48;2;{bg[0]};{bg[1]};{bg[2]}")
            elif depth == "256":
                codes.append(f"48;5;{nearest_256(bg)}")
            else:
                codes.append(str(nearest_16(bg)[1]))

        if codes:
            parts.append(f"\x1b[{';'.join(codes)}m")
            line_styled = True

        parts.append(safe_text(cell.char))
        cur_fg = fg
        cur_bg = bg
        cur_bold = bold
        cur_italic = italic
        cur_underline = underline
        cur_strike = strike
        cur_reverse = reverse

    if line_styled and (
        cur_bold
        or cur_italic
        or cur_underline
        or cur_strike
        or cur_reverse
        or cur_fg is not None
        or cur_bg is not None
    ):
        parts.append("\x1b[0m")

    return "".join(parts)


class TextGrid:
    """A 2D grid of styled :class:`Cell`s produced by :class:`TextBackend`.

    ``columns`` is the requested viewport width in columns, while ``width`` is
    the length of the widest row (``>= columns``). Every row holds at least
    ``columns`` cells and is longer only where content overflows, so rows
    can differ in length: check ``len(row)`` before indexing past
    ``columns``.

    ``to_string``, ``to_ansi`` and ``terminal.grid_to_terminal`` replace the
    control characters a page can hold, so their output is safe to print. Cells
    and their links keep the text of the page: code that writes ``Cell.char`` or
    ``Cell.link`` to a terminal itself has to do the same.
    """

    __slots__ = (
        "_cell_link_keys",
        "_link_urls",
        "animated",
        "canvas",
        "columns",
        "control_areas",
        "images",
        "rows",
        "scrolled",
        "truncated",
        "width",
    )

    def __init__(
        self,
        rows: list[list[Cell]],
        columns: int,
        cell_link_keys: list[list[int]] | None = None,
        link_urls: dict[int, str] | None = None,
        width: int | None = None,
        truncated: bool = False,
        images: list[ImagePlacement] | None = None,
        canvas: tuple[int, int, int] | None = None,
    ) -> None:
        # The background of the whole page, also below its last row; ``None``
        # is white, as in a cell.
        self.canvas = canvas
        self.rows = rows
        self.columns = columns
        self.width = width if width is not None else (len(rows[0]) if rows else columns)
        self._cell_link_keys = cell_link_keys
        self._link_urls = link_urls if link_urls is not None else {}
        self.truncated = truncated
        self.images: list[ImagePlacement] = list(images) if images is not None else []
        # Where the text of each text field was drawn, by the ``id`` of its
        # box: ``(column0, row0, column1, row1, columns moved, rows moved)``.
        # ``TextBackend`` fills it, to write one field again without drawing
        # the page.
        self.control_areas: dict[int, tuple[int, int, int, int, int, int]] = {}
        # The animated images drawn as cells, filled by ``TextBackend``.
        self.animated: list[AnimatedCells] = []
        # ``TextBackend.render(detach=True)``: the grid at a scroll position,
        # ``None`` when nothing in it stays in the view.
        self.scrolled: Callable[[float, float, int, int], TextGrid] | None = None

    def cell_data(self, row: int, column: int) -> list[Any]:
        """One cell as :meth:`to_data` gives it."""
        cell = self.rows[row][column]
        keys = self._cell_link_keys
        row_keys = keys[row] if keys else ()
        return _cell_data(cell, row_keys[column] if column < len(row_keys) else 0)

    def to_data(self, start: int = 0, stop: int | None = None) -> dict[str, Any]:
        """The rows ``start`` to ``stop`` as plain data (without the images).

        Each cell is ``[char, fg, bg, flags, link]``: colours are ``[r, g, b]``
        or ``None``, ``flags`` adds 1 bold, 2 italic, 4 underline, 8 strike and
        16 reverse, and ``link`` is a key of ``links`` or 0. The empty cell
        after a wide character is kept. :meth:`from_data` rebuilds a grid.
        """
        keys = self._cell_link_keys
        rows = []
        for index in range(start, len(self.rows) if stop is None else stop):
            if not 0 <= index < len(self.rows):
                break
            row = self.rows[index]
            row_keys = keys[index] if keys else ()
            rows.append(
                [
                    _cell_data(cell, row_keys[column] if column < len(row_keys) else 0)
                    for column, cell in enumerate(row)
                ]
            )
        used = {cell[4] for row in rows for cell in row}
        return {
            "columns": self.columns,
            "width": self.width,
            "truncated": self.truncated,
            "canvas": None if self.canvas is None else list(self.canvas),
            "rows": rows,
            "links": [
                [key, url]
                for key, url in sorted(self._link_urls.items())
                if key in used
            ],
        }

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> TextGrid:
        """A grid from :meth:`to_data`, to write it out on the other side."""
        links = dict(data["links"])
        rows = []
        keys = []
        # Equal cells are one object: they are immutable, and a page has far
        # fewer kinds of cell than cells.
        made: dict[tuple[Any, ...], Cell] = {}
        for row in data["rows"]:
            cells = []
            for char, fg, bg, flags, link in row:
                fg = None if fg is None else tuple(fg)
                bg = None if bg is None else tuple(bg)
                key = (char, fg, bg, flags, link)
                cell = made.get(key)
                if cell is None:
                    cell = made[key] = Cell(
                        char,
                        fg,
                        bg,
                        bool(flags & 1),
                        bool(flags & 2),
                        bool(flags & 4),
                        bool(flags & 8),
                        links.get(link),
                        bool(flags & 16),
                    )
                cells.append(cell)
            rows.append(cells)
            keys.append([cell[4] for cell in row])
        return cls(
            rows,
            data["columns"],
            cell_link_keys=keys,
            link_urls=links,
            width=data["width"],
            truncated=data["truncated"],
            canvas=None if data["canvas"] is None else tuple(data["canvas"]),
        )

    def _references(
        self,
    ) -> tuple[dict[tuple[int, int], int], list[tuple[int, str]]]:
        """Where each link's ``[n]`` goes, and the ``(n, url)`` list."""
        # Number distinct link elements in document order and locate each link's
        # last non-space cell (falling back to last cell if all spaces).
        key_to_num: dict[int, int] = {}
        refs: list[tuple[int, str]] = []
        last_pos: dict[int, tuple[int, int]] = {}
        last_non_space_pos: dict[int, tuple[int, int]] = {}

        for r, key_row in enumerate(self._cell_link_keys):
            cell_row = self.rows[r]
            for c, key in enumerate(key_row):
                if key == 0:
                    continue
                if key not in key_to_num:
                    num = len(refs) + 1
                    key_to_num[key] = num
                    refs.append((num, self._link_urls[key]))
                last_pos[key] = (r, c)
                ch = cell_row[c].char
                if ch and not ch.isspace():
                    last_non_space_pos[key] = (r, c)

        markers_at: dict[tuple[int, int], int] = {
            last_non_space_pos.get(key, pos): key_to_num[key]
            for key, pos in last_pos.items()
        }

        return markers_at, refs

    def to_string(self, references: bool = False) -> str:
        """Render the grid as plain text, trimming trailing spaces and blank rows.

        When ``references=True``, appends ``[n]`` after each link's text and
        adds a ``References`` section listing ``n. URL`` in document order.
        """
        if not references or not self._cell_link_keys:
            lines = [
                safe_text("".join(cell.char for cell in row if cell.char)).rstrip(" ")
                for row in self.rows
            ]
            while lines and not lines[-1]:
                lines.pop()
            return "\n".join(lines)

        markers_at, refs = self._references()

        lines = []
        for r, row in enumerate(self.rows):
            parts: list[str] = []
            for c, cell in enumerate(row):
                if cell.char:
                    parts.append(cell.char)
                num = markers_at.get((r, c))
                if num is not None:
                    parts.append(f"[{num}]")
            lines.append(safe_text("".join(parts)).rstrip(" "))

        while lines and not lines[-1]:
            lines.pop()

        return _with_references("\n".join(lines), refs)

    def to_ansi(self, depth: str = "truecolor", references: bool = False) -> str:
        """Render the grid with SGR escape sequences at ``depth``.

        Supported depths are ``"truecolor"``, ``"256"``, ``"16"``, and ``"none"``.
        ``references`` numbers the links and lists them, as in :meth:`to_string`.
        """
        if depth not in DEPTHS:
            raise ValueError(f"Unknown color depth: {depth!r}")

        rows = self.rows
        refs: list[tuple[int, str]] = []
        if references and self._cell_link_keys:
            markers_at, refs = self._references()
            rows = [list(row) for row in rows]
            # From the right, so that earlier columns stay where they were.
            for (r, c), num in sorted(markers_at.items(), reverse=True):
                rows[r].insert(c + 1, Cell(f"[{num}]"))
        rendered_lines = [render_ansi_row(row, depth) for row in rows]

        while rendered_lines and not rendered_lines[-1]:
            rendered_lines.pop()
        return _with_references("\n".join(rendered_lines), refs)


def _with_references(body: str, refs: list[tuple[int, str]]) -> str:
    """``body`` followed by the numbered list of link URLs."""
    if not refs:
        return body
    ref_lines = "\n".join(f"{num}. {safe_url(url)}" for num, url in refs)
    if body:
        return f"{body}\n\nReferences\n\n{ref_lines}"
    return f"References\n\n{ref_lines}"


def reverse_cells(
    grid: TextGrid,
    rects: Iterable[Rect],
    *,
    cell_width: float = 8.0,
    cell_height: float = 16.0,
) -> None:
    """Draw the cells that ``rects`` (page CSS pixels) cover in reverse video.

    The text mode form of a focus ring and of find highlights
    (:mod:`fastenough.renderer.hit`). Cells outside the grid are ignored.
    """
    for rect in rects:
        c0 = max(0, round(rect.x / cell_width))
        c1 = max(c0 + 1, round(rect.right / cell_width))
        r0 = max(0, round(rect.y / cell_height))
        r1 = max(r0 + 1, round(rect.bottom / cell_height))
        for row in grid.rows[r0:r1]:
            for column in range(c0, min(c1, len(row))):
                row[column] = replace(row[column], reverse=True)
