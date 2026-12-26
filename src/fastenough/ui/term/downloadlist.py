"""The terminal browser's list of downloads, a screen of its own as help is."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastenough.renderer.terminal_safe import safe_text, safe_url

from .._downloads import state_text
from .input import Event, KeyEvent, Modifiers, MouseEvent
from .output import Frame
from .widgets import BAR, elide_end, elide_middle

__all__ = ["DownloadList"]

_HINTS = "p pause  c cancel  r retry  x remove  y copy path  Escape close"
_LINES = 2  # rows of one download
_ACTIONS = {
    "p": "pause",
    "c": "cancel",
    "r": "retry",
    "x": "remove",
    "delete": "remove",
    "y": "copy",
}


class DownloadList:
    """Which download is selected, and drawing them, the newest first.

    :meth:`handle` returns ``"close"``, or an action (``pause``, which also
    resumes, ``cancel``, ``retry``, ``remove``, ``copy``) on :attr:`selected`,
    else ``None``.
    """

    def __init__(self) -> None:
        #: The id of the selected download.
        self.selected: int | None = None
        self._ids: list[int] = []  # as last drawn, top first
        self._first = 0

    def _move(self, step: int) -> None:
        if not self._ids:
            return
        at = self._ids.index(self.selected) if self.selected in self._ids else 0
        self.selected = self._ids[max(0, min(len(self._ids) - 1, at + step))]

    def handle(self, event: Event) -> str | None:
        if isinstance(event, MouseEvent):
            if event.action == "press" and event.button == "left" and event.row >= 1:
                at = self._first + (event.row - 1) // _LINES
                if at < len(self._ids):
                    self.selected = self._ids[at]
            elif event.action == "wheel" and event.button in ("wheelup", "wheeldown"):
                self._move(-1 if event.button == "wheelup" else 1)
            return None
        if not isinstance(event, KeyEvent) or event.modifiers & (
            Modifiers.CTRL | Modifiers.ALT
        ):
            return None
        name = event.name
        if name in ("escape", "q", "D"):
            return "close"
        if name in ("up", "k"):
            self._move(-1)
        elif name in ("down", "j"):
            self._move(1)
        elif name == "home":
            self._move(-len(self._ids))
        elif name == "end":
            self._move(len(self._ids))
        elif name in _ACTIONS and self.selected is not None:
            return _ACTIONS[name]
        return None

    def draw(
        self, frame: Frame, downloads: Sequence[dict[str, Any]], message: str = ""
    ) -> None:
        newest = list(reversed(downloads))
        self._ids = [d["id"] for d in newest]
        if self.selected not in self._ids:
            self.selected = self._ids[0] if self._ids else None
        columns = frame.columns
        frame.fill(0, 0, 1, columns, BAR)
        frame.put(0, 1, "Downloads", BAR)
        shown = max(1, (frame.rows - 2) // _LINES)
        if self.selected is not None:
            at = self._ids.index(self.selected)
            self._first = max(at - shown + 1, min(self._first, at))
        self._first = max(0, min(self._first, len(newest) - shown))
        if not newest:
            frame.put(2, 2, "Nothing has been downloaded.")
        for number, download in enumerate(newest[self._first : self._first + shown]):
            row = 1 + number * _LINES
            if row >= frame.rows - 1:
                break
            chosen = download["id"] == self.selected
            mark = ">" if chosen else " "
            name = elide_end(safe_text(download["name"]), max(10, columns // 2))
            state = safe_text(state_text(download))
            frame.put(row, 0, elide_end(f"{mark} {name}  {state}", columns))
            if row + 1 < frame.rows - 1:
                where = download["path"] or safe_url(download["url"])
                frame.put(row + 1, 4, elide_middle(safe_text(where), columns - 5))
        last = frame.rows - 1
        frame.fill(last, 0, 1, columns, BAR)
        frame.put(last, 0, elide_end(message or _HINTS, columns), BAR)
