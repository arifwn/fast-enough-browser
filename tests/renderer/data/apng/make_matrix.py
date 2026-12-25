"""Write ``matrix.apng``: every dispose and blend operation, random pixels.

Run in this folder: ``python make_matrix.py``. The README says how
``matrix.png`` is made from it.
"""

from __future__ import annotations

import random
import struct
import zlib
from pathlib import Path

WIDTH, HEIGHT = 12, 10


def chunk(tag, body):
    crc = zlib.crc32(tag + body)
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)


def pixels(rng, width, height):
    """Blocks of two by two pixels with random colour and alpha."""
    blocks = {}
    rows = b""
    for y in range(height):
        rows += b"\0"
        for x in range(width):
            key = (x // 2, y // 2)
            if key not in blocks:
                colour = [rng.randrange(256) for _ in range(3)]
                alpha = rng.choice([0, 255, 1, 128, 254, rng.randrange(256)])
                blocks[key] = bytes((*colour, alpha))
            rows += blocks[key]
    return zlib.compress(rows)


def control(number, width, height, x, y, dispose, blend):
    body = struct.pack(
        ">IIIIIHHBB", number, width, height, x, y, 10, 100, dispose, blend
    )
    return chunk(b"fcTL", body)


def main():
    rng = random.Random(5)
    ops = [(dispose, blend) for dispose in (2, 0, 1) for blend in (0, 1)] * 2
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 6, 0, 0, 0)
    chunks = [
        chunk(b"IHDR", header),
        chunk(b"acTL", struct.pack(">II", len(ops) + 1, 2)),
        control(0, WIDTH, HEIGHT, 0, 0, 2, 1),
        chunk(b"IDAT", pixels(rng, WIDTH, HEIGHT)),
    ]
    number = 1
    for index, (dispose, blend) in enumerate(ops):
        width, height = (WIDTH, HEIGHT) if index % 5 == 4 else (7, 6)
        x, y = (0, 0) if width == WIDTH else (index % 3 * 2, index % 4)
        chunks.append(control(number, width, height, x, y, dispose, blend))
        body = struct.pack(">I", number + 1) + pixels(rng, width, height)
        chunks.append(chunk(b"fdAT", body))
        number += 2
    chunks.append(chunk(b"IEND", b""))
    Path(__file__).with_name("matrix.apng").write_bytes(
        b"\x89PNG\r\n\x1a\n" + b"".join(chunks)
    )


if __name__ == "__main__":
    main()
