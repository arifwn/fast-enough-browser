"""The terminal layer put together: ``python -m fastenough.ui.term.demo``.

An address bar, a long text to scroll, a status line counting on a timer, a
pop-up list and a help screen. It shows the layer working; it is not the
terminal shell and loads no page.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence

from ..loop import EventLoop
from . import capabilities
from .input import Event, KeyEvent, Modifiers, MouseEvent, ResizeEvent
from .output import Frame, Screen, Style
from .widgets import (
    HelpScreen,
    LineEditor,
    PopupList,
    ScrollView,
    StatusLine,
    text_cells,
)

__all__ = ["Demo", "main"]

_LABEL = " URL: "
_ADDRESS = Style(reverse=True)
_HEADING = Style(fg=(80, 160, 255), bold=True)
_HELP = (
    "g, Ctrl+L     edit the address (Enter accepts, Escape leaves it)",
    "Up/Down, k/j  scroll a line",
    "Left/Right    scroll sideways",
    "Space, PgDn   scroll a page (Shift+Space, PgUp: back)",
    "Home, End     top and bottom",
    "s             open a list",
    "?             this help",
    "Ctrl+Z        stop, and fg to come back",
    "q, Ctrl+C     quit",
)
_COLORS = ("red", "orange", "yellow", "green", "blue", "indigo", "violet")


def _document() -> list:
    rows = []
    for section in range(1, 21):
        rows.append(text_cells(f"Section {section}", _HEADING))
        rows.append(text_cells(""))
        rows += [
            text_cells(f"  line {section}.{line}: the quick brown fox, 漢字かな, é")
            for line in range(1, 9)
        ]
        rows.append(text_cells("  wide: " + "0123456789" * 12))
    return rows


class _StatusHandler(logging.Handler):
    """Log records would scribble over the screen: show them in the status."""

    def __init__(self, demo: Demo) -> None:
        super().__init__(logging.WARNING)
        self.demo = demo

    def emit(self, record: logging.LogRecord) -> None:
        self.demo.status.message = record.getMessage()


class Demo:
    def __init__(self, screen: Screen, loop: EventLoop, tick: float = 0.5) -> None:
        self.screen = screen
        self.loop = loop
        self.tick = tick
        self.address = LineEditor("https://example.org/")
        self.location = self.address.text
        self.view = ScrollView(_document())
        self.status = StatusLine()
        self.popup: PopupList | None = None
        self.help: HelpScreen | None = None
        self.editing = False
        self._count = 0
        self._draw_queued = False

    def start(self) -> None:
        self.loop.call_every(self.tick, self._count_up)
        self._count_up()
        self.draw()

    def _count_up(self) -> None:
        self._count += 1
        self.status.progress = f"Loading {self._count}"
        self.status.url = self.location
        self.request_draw()

    def request_draw(self) -> None:
        """Draw once after the events of this turn."""
        if not self._draw_queued:
            self._draw_queued = True
            self.loop.call_soon(self.draw)

    def draw(self) -> None:
        self._draw_queued = False
        frame = Frame(*self.screen.size())
        cursor = None
        if self.help is not None:
            self.help.draw(frame)
        else:
            self.view.draw(frame, 1, 0, frame.rows - 2, frame.columns)
            frame.fill(0, 0, 1, frame.columns, _ADDRESS)
            frame.put(0, 0, _LABEL, _ADDRESS)
            width = frame.columns - len(_LABEL)
            where = self.address.draw(frame, 0, len(_LABEL), width, _ADDRESS)
            self.status.draw(frame, frame.rows - 1, 0, frame.columns)
            if self.popup is not None:
                self.popup.draw(frame)
            elif self.editing:
                cursor = where
        self.screen.draw(frame, cursor)

    def handle(self, event: Event) -> None:
        if isinstance(event, ResizeEvent):
            self.screen.invalidate()
        elif (
            isinstance(event, KeyEvent)
            and event.modifiers == Modifiers.CTRL
            and event.name.lower() == "z"
        ):
            self.screen.suspend()
        elif self.help is not None:
            if self.help.handle(event) == "close":
                self.help = None
        elif self.popup is not None:
            self._in_popup(event)
        elif self.editing:
            self._in_address(event)
        else:
            self._in_page(event)
        self.request_draw()

    def _in_popup(self, event: Event) -> None:
        assert self.popup is not None
        result = self.popup.handle(event)
        if result == "select":
            self.status.message = f"chose {self.popup.items[self.popup.selected]}"
        if result in ("select", "cancel"):
            self.popup = None

    def _in_address(self, event: Event) -> None:
        if isinstance(event, MouseEvent):
            if event.action == "press" and event.row == 0:
                self.address.click(event.column - len(_LABEL))
            elif event.action == "press":
                self.editing = False
                self.address.set_text(self.location)
            return
        result = self.address.handle(event)
        if result == "submit":
            self.location = self.status.url = self.address.text
            self.status.message = "submitted"
            self.editing = False
        elif result == "cancel":
            self.address.set_text(self.location)
            self.editing = False

    def _in_page(self, event: Event) -> None:
        if isinstance(event, MouseEvent) and event.row == 0:
            if event.action == "press":
                self.editing = True
                self.address.click(event.column - len(_LABEL))
            return
        if isinstance(event, KeyEvent):
            name, modifiers = event.name, event.modifiers
            if modifiers == Modifiers.CTRL:
                name = f"ctrl+{name.lower()}"
            if name in ("q", "ctrl+c"):
                self.loop.stop()
                return
            if name == "?":
                self.help = HelpScreen(_HELP)
                return
            if name in ("g", "ctrl+l"):
                self.editing = True
                return
            if name == "s":
                self.popup = PopupList(_COLORS, anchor=(1, 4))
                return
        self.view.handle(event)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m fastenough.ui.term.demo", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--color", choices=capabilities.COLOR_CHOICES, default="auto")
    args = parser.parse_args(argv)
    if not (os.isatty(0) and os.isatty(1)):
        print("the demo needs a terminal", file=sys.stderr)
        return 1

    found = capabilities.detect(0, 1, color=args.color)
    abilities = found.capabilities
    logger = logging.getLogger("fastenough")
    with EventLoop() as loop:
        screen = Screen(
            1,
            0,
            depth=abilities.depth,
            synchronized=abilities.synchronized,
            kitty_keyboard=abilities.kitty_keyboard,
        )
        demo = Demo(screen, loop)
        handler = _StatusHandler(demo)
        propagate, logger.propagate = logger.propagate, False
        logger.addHandler(handler)
        try:
            with screen:
                screen.attach(
                    loop,
                    on_resize=lambda rows, columns: demo.handle(
                        ResizeEvent(rows, columns)
                    ),
                    on_repaint=demo.draw,
                )
                if os.name == "posix":
                    from .input_posix import PosixInput

                    source = PosixInput(
                        0, loop, demo.handle, decoder=found.decoder, on_eof=loop.stop
                    )
                else:
                    from .input_windows import WindowsInput

                    source = WindowsInput(loop, demo.handle, on_eof=loop.stop)
                demo.start()
                for event in found.events:
                    loop.call_soon(demo.handle, event)
                source.start()
                try:
                    loop.run()
                finally:
                    source.stop()
        finally:
            logger.removeHandler(handler)
            logger.propagate = propagate
    return 0


if __name__ == "__main__":
    sys.exit(main())
