"""``--colors terminal``: the terminal's own colours with readable text."""

import pytest

from fastenough.renderer.grid import Cell
from fastenough.ui.term.colors import TerminalColors, canvas_color, contrast
from fastenough.ui.term.widgets import grid_cells

BLACK, WHITE, DARK_CANVAS = (0, 0, 0), (255, 255, 255), (18, 18, 18)
DARK = TerminalColors(BLACK, WHITE)


def test_contrast():
    assert contrast(BLACK, WHITE) == pytest.approx(21.0)
    assert contrast(WHITE, WHITE) == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("colors", "fg", "bg", "expected"),
    [
        # Unset text on an unset background is the terminal's.
        (DARK, None, None, (None, None)),
        # A background near the canvas is the terminal's too.
        (DARK, None, (250, 250, 250), (None, None)),
        # Dark text on an unset background on a dark terminal becomes light.
        (DARK, (30, 30, 30), None, ((225, 225, 225), None)),
        # The hue stays.
        (DARK, (0, 0, 128), None, ((127, 127, 255), None)),
        # A colour that reads well stays.
        (DARK, (255, 128, 0), None, ((255, 128, 0), None)),
        # A light terminal keeps dark text and flips light text.
        (TerminalColors(WHITE, WHITE), (30, 30, 30), None, ((30, 30, 30), None)),
        (TerminalColors(WHITE, WHITE), WHITE, None, (BLACK, None)),
        # A coloured box keeps its colour and the page's black text.
        (DARK, None, (255, 255, 0), (BLACK, (255, 255, 0))),
        # ... and black text on a dark box is flipped.
        (DARK, None, (0, 0, 100), (WHITE, (0, 0, 100))),
        # Flipping cannot help mid grey on mid grey: the terminal's colour.
        (DARK, (128, 128, 128), (127, 127, 127), (None, (127, 127, 127))),
        # A dark page: its canvas is the terminal's.
        (TerminalColors(BLACK, DARK_CANVAS), WHITE, DARK_CANVAS, (WHITE, None)),
    ],
)
def test_adapt(colors, fg, bg, expected):
    assert colors.adapt("a", fg, bg) == expected


@pytest.mark.parametrize("char", ["▀", "▄", "▟", "⣿", "\U0001fb00"])
def test_image_cells_are_left_as_drawn(char):
    assert DARK.adapt(char, (10, 10, 10), (20, 20, 20)) == (
        (10, 10, 10),
        (20, 20, 20),
    )
    assert DARK.adapt(char, None, None) == (BLACK, WHITE)


def test_canvas_color():
    assert canvas_color([]) == WHITE
    assert canvas_color([[Cell("a")]]) == WHITE
    assert canvas_color([[Cell("a"), Cell(" ", bg=DARK_CANVAS)]]) == DARK_CANVAS


def test_grid_cells_with_terminal_colors():
    row = [Cell("a"), Cell("b", fg=(20, 20, 20), bg=None), Cell("▀", (9, 9, 9))]
    styles = [style for _, style in grid_cells(row, terminal=DARK)]
    assert [(s.fg, s.bg) for s in styles] == [
        (None, None),
        ((235, 235, 235), None),
        ((9, 9, 9), WHITE),
    ]
