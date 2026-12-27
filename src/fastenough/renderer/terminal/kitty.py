"""kitty graphics protocol encoder (step 1d, ADR 0017).

Produces APC ``ESC _G ... ESC \\`` sequences with zlib-compressed 32-bit RGBA
payloads, chunked base64 (<= 4096 bytes per chunk), optional ``image_id`` for
reuse, ``source`` crop keys, and cell placement. Supported by kitty, Ghostty,
WezTerm and Konsole.
"""

from __future__ import annotations

import base64
import math
import zlib

from ..geometry import Rect
from ..images import Image

__all__ = ["encode_kitty"]

_VALID_ACTIONS = {
    "transmit-and-place": "T",
    "transmit": "t",
    "place": "p",
}
_CHUNK_SIZE = 4096


def _resolve_kitty_source(image: Image, source: Rect) -> tuple[int, int, int, int]:
    if source.width <= 0.0 or source.height <= 0.0:
        raise ValueError(
            f"source rect must have positive width and height, got {source!r}"
        )
    if source.x >= image.width or source.right <= 0.0:
        raise ValueError(f"source rect {source!r} is outside image bounds")
    if source.y >= image.height or source.bottom <= 0.0:
        raise ValueError(f"source rect {source!r} is outside image bounds")

    sx0 = max(0, min(image.width, math.floor(source.x)))
    sy0 = max(0, min(image.height, math.floor(source.y)))
    sx1 = max(0, min(image.width, math.ceil(source.right)))
    sy1 = max(0, min(image.height, math.ceil(source.bottom)))
    sw = sx1 - sx0
    sh = sy1 - sy0
    if sw <= 0 or sh <= 0:
        raise ValueError(f"source rect {source!r} resolves to empty region")
    return sx0, sy0, sw, sh


def encode_kitty(
    image: Image,
    columns: int,
    rows: int,
    *,
    source: Rect | None = None,
    image_id: int | None = None,
    action: str = "transmit-and-place",
    placement_id: int | None = None,
) -> bytes:
    """Encode ``image`` for the kitty graphics protocol.

    ``placement_id`` names a placement (``action="place"``), so that several of
    one image stay apart in every terminal.
    """
    action_code = _VALID_ACTIONS.get(action)
    if action_code is None:
        raise ValueError(
            f"Unknown kitty action {action!r}; expected one of {sorted(_VALID_ACTIONS)}"
        )
    if image.width <= 0 or image.height <= 0:
        raise ValueError(
            f"Image dimensions must be > 0, got {image.width}x{image.height}"
        )
    if action == "transmit":
        if columns < 0 or rows < 0:
            raise ValueError(f"columns and rows must be >= 0, got {columns}x{rows}")
    elif columns <= 0 or rows <= 0:
        raise ValueError(f"columns and rows must be > 0, got {columns}x{rows}")

    if image_id is not None and (
        not isinstance(image_id, int)
        or isinstance(image_id, bool)
        or not (1 <= image_id <= 0xFFFFFFFF)
    ):
        raise ValueError(f"image_id must be in 1..2^32-1, got {image_id!r}")

    if action == "place" and image_id is None:
        raise ValueError("action='place' requires image_id")

    src_crop: tuple[int, int, int, int] | None = None
    if source is not None:
        src_crop = _resolve_kitty_source(image, source)

    if action == "place":
        keys = [
            f"a={action_code}",
            f"i={image_id}",
            f"c={columns}",
            f"r={rows}",
            "C=1",
        ]
        if src_crop is not None:
            sx0, sy0, sw, sh = src_crop
            keys.extend((f"x={sx0}", f"y={sy0}", f"w={sw}", f"h={sh}"))
        if placement_id is not None:
            keys.append(f"p={placement_id}")
        keys.append("q=2")
        return b"\x1b_G" + ",".join(keys).encode("ascii") + b"\x1b\\"

    compressed = zlib.compress(image.rgba, level=1)
    b64 = base64.b64encode(compressed)
    total_len = len(b64)
    chunks = [b64[i : i + _CHUNK_SIZE] for i in range(0, total_len, _CHUNK_SIZE)]
    if not chunks:
        chunks = [b""]

    first_keys = [
        f"a={action_code}",
        "f=32",
        f"s={image.width}",
        f"v={image.height}",
        "o=z",
    ]
    if image_id is not None:
        first_keys.append(f"i={image_id}")
    if action == "transmit-and-place":
        first_keys.extend((f"c={columns}", f"r={rows}", "C=1"))
        if src_crop is not None:
            sx0, sy0, sw, sh = src_crop
            first_keys.extend((f"x={sx0}", f"y={sy0}", f"w={sw}", f"h={sh}"))
    first_keys.append("q=2")
    first_keys.append(f"m={1 if len(chunks) > 1 else 0}")

    out: list[bytes] = [
        b"\x1b_G" + ",".join(first_keys).encode("ascii") + b";" + chunks[0] + b"\x1b\\"
    ]
    last_idx = len(chunks) - 1
    for idx in range(1, len(chunks)):
        m_val = b"0" if idx == last_idx else b"1"
        out.append(b"\x1b_Gm=" + m_val + b";" + chunks[idx] + b"\x1b\\")
    return b"".join(out)
