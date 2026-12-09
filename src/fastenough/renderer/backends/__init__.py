"""Output backends (ADR 0006).

``text`` builds styled character cells from the layout tree (step 1a);
``raster`` rasterizes a display list into RGBA (step 1b); ``cellart``
draws images as character cells (step 1c); ``surface`` is the protocol
``ui`` shells implement to draw with native primitives.
"""
