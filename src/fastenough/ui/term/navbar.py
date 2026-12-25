"""The terminal browser's navigation bar: its layout and drawing.

One row: back, forward, reload (stop while loading), the address and the
menu. The glyphs are East Asian width N, one cell in every terminal, and have
ASCII forms for a locale that is not UTF-8. :func:`nav_bar` draws the bar
without the address's text and says what a click on each part does; it does
no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastenough.renderer.cellwidth import text_cell_width

from .output import Frame, Style
from .tabs import Zone
from .widgets import BAR

__all__ = ["ASCII_GLYPHS", "DISABLED", "GLYPHS", "NavBar", "nav_bar"]

# The angle quotes are meant: one cell in every terminal.
GLYPHS = {
    "back": "‹",  # noqa: RUF001
    "forward": "›",  # noqa: RUF001
    "reload": "↻",
    "stop": "✕",
    "menu": "⋮",
}
ASCII_GLYPHS = {"back": "<", "forward": ">", "reload": "R", "stop": "x", "menu": "="}
# Below these widths the buttons lose their padding, then forward goes.
_COMPACT = 40
_NO_FORWARD = 24
_ADDRESS_MIN = 10
_UNSAFE = " unsandboxed "
_UNSAFE_SHORT = " ! "
_UNSAFE_STYLE = Style(fg=(255, 80, 80), bold=True)
# A button that cannot act. The grey shows where there are colours, the SGR
# faint where there are none.
DISABLED = Style(fg=(225, 225, 225), bg=(110, 110, 110), reverse=True, dim=True)
# The one under the pointer: the bar's colours the other way round.
_HOVER = Style(bold=True)


@dataclass(frozen=True, slots=True)
class NavBar:
    """What was drawn: the zones, and the cells left for the address."""

    zones: tuple[Zone, ...]
    start: int
    width: int

    def at(self, column: int) -> str | None:
        """The action of the zone at ``column``."""
        for zone in self.zones:
            if zone.start <= column < zone.end:
                return zone.action
        return None


def nav_bar(
    frame: Frame,
    *,
    back: bool,
    forward: bool,
    reload: bool,
    loading: bool,
    unsafe: bool = False,
    hover: str | None = None,
    unicode: bool = True,
) -> NavBar:
    """Draw the bar in row 0. ``back``, ``forward`` and ``reload`` say whether
    those can act; ``loading`` turns reload into stop."""
    columns = frame.columns
    glyphs = GLYPHS if unicode else ASCII_GLYPHS
    frame.fill(0, 0, 1, columns, BAR)
    buttons = [("back", back)]
    if columns >= _NO_FORWARD:
        buttons.append(("forward", forward))
    buttons.append(("reload", reload or loading))
    padded = columns >= _COMPACT
    zones: list[Zone] = []
    x = 0
    for name, enabled in buttons:
        width = 2 if padded else 1
        style = BAR if enabled else DISABLED
        if hover == name and enabled:
            style = _HOVER
        glyph = glyphs["stop" if name == "reload" and loading else name]
        at = x + 1 if padded else x
        frame.put(0, at, glyph, style)
        zones.append(Zone(x, x + width, name))
        x += width
    start = x + 2 if padded else x + 1
    # The menu, at the right end: " ⋮ " or "⋮".
    menu = columns - (2 if padded else 1)
    style = _HOVER if hover == "menu" else BAR
    frame.put(0, menu, glyphs["menu"], style)
    zones.append(Zone(menu - 1, columns, "menu"))
    end = menu - (2 if padded else 1)
    if unsafe:
        marker = _UNSAFE
        if end - start - text_cell_width(marker) < _ADDRESS_MIN:
            marker = _UNSAFE_SHORT
        end = max(start, end - len(marker))
        frame.put(0, end, marker, _UNSAFE_STYLE)
    width = max(0, end - start)
    zones.append(Zone(start, start + width, "address"))
    return NavBar(tuple(zones), start, width)
