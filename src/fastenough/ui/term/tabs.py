"""The terminal browser's tabs: what each one holds, and the strip of them.

A :class:`Tab` is one navigator (so one page and, in the sandbox, one engine
process) with everything the shell keeps about showing it, so that switching
tabs shows the last frame again without asking the engine for anything.
:func:`tab_strip` lays the strip out; it draws nothing and does no I/O.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from fastenough.renderer.images import Image
from fastenough.renderer.terminal_safe import safe_text

from .._factory import MAX_TABS
from .graphics import Picture
from .output import Frame, Style
from .widgets import BAR, StatusLine, elide_end

__all__ = ["MAX_TABS", "Tab", "Zone", "tab_strip"]

# The cells of one tab in the strip, its separator included.
_TAB_MIN = 10
_TAB_MAX = 24
_ACTIVE = Style(bold=True)
_PLUS = " + "


class Tab:
    """One tab: its navigator and what is shown of its page."""

    def __init__(self, navigator: Any, canvas: Style, notice: tuple[str, ...]) -> None:
        self.navigator = navigator
        self.fd = navigator.fileno()
        self.closed = False
        self.refresh_timer: Any = None
        self.message = ""
        self.status = StatusLine()
        self.location = ""
        self.title = ""
        self.notice = notice
        self.focus: dict[str, Any] | None = None
        self.hover: str | None = None
        self.query = ""
        # What the page looked like last: cells data or the pixel picture.
        self.data: dict[str, Any] | None = None
        self.grid: list[list[tuple[str, Style]]] = []
        self.canvas = canvas
        self.pictures: list[Picture] = []
        # The rows of the last pixel picture by their pixels.
        self.tiles: dict[bytes, Image] = {}
        self.images: dict[int, Image] = {}
        self.caret: list[int] | None = None
        self.pixel_key: Any = None
        self.stale = False
        # The size, mode and images the last frame was made for, the colors its
        # cells were converted with, the scheme the page was told and the
        # fonts it was made with.
        self.view_key: tuple[int, int, int, bool, Any] | None = None
        self.colors: str | None = None
        self.scheme: str | None = None
        self.fonts: str | None = None
        self.left = 0
        self.top = 0
        # Rows the page was scrolled that the frame does not show yet.
        self.ahead = 0
        self.total = 0
        # Animated images: the next step, whether the page may have one, when
        # time was last given to the engine and what the last step cost.
        self.animation_timer: Any = None
        self.animation_due = 0.0
        self.animating = False
        self.animation_clock: float | None = None
        self.animation_cost = 0.0
        self.last_cost = 0.0
        # How often in a row input stopped a step, and until when the next one
        # waits because of that.
        self.interruptions = 0
        self.animation_hold = 0.0
        # What animation steps change: the pictures of a cell frame by their
        # number, the pixels of a pixel frame and the patches over it.
        self.view_images: list[Image] = []
        self.frame_rgba: bytearray | None = None
        self.patches: dict[tuple[int, int, int, int], Picture] = {}

    @property
    def page(self) -> Any:
        return self.navigator.page

    def label(self) -> str:
        """What the strip calls it."""
        name = self.title or self.location.rstrip("/").rpartition("/")[2]
        return name or self.location or "New tab"


@dataclass(frozen=True, slots=True)
class Zone:
    """Cells ``start`` to ``end`` of a bar, and what a click there does."""

    start: int
    end: int
    action: str
    index: int = -1


def tab_strip(
    frame: Frame,
    row: int,
    tabs: Sequence[tuple[str, bool]],
    active: int,
    first: int,
    *,
    unicode: bool = True,
) -> tuple[int, list[Zone]]:
    """Draw the strip of ``tabs`` (label, whether it loads) in a row.

    ``first`` is the first tab shown last time. Returns the first tab shown
    now (moved as little as keeps the active one visible) and the zones.
    """
    columns = frame.columns
    close, loading = ("✕", "↻") if unicode else ("x", "*")
    before, after = ("«", "»") if unicode else ("<", ">")
    frame.fill(row, 0, 1, columns, BAR)
    count = len(tabs)
    room = columns - len(_PLUS)
    if count * _TAB_MIN <= room:
        width = min(_TAB_MAX, room // count)
        first, shown, x = 0, count, 0
    else:
        room -= 2  # the two markers
        shown = max(1, room // _TAB_MIN)
        width = max(4, min(_TAB_MAX, room // shown))
        first = max(active - shown + 1, min(first, active))
        first = max(0, min(first, count - shown))
        x = 1
    zones: list[Zone] = []
    if first > 0:
        frame.put(row, 0, before, BAR)
        zones.append(Zone(0, 1, "tab", first - 1))
    for index in range(first, min(count, first + shown)):
        label, busy = tabs[index]
        style = _ACTIVE if index == active else BAR
        body = width - 1
        text = f"{index + 1} {loading + ' ' if busy else ''}{safe_text(label)}"
        room_for_text = max(0, body - 3)
        text = elide_end(text, room_for_text)
        frame.fill(row, x, 1, body, style)
        frame.put(row, x + 1, text, style)
        cross = x + body - 1
        frame.put(row, cross, close, style)
        zones.append(Zone(x, cross - 1, "tab", index))
        zones.append(Zone(cross - 1, x + body, "close", index))
        x += body
        frame.put(row, x, "|", BAR)
        x += 1
    if first + shown < count:
        frame.put(row, x, after, BAR)
        zones.append(Zone(x, x + 1, "tab", first + shown))
        x += 1
    start = max(0, min(x, columns - len(_PLUS)))
    frame.put(row, start, _PLUS, BAR)
    zones.append(Zone(start, start + len(_PLUS), "new"))
    return first, zones
