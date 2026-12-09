"""Images as character-cell art (step 1c, ADR 0012).

Planned: scales a decoded RGBA image to its box in cells, using the cell
aspect ratio, and draws it with half blocks, quadrant or sextant blocks,
braille patterns, or an ASCII brightness ramp, with dithering for low color
depths. The output is styled cells, so it composes with ``TextBackend``.
"""
