"""Build the BI_RLE4 fixture of this folder.

ImageMagick reads the four-bit RLE form but never writes it (``-compress RLE``
always gives a BI_RLE8 file), so this one is written here by hand and its
expected PNG is still made by ImageMagick reading it back. It uses an encoded
run, an absolute run, an end of line and an end of bitmap; the delta record is
covered by the tests, which is where its transparent gap belongs.

Run in this folder with ImageMagick installed::

    python make_rle4.py
"""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path

HERE = Path(__file__).parent

WIDTH, HEIGHT = 8, 5

#: Index to colour, so the picture is recognisable when ImageMagick reads it.
PALETTE = [
    (0, 0, 0),
    (255, 0, 0),
    (0, 0, 255),
    (0, 255, 0),
    (255, 255, 255),
    (255, 255, 0),
    (0, 255, 255),
    (255, 0, 255),
]


def stream() -> bytes:
    """The RLE4 record stream, written bottom row first.

    Row by row: eight 5s, then four 3s and four 4s, then eight pixels that
    alternate 2 and 1, then an absolute run of 0 to 7, then eight 1s.
    """
    out = bytearray()
    out += bytes((8, 0x55)) + bytes((0, 0))
    out += bytes((4, 0x33)) + bytes((4, 0x44)) + bytes((0, 0))
    out += bytes((8, 0x21)) + bytes((0, 0))
    out += bytes((0, 8)) + bytes((0x01, 0x23, 0x45, 0x67)) + bytes((0, 0))
    out += bytes((8, 0x11)) + bytes((0, 0))
    out += bytes((0, 1))  # end of bitmap
    return bytes(out)


def build() -> bytes:
    """The whole file: header, palette of 16 entries and the stream."""
    body = stream()
    palette = bytearray()
    for index in range(16):
        red, green, blue = PALETTE[index] if index < len(PALETTE) else (0, 0, 0)
        palette += bytes((blue, green, red, 0))
    dib = struct.pack(
        "<IiiHHIIiiII", 40, WIDTH, HEIGHT, 1, 4, 2, len(body), 0, 0, 0, 0
    )
    offset = 14 + len(dib) + len(palette)
    header = b"BM" + struct.pack("<IHHI", offset + len(body), 0, 0, offset)
    return header + dib + bytes(palette) + body


def main() -> None:
    (HERE / "rle4.bmp").write_bytes(build())
    subprocess.run(["magick", "rle4.bmp", "-strip", "rle4.png"], cwd=HERE, check=True)


if __name__ == "__main__":
    main()
