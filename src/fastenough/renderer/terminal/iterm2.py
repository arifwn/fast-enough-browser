"""iTerm2 inline image encoder (step 1d, ADR 0017).

Produces the OSC 1337 ``File=`` sequence carrying a PNG (from
:func:`~fastenough.renderer.images.encode_png`) sized in cells. Supported by
iTerm2 and WezTerm.
"""

from __future__ import annotations

import base64

from ..geometry import Rect
from ..images import Image, encode_png, scale_image
from ..images.scale import _resolve_source_rect

__all__ = ["encode_iterm2"]


def encode_iterm2(
    image: Image,
    columns: int,
    rows: int,
    *,
    source: Rect | None = None,
) -> bytes:
    """Encode ``image`` as an iTerm2 OSC 1337 inline image."""
    if image.width <= 0 or image.height <= 0:
        raise ValueError(
            f"Image dimensions must be > 0, got {image.width}x{image.height}"
        )
    if columns <= 0 or rows <= 0:
        raise ValueError(f"columns and rows must be > 0, got {columns}x{rows}")

    if source is not None:
        sx0, sy0, sx1, sy1 = _resolve_source_rect(image, source)
        cropped = scale_image(image, sx1 - sx0, sy1 - sy0, source=source)
    else:
        cropped = image

    png_bytes = encode_png(cropped.width, cropped.height, cropped.rgba)
    header = (
        f"\x1b]1337;File=inline=1;size={len(png_bytes)};"
        f"width={columns};height={rows};preserveAspectRatio=0:"
    ).encode("ascii")
    return header + base64.b64encode(png_bytes) + b"\x07"
