"""The ``TextMeasurer`` protocol and the text-mode ``CellMeasurer`` (step 1a).

Planned: a measurer gives the advance width of a text run in a computed
style, the line box height, and ``snap_inline(px)``/``snap_block(px)``.

``CellMeasurer`` lays pages out on a character grid: one column is 8 CSS
pixels and one row 16, every line box is one row whatever the font size,
characters with East Asian width W or F take two columns, categories Mn,
Me and Cf take none, and everything else takes one. Its snapping rounds
half up (``floor(px / unit + 0.5)``) to whole columns and rows, so every
border box starts and ends on the grid. A raster measurer's snapping is
the identity.
"""
