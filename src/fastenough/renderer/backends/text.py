"""``TextBackend``: render a laid-out ``Page`` into a grid of styled cells.

Works from the layout tree rather than a display list (ADR 0006 point 3),
producing a :class:`TextGrid` of immutable :class:`Cell` objects. Supports
plain text (with optional lynx-style link references) and SGR ANSI output at
``"truecolor"``, ``"256"``, ``"16"``, and ``"none"`` color depths (ADR 0017).

Special case: ``<hr>`` elements whose 1px border snaps to zero in text mode
are drawn across their content box using ``─`` (or ``-`` when ``ascii=True``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fastenough.css import values
from fastenough.utils.url import resolve_url

from ..boxes import BlockBox, MarkerBox
from ..fonts.metrics import CellMeasurer, char_cell_width
from ..page import Page

__all__ = ["Cell", "TextBackend", "TextGrid"]

_VALID_DEPTHS = frozenset({"truecolor", "256", "16", "none"})

# Standard xterm 16-color palette: (SGR_fg, SGR_bg, (r, g, b))
_XTERM_16: tuple[tuple[int, int, tuple[int, int, int]], ...] = (
    (30, 40, (0, 0, 0)),
    (31, 41, (205, 0, 0)),
    (32, 42, (0, 205, 0)),
    (33, 43, (205, 205, 0)),
    (34, 44, (0, 0, 238)),
    (35, 45, (205, 0, 205)),
    (36, 46, (0, 205, 205)),
    (37, 47, (229, 229, 229)),
    (90, 100, (127, 127, 127)),
    (91, 101, (255, 0, 0)),
    (92, 102, (0, 255, 0)),
    (93, 103, (255, 255, 0)),
    (94, 104, (92, 92, 255)),
    (95, 105, (255, 0, 255)),
    (96, 106, (0, 255, 255)),
    (97, 107, (255, 255, 255)),
)

_CUBE_LEVELS = (0, 95, 135, 175, 215, 255)


def _build_256_palette() -> tuple[tuple[int, tuple[int, int, int]], ...]:
    entries: list[tuple[int, tuple[int, int, int]]] = []
    idx = 16
    for r in _CUBE_LEVELS:
        for g in _CUBE_LEVELS:
            for b in _CUBE_LEVELS:
                entries.append((idx, (r, g, b)))
                idx += 1
    for i in range(24):
        v = 8 + 10 * i
        entries.append((232 + i, (v, v, v)))
    return tuple(entries)


_XTERM_256 = _build_256_palette()

_ASCII_BULLETS = {
    "disc": "* ",
    "circle": "o ",
    "square": "+ ",
}


def _to_srgb_tuple(color_val: Any) -> tuple[int, int, int, float] | None:
    """Convert a computed CSS color to clamped ``(r, g, b, alpha)`` or ``None``."""
    if isinstance(color_val, values.ColorFunction):
        c = values.convert_color(color_val, "srgb")
    elif isinstance(color_val, values.Color):
        c = color_val
    else:
        return None
    if c.alpha <= 0.0:
        return None
    r = max(0, min(255, round(c.r)))
    g = max(0, min(255, round(c.g)))
    b = max(0, min(255, round(c.b)))
    return (r, g, b, c.alpha)


def _fg_color(style: Mapping[str, Any]) -> tuple[int, int, int] | None:
    """Extract foreground RGB, suppressing default CanvasText black ``(0, 0, 0)``."""
    rgba = _to_srgb_tuple(style["color"])
    if rgba is None:
        return None
    rgb = (rgba[0], rgba[1], rgba[2])
    if rgb == (0, 0, 0):
        return None
    return rgb


def _bg_color(style: Mapping[str, Any]) -> tuple[int, int, int] | None:
    """Extract background RGB, suppressing transparent and default Canvas white."""
    rgba = _to_srgb_tuple(style["background-color"])
    if rgba is None:
        return None
    rgb = (rgba[0], rgba[1], rgba[2])
    if rgb == (255, 255, 255):
        return None
    return rgb


def _nearest_256(rgb: tuple[int, int, int]) -> int:
    """Return the nearest xterm-256 index (16..255) by squared RGB distance."""
    r, g, b = rgb
    best_idx = 16
    best_dist = 1 << 30
    for idx, (pr, pg, pb) in _XTERM_256:
        dr = r - pr
        dg = g - pg
        db = b - pb
        dist = dr * dr + dg * dg + db * db
        if dist < best_dist:
            best_dist = dist
            best_idx = idx
            if dist == 0:
                break
    return best_idx


def _nearest_16(rgb: tuple[int, int, int]) -> tuple[int, int]:
    """Return ``(sgr_fg, sgr_bg)`` for the nearest xterm 16-color palette entry."""
    r, g, b = rgb
    best_fg = 30
    best_bg = 40
    best_dist = 1 << 30
    for fg_code, bg_code, (pr, pg, pb) in _XTERM_16:
        dr = r - pr
        dg = g - pg
        db = b - pb
        dist = dr * dr + dg * dg + db * db
        if dist < best_dist:
            best_dist = dist
            best_fg = fg_code
            best_bg = bg_code
            if dist == 0:
                break
    return best_fg, best_bg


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


_DEFAULT_CELL = Cell()


def _cell_is_plain_space(cell: Cell) -> bool:
    return (
        cell.char == " "
        and cell.fg is None
        and cell.bg is None
        and not cell.bold
        and not cell.italic
        and not cell.underline
        and not cell.strike
    )


class TextGrid:
    """A 2D grid of styled :class:`Cell`s produced by :class:`TextBackend`."""

    __slots__ = ("_cell_link_keys", "_link_urls", "columns", "rows")

    def __init__(
        self,
        rows: list[list[Cell]],
        columns: int,
        cell_link_keys: list[list[int]] | None = None,
        link_urls: dict[int, str] | None = None,
    ) -> None:
        self.rows = rows
        self.columns = columns
        self._cell_link_keys = cell_link_keys
        self._link_urls = link_urls if link_urls is not None else {}

    def to_string(self, references: bool = False) -> str:
        """Render the grid as plain text, trimming trailing spaces and blank rows.

        When ``references=True``, appends ``[n]`` after each link's text and
        adds a ``References`` section listing ``n. URL`` in document order.
        """
        if not references or not self._cell_link_keys:
            lines = [
                "".join(cell.char for cell in row if cell.char).rstrip(" ")
                for row in self.rows
            ]
            while lines and not lines[-1]:
                lines.pop()
            return "\n".join(lines)

        # Number distinct link elements in document order and locate each link's last cell.
        key_to_num: dict[int, int] = {}
        refs: list[tuple[int, str]] = []
        last_pos: dict[int, tuple[int, int]] = {}

        for r, key_row in enumerate(self._cell_link_keys):
            for c, key in enumerate(key_row):
                if key == 0:
                    continue
                if key not in key_to_num:
                    num = len(refs) + 1
                    key_to_num[key] = num
                    refs.append((num, self._link_urls[key]))
                last_pos[key] = (r, c)

        markers_at: dict[tuple[int, int], int] = {
            pos: key_to_num[key] for key, pos in last_pos.items()
        }

        lines = []
        for r, row in enumerate(self.rows):
            parts: list[str] = []
            for c, cell in enumerate(row):
                if cell.char:
                    parts.append(cell.char)
                num = markers_at.get((r, c))
                if num is not None:
                    parts.append(f"[{num}]")
            lines.append("".join(parts).rstrip(" "))

        while lines and not lines[-1]:
            lines.pop()

        body = "\n".join(lines)
        if not refs:
            return body
        ref_lines = "\n".join(f"{num}. {url}" for num, url in refs)
        if body:
            return f"{body}\n\nReferences\n\n{ref_lines}"
        return f"References\n\n{ref_lines}"

    def to_ansi(self, depth: str = "truecolor") -> str:
        """Render the grid with SGR escape sequences at ``depth``.

        Supported depths are ``"truecolor"``, ``"256"``, ``"16"``, and ``"none"``.
        """
        if depth not in _VALID_DEPTHS:
            raise ValueError(f"Unknown color depth: {depth!r}")

        use_color = depth != "none"
        rendered_lines: list[str] = []

        for row in self.rows:
            # Trim trailing unstyled spaces from the right of the row.
            end = len(row)
            while end > 0 and _cell_is_plain_space(row[end - 1]):
                end -= 1
            if end == 0:
                rendered_lines.append("")
                continue

            parts: list[str] = []
            cur_fg: tuple[int, int, int] | None = None
            cur_bg: tuple[int, int, int] | None = None
            cur_bold = False
            cur_italic = False
            cur_underline = False
            cur_strike = False
            line_styled = False

            for c in range(end):
                cell = row[c]
                if not cell.char:
                    continue

                fg = cell.fg if use_color else None
                bg = cell.bg if use_color else None
                bold = cell.bold
                italic = cell.italic
                underline = cell.underline
                strike = cell.strike

                need_reset = (
                    (cur_bold and not bold)
                    or (cur_italic and not italic)
                    or (cur_underline and not underline)
                    or (cur_strike and not strike)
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

                if bold and not cur_bold:
                    codes.append("1")
                if italic and not cur_italic:
                    codes.append("3")
                if underline and not cur_underline:
                    codes.append("4")
                if strike and not cur_strike:
                    codes.append("9")

                if fg is not None and fg != cur_fg:
                    if depth == "truecolor":
                        codes.append(f"38;2;{fg[0]};{fg[1]};{fg[2]}")
                    elif depth == "256":
                        codes.append(f"38;5;{_nearest_256(fg)}")
                    else:
                        codes.append(str(_nearest_16(fg)[0]))

                if bg is not None and bg != cur_bg:
                    if depth == "truecolor":
                        codes.append(f"48;2;{bg[0]};{bg[1]};{bg[2]}")
                    elif depth == "256":
                        codes.append(f"48;5;{_nearest_256(bg)}")
                    else:
                        codes.append(str(_nearest_16(bg)[1]))

                if codes:
                    parts.append(f"\x1b[{';'.join(codes)}m")
                    line_styled = True

                parts.append(cell.char)
                cur_fg = fg
                cur_bg = bg
                cur_bold = bold
                cur_italic = italic
                cur_underline = underline
                cur_strike = strike

            if line_styled and (
                cur_bold
                or cur_italic
                or cur_underline
                or cur_strike
                or cur_fg is not None
                or cur_bg is not None
            ):
                parts.append("\x1b[0m")

            rendered_lines.append("".join(parts))

        while rendered_lines and not rendered_lines[-1]:
            rendered_lines.pop()
        return "\n".join(rendered_lines)


def _format_text_for_marker(marker: MarkerBox, ascii_mode: bool) -> str:
    if ascii_mode and not marker.custom_content:
        replacement = _ASCII_BULLETS.get(marker.list_style_type)
        if replacement is not None:
            return replacement
    return marker.text


def _draw_text(
    rows: list[list[Cell]],
    link_keys: list[list[int]],
    columns: int,
    row_idx: int,
    col_idx: int,
    text: str,
    fg: tuple[int, int, int] | None,
    bg_override: tuple[int, int, int] | None,
    bold: bool,
    italic: bool,
    underline: bool,
    strike: bool,
    link_url: str | None,
    link_key: int,
) -> None:
    """Write ``text`` onto ``rows[row_idx]`` starting at ``col_idx``."""
    if row_idx < 0 or row_idx >= len(rows):
        return
    row = rows[row_idx]
    krow = link_keys[row_idx]
    c = col_idx
    for ch in text:
        w = char_cell_width(ch)
        if w == 0:
            # Combining mark attaches to previous non-continuation cell.
            prev_c = c - 1
            while prev_c >= 0 and prev_c < columns and row[prev_c].char == "":
                prev_c -= 1
            if 0 <= prev_c < columns:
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

        if c >= columns:
            break
        if w == 2 and c + 1 >= columns:
            break

        if c >= 0:
            cell_bg = bg_override if bg_override is not None else row[c].bg
            row[c] = Cell(ch, fg, cell_bg, bold, italic, underline, strike, link_url)
            krow[c] = link_key
            if w == 2:
                cell_bg2 = bg_override if bg_override is not None else row[c + 1].bg
                row[c + 1] = Cell(
                    "", fg, cell_bg2, bold, italic, underline, strike, link_url
                )
                krow[c + 1] = link_key
        c += w


class TextBackend:
    """Render a :class:`~fastenough.renderer.page.Page` to a :class:`TextGrid`."""

    __slots__ = ("_measurer", "ascii", "columns")

    def __init__(self, columns: int = 80, ascii: bool = False) -> None:
        self.columns = columns
        self.ascii = ascii
        self._measurer = CellMeasurer()

    def render(self, page: Page) -> TextGrid:
        """Lay out ``page`` at ``columns * 8`` CSS px and build a :class:`TextGrid`."""
        cw = self._measurer.cell_width
        ch = self._measurer.cell_height
        root = page.layout(width=self.columns * cw, measurer=self._measurer)

        # Iterative pre-order pass 1: find total row count.
        max_y = 0.0
        stack: list[BlockBox] = [root]
        while stack:
            box = stack.pop()
            max_y = max(max_y, box.border_box.bottom)
            for line in box.lines:
                max_y = max(max_y, line.rect.bottom)
            if box.marker is not None and box.marker.border_box.bottom > max_y:
                max_y = box.marker.border_box.bottom
            for child in box.children:
                if isinstance(child, BlockBox):
                    stack.append(child)

        num_rows = max(1, int((max_y + ch - 1e-6) // ch))
        cols = self.columns
        rows: list[list[Cell]] = [[_DEFAULT_CELL] * cols for _ in range(num_rows)]
        link_keys: list[list[int]] = [[0] * cols for _ in range(num_rows)]
        link_urls: dict[int, str] = {}
        link_key_map: dict[int, int] = {}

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

        # Iterative pre-order pass 2: paint backgrounds, <hr>, markers, and lines.
        # Tuple: (box, anc_underline, anc_strike, anc_link_key, anc_link_url)
        paint_stack: list[tuple[BlockBox, bool, bool, int, str | None]] = [
            (root, False, False, 0, None)
        ]
        while paint_stack:
            box, anc_ul, anc_st, anc_lkey, anc_lurl = paint_stack.pop()
            bstyle = box.style
            decor = bstyle["text-decoration-line"]
            cur_ul = anc_ul or ("underline" in decor)
            cur_st = anc_st or ("line-through" in decor)
            cur_lkey, cur_lurl = _link_for_element(box.element, anc_lkey, anc_lurl)

            # Fill block background over border box.
            bg = _bg_color(bstyle)
            if (
                bg is not None
                and box.border_box.width > 0
                and box.border_box.height > 0
            ):
                c0 = max(0, round(box.border_box.x / cw))
                c1 = min(cols, round(box.border_box.right / cw))
                r0 = max(0, round(box.border_box.y / ch))
                r1 = min(num_rows, round(box.border_box.bottom / ch))
                for r in range(r0, r1):
                    row = rows[r]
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

            # <hr> special case.
            if (
                box.element is not None
                and getattr(box.element, "local_name", None) == "hr"
            ):
                r = round(box.border_box.y / ch)
                cb = box.content_box
                c0 = max(0, round(cb.x / cw))
                c1 = min(cols, round(cb.right / cw))
                if 0 <= r < num_rows and c1 > c0:
                    hr_char = "-" if self.ascii else "─"
                    hr_fg = _fg_color(bstyle)
                    _draw_text(
                        rows,
                        link_keys,
                        cols,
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
                    )

            # Outside ::marker.
            if box.marker is not None and box.marker.is_outside:
                m = box.marker
                mr = round(m.border_box.y / ch)
                mc = round(m.border_box.x / cw)
                m_text = _format_text_for_marker(m, self.ascii)
                mstyle = m.style
                _draw_text(
                    rows,
                    link_keys,
                    cols,
                    mr,
                    mc,
                    m_text,
                    _fg_color(mstyle),
                    _bg_color(mstyle),
                    mstyle["font-weight"] >= 600,
                    mstyle["font-style"] in ("italic", "oblique"),
                    cur_ul,
                    cur_st,
                    cur_lurl,
                    cur_lkey,
                )

            # Inline lines.
            for line in box.lines:
                for frag in line.fragments:
                    fr = frag.rect
                    r = round(fr.y / ch)
                    c = round(fr.x / cw)
                    fstyle = frag.style
                    fg = _fg_color(fstyle)
                    bold = fstyle["font-weight"] >= 600
                    italic = fstyle["font-style"] in ("italic", "oblique")
                    frag_ul = cur_ul
                    frag_st = cur_st
                    frag_lkey = cur_lkey
                    frag_lurl = cur_lurl
                    frag_bg: tuple[int, int, int] | None = None

                    for anc in frag.ancestors:
                        astyle = anc.style
                        adecor = astyle["text-decoration-line"]
                        if "underline" in adecor:
                            frag_ul = True
                        if "line-through" in adecor:
                            frag_st = True
                        abg = _bg_color(astyle)
                        if abg is not None:
                            frag_bg = abg
                        frag_lkey, frag_lurl = _link_for_element(
                            anc.element, frag_lkey, frag_lurl
                        )

                    fdecor = fstyle["text-decoration-line"]
                    if "underline" in fdecor:
                        frag_ul = True
                    if "line-through" in fdecor:
                        frag_st = True
                    fbg = _bg_color(fstyle)
                    if fbg is not None:
                        frag_bg = fbg
                    frag_lkey, frag_lurl = _link_for_element(
                        frag.box.element, frag_lkey, frag_lurl
                    )

                    if frag.text == "\t":
                        tab_cols = max(0, round(fr.width / cw))
                        text = " " * tab_cols
                    elif isinstance(frag.box, MarkerBox):
                        text = _format_text_for_marker(frag.box, self.ascii)
                    else:
                        text = frag.text

                    _draw_text(
                        rows,
                        link_keys,
                        cols,
                        r,
                        c,
                        text,
                        fg,
                        frag_bg,
                        bold,
                        italic,
                        frag_ul,
                        frag_st,
                        frag_lurl,
                        frag_lkey,
                    )

            for child in reversed(box.children):
                if isinstance(child, BlockBox):
                    paint_stack.append((child, cur_ul, cur_st, cur_lkey, cur_lurl))

        return TextGrid(rows, cols, link_keys, link_urls)
