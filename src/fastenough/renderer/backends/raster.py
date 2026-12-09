"""``RasterBackend``: software rasterizer into an RGBA ``bytearray`` (step 1b).

Planned: consumes a display list; rectangle fills as span slice
assignments, glyph blits from the bitmap font cache, clipping, and
source-over alpha blending. Output is deterministic: the same page and
viewport always give the same bytes.
"""
