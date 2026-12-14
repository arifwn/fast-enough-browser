"""Write VP8 key frames that no tool here produces (RFC 6386).

``cwebp`` never sets loop filter deltas, delta coded segment values or all of
the quantizer deltas, and it picks its modes itself. :func:`frame` writes a
frame of random modes and coefficients with the header features asked for, so
that ``dwebp`` can say what it looks like. Used by ``make.py``.
"""

from __future__ import annotations

import random

from fastenough.renderer.images._vp8_tables import (
    COEFF_UPDATE_PROBS,
    DEFAULT_COEFF_PROBS,
    KF_BMODE_PROBS,
)

_BANDS = (0, 1, 2, 3, 6, 4, 5, 6, 6, 6, 6, 6, 6, 6, 6, 7)
_EXTRA = (
    (173, 148, 140),
    (176, 155, 140, 135),
    (180, 157, 141, 134, 130),
    (254, 254, 243, 230, 196, 177, 153, 140, 133, 130, 129),
)
# The bits of the trees, as (node probability index, bit) pairs.
_BMODES = (
    ((0, 0),),
    ((0, 1), (1, 0)),
    ((0, 1), (1, 1), (2, 0)),
    ((0, 1), (1, 1), (2, 1), (3, 0), (4, 0)),
    ((0, 1), (1, 1), (2, 1), (3, 1), (6, 0)),
    ((0, 1), (1, 1), (2, 1), (3, 0), (4, 1), (5, 0)),
    ((0, 1), (1, 1), (2, 1), (3, 0), (4, 1), (5, 1)),
    ((0, 1), (1, 1), (2, 1), (3, 1), (6, 1), (7, 0)),
    ((0, 1), (1, 1), (2, 1), (3, 1), (6, 1), (7, 1), (8, 0)),
    ((0, 1), (1, 1), (2, 1), (3, 1), (6, 1), (7, 1), (8, 1)),
)


class _Encoder:
    """The boolean encoder of RFC 6386 §7.3."""

    def __init__(self):
        self.out = bytearray()
        self.low = 0
        self.range = 255
        self.count = 24

    def write(self, bit, probability=128):
        split = 1 + (((self.range - 1) * probability) >> 8)
        if bit:
            self.low += split
            self.range -= split
        else:
            self.range = split
        while self.range < 128:
            self.range <<= 1
            if self.low & 1 << 31:
                at = len(self.out) - 1
                while self.out[at] == 255:
                    self.out[at] = 0
                    at -= 1
                self.out[at] += 1
            self.low = self.low << 1 & 0xFFFFFFFF
            self.count -= 1
            if not self.count:
                self.out.append(self.low >> 24)
                self.low &= 0xFFFFFF
                self.count = 8

    def literal(self, value, bits):
        for shift in range(bits - 1, -1, -1):
            self.write(value >> shift & 1)

    def optional_signed(self, value, bits):
        self.write(value != 0)
        if value:
            self.literal(abs(value), bits)
            self.write(value < 0)

    def finish(self):
        for _ in range(32):
            self.write(0)
        return bytes(self.out)


def _token(enc, probs, value):
    """The branches after "not zero", for the magnitude ``value``."""
    if value == 1:
        enc.write(0, probs[2])
        return
    enc.write(1, probs[2])
    if value < 5:
        enc.write(0, probs[3])
        enc.write(value > 2, probs[4])
        if value > 2:
            enc.write(value == 4, probs[5])
        return
    enc.write(1, probs[3])
    if value < 11:
        enc.write(0, probs[6])
        enc.write(value > 6, probs[7])
        if value < 7:
            enc.write(value - 5, 159)
        else:
            enc.write((value - 7) >> 1, 165)
            enc.write((value - 7) & 1, 145)
        return
    enc.write(1, probs[6])
    category = next(c for c in (3, 2, 1, 0) if value >= 3 + (8 << c))
    enc.write(category >> 1, probs[8])
    enc.write(category & 1, probs[9 + (category >> 1)])
    extra = value - 3 - (8 << category)
    table = _EXTRA[category]
    for i, probability in enumerate(table):
        enc.write(extra >> (len(table) - 1 - i) & 1, probability)


def _block(enc, bands, context, first, values):
    """One block's tokens; returns whether there were any."""
    end = max((i + 1 for i in range(first, 16) if values[i]), default=first)
    probs = bands[first][context]
    enc.write(end > first, probs[0])
    if end <= first:
        return 0
    i = first
    while True:
        value = values[i]
        enc.write(value != 0, probs[1])
        if not value:
            i += 1
            probs = bands[i][0]
            continue
        _token(enc, probs, abs(value))
        enc.write(value < 0)
        i += 1
        if i == 16:
            return 1
        probs = bands[i][min(abs(value), 2)]
        enc.write(i < end, probs[0])
        if i >= end:
            return 1


def _coefficients(rng, magnitude):
    choices = (1, 2, 3, 4, 5, 6, 7, 10, 11, 18, 19, 34, 35, 66, 67, magnitude)
    choices = [value for value in choices if value <= magnitude]
    values = [0] * 16
    if rng.random() < 0.6:
        for _ in range(rng.choice((1, 1, 2, 4, 16))):
            sign = rng.choice((1, -1))
            values[rng.choice((0, rng.randrange(16)))] = sign * rng.choice(choices)
    return values


def frame(
    seed,
    width,
    height,
    *,
    partitions=1,
    simple=False,
    level=30,
    sharpness=0,
    segments=None,
    deltas=None,
    quant=40,
    quant_deltas=(0, 0, 0, 0, 0),
    skip=True,
    updates=0.05,
    magnitude=120,
    scale_bits=0,
):
    """A ``VP8 `` chunk payload.

    ``segments`` is ``(absolute, quantizers, levels)`` with four values each,
    ``deltas`` the four reference and four mode loop filter deltas.
    """
    rng = random.Random(seed)
    enc = _Encoder()
    enc.literal(0, 2)  # Colour space and clamping.
    enc.write(segments is not None)
    segment_probs = None
    if segments is not None:
        absolute, quantizers, levels = segments
        enc.write(1)  # Update the map.
        enc.write(1)  # Update the data.
        enc.write(absolute)
        for value in quantizers:
            enc.optional_signed(value, 7)
        for value in levels:
            enc.optional_signed(value, 6)
        segment_probs = (110, 140, 90)
        for probability in segment_probs:
            enc.write(1)
            enc.literal(probability, 8)
    enc.write(simple)
    enc.literal(level, 6)
    enc.literal(sharpness, 3)
    enc.write(deltas is not None)
    if deltas is not None:
        enc.write(1)
        for value in deltas:
            enc.optional_signed(value, 6)
    count = {1: 0, 2: 1, 4: 2, 8: 3}[partitions]
    enc.literal(count, 2)
    enc.literal(quant, 7)
    for value in quant_deltas:
        enc.optional_signed(value, 4)
    enc.write(0)  # Refresh the probabilities.
    probs = list(DEFAULT_COEFF_PROBS)
    for index, update in enumerate(COEFF_UPDATE_PROBS):
        change = rng.random() < updates
        enc.write(change, update)
        if change:
            probs[index] = rng.randrange(1, 256)
            enc.literal(probs[index], 8)
    skip_prob = 100 if skip else None
    enc.write(skip)
    if skip:
        enc.literal(skip_prob, 8)
    typed = []
    for kind in range(4):
        bands = [
            [probs[((kind * 8 + band) * 3 + c) * 11 :][:11] for c in range(3)]
            for band in range(8)
        ]
        typed.append([bands[band] for band in _BANDS])

    mb_width = (width + 15) // 16
    mb_height = (height + 15) // 16
    tokens = [_Encoder() for _ in range(partitions)]
    above_modes = [0] * (4 * mb_width)
    above_flags = [[0] * 9 for _ in range(mb_width)]
    for mby in range(mb_height):
        out = tokens[mby % partitions]
        left_modes = [0] * 4
        left = [0] * 9
        for mbx in range(mb_width):
            if segment_probs:
                segment = rng.randrange(4)
                enc.write(segment >> 1, segment_probs[0])
                enc.write(segment & 1, segment_probs[1 + (segment >> 1)])
            skipped = skip and rng.random() < 0.3
            if skip:
                enc.write(skipped, skip_prob)
            is_4x4 = rng.random() < 0.6
            enc.write(not is_4x4, 145)
            if not is_4x4:
                mode = rng.randrange(4)  # DC, TM, V, H.
                enc.write(mode in (1, 3), 156)
                if mode in (1, 3):
                    enc.write(mode == 1, 128)
                else:
                    enc.write(mode == 2, 163)
                above_modes[4 * mbx : 4 * mbx + 4] = [mode] * 4
                left_modes = [mode] * 4
            else:
                for y in range(4):
                    for x in range(4):
                        mode = rng.randrange(10)
                        at = (above_modes[4 * mbx + x] * 10 + left_modes[y]) * 9
                        for node, bit in _BMODES[mode]:
                            enc.write(bit, KF_BMODE_PROBS[at + node])
                        above_modes[4 * mbx + x] = left_modes[y] = mode
            chroma = rng.randrange(4)
            enc.write(chroma != 0, 142)
            if chroma:
                enc.write(chroma != 2, 114)
                if chroma != 2:
                    enc.write(chroma == 1, 183)

            above = above_flags[mbx]
            if skipped:
                above[:8] = left[:8] = [0] * 8
                if not is_4x4:
                    above[8] = left[8] = 0
                continue
            empty = rng.random() < 0.2

            def block(
                bands, a, side, first, out=out, above=above, left=left, empty=empty
            ):
                values = [0] * 16 if empty else _coefficients(rng, magnitude)
                flag = _block(out, bands, above[a] + left[side], first, values)
                above[a] = left[side] = flag

            if not is_4x4:
                block(typed[1], 8, 8, 0)
            for i in range(16):
                block(typed[3 if is_4x4 else 0], i & 3, i >> 2, 0 if is_4x4 else 1)
            for i in range(8):
                block(
                    typed[2],
                    4 + (i & 1) + 2 * (i >> 2),
                    4 + (i >> 1 & 1) + 2 * (i >> 2),
                    0,
                )

    first = enc.finish()
    rest = [t.finish() for t in tokens]
    tag = 1 << 4 | len(first) << 5
    return b"".join(
        [
            tag.to_bytes(3, "little"),
            b"\x9d\x01\x2a",
            (width | scale_bits << 14).to_bytes(2, "little"),
            (height | scale_bits << 14).to_bytes(2, "little"),
            first,
            *(len(part).to_bytes(3, "little") for part in rest[:-1]),
            *rest,
        ]
    )
