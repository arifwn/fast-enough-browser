"""``incremental_decoder`` gives what ``decode`` gives, however the input is cut."""

import random

import pytest

from fastenough.utils.encoding import decode, incremental_decoder

# Lead, trail and escape bytes of the multi-byte encodings, and some ASCII.
ALPHABET = bytes.fromhex("1b242842404a490e0f80818e8fa1feff303941d8dc00c3e2f09f")
ENCODINGS = [
    "UTF-8",
    "UTF-16BE",
    "UTF-16LE",
    "Big5",
    "EUC-JP",
    "ISO-2022-JP",
    "Shift_JIS",
    "EUC-KR",
    "GBK",
    "gb18030",
    "windows-1252",
    "KOI8-R",
    "x-user-defined",
    "replacement",
]


@pytest.mark.parametrize("encoding", ENCODINGS)
def test_chunks_decode_as_the_whole(encoding):
    generator = random.Random(encoding)
    for _ in range(1000):
        data = bytes(
            generator.choice(ALPHABET)
            if generator.random() < 0.8
            else generator.randrange(256)
            for _ in range(generator.randrange(1, 14))
        )
        decoder = incremental_decoder(encoding)
        text, position = [], 0
        while position < len(data):
            size = generator.randrange(1, 4)
            text.append(decoder.decode(data[position : position + size]))
            position += size
        text.append(decoder.decode(b"", True))
        assert "".join(text) == decode(data, encoding), data


def test_an_unknown_encoding():
    with pytest.raises(ValueError, match="unknown encoding"):
        incremental_decoder("nope")
