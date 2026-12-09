"""Text measurement and fonts.

``metrics`` defines the ``TextMeasurer`` protocol and the text-mode
``CellMeasurer`` (step 1a); ``bitmap`` loads the bundled bitmap font for
the raster backend (step 1b, ADR 0016). A pure Python TrueType parser and
rasterizer is a later step and plugs in through the same protocol.
"""
