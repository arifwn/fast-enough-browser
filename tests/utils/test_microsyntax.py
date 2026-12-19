import pytest

from fastenough.css import values
from fastenough.utils.microsyntax import (
    date_to_ms,
    has_step_mismatch,
    is_valid_floating_point,
    local_datetime_to_ms,
    month_to_number,
    parse_date,
    parse_dimension,
    parse_floating_point,
    parse_integer,
    parse_legacy_color,
    parse_local_datetime,
    parse_month,
    parse_non_negative_integer,
    parse_nonzero_dimension,
    parse_step,
    parse_time,
    parse_week,
    snap_to_step,
    time_to_ms,
    week_to_ms,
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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5", 5.0),
        ("0.5", 0.5),
        (".5", 0.5),
        ("-.5", -0.5),
        ("5.", 5.0),
        ("5.e2", 500.0),
        ("1.x", 1.0),
        (" \t\n\f\r7", 7.0),
        ("+7", 7.0),
        ("-7", -7.0),
        ("1e3", 1000.0),
        ("1E+3", 1000.0),
        ("25e-1", 2.5),
        ("1e", 1.0),
        ("1e+", 1.0),
        ("12px", 12.0),
        ("1_000", 1.0),
        ("0x10", 0.0),
        ("1e-999", 0.0),
        ("0e999999999", 0.0),
        ("1.7976931348623157e308", 1.7976931348623157e308),
    ],
)
def test_parse_floating_point(text, expected):
    assert parse_floating_point(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "x",
        ".",
        ".e1",
        "e5",
        "+",
        "-",
        "- 1",
        "++1",
        "\v1",
        "\u00a01",
        "\u0663",
        "nan",
        "NaN",
        "inf",
        "-Infinity",
        "1e309",
        "-1e309",
        "9" * 400,
    ],
)
def test_parse_floating_point_errors(text):
    assert parse_floating_point(text) is None


def test_parse_floating_point_long_input():
    assert parse_floating_point("1." + "5" * 100_000) == 1.5555555555555556
    assert parse_floating_point("1" * 100_000) is None


def test_parse_floating_point_has_no_negative_zero():
    assert str(parse_floating_point("-0")) == "0.0"


@pytest.mark.parametrize("text", ["5", "-5", "0.5", ".5", "1e3", "1E-3"])
def test_valid_floating_point(text):
    assert is_valid_floating_point(text)


@pytest.mark.parametrize(
    "text", ["", "+5", " 5", "5 ", "5.", "5px", "nan", "inf", "1e999"]
)
def test_invalid_floating_point(text):
    assert not is_valid_floating_point(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2020-02-29", (2020, 2, 29)),
        ("10000-01-01", (10000, 1, 1)),
        ("2100-02-29", None),
        ("0000-01-01", None),
        ("2020-2-01", None),
        ("2020-02-01x", None),
    ],
)
def test_parse_date(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2020-01", (2020, 1)),
        ("2020-12", (2020, 12)),
        ("2020-00", None),
        ("2020-13", None),
        ("999-01", None),
    ],
)
def test_parse_month(text, expected):
    assert parse_month(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2020-W53", (2020, 53)),
        ("2021-W53", None),
        ("2020-W01", (2020, 1)),
        ("2020-w01", None),
        ("2020-W00", None),
    ],
)
def test_parse_week(text, expected):
    assert parse_week(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("00:00", (0, 0, 0.0)),
        ("23:59:59.5", (23, 59, 59.5)),
        ("12:34:56.789", (12, 34, 56.789)),
        ("24:00", None),
        ("12:60", None),
        ("12:00:60", None),
        ("12:00:00.", None),
        ("12:00:123", None),
    ],
)
def test_parse_time(text, expected):
    assert parse_time(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2020-01-01T12:00", (2020, 1, 1, 12, 0, 0.0)),
        ("2020-01-01 12:00:30.25", (2020, 1, 1, 12, 0, 30.25)),
        ("2020-01-01t12:00", None),
        ("2020-01-01T24:00", None),
    ],
)
def test_parse_local_datetime(text, expected):
    assert parse_local_datetime(text) == expected


def test_temporal_numeric_conversions_and_step_helpers():
    assert date_to_ms(1970, 1, 1) == 0
    assert month_to_number(1970, 1) == 0
    assert week_to_ms(1970, 1) == -259_200_000
    assert time_to_ms(1, 0, 0.5) == 3_600_500.0
    assert local_datetime_to_ms(1970, 1, 2, 0, 0, 0.0) == 86_400_000.0
    assert parse_step("ANY", 1.0, 1.0) is None
    assert parse_step("-1", 1.0, 1000.0) == 1000.0
    assert snap_to_step(3.0, 2.0, 0.0, 0.0, 10.0) == 4.0
    assert has_step_mismatch(0.3, 0.1, 0.1) is False
    assert has_step_mismatch(0.8, 0.0, 0.3) is True
    assert has_step_mismatch(1e308, 0.0, 1e-300) is False
    assert has_step_mismatch(1.5e-300, 0.0, 1e-300) is True
