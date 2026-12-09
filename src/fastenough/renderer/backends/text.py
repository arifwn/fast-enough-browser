"""``TextBackend``: the page as a grid of styled character cells (step 1a).

Planned: ``TextBackend(columns=80, ascii=False).render(page)`` lays the page
out with a ``CellMeasurer`` and returns a ``TextGrid``. Each ``Cell`` holds a
character, foreground and background RGB colors (full colors, never
quantized here), bold, italic, underline and strikethrough, and the link it
belongs to. ``TextGrid.to_string(references=False)`` gives plain text, with
a lynx ``-dump`` style numbered References list when asked;
``TextGrid.to_ansi(depth)`` writes SGR escape sequences at a depth the
caller chooses (``"truecolor"``, ``"256"``, ``"16"`` or ``"none"``), with no
terminal detection (ADR 0017). From step 1c images become cell art, and
from step 1d the grid also reports image placements for the terminal
encoders.
"""
