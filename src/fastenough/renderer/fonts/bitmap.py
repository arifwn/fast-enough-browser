"""The bundled bitmap font (step 1b, ADR 0016).

Planned: a BDF loader for the bundled Spleen fonts (read through
``importlib.resources``), choosing the nearest size at or below the
computed font size with integer scaling for larger sizes, synthetic bold,
a replacement glyph for missing code points, and a glyph cache. It is also
a ``TextMeasurer`` for raster layout.
"""
