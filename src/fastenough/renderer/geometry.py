"""Geometry value types shared by layout, paint and the backends (step 1a).

Planned: ``Point``, ``Size``, ``Rect`` (x, y, width, height) and ``Edges``
(top, right, bottom, left, for margins, borders and padding). Coordinates
are CSS pixels as ``float``, with the origin at the top left of the initial
containing block. The types are immutable and hashable.
"""
