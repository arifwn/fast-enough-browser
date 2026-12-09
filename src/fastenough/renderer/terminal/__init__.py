"""Terminal graphics protocol encoders (step 1d, ADR 0017).

Pure functions that turn an RGBA :class:`~fastenough.renderer.images.Image` and
its placement into the escape sequences of the kitty graphics protocol, iTerm2
inline images and sixel, plus :func:`grid_to_terminal` to serialize a
:class:`~fastenough.renderer.backends.text.TextGrid` with its images. They do no
terminal I/O and no capability detection; ``ui`` decides which protocol a
terminal supports.
"""

from __future__ import annotations

from .grid import grid_to_terminal
from .iterm2 import encode_iterm2
from .kitty import encode_kitty
from .sixel import encode_sixel

__all__ = [
    "encode_iterm2",
    "encode_kitty",
    "encode_sixel",
    "grid_to_terminal",
]
