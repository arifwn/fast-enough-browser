"""Block formatting context (step 1a).

Planned: CSS 2.2 section 10.3.3 widths (auto margins, ``width``,
``min-width``/``max-width``, ``box-sizing``), section 10.6.3 auto heights,
padding and borders, and margin collapsing (section 8.3.1). Every length
goes through the measurer's snapping (``snap_inline``/``snap_block``), so
text-mode boxes land on the cell grid.
"""
