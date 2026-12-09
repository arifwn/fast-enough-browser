"""PNG encoding and decoding with ``zlib`` and ``struct``.

Planned: ``write_png`` (step 1b) encodes an RGBA buffer. The decoder
(step 1c) handles every color type and bit depth, palettes with ``tRNS``,
Adam7 interlacing and CRC checks, and rejects images whose declared size
would exceed a pixel budget before allocating.
"""
