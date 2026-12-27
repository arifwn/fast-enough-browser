"""The terminal browser's controls, drawn on a :class:`~.output.Frame`.

A widget's ``handle(event)`` returns ``None`` for an event it does not use,
else a word saying what happened, and ``draw`` puts it in a frame. None of
them does I/O. Text from a page or the network may be given to any of them.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from fastenough.renderer.cellwidth import text_cell_width
from fastenough.renderer.grid import Cell
from fastenough.renderer.terminal_safe import safe_text, safe_url

from .colors import TerminalColors
from .input import Event, KeyEvent, Modifiers, MouseEvent, PasteEvent
from .output import PLAIN, Frame, Style, graphemes

__all__ = [
    "BAR",
    "PAGE_BACKGROUND",
    "PAGE_TEXT",
    "HelpScreen",
    "LineEditor",
    "Menu",
    "MenuItem",
    "PopupList",
    "ScrollView",
    "StatusLine",
    "elide_end",
    "elide_middle",
    "grid_cells",
    "text_cells",
]

Row = Sequence[tuple[str, Style]]

# The bars: black on light grey. Reversed, so that a terminal without colours
# still shows a bar; with colours they are known, so the cursor's colour can
# be chosen to show on them (a reversed bar in the terminal's own colours
# would have its text colour as background, usually its cursor colour too).
BAR = Style(fg=(225, 225, 225), bg=(0, 0, 0), reverse=True)
_BAR = BAR
_WHEEL_LINES = 3
_COLUMN_STEP = 8
# The menu's mark of the current choice, a submenu's arrow and the way back.
# East Asian width N, one cell in every terminal; ASCII where the locale is
# not UTF-8.
MENU_GLYPHS = {"mark": "✓", "open": "›", "back": "‹"}  # noqa: RUF001
MENU_ASCII_GLYPHS = {"mark": "*", "open": ">", "back": "<"}
# The box: corners, lines and the scroll marks, as PopupList draws them.
_BOX = ("┌┐└┘", "─", "│", "↑↓")
_ASCII_BOX = ("++++", "-", "|", "^v")


def _take(clusters: Iterable[str], width: int) -> list[str]:
    """The leading clusters that fit ``width`` cells."""
    taken = []
    for cluster in clusters:
        width -= text_cell_width(cluster)
        if width < 0:
            break
        taken.append(cluster)
    return taken


def elide_end(text: str, width: int) -> str:
    """``text`` cut to ``width`` cells, ending in ``…`` if it was cut."""
    clusters = graphemes(text[: max(0, width) * 32 + 1])
    if len(_take(clusters, width)) == len(clusters) and len(text) <= width * 32 + 1:
        return text
    if width <= 0:
        return ""
    return "".join(_take(clusters, width - 1)) + "…"


def elide_middle(text: str, width: int) -> str:
    """``text`` cut to ``width`` cells with ``…`` in the middle.

    Both ends stay, as a URL's host and file name are what tell it apart.
    """
    if len(text) <= width * 32 and text_cell_width(text) <= width:
        return text
    if width <= 0:
        return ""
    room = width - 1
    head = _take(graphemes(text[: room * 32]), (room + 1) // 2)
    used = sum(map(text_cell_width, head))
    tail = _take(reversed(graphemes(text[-room * 32 :] if room else "")), room - used)
    return "".join(head) + "…" + "".join(reversed(tail))


def text_cells(text: str, style: Style = PLAIN) -> list[tuple[str, Style]]:
    """One row of cells for a string."""
    cells: list[tuple[str, Style]] = []
    for cluster in graphemes(safe_text(text)):
        size = text_cell_width(cluster)
        if size:
            cells.append((cluster, style))
            cells += [("", style)] * (size - 1)
    return cells


# What a page shows where it sets no colour, as in a browser: the renderer's
# text mode leaves white backgrounds and black text unset (``None``).
PAGE_BACKGROUND = (255, 255, 255)
PAGE_TEXT = (0, 0, 0)


def grid_cells(
    row: Iterable[Cell],
    *,
    page_colors: bool = True,
    terminal: TerminalColors | None = None,
) -> list[tuple[str, Style]]:
    """A row of the renderer's ``TextGrid`` as cells for a :class:`ScrollView`.

    With ``page_colors`` an unset background is white and unset text black,
    as the page would be drawn in a browser, whatever the terminal's own
    colours; without it they stay the terminal's. ``terminal`` draws with the
    terminal's own colours instead (:class:`~.colors.TerminalColors`).
    """
    styles: dict[tuple, Style] = {}
    cells = []
    for cell in row:
        fg, bg = cell.fg, cell.bg
        if terminal is not None:
            fg, bg = terminal.adapt(cell.char, fg, bg)
        elif page_colors:
            if fg is None:
                fg = PAGE_TEXT
            if bg is None:
                bg = PAGE_BACKGROUND
        key = (
            fg,
            bg,
            cell.bold,
            cell.italic,
            cell.underline,
            cell.strike,
            cell.reverse,
        )
        style = styles.get(key)
        if style is None:
            style = styles[key] = Style(
                fg=fg,
                bg=bg,
                bold=cell.bold,
                italic=cell.italic,
                underline=cell.underline,
                strike=cell.strike,
                reverse=cell.reverse,
            )
        cells.append((cell.char, style))
    return cells


def _is_word(cluster: str) -> bool:
    return unicodedata.category(cluster[0])[0] in "LNM"


class LineEditor:
    """One line of editable text: the address bar and the find bar.

    ``handle`` returns ``"submit"`` (Enter), ``"cancel"`` (Escape, Ctrl+C,
    Ctrl+G) or ``"edit"``. Words are runs of letters and digits. The cursor
    moves and deletes by grapheme.
    """

    MAX_LENGTH = 32768
    MAX_HISTORY = 200

    def __init__(self, text: str = "", history: list[str] | None = None) -> None:
        self.history = [] if history is None else history
        self.set_text(text)

    @property
    def text(self) -> str:
        return "".join(self._clusters)

    def set_text(self, text: str) -> None:
        """Replace the line, with the cursor at its end."""
        self._clusters = graphemes(self._clean(text))
        self.cursor = len(self._clusters)
        self._offset = 0
        self._recalled: int | None = None
        self._draft = ""

    def _clean(self, text: str) -> str:
        """Without controls and line ends, which a pasted URL may carry."""
        text = text[: self.MAX_LENGTH].replace("\t", " ")
        if text.isprintable():
            return text
        return "".join(
            ch
            for ch in text
            if unicodedata.category(ch) not in ("Cc", "Cs", "Zl", "Zp")
        )

    def insert(self, text: str) -> None:
        room = self.MAX_LENGTH - sum(map(len, self._clusters))
        before = "".join(self._clusters[: self.cursor]) + self._clean(text)[:room]
        # Segmented again, so that a combining mark joins what it follows.
        left = graphemes(before)
        self._clusters[: self.cursor] = left
        self.cursor = len(left)

    def _word_left(self) -> int:
        i = self.cursor
        while i and not _is_word(self._clusters[i - 1]):
            i -= 1
        while i and _is_word(self._clusters[i - 1]):
            i -= 1
        return i

    def _word_right(self) -> int:
        i, end = self.cursor, len(self._clusters)
        while i < end and not _is_word(self._clusters[i]):
            i += 1
        while i < end and _is_word(self._clusters[i]):
            i += 1
        return i

    def _delete(self, start: int, end: int) -> None:
        del self._clusters[start:end]
        self.cursor = start

    def _recall(self, step: int) -> None:
        position = len(self.history) if self._recalled is None else self._recalled
        new = min(len(self.history), max(0, position + step))
        if new == position:
            return
        if self._recalled is None:
            self._draft = self.text
        draft = self._draft
        self.set_text(draft if new == len(self.history) else self.history[new])
        self._draft = draft
        self._recalled = None if new == len(self.history) else new

    def _submit(self) -> None:
        text = self.text
        if text and self.history[-1:] != [text]:
            self.history.append(text)
            del self.history[: -self.MAX_HISTORY]
        self._recalled = None

    def handle(self, event: Event) -> str | None:
        if isinstance(event, PasteEvent):
            self.insert(event.text)
            return "edit"
        if not isinstance(event, KeyEvent):
            return None
        name, modifiers = event.name, event.modifiers
        ctrl = bool(modifiers & Modifiers.CTRL)
        alt = bool(modifiers & Modifiers.ALT)
        if ctrl or alt:
            name = name.lower()
        chord = (ctrl, alt, name)
        cursor, end = self.cursor, len(self._clusters)
        if name == "enter":
            self._submit()
            return "submit"
        if name == "escape" or chord in ((True, False, "c"), (True, False, "g")):
            return "cancel"
        if (name == "left" and (ctrl or alt)) or chord == (False, True, "b"):
            self.cursor = self._word_left()
        elif (name == "right" and (ctrl or alt)) or chord == (False, True, "f"):
            self.cursor = self._word_right()
        elif name == "left" or chord == (True, False, "b"):
            self.cursor = max(0, cursor - 1)
        elif name == "right" or chord == (True, False, "f"):
            self.cursor = min(end, cursor + 1)
        elif name == "home" or chord == (True, False, "a"):
            self.cursor = 0
        elif name == "end" or chord == (True, False, "e"):
            self.cursor = end
        elif chord == (True, False, "k"):
            self._delete(cursor, end)
        elif chord == (True, False, "u"):
            self._delete(0, cursor)
        elif (name == "backspace" and (ctrl or alt)) or chord == (True, False, "w"):
            self._delete(self._word_left(), cursor)
        elif chord == (False, True, "d") or (name == "delete" and (ctrl or alt)):
            self._delete(cursor, self._word_right())
        elif name == "backspace" or chord == (True, False, "h"):
            self._delete(max(0, cursor - 1), cursor)
        elif name == "delete" or chord == (True, False, "d"):
            self._delete(cursor, min(end, cursor + 1))
        elif name == "up" or chord == (True, False, "p"):
            self._recall(-1)
        elif name == "down" or chord == (True, False, "n"):
            self._recall(1)
        elif event.text and not ctrl and not alt and name != "tab":
            self.insert(event.text)
        else:
            return None
        return "edit"

    def _start_before(self, index: int, width: int) -> int:
        """The first cluster from which ``index`` is at most ``width`` cells on."""
        while index:
            width -= text_cell_width(self._clusters[index - 1])
            if width < 0:
                break
            index -= 1
        return index

    def draw(
        self, frame: Frame, row: int, column: int, width: int, style: Style = PLAIN
    ) -> tuple[int, int]:
        """Draw the line; return where the cursor belongs."""
        frame.fill(row, column, 1, width, style)
        # Scroll so the cursor shows, and not further than the text needs.
        self._offset = max(
            min(
                self._offset,
                self.cursor,
                self._start_before(len(self._clusters), width - 1),
            ),
            self._start_before(self.cursor, width - 1),
        )
        shown = _take(self._clusters[self._offset : self._offset + width], width)
        frame.put(row, column, "".join(shown), style, width)
        before = self._clusters[self._offset : self.cursor]
        x = column + sum(map(text_cell_width, before))
        return (row, min(x, column + max(0, width - 1)))

    def place(self, column: int, *, from_end: bool = False) -> None:
        """Put the cursor ``column`` cells into the text, or that many before
        its end, and scroll from its start."""
        self._offset = 0
        if from_end:
            index = len(self._clusters)
            while index and column > 0:
                index -= 1
                column -= text_cell_width(self._clusters[index])
            self.cursor = index
            # The line shows its end, as the address did.
            self._offset = len(self._clusters)
        else:
            self.click(column)

    def click(self, offset: int) -> None:
        """Put the cursor where ``offset`` cells from the line's start show."""
        index = self._offset
        while index < len(self._clusters):
            offset -= text_cell_width(self._clusters[index])
            if offset < 0:
                break
            index += 1
        self.cursor = index


class StatusLine:
    """Progress and its URL on the left, a message on the right."""

    def __init__(self) -> None:
        self.progress = ""
        self.url = ""
        self.message = ""

    def draw(
        self, frame: Frame, row: int, column: int, width: int, style: Style = _BAR
    ) -> None:
        frame.fill(row, column, 1, width, style)
        busy = bool(self.progress or self.url)
        message = ""
        if self.message:
            room = width // 2 if busy else width
            message = elide_end(safe_text(self.message), room)
        used = text_cell_width(message)
        frame.put(row, column + width - used, message, style)
        room = width - used - (1 if message else 0)
        progress = elide_end(safe_text(self.progress), room)
        x = frame.put(row, column, progress, style)
        if self.url:
            if progress:
                x += 1
            url = elide_middle(safe_url(self.url), column + room - x)
            frame.put(row, x, url, style)


class ScrollView:
    """Rows of cells seen through a window, with a scroll bar on the right.

    ``top`` and ``left`` are the first row and column shown. ``handle`` takes
    keys and the mouse and returns ``"scroll"``.
    """

    def __init__(self, rows: Sequence[Row] = ()) -> None:
        self.top = 0
        self.left = 0
        self._area = (0, 0, 0, 0)  # row, column, height, width of the last draw
        self._dragging = False
        self.set_rows(rows)

    def set_rows(self, rows: Sequence[Row]) -> None:
        """Replace the content, keeping the position where it still exists."""
        self.rows = rows
        self.content_width = max(map(len, rows), default=0)
        self.scroll_to(self.top, self.left)

    @property
    def page_height(self) -> int:
        return self._area[2]

    @property
    def page_width(self) -> int:
        return max(0, self._area[3] - 1)

    def scroll_to(self, top: int, left: int | None = None) -> None:
        self.top = max(0, min(top, len(self.rows) - self.page_height))
        if left is not None:
            self.left = max(0, min(left, self.content_width - self.page_width))

    def scroll_by(self, rows: int, columns: int = 0) -> None:
        self.scroll_to(self.top + rows, self.left + columns)

    def handle(self, event: Event) -> str | None:
        if isinstance(event, MouseEvent):
            return self._mouse(event)
        if not isinstance(event, KeyEvent):
            return None
        page = max(1, self.page_height - 1)
        name, modifiers = event.name, event.modifiers
        if modifiers == Modifiers.CTRL and name.lower() in ("d", "u"):
            half = max(1, self.page_height // 2)
            self.scroll_by(half if name.lower() == "d" else -half)
        elif modifiers & (Modifiers.CTRL | Modifiers.ALT):
            return None
        elif name in ("down", "j"):
            self.scroll_by(1)
        elif name in ("up", "k"):
            self.scroll_by(-1)
        elif name == "pagedown" or (name == "space" and not modifiers):
            self.scroll_by(page)
        elif name in ("pageup", "space"):
            self.scroll_by(-page)
        elif name == "home":
            self.scroll_to(0, 0)
        elif name == "end":
            self.scroll_to(len(self.rows))
        elif name == "left":
            self.scroll_by(0, -_COLUMN_STEP)
        elif name == "right":
            self.scroll_by(0, _COLUMN_STEP)
        else:
            return None
        return "scroll"

    def _mouse(self, event: MouseEvent) -> str | None:
        row, column, height, width = self._area
        if event.action == "release" and self._dragging:
            self._dragging = False
            return "scroll"
        if self._dragging and event.action == "move":
            self._drag(event.row - row)
            return "scroll"
        inside = row <= event.row < row + height and column <= event.column
        if not inside or event.column >= column + width:
            return None
        if event.action == "wheel":
            sideways = event.button in ("wheelleft", "wheelright")
            back = event.button in ("wheelup", "wheelleft")
            step = -_WHEEL_LINES if back else _WHEEL_LINES
            if sideways or event.modifiers & Modifiers.SHIFT:
                self.scroll_by(0, step)
            else:
                self.scroll_by(step)
            return "scroll"
        on_bar = event.column == column + width - 1
        if on_bar and event.button == "left" and event.action == "press":
            self._dragging = True
            self._drag(event.row - row)
            return "scroll"
        return None

    def _drag(self, offset: int) -> None:
        span = max(1, self.page_height - 1)
        hidden = max(0, len(self.rows) - self.page_height)
        self.scroll_to(round(hidden * min(span, max(0, offset)) / span))

    def _thumb(self, height: int) -> tuple[int, int]:
        """The scroll bar's thumb: its first row and its length."""
        total = len(self.rows)
        if total <= height:
            return (0, 0)
        length = max(1, height * height // total)
        hidden = total - height
        start = (self.top * (height - length) + hidden // 2) // hidden
        return (start, length)

    def draw(
        self, frame: Frame, row: int, column: int, height: int, width: int
    ) -> None:
        height, width = max(0, height), max(0, width)
        self._area = (row, column, height, width)
        self.scroll_to(self.top, self.left)
        frame.fill(row, column, height, width)
        if not width:
            return
        for y, cells in enumerate(self.rows[self.top : self.top + height]):
            frame.blit(row + y, column, cells, width - 1, self.left)
        start, length = self._thumb(height)
        for y in range(height):
            thumb = start <= y < start + length
            frame.put(row + y, column + width - 1, "█" if thumb else "│")


class PopupList:
    """The list a ``<select>`` opens, over the page.

    ``anchor`` is the ``(row, column)`` of the control: the box goes below it,
    or above where there is no room. ``handle`` returns ``"select"``,
    ``"cancel"`` or ``"move"``.
    """

    def __init__(
        self, items: Sequence[str], selected: int = 0, anchor: tuple[int, int] = (0, 0)
    ) -> None:
        self.items = list(items)
        self.selected = max(0, min(selected, len(self.items) - 1))
        self.anchor = anchor
        self._top = 0
        self._box = (0, 0, 0, 0)

    def _move(self, to: int) -> str:
        self.selected = max(0, min(to, len(self.items) - 1))
        return "move"

    def handle(self, event: Event) -> str | None:
        row, column, height, width = self._box
        if isinstance(event, MouseEvent):
            if event.action == "wheel":
                return self._move(
                    self.selected + (-1 if event.button == "wheelup" else 1)
                )
            if event.action != "press":
                return None
            if not (
                row <= event.row < row + height
                and column <= event.column < column + width
            ):
                return "cancel"
            index = self._top + event.row - row - 1
            if (
                event.button == "left"
                and row < event.row < row + height - 1
                and index < len(self.items)
            ):
                self.selected = index
                return "select"
            return "move"
        if not isinstance(event, KeyEvent):
            return None
        name, page = event.name, max(1, height - 3)
        if event.modifiers & (Modifiers.CTRL | Modifiers.ALT):
            return "cancel" if name.lower() in ("c", "g") else None
        if name in ("down", "j", "tab"):
            back = event.modifiers & Modifiers.SHIFT
            return self._move(self.selected + (-1 if back else 1))
        if name in ("up", "k"):
            return self._move(self.selected - 1)
        if name == "pagedown":
            return self._move(self.selected + page)
        if name == "pageup":
            return self._move(self.selected - page)
        if name == "home":
            return self._move(0)
        if name == "end":
            return self._move(len(self.items))
        if name in ("enter", "space"):
            return "select" if self.items else "cancel"
        if name in ("escape", "q"):
            return "cancel"
        return None

    def draw(self, frame: Frame) -> None:
        anchor_row, anchor_column = self.anchor
        longest = max((text_cell_width(item[:512]) for item in self.items), default=0)
        width = min(frame.columns, max(8, longest + 4))
        wanted = len(self.items) + 2
        below = frame.rows - anchor_row - 1
        above = anchor_row
        if wanted <= below or below >= above:
            height = min(wanted, max(below, 3), frame.rows)
            row = anchor_row + 1
        else:
            height = min(wanted, above)
            row = anchor_row - height
        row = max(0, min(row, frame.rows - height))
        column = max(0, min(anchor_column, frame.columns - width))
        self._box = (row, column, height, width)
        inner = max(0, height - 2)
        if inner:
            self._top = min(self._top, self.selected)
            self._top = max(self._top, self.selected - inner + 1)
            self._top = max(0, min(self._top, len(self.items) - inner))
        frame.fill(row, column, height, width)
        horizontal = "─" * max(0, width - 2)
        frame.put(row, column, f"┌{horizontal}┐")
        frame.put(row + height - 1, column, f"└{horizontal}┘")
        for y in range(inner):
            frame.put(row + 1 + y, column, "│")
            frame.put(row + 1 + y, column + width - 1, "│")
            index = self._top + y
            if index >= len(self.items):
                continue
            style = _BAR if index == self.selected else PLAIN
            frame.fill(row + 1 + y, column + 1, 1, width - 2, style)
            label = elide_end(safe_text(self.items[index]), width - 4)
            frame.put(row + 1 + y, column + 2, label, style)
        if self._top > 0:
            frame.put(row, column + width - 2, "↑")
        if self._top + inner < len(self.items):
            frame.put(row + height - 1, column + width - 2, "↓")


class MenuItem(NamedTuple):
    """One row of a :class:`Menu`. An item with no label is a separator.

    ``key`` is shown at the right; an item with a ``submenu`` shows ``value``
    there with an arrow. ``checked`` is ``True`` or ``False`` in a list of
    choices, marking the current one, and ``hint`` says more about a choice.
    Those not ``enabled`` are dim and skipped.
    """

    label: str = ""
    key: str = ""
    action: str = ""
    enabled: bool = True
    value: str = ""
    hint: str = ""
    checked: bool | None = None
    submenu: tuple[MenuItem, ...] = ()


class Menu:
    """A menu below a button at the top right, or at ``at``, with submenus.

    ``at`` is the ``(row, column)`` it opens at, as a context menu: it is kept
    inside the screen, above the row where there is no room below.

    ``items`` are :class:`MenuItem` objects or ``(label, key, action,
    enabled)`` tuples. A submenu takes the menu's place; Left, Escape or a
    click on its title go back. ``handle`` returns ``"select"`` (``action``
    says which), ``"cancel"`` or ``"move"``.
    """

    def __init__(
        self,
        items: Sequence[MenuItem | tuple],
        *,
        unicode: bool = True,
        at: tuple[int, int] | None = None,
    ) -> None:
        self.at = at
        self.items = [MenuItem(*item) for item in items]
        self.title = ""
        self.unicode = unicode
        self.selected = self._first()
        self._top = 0
        self.box = (0, 0, 0, 0)
        # The menus this submenu was opened from.
        self._parents: list[tuple[list[MenuItem], str, int, int]] = []

    @property
    def action(self) -> str:
        return self.items[self.selected].action

    def _first(self) -> int:
        """The current choice, or else the first item that can be chosen."""
        usable = [i for i, item in enumerate(self.items) if item.enabled]
        current = [i for i in usable if self.items[i].checked]
        return (current or usable or [0])[0]

    def _move(self, step: int, start: int | None = None) -> str:
        """To the next enabled item from ``start`` on, going ``step``."""
        index = self.selected + step if start is None else start
        while 0 <= index < len(self.items):
            if self.items[index].enabled:
                self.selected = index
                break
            index += step
        return "move"

    def _choose(self) -> str:
        """Open the selected item's submenu, or say it was chosen."""
        item = self.items[self.selected]
        if not item.enabled:
            return "move"
        if not item.submenu:
            return "select"
        self._parents.append((self.items, self.title, self.selected, self._top))
        self.items, self.title = list(item.submenu), item.label
        self.selected, self._top = self._first(), 0
        return "move"

    def _back(self) -> str:
        self.items, self.title, self.selected, self._top = self._parents.pop()
        return "move"

    def handle(self, event: Event) -> str | None:
        row, column, height, width = self.box
        if isinstance(event, MouseEvent):
            if event.action == "wheel":
                return self._move(-1 if event.button == "wheelup" else 1)
            inside = (
                row <= event.row < row + height
                and column <= event.column < column + width
            )
            index = self._top + event.row - row - 1
            on_item = (
                inside
                and row < event.row < row + height - 1
                and index < len(self.items)
                and self.items[index].enabled
            )
            if event.action == "move":
                if on_item:
                    self.selected = index
                return "move"
            if event.action != "press":
                return None
            if not inside:
                return "cancel"
            if event.button == "left" and on_item:
                self.selected = index
                return self._choose()
            if event.button == "left" and self._parents and event.row == row:
                return self._back()
            return "move"
        if not isinstance(event, KeyEvent):
            return None
        name = event.name
        if event.modifiers & (Modifiers.CTRL | Modifiers.ALT):
            return "cancel" if name.lower() in ("c", "g") else None
        if name in ("escape", "left", "backspace"):
            if self._parents:
                return self._back()
            return "cancel" if name == "escape" else "move"
        if name in ("q", "m", "f10"):
            return "cancel"
        if name in ("down", "j", "tab"):
            return self._move(-1 if event.modifiers & Modifiers.SHIFT else 1)
        if name in ("up", "k"):
            return self._move(-1)
        if name == "home":
            return self._move(1, 0)
        if name == "end":
            return self._move(-1, len(self.items) - 1)
        if name == "right":
            return self._choose() if self.items[self.selected].submenu else "move"
        if name in ("enter", "space"):
            return self._choose()
        return None

    def _cut(self, text: str, width: int) -> str:
        cut = elide_end(text, width)
        return cut if self.unicode else cut.replace("…", "~")

    def _texts(self, item: MenuItem) -> tuple[str, str, str]:
        """An item's left and right text, and the arrow after the right."""
        glyphs = MENU_GLYPHS if self.unicode else MENU_ASCII_GLYPHS
        label = item.label
        if item.checked is not None:
            label = f"{glyphs['mark'] if item.checked else ' '} {label}"
        if item.submenu:
            return label, item.value, f" {glyphs['open']}"
        return label, item.hint or item.key, ""

    def draw(self, frame: Frame) -> None:
        corners, line, side, marks = _BOX if self.unicode else _ASCII_BOX
        glyphs = MENU_GLYPHS if self.unicode else MENU_ASCII_GLYPHS
        title = f"{glyphs['back']} {self.title} " if self._parents else ""
        wanted = text_cell_width(title) + 1
        for item in self.items:
            label, right, arrow = self._texts(item)
            used = text_cell_width(right) + len(arrow)
            wanted = max(wanted, text_cell_width(label) + (used + 2 if used else 0))
        width = min(frame.columns, wanted + 4)
        height = min(len(self.items) + 2, max(3, frame.rows - 1))
        if self.at is None:
            row, column = 1, frame.columns - width
        else:
            height = min(len(self.items) + 2, max(3, frame.rows))
            row, column = self.at
            column = max(0, min(column, frame.columns - width))
            if row + height > frame.rows:
                row -= height  # above the row it was asked on
            row = max(0, min(row, frame.rows - height))
        self.box = (row, column, height, width)
        inner = height - 2
        self._top = min(self._top, self.selected)
        self._top = max(self._top, self.selected - inner + 1)
        self._top = max(0, min(self._top, len(self.items) - inner))
        frame.fill(row, column, height, width)
        horizontal = line * max(0, width - 2)
        frame.put(row, column, f"{corners[0]}{horizontal}{corners[1]}")
        frame.put(row + height - 1, column, f"{corners[2]}{horizontal}{corners[3]}")
        if title:
            frame.put(row, column + 2, self._cut(title, width - 5))
        room = max(0, width - 4)
        for y in range(inner):
            at = row + 1 + y
            frame.put(at, column, side)
            frame.put(at, column + width - 1, side)
            index = self._top + y
            if index >= len(self.items):
                continue
            item = self.items[index]
            if not item.label:
                frame.put(at, column + 1, horizontal)
                continue
            style = PLAIN if item.enabled else Style(dim=True)
            if index == self.selected and item.enabled:
                style = _BAR
            frame.fill(at, column + 1, 1, width - 2, style)
            label, right, arrow = self._texts(item)
            label = self._cut(label, room - len(arrow))
            frame.put(at, column + 2, label, style)
            # What is left of the label: a value or a hint is cut to it, and
            # left out when nothing of use would stay; a key is never cut.
            left = room - text_cell_width(label) - len(arrow) - 2
            if right != item.key and left >= min(4, text_cell_width(right)):
                right = self._cut(right, left)
            if text_cell_width(right) > left:
                right = ""
            used = text_cell_width(right) + len(arrow)
            if used:
                frame.put(at, column + 2 + room - used, right + arrow, style)
        if self._top > 0:
            frame.put(row, column + width - 2, marks[0])
        if self._top + inner < len(self.items):
            frame.put(row + height - 1, column + width - 2, marks[1])


class HelpScreen:
    """A full screen of help. ``handle`` returns ``"close"`` or ``"scroll"``."""

    def __init__(self, lines: Sequence[str], title: str = "Help") -> None:
        self.title = title
        self.view = ScrollView([text_cells(line) for line in lines])

    def handle(self, event: Event) -> str | None:
        if isinstance(event, KeyEvent) and (
            event.name in ("escape", "q", "?")
            or (event.modifiers == Modifiers.CTRL and event.name.lower() == "c")
        ):
            return "close"
        return self.view.handle(event)

    def draw(self, frame: Frame) -> None:
        frame.fill(0, 0, frame.rows, frame.columns)
        frame.fill(0, 0, 1, frame.columns, _BAR)
        frame.put(0, 1, f"{self.title} (q to close)", _BAR)
        self.view.draw(frame, 1, 0, frame.rows - 1, frame.columns)
