import pytest

from fastenough.js.api.strings import from_code_units, to_code_units


@pytest.mark.parametrize(
    ("text", "units"),
    [
        ("", ""),
        ("abc", "abc"),
        ("é", "é"),
        ("\U0001f600", "\ud83d\ude00"),
        ("a\U00010000b\U0010ffff", "a\ud800\udc00b\udbff\udfff"),
        ("\ud800", "\ud800"),  # a lone surrogate stays
        ("\udc00\ud800", "\udc00\ud800"),  # reversed: two lone surrogates
    ],
)
def test_round_trip(text, units):
    assert to_code_units(text) == units
    assert from_code_units(units) == text
    assert all(ord(c) <= 0xFFFF for c in to_code_units(text))


def test_long_text_is_converted_in_pieces():
    text = "a" + "\U0001f600" * 70_000 + "\ud800" + "b" * 70_000 + "\U00010000"
    units = to_code_units(text)
    assert units == "".join(to_code_units(char) for char in text)
    assert from_code_units(units) == text
