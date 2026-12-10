import pytest

from fastenough.css import values
from fastenough.utils.microsyntax import (
    parse_dimension,
    parse_integer,
    parse_legacy_color,
    parse_non_negative_integer,
    parse_nonzero_dimension,
)

NAMED = {
    name: (round(c.r), round(c.g), round(c.b))
    for name, c in values.NAMED_COLORS.items()
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12", 12),
        ("  +7px", 7),
        ("-3", -3),
        ("\t42abc", 42),
        ("", None),
        ("-", None),
        ("x1", None),
        ("1.9", 1),
    ],
)
def test_parse_integer(text, expected):
    assert parse_integer(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"), [("5", 5), ("-0", 0), ("-1", None), ("abc", None)]
)
def test_parse_non_negative_integer(text, expected):
    assert parse_non_negative_integer(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("100", (100.0, False)),
        (" 50%", (50.0, True)),
        ("12.5px", (12.5, False)),
        ("7.", (7.0, False)),
        ("3.25%", (3.25, True)),
        ("0", (0.0, False)),
        (".5", None),
        ("-5", None),
        ("", None),
    ],
)
def test_parse_dimension(text, expected):
    assert parse_dimension(text) == expected


def test_parse_nonzero_dimension_rejects_zero():
    assert parse_nonzero_dimension("0") is None
    assert parse_nonzero_dimension("0%") is None
    assert parse_nonzero_dimension("1") == (1.0, False)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("red", (255, 0, 0)),
        ("  RED ", (255, 0, 0)),
        ("#abc", (170, 187, 204)),
        ("#a0b0c0", (160, 176, 192)),
        ("a0b0c0", (160, 176, 192)),
        ("chucknorris", (192, 0, 0)),
        ("#1234567890", (18, 86, 144)),
        ("#00000f00000f00000f", (15, 15, 15)),
        ("#fff0", (255, 240, 0)),
        ("\U0001f600", (0, 0, 0)),
        ("transparent", None),
        ("", None),
        ("   ", None),
    ],
)
def test_parse_legacy_color(text, expected):
    assert parse_legacy_color(text, NAMED) == expected


@pytest.mark.parametrize(
    "text", ["9" * 19, "9" * 5000, "-" + "9" * 5000, "1" + "0" * 18]
)
def test_parse_integer_rejects_out_of_range(text):
    assert parse_integer(text) is None


def test_parse_integer_ignores_leading_zeros():
    assert parse_integer("0" * 5000 + "42") == 42


@pytest.mark.parametrize("text", ["9" * 400, "9" * 5000, "9" * 5000 + "%"])
def test_parse_dimension_rejects_overflow(text):
    assert parse_dimension(text) is None


def test_parse_dimension_long_fraction():
    assert parse_dimension("1." + "5" * 5000) == (1.5555555555555556, False)
