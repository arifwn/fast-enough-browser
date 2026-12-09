"""Inline formatting context: line boxes (step 1a).

Planned: places text runs and inline boxes on line boxes, breaking at the
opportunities ``layout.text`` finds, with ``text-align``, ``text-indent``
and forced breaks. Text widths come from the measurer, never from a
hard-coded font, so the text and raster backends share this code.
"""
