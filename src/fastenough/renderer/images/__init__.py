"""Image codecs in pure Python.

``png`` holds the PNG decoder (step 1c) and ``write_png`` (step 1b). GIF
and baseline JPEG decoders come later. Decoders produce RGBA ``bytes`` plus
a size; fetching is the caller's loader's job.
"""
