"""Frames of styled cells and the screen that shows them.

A :class:`Frame` is what one screenful should look like. :class:`Screen`
enters raw mode and the alternate screen, writes frames (only the lines that
changed since the last one) and puts the terminal back as it was.

Every character written goes through :meth:`Frame.put`, which replaces
control and reordering characters, so text of a page cannot steer the
terminal.
"""

from __future__ import annotations

import atexit
import base64
import contextlib
import os
import select
import signal
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Protocol, Self

from fastenough.renderer.cellwidth import text_cell_width
from fastenough.renderer.colors import DEPTHS, nearest_16, nearest_256
from fastenough.renderer.terminal_safe import safe_text

from ..loop import EventLoop
from .graphics import Graphics, Picture

__all__ = [
    "DEPTHS",
    "MAX_COPY",
    "PLAIN",
    "Frame",
    "PosixMode",
    "Screen",
    "Style",
    "clean_text",
    "graphemes",
    "sgr",
]

# A terminal reporting a huge size must not make a frame exhaust memory.
MAX_ROWS = 1000
MAX_COLUMNS = 2000
# A terminal that takes nothing for this long is given up on.
WRITE_TIMEOUT = 5.0
# The most bytes of text that are copied to the clipboard.
MAX_COPY = 100_000
# Code points kept in one cell: a page can stack combining marks without end.
_MAX_CLUSTER = 32


@dataclass(frozen=True, slots=True)
class Style:
    """How a cell looks. Colours are RGB and reduced to the screen's depth."""

    fg: tuple[int, int, int] | None = None
    bg: tuple[int, int, int] | None = None
    bold: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False
    strike: bool = False
    dim: bool = False


PLAIN = Style()


_CURSOR_RESET = "\x1b]112\x1b\\"


def _luminance(rgb: tuple[int, int, int]) -> float:
    """WCAG relative luminance."""
    channels = []
    for value in rgb:
        c = value / 255.0
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _plain_under_cursor(
    rows: list[list[tuple[str, Style]]], cursor: tuple[int, int] | None
) -> list[list[tuple[str, Style]]]:
    """``rows``, with the cell under the cursor drawn unreversed when it is
    reversed in the terminal's own colours (an address bar). Its background
    would be the terminal's text colour, which is usually its cursor colour
    too, and no colour can be chosen without knowing it."""
    if cursor is None:
        return rows
    row, column = cursor
    if not (0 <= row < len(rows) and 0 <= column < len(rows[row])):
        return rows
    cluster, style = rows[row][column]
    if not style.reverse or style.fg is not None or style.bg is not None:
        return rows
    rows = list(rows)
    rows[row] = list(rows[row])
    rows[row][column] = (cluster, replace(style, reverse=False))
    return rows


def _cursor_rgb(frame: Frame, cursor: tuple[int, int]) -> tuple[int, int, int] | None:
    """The cursor colour that shows on the cell at ``cursor``: black on a
    light background, white on a dark one, the terminal's own (``None``) on
    the terminal's own background."""
    row, column = cursor
    if not (0 <= row < frame.rows and 0 <= column < frame.columns):
        return None
    style = frame.cells[row][column][1]
    background = style.fg if style.reverse else style.bg
    if background is None:
        return None
    # 0.179 is where black and white contrast equally with the background.
    return (0, 0, 0) if _luminance(background) > 0.179 else (255, 255, 255)


@lru_cache(maxsize=4096)
def sgr(style: Style, depth: str) -> str:
    """The SGR sequence that sets exactly ``style``, starting from any state."""
    codes = ["0"]
    for flag, code in (
        (style.bold, "1"),
        (style.dim, "2"),
        (style.italic, "3"),
        (style.underline, "4"),
        (style.reverse, "7"),
        (style.strike, "9"),
    ):
        if flag:
            codes.append(code)
    if depth != "none":
        for color, truecolor, index, basic in (
            (style.fg, "38;2", "38;5", 0),
            (style.bg, "48;2", "48;5", 1),
        ):
            if color is None:
                continue
            if depth == "truecolor":
                codes.append(f"{truecolor};{color[0]};{color[1]};{color[2]}")
            elif depth == "256":
                codes.append(f"{index};{nearest_256(color)}")
            else:
                codes.append(str(nearest_16(color)[basic]))
    return f"\x1b[{';'.join(codes)}m"


def graphemes(text: str) -> list[str]:
    """``text`` in user-perceived characters, close to UAX 29.

    Combining marks, variation selectors, zero-width joiner sequences, skin
    tone modifiers and flag pairs stay with their base. Hangul jamo and
    Indic conjuncts are not joined.
    """
    if text.isascii():
        return list(text)
    clusters: list[str] = []
    flags = 0
    for ch in text:
        code = ord(ch)
        joins = False
        regional = 0x1F1E6 <= code <= 0x1F1FF
        if clusters and len(clusters[-1]) < _MAX_CLUSTER:
            previous = clusters[-1][-1]
            joins = (
                previous == "\u200d"
                or ch == "\u200d"
                or 0x1F3FB <= code <= 0x1F3FF
                or unicodedata.category(ch) in ("Mn", "Me", "Mc")
                or (regional and flags % 2 == 1)
            ) and previous >= " "
        flags = flags + 1 if regional else 0
        if joins:
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


class Frame:
    """``rows`` by ``columns`` cells, each a cluster of text and a style.

    A wide character takes its cell and the next, which holds ``""``.
    """

    def __init__(self, rows: int, columns: int, style: Style = PLAIN) -> None:
        self.rows = max(0, min(rows, MAX_ROWS))
        self.columns = max(0, min(columns, MAX_COLUMNS))
        self.cells: list[list[tuple[str, Style]]] = [
            [(" ", style)] * self.columns for _ in range(self.rows)
        ]

    def put(
        self,
        row: int,
        column: int,
        text: str,
        style: Style = PLAIN,
        width: int | None = None,
    ) -> int:
        """Write ``text`` from a cell on, clipped to ``width`` cells.

        Returns the column after the last cell written.
        """
        if not 0 <= row < self.rows:
            return column
        limit = self.columns
        if width is not None:
            limit = min(limit, column + width)
        cells = self.cells[row]
        # No more clusters than cells can be shown, so do not split them all.
        room = max(0, limit - column) + max(0, -column)
        for cluster in graphemes(safe_text(text[: room * _MAX_CLUSTER])):
            size = text_cell_width(cluster)
            if size == 0:
                continue
            end = column + size
            if end > limit:
                break
            if column >= 0:
                self._clear_halves(cells, column, end)
                cells[column] = (cluster, style)
                for i in range(column + 1, end):
                    cells[i] = ("", style)
            column = end
        return column

    def _clear_halves(
        self, cells: list[tuple[str, Style]], start: int, end: int
    ) -> None:
        """Blank what is left of wide characters that ``start:end`` cuts."""
        if cells[start][0] == "":
            i = start - 1
            while i >= 0 and cells[i][0] == "":
                cells[i] = (" ", cells[i][1])
                i -= 1
            if i >= 0:
                cells[i] = (" ", cells[i][1])
        i = end
        while i < len(cells) and cells[i][0] == "":
            cells[i] = (" ", cells[i][1])
            i += 1

    def blit(
        self,
        row: int,
        column: int,
        cells: Sequence[tuple[str, Style]],
        width: int,
        start: int = 0,
    ) -> None:
        """Copy ``width`` cells of ``cells``, from ``start``, to a row.

        A wide character cut by either edge leaves blanks.
        """
        if not 0 <= row < self.rows or column < 0:
            return
        width = min(width, self.columns - column)
        if width <= 0:
            return
        part = list(cells[start : start + width])
        index = 0
        while index < len(part):
            cluster, style = part[index]
            if not cluster.isprintable():
                cluster = safe_text(cluster[:_MAX_CLUSTER])
            size = max(1, text_cell_width(cluster))
            tail = part[index + 1 : index + size]
            if (
                not text_cell_width(cluster)
                or len(tail) != size - 1
                or any(other for other, _ in tail)
            ):
                part[index] = (" ", style)
                size = 1
            else:
                part[index] = (cluster, style)
            index += size
        target = self.cells[row]
        self._clear_halves(target, column, column + len(part))
        target[column : column + len(part)] = part

    def fill(
        self,
        row: int,
        column: int,
        height: int,
        width: int,
        style: Style = PLAIN,
        char: str = " ",
    ) -> None:
        start = max(0, column)
        end = min(self.columns, column + width)
        if end <= start:
            return
        for r in range(max(0, row), min(self.rows, row + height)):
            cells = self.cells[r]
            self._clear_halves(cells, start, end)
            cells[start:end] = [(char, style)] * (end - start)

    def text(self, row: int) -> str:
        """The characters of one row, for tests and debugging."""
        return "".join(cluster for cluster, _ in self.cells[row])


class Mode(Protocol):
    """Switches the terminal to raw input and back."""

    def enter(self) -> None: ...

    def leave(self) -> None: ...


class PosixMode:
    """Raw mode through ``termios``: no echo, no line editing, no signals keys.

    The attributes found on the first :meth:`enter` are the ones restored, so
    entering again after a stop cannot save the raw ones.
    """

    def __init__(self, fd: int) -> None:
        self.fd = fd
        self._saved: list | None = None
        # Set when the terminal stopped reading: do not wait for its output.
        self.stalled = False

    def enter(self) -> None:
        import termios

        if self._saved is None:
            self._saved = termios.tcgetattr(self.fd)
        mode = termios.tcgetattr(self.fd)
        mode[0] &= ~(
            termios.BRKINT
            | termios.ICRNL
            | termios.INLCR
            | termios.IGNCR
            | termios.INPCK
            | termios.ISTRIP
            | termios.IXON
        )
        mode[1] &= ~termios.OPOST
        mode[2] = (mode[2] & ~termios.CSIZE) | termios.CS8
        mode[3] &= ~(termios.ECHO | termios.ICANON | termios.IEXTEN | termios.ISIG)
        # One byte at least: a read after the loop saw the terminal readable
        # does not block, and an empty read still means the terminal is gone.
        mode[6][termios.VMIN] = 1
        mode[6][termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSADRAIN, mode)

    def leave(self) -> None:
        import termios

        if self._saved is None:
            return
        if self.stalled:
            termios.tcflush(self.fd, termios.TCOFLUSH)
            termios.tcsetattr(self.fd, termios.TCSANOW, self._saved)
        else:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self._saved)


def write_all(fd: int, data: bytes, timeout: float = WRITE_TIMEOUT) -> None:
    """Write all of ``data``; :class:`TimeoutError` if the reader takes nothing
    for ``timeout`` seconds."""
    view = memoryview(data)
    if os.name != "posix":
        while view:
            view = view[os.write(fd, view) :]
        return
    # A blocking write to a terminal that stopped reading never returns. The
    # flag is shared with whoever else holds the terminal, so it is put back.
    blocking = os.get_blocking(fd)
    os.set_blocking(fd, False)
    try:
        while view:
            try:
                view = view[os.write(fd, view) :]
            except BlockingIOError:
                if not select.select([], [fd], [], timeout)[1]:
                    raise TimeoutError("the terminal stopped reading") from None
    finally:
        os.set_blocking(fd, blocking)


def clean_text(text: str) -> str:
    """``text`` to be copied or pasted: line ends as ``"\\n"``, and no control
    characters but those and tabs."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        ch
        for ch in text
        if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cs")
    )


class Screen:
    """The alternate screen of a terminal in raw mode.

    Use it as a context manager, so the terminal is restored on exit and on an
    exception. :meth:`attach` adds what needs an event loop: ``SIGTERM``,
    ``SIGHUP``, ``SIGINT``, stopping and continuing, and resizes.
    """

    def __init__(
        self,
        out_fd: int,
        in_fd: int | None = None,
        *,
        depth: str = "truecolor",
        mouse: bool = True,
        mouse_motion: bool = False,
        paste: bool = True,
        focus: bool = True,
        synchronized: bool = False,
        kitty_keyboard: bool = False,
        graphics: str | None = None,
        cell_size: tuple[int, int] = (8, 16),
        mode: Mode | None = None,
        write_timeout: float = WRITE_TIMEOUT,
        cursor_color: bool | None = None,
    ) -> None:
        if depth not in DEPTHS:
            raise ValueError(f"unknown color depth: {depth!r}")
        self.out_fd = out_fd
        self.depth = depth
        self.mouse = mouse
        self.mouse_motion = mouse_motion
        self.paste = paste
        self.focus = focus
        self.synchronized = synchronized
        self.kitty_keyboard = kitty_keyboard
        self.graphics = None if graphics is None else Graphics(graphics, cell_size)
        self.write_timeout = write_timeout
        # Called after the screen gave up on a terminal that stopped reading.
        self.on_stall: Callable[[], object] | None = None
        if mode is None:
            mode = _default_mode(out_fd if in_fd is None else in_fd)
        self._mode = mode
        self.active = False
        self.on_repaint: Callable[[], object] | None = None
        self._previous: list[list[tuple[str, Style]]] | None = None
        self._cursor: tuple[int, int] | None = None
        # The cursor's colour follows the cell under it (OSC 12), so that it
        # shows on a page's light background in a dark terminal. Not without
        # colours, and not on the Linux console, which does not know OSC 12.
        self._cursor_color_given = cursor_color
        self.cursor_color = self._wants_cursor_color()
        # What the cursor's colour was set to; None is the terminal's own.
        self._cursor_rgb: tuple[int, int, int] | None = None
        # The Linux console and dumb terminals have no OSC 52.
        self._clipboard = os.environ.get("TERM") not in ("linux", "dumb")
        self._tmux = bool(os.environ.get("TMUX"))

    def _wants_cursor_color(self) -> bool:
        if self._cursor_color_given is not None:
            return self._cursor_color_given
        return self.depth != "none" and os.environ.get("TERM") not in ("linux", "dumb")

    def set_depth(self, depth: str) -> None:
        """Write colors at another depth from the next frame on, which is
        written whole."""
        if depth not in DEPTHS:
            raise ValueError(f"unknown color depth: {depth!r}")
        self.depth = depth
        self.cursor_color = self._wants_cursor_color()
        reset = not self.cursor_color and self._cursor_rgb is not None
        self.invalidate()
        if reset:
            self._cursor_rgb = None
            if self.active:
                try:
                    self._write(_CURSOR_RESET)
                except TimeoutError:
                    self._stalled()

    def size(self) -> tuple[int, int]:
        """The terminal's ``(rows, columns)``; 24 by 80 when it does not say."""
        try:
            columns, rows = os.get_terminal_size(self.out_fd)
        except OSError:
            columns, rows = 0, 0
        return (min(rows or 24, MAX_ROWS), min(columns or 80, MAX_COLUMNS))

    # Entering and leaving.

    def enter(self) -> None:
        if self.active:
            return
        self.active = True
        atexit.register(self.leave)
        try:
            self._mode.enter()
            self._write(self._enter_sequence())
        except BaseException:
            self.leave()
            raise
        self.invalidate()

    def leave(self) -> None:
        """Put the terminal back. Safe to call twice or after it is gone."""
        if not self.active:
            return
        self.active = False
        atexit.unregister(self.leave)
        try:
            if not getattr(self._mode, "stalled", False):
                try:
                    if self.graphics is not None:
                        self._write_bytes(b"".join(self.graphics.forget()))
                    self._write(self._leave_sequence())
                except TimeoutError:
                    if isinstance(self._mode, PosixMode):
                        self._mode.stalled = True
                except OSError:
                    pass
        finally:
            with contextlib.suppress(OSError, _termios_error()):
                self._mode.leave()

    def __enter__(self) -> Self:
        self.enter()
        return self

    def __exit__(self, *exc: object) -> None:
        self.leave()

    def _enter_sequence(self) -> str:
        parts = ["\x1b[?1049h\x1b[0m\x1b[?25l\x1b[?7l\x1b[2J"]
        if self.kitty_keyboard:
            # Flags 1: disambiguate escape codes. The alternate screen has its
            # own stack, so this goes after switching to it.
            parts.append("\x1b[>1u")
        if self.mouse:
            motion = "1003" if self.mouse_motion else "1002"
            parts.append(f"\x1b[?1000h\x1b[?{motion}h\x1b[?1006h")
        if self.paste:
            parts.append("\x1b[?2004h")
        if self.focus:
            parts.append("\x1b[?1004h")
        return "".join(parts)

    def _leave_sequence(self) -> str:
        parts = []
        if self.synchronized:
            parts.append("\x1b[?2026l")
        if self.focus:
            parts.append("\x1b[?1004l")
        if self.paste:
            parts.append("\x1b[?2004l")
        if self.mouse:
            parts.append("\x1b[?1006l\x1b[?1003l\x1b[?1002l\x1b[?1000l")
        if self.kitty_keyboard:
            parts.append("\x1b[<u")
        if self._cursor_rgb is not None:
            parts.append(_CURSOR_RESET)
            self._cursor_rgb = None
        parts.append("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
        return "".join(parts)

    # Stopping, continuing and ending.

    def attach(
        self,
        loop: EventLoop,
        *,
        on_resize: Callable[[int, int], object] | None = None,
        on_repaint: Callable[[], object] | None = None,
        on_quit: Callable[[], object] | None = None,
    ) -> None:
        """Handle the terminal's signals on ``loop``.

        ``on_resize(rows, columns)`` follows ``SIGWINCH``; ``on_repaint()``
        follows a resume, and should draw the frame again; ``on_quit()``
        follows ``SIGTERM``, ``SIGHUP`` and ``SIGINT`` (by default it stops
        the loop, and leaving the ``with`` block restores the terminal).
        """
        self.on_repaint = on_repaint
        quit_callback = loop.stop if on_quit is None else on_quit
        for name in ("SIGTERM", "SIGHUP", "SIGINT"):
            signum = getattr(signal, name, None)
            if signum is not None:
                loop.add_signal(signum, quit_callback)
        if hasattr(signal, "SIGTSTP"):
            loop.add_signal(signal.SIGTSTP, self.suspend)
            loop.add_signal(signal.SIGCONT, self.resume)
        if hasattr(signal, "SIGWINCH") and on_resize is not None:

            def resized() -> None:
                self.invalidate()
                on_resize(*self.size())

            loop.add_signal(signal.SIGWINCH, resized)

    def suspend(self) -> None:
        """Restore the terminal, stop the process group, and come back.

        Raw mode turns Ctrl+Z into an ordinary key: call this for it.
        """
        if not hasattr(signal, "SIGTSTP") or not self.active:
            return
        self.leave()
        previous = signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        try:
            # The process stops here. Where nothing could continue it (an
            # orphaned process group) the kernel drops the signal instead.
            os.kill(0, signal.SIGTSTP)
        finally:
            signal.signal(signal.SIGTSTP, previous)
        self.enter()
        if self.on_repaint is not None:
            self.on_repaint()

    def resume(self) -> None:
        """After ``SIGCONT``: set the modes again, since a shell may have them.

        Also covers ``SIGSTOP``, which cannot be caught.
        """
        if not self.active:
            return
        self._mode.enter()
        # Popping first keeps one entry on the keyboard protocol's stack.
        pop = "\x1b[<u" if self.kitty_keyboard else ""
        self._write(pop + self._enter_sequence())
        self.invalidate()
        if self.on_repaint is not None:
            self.on_repaint()

    # The clipboard.

    def copy(self, text: str) -> bool:
        """Ask the terminal to put ``text`` on the clipboard (``OSC 52``).

        The text is cleaned with :func:`clean_text` and cut to
        :data:`MAX_COPY` bytes. ``False`` when nothing was written: there is
        no text, no terminal, or one without a clipboard. A terminal does not
        answer, so ``True`` does not say that it obeyed.
        """
        if not (self.active and self._clipboard and os.isatty(self.out_fd)):
            return False
        data = clean_text(text).encode("utf-8")[:MAX_COPY]
        # The cut may leave part of a character.
        data = data.decode("utf-8", "ignore").encode("utf-8")
        if not data:
            return False
        sequence = b"\x1b]52;c;" + base64.b64encode(data) + b"\x1b\\"
        if self._tmux:
            # tmux takes the plain form only with "set-clipboard on", and
            # passes the wrapped one on only with "allow-passthrough on".
            doubled = sequence.replace(b"\x1b", b"\x1b\x1b")
            sequence += b"\x1bPtmux;" + doubled + b"\x1b\\"
        try:
            self._write_bytes(sequence)
        except TimeoutError:
            self._stalled()
            return False
        return True

    # Drawing.

    def invalidate(self) -> None:
        """Forget what is on the screen, so the next frame is written whole."""
        self._previous = None
        self._cursor = None

    def draw(
        self,
        frame: Frame,
        cursor: tuple[int, int] | None = None,
        pictures: Sequence[Picture] = (),
    ) -> None:
        """Show ``frame``, with the cursor at ``(row, column)`` or hidden, and
        ``pictures`` over its cells where the screen draws images."""
        if not self.active:
            return
        parts: list[str] = []
        graphics = self.graphics
        shown: list[Picture] = []
        previous = self._previous
        if previous is not None and (
            len(previous) != frame.rows
            or (previous and len(previous[0]) != frame.columns)
        ):
            previous = None
        if graphics is not None:
            shown = graphics.visible(pictures, frame.rows, frame.columns)
            if graphics.must_clear(shown):
                previous = None
            elif previous is not None and (stale := graphics.stale_rows(shown)):
                previous = [
                    None if number in stale else row
                    for number, row in enumerate(previous)
                ]
        if previous is None:
            parts.append("\x1b[0m\x1b[2J")
        written: set[int] = set()
        rows = _plain_under_cursor(frame.cells, cursor)
        for number, row in enumerate(rows):
            if previous is None or previous[number] != row:
                parts.append(self._render_row(number, row))
                written.add(number)
        images = []
        if graphics is not None:
            images = graphics.draw(shown, written, previous is None)
        color = ""
        if cursor is not None and self.cursor_color:
            wanted = _cursor_rgb(frame, cursor)
            if wanted != self._cursor_rgb:
                if wanted is None:
                    color = _CURSOR_RESET
                else:
                    color = "\x1b]12;#{:02x}{:02x}{:02x}\x1b\\".format(*wanted)
                self._cursor_rgb = wanted
        if not parts and not images and not color and cursor == self._cursor:
            return
        head = "\x1b[?25l"
        if cursor is None:
            tail = ""
        else:
            tail = f"{color}\x1b[{cursor[0] + 1};{cursor[1] + 1}H\x1b[?25h"
        data = b"".join(
            [
                (head + "".join(parts)).encode("utf-8", "replace"),
                *images,
                tail.encode("ascii"),
            ]
        )
        if self.synchronized:
            data = b"\x1b[?2026h" + data + b"\x1b[?2026l"
        try:
            self._write_bytes(data)
        except TimeoutError:
            self._stalled()
            return
        self._previous = [list(row) for row in rows]
        self._cursor = cursor

    def _render_row(self, number: int, row: list[tuple[str, Style]]) -> str:
        parts = [f"\x1b[{number + 1};1H"]
        ascii_only = all(cluster.isascii() for cluster, _ in row)
        if not ascii_only:
            # A terminal may draw a character narrower than counted: clear
            # first, and place what follows by column.
            parts.append("\x1b[0m\x1b[2K")
        current: Style | None = None
        reposition = False
        for column, (cluster, style) in enumerate(row):
            if not cluster:
                continue
            if reposition:
                parts.append(f"\x1b[{column + 1}G")
                reposition = False
            if style != current:
                parts.append(sgr(style, self.depth))
                current = style
            parts.append(cluster)
            if not ascii_only and not cluster.isascii():
                reposition = True
        parts.append("\x1b[0m")
        return "".join(parts)

    def _write(self, data: str) -> None:
        self._write_bytes(data.encode("utf-8", "replace"))

    def _write_bytes(self, data: bytes) -> None:
        write_all(self.out_fd, data, self.write_timeout)

    def _stalled(self) -> None:
        if isinstance(self._mode, PosixMode):
            self._mode.stalled = True
        self.leave()
        if self.on_stall is not None:
            self.on_stall()


def _default_mode(fd: int) -> Mode:
    if os.name == "posix":
        return PosixMode(fd)
    from .input_windows import WindowsConsoleMode

    return WindowsConsoleMode()


def _termios_error() -> type[BaseException]:
    try:
        import termios
    except ImportError:
        return OSError
    return termios.error
