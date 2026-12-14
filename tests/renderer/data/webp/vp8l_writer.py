"""Write VP8L streams that use what is asked for (RFC 9649 §3).

``cwebp`` picks the transforms, predictor modes and prefix codes itself.
:func:`stream` takes them as arguments and fills the rest with random
residuals, copies and cache hits, so that ``dwebp`` can say what it looks like.
Used by ``make.py``.
"""

from __future__ import annotations

import random

from fastenough.renderer.images._vp8l import _DISTANCE_MAP

_CODE_LENGTH_ORDER = (
    17, 18, 0, 1, 2, 3, 4, 5, 16, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
)  # fmt: skip


class _Bits:
    def __init__(self):
        self.value = 0
        self.count = 0

    def write(self, value, bits):
        self.value |= value << self.count
        self.count += bits

    def bytes(self):
        return self.value.to_bytes((self.count + 7) // 8, "little")


def _lengths(rng, size):
    """The lengths of a random complete code of ``size`` symbols, up to 15 bits."""
    leaves = [0]
    while len(leaves) < size:
        at = rng.randrange(len(leaves))
        # Half the time, split the newest leaf again, for long codes.
        if rng.random() < 0.5 and leaves[-1] < 15:
            at = len(leaves) - 1
        if leaves[at] < 15:
            depth = leaves.pop(at) + 1
            leaves += [depth, depth]
    rng.shuffle(leaves)
    return leaves


def _write_code(out, lengths):
    """Store the lengths and return ``symbol -> (bits, length)``."""
    out.write(0, 1)  # The normal form.
    out.write(19 - 4, 4)
    # Every length from 0 to 15 takes four bits.
    for symbol in _CODE_LENGTH_ORDER:
        out.write(4 if symbol < 16 else 0, 3)
    out.write(0, 1)  # No shorter count.
    for length in lengths:
        out.write(int(f"{length:04b}"[::-1], 2), 4)
    codes = {}
    code = previous = 0
    for length, symbol in sorted((n, s) for s, n in enumerate(lengths) if n):
        code <<= length - previous
        previous = length
        codes[symbol] = (int(f"{code:0{length}b}"[::-1], 2), length)
        code += 1
    return codes


def _prefix(value):
    """The prefix symbol and extra bits of a length or distance value."""
    value -= 1
    if value < 4:
        return value, 0, 0
    extra = value.bit_length() - 2
    symbol = 2 * extra + 2 + (value >> extra & 1)
    return symbol, extra, value & ((1 << extra) - 1)


def _image(out, rng, width, height, main, cache_bits=0, meta=None, lz77=False):
    """One entropy coded image. ``meta`` is ``(bits, groups)``."""
    out.write(cache_bits > 0, 1)
    if cache_bits:
        out.write(cache_bits, 4)
    cache_size = 1 << cache_bits if cache_bits else 0
    tiles = None
    count = 1
    if main:
        out.write(meta is not None, 1)
    if meta is not None:
        bits, count = meta
        wide = (width + (1 << bits) - 1) >> bits
        high = (height + (1 << bits) - 1) >> bits
        tiles = [rng.randrange(count) for _ in range(wide * high)]
        tiles[-1] = count - 1
        out.write(bits - 2, 3)
        _literals(out, rng, [group << 8 for group in tiles])
    groups = [
        [
            _write_code(out, _lengths(rng, size))
            for size in (280 + cache_size, 256, 256, 256, 40)
        ]
        for _ in range(count)
    ]
    end = width * height
    pos = 0
    while pos < end:
        group = 0
        if tiles is not None:
            bits = meta[0]
            y, x = divmod(pos, width)
            group = tiles[
                (y >> bits) * ((width + (1 << bits) - 1) >> bits) + (x >> bits)
            ]
        green, red, blue, alpha, distance = groups[group]
        kind = rng.random()
        if lz77 and pos and kind < 0.15:
            # A plane code or a plain distance that stays inside the image.
            code = 0
            while not code:
                code = rng.randrange(1, 121 + min(pos, 200))
                if not _fits(code, width, pos):
                    code = 0
            length = min(rng.choice((1, 2, 3, 4, 5, 9, 17, 40, 300)), end - pos)
            symbol, extra, rest = _prefix(length)
            out.write(*green[256 + symbol])
            out.write(rest, extra)
            symbol, extra, rest = _prefix(code)
            out.write(*distance[symbol])
            out.write(rest, extra)
            pos += length
        elif cache_size and kind < 0.3:
            out.write(*green[280 + rng.randrange(cache_size)])
            pos += 1
        else:
            out.write(*green[rng.randrange(256)])
            for codes in (red, blue, alpha):
                out.write(*codes[rng.randrange(256)])
            pos += 1


def _fits(code, width, pos):
    if code > 120:
        return code - 120 <= pos
    near = _DISTANCE_MAP[code - 1]
    return max(1, (near >> 4) * width + 8 - (near & 15)) <= pos


def _literals(out, rng, pixels):
    """A sub-image of exactly ``pixels``, with fixed length codes."""
    out.write(0, 1)  # No colour cache.
    codes = [
        _write_code(out, [8] * 256 + [0] * 24),
        _write_code(out, [8] * 256),
        _write_code(out, [8] * 256),
        _write_code(out, [8] * 256),
    ]
    _write_code(out, [1, 1] + [0] * 38)
    for value in pixels:
        for table, shift in zip(codes, (8, 16, 0, 24), strict=True):
            out.write(*table[value >> shift & 255])


def stream(
    seed,
    width,
    height,
    *,
    transforms=(),
    cache_bits=0,
    meta=None,
    lz77=False,
    alpha_used=True,
):
    """A ``VP8L`` chunk payload.

    ``transforms`` are, in the order stored: ``("predictor", bits, modes)`` and
    ``("color", bits)`` with random tile data (``modes`` are used in turn),
    ``("subtract",)`` and ``("palette", colours)``.
    """
    return _stream(
        random.Random(seed),
        width,
        height,
        transforms,
        cache_bits,
        meta,
        lz77,
        alpha_used,
    )


def _stream(rng, width, height, transforms, cache_bits, meta, lz77, alpha_used):
    out = _Bits()
    out.write(0x2F, 8)
    out.write(width - 1, 14)
    out.write(height - 1, 14)
    out.write(alpha_used, 1)
    out.write(0, 3)
    coded = width
    for transform in transforms:
        out.write(1, 1)
        kind = ("predictor", "color", "subtract", "palette").index(transform[0])
        out.write(kind, 2)
        if kind < 2:
            bits = transform[1]
            out.write(bits - 2, 3)
            count = ((coded + (1 << bits) - 1) >> bits) * (
                (height + (1 << bits) - 1) >> bits
            )
            if kind == 0:
                modes = transform[2]
                data = [modes[i % len(modes)] << 8 for i in range(count)]
            else:
                data = [rng.getrandbits(32) for _ in range(count)]
            _literals(out, rng, data)
        elif kind == 3:
            colours = transform[1]
            out.write(colours - 1, 8)
            _literals(out, rng, [rng.getrandbits(32) for _ in range(colours)])
            bits = 0 if colours > 16 else 1 if colours > 4 else 2 if colours > 2 else 3
            coded = (coded + (1 << bits) - 1) >> bits
    out.write(0, 1)
    _image(out, rng, coded, height, True, cache_bits, meta, lz77)
    return out.bytes()
