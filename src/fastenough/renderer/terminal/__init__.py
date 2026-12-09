"""Terminal graphics protocol encoders (step 1d, ADR 0017).

Planned: pure functions that turn an RGBA image and its placement into the
escape sequences of the kitty graphics protocol, iTerm2 inline images and
sixel. They do no terminal I/O and no capability detection; ``ui`` decides
which one a terminal supports.
"""
