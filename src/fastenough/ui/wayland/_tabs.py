"""The window browser's tabs: what each one holds, and which the strip shows.

A :class:`Tab` is one page worker (so one navigator, one page and, in the
sandbox, one engine process) with what the shell keeps about showing it, so
that switching tabs finds the scroll position, the focus, the find bar and the
message as they were.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ._workers import PageWorker

__all__ = ["TABS_HEIGHT", "Tab", "shown_tabs", "title_of"]

# CSS pixels, as in data/controls.html.
TABS_HEIGHT = 38
_PLUS = 34
_WINDOW_BUTTONS = 100  # minimize, maximize and close
_ARROW = 24
_TAB_MIN = 100


@dataclass(eq=False)
class Tab:
    """One tab. ``number`` names it in the controls' links."""

    number: int
    worker: PageWorker = None  # type: ignore[assignment]
    closed: bool = False

    # What the page is.
    url: str = ""
    title: str = ""
    message: str = ""
    loading: bool = False
    navigating: bool = False  # another page is on its way
    progress: str = ""
    back: bool = False
    forward: bool = False
    slow: bool = False
    hover_link: str | None = None

    # The frame, and what is being rendered.
    frame: dict[str, Any] | None = None
    zoom: float = 1.0
    fonts: str | None = None  # those the page shown was made with
    frame_key: Any = None  # the size, scale and scheme it was asked for
    busy: bool = False
    dirty: bool = False
    playing: bool = False  # what the worker was last told about animations
    unshown: bool = False  # patches applied and not yet on screen
    lost: bool = False  # a render was stopped: the engine may be ahead of frame

    # Scrolling (ADR 0051). The window shows the frame moved to where the user
    # asked, until the engine's frame for it comes.
    asked: tuple[float, float] | None = None  # None: where the frame is
    early: tuple[float, float] = (0.0, 0.0)  # before the page's first frame
    moves: int = 0  # the user's scrolls
    told: int = 0  # ... the engine has been told of
    drawn: int = 0  # ... a frame shows
    page_number: int = 0  # the pages the worker has delivered
    posted_moves: int = 0  # of the render under way
    posted_at: float = 0.0
    posted_from: tuple[float, float] = (0.0, 0.0)  # asked when it was posted
    interrupted: bool = False  # the last render was cut short for a scroll
    element: bool = False  # a page element has the keys
    inputs: int = 0  # posted and not yet answered
    down: bool = True  # the way the user last scrolled
    # Drawing more than the view, when there is time.
    extend_due: bool = False
    extending: bool = False  # the render under way
    extensions: int = 0  # in a row

    # Where keys go ("page", "address" or "find"), and the two fields.
    focus: str = "page"
    draft: str | None = None  # typed into the address and not gone to
    finding: bool = False
    query: str = ""
    count: str = ""


def title_of(tab: Tab) -> str:
    """What the strip calls it: the title, or the address while it loads."""
    if tab.loading:
        return tab.url or "Loading"
    return tab.title or tab.url or "New tab"


def shown_tabs(width: int, count: int, active: int, first: int) -> tuple[int, int]:
    """The first tab and how many the strip of a window ``width`` wide shows:
    as many as fit at their smallest, moved from ``first`` as little as keeps
    the ``active`` one among them."""
    room = width - _PLUS - _WINDOW_BUTTONS
    if count * _TAB_MIN <= room:
        return 0, count
    shown = max(1, (room - 2 * _ARROW) // _TAB_MIN)
    first = max(active - shown + 1, min(first, active))
    return max(0, min(first, count - shown)), shown
