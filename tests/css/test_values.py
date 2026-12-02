"""Tests for the typed value parsers in ``fastenough.css.values``."""

import pytest

from fastenough.css import parser, values


def parse(text):
    return parser.parse_component_value_list(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0", values.Length(0.0, "px")),
        ("0px", values.Length(0.0, "px")),
        ("12px", values.Length(12.0, "px")),
        ("1.5em", values.Length(1.5, "em")),
        ("2REM", values.Length(2.0, "rem")),
        ("3ex", values.Length(3.0, "ex")),
        ("4ch", values.Length(4.0, "ch")),
        ("10vw", values.Length(10.0, "vw")),
        ("10vh", values.Length(10.0, "vh")),
        ("10vmin", values.Length(10.0, "vmin")),
        ("10vmax", values.Length(10.0, "vmax")),
        ("1in", values.Length(1.0, "in")),
        ("2.54cm", values.Length(2.54, "cm")),
        ("25.4mm", values.Length(25.4, "mm")),
        ("1Q", values.Length(1.0, "q")),
        ("12pt", values.Length(12.0, "pt")),
        ("1pc", values.Length(1.0, "pc")),
    ],
)
def test_parse_length_accepts_units(text, expected):
    assert values.parse_length(parse(text)) == expected


@pytest.mark.parametrize(
    "text",
    ["", "  ", "1", "12", "-1", "12deg", "1foo", "12px 1px", "red", "12%"],
)
def test_parse_length_rejects_invalid(text):
    assert values.parse_length(parse(text)) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10%", values.Percentage(10.0)),
        ("-2.5%", values.Percentage(-2.5)),
        ("3px", values.Length(3.0, "px")),
        ("0", values.Length(0.0, "px")),
    ],
)
def test_parse_length_percentage(text, expected):
    assert values.parse_length_percentage(parse(text)) == expected


@pytest.mark.parametrize("text", ["", "auto", "3"])
def test_parse_length_percentage_rejects_invalid(text):
    assert values.parse_length_percentage(parse(text)) is None


@pytest.mark.parametrize(
    ("text", "expected"), [("0", 0), ("1", 1), ("-2", -2), ("1.5", 1.5), ("+3", 3)]
)
def test_parse_number(text, expected):
    assert values.parse_number(parse(text)) == expected


@pytest.mark.parametrize("text", ["", "1px", "5%", "auto", "1 2"])
def test_parse_number_rejects_invalid(text):
    assert values.parse_number(parse(text)) is None


def test_named_color_count_and_transparent():
    assert len(values.NAMED_COLORS) == 148
    assert values.parse_color(parse("rebeccapurple")) == values.Color(102, 51, 153)
    assert values.parse_color(parse("transparent")) == values.Color(0, 0, 0, 0)
    assert values.parse_color(parse("Red")) == values.Color(255, 0, 0)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("#abc", values.Color(170, 187, 204)),
        ("#abcd", values.Color(170, 187, 204, alpha=0xDD / 255)),
        ("#aabbcc", values.Color(170, 187, 204)),
        ("#aabbccdd", values.Color(170, 187, 204, alpha=0xDD / 255)),
        ("#000", values.Color(0, 0, 0)),
        ("#0008", values.Color(0, 0, 0, alpha=0x88 / 255)),
    ],
)
def test_hex_colors(text, expected):
    assert values.parse_color(parse(text)) == expected


@pytest.mark.parametrize("text", ["#12", "#12345", "#1234567", "#ggg", "#123456789"])
def test_invalid_hex_colors(text):
    assert values.parse_color(parse(text)) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("rgb(1, 2, 3)", values.Color(1, 2, 3)),
        ("rgba(1, 2, 3, 0.5)", values.Color(1, 2, 3, 0.5)),
        ("rgb(10%, 50%, 100%)", values.Color(25.5, 127.5, 255)),
        ("rgb(300, -5, 0)", values.Color(255, 0, 0)),
        ("rgb(1 2 3)", values.Color(1, 2, 3)),
        ("rgb(1 2 3 / 50%)", values.Color(1, 2, 3, 0.5)),
        ("rgba(none 2 3)", values.Color(0, 2, 3)),
        ("hsl(0, 100%, 50%)", values.Color(255, 0, 0)),
        ("hsl(120 100% 50%)", values.Color(0, 255, 0)),
        ("hsl(0 100 50)", values.Color(255, 0, 0)),
        ("hsl(0 100 50 / 0.25)", values.Color(255, 0, 0, 0.25)),
        ("hsl(none 0 0)", values.Color(0, 0, 0)),
        ("hsl(1turn 100% 50%)", values.Color(255, 0, 0)),
        ("hsl(0.5turn 100% 50%)", values.Color(0, 255, 255)),
        ("hsl(200grad 100% 50%)", values.Color(0, 255, 255)),
        ("hsl(-120 100 50)", values.Color(0, 0, 255)),
    ],
)
def test_rgb_and_hsl_forms(text, expected):
    assert values.parse_color(parse(text)) == expected


@pytest.mark.parametrize(
    "text",
    [
        "rgb(1, 2)",
        "rgb(1, 2, 3, 4, 5)",
        "rgb(1px, 2, 3)",
        "rgb(1%, 2, 3)",
        "rgb(1 2)",
        "rgb(1 2 3 4)",
        "hsl(0, 100, 50%)",
        "hsl(0 100 50 / )",
        "hsl(none none none none)",
    ],
)
def test_invalid_color_functions(text):
    assert values.parse_color(parse(text)) is None


def test_currentcolor_is_a_marker():
    assert values.parse_color(parse("currentColor")) == "currentcolor"
    assert values.serialize_color("currentcolor") == "currentcolor"


def test_system_colors_used_by_the_user_agent_sheet():
    assert values.parse_color(parse("Canvas")) == values.Color(255, 255, 255)
    assert values.parse_color(parse("CanvasText")) == values.Color(0, 0, 0)
    assert values.parse_color(parse("LinkText")) == values.Color(0, 0, 238)
    assert values.parse_color(parse("VisitedText")) == values.Color(85, 26, 139)
    assert values.SYSTEM_COLORS["threedface"] == values.Color(240, 240, 240)


@pytest.mark.parametrize(
    ("color", "text"),
    [
        (values.Color(255, 0, 0), "rgb(255, 0, 0)"),
        (values.Color(0, 0, 0), "rgb(0, 0, 0)"),
        (values.Color(0, 0, 0, 0), "rgba(0, 0, 0, 0)"),
        (values.Color(0, 0, 0, 0.5), "rgba(0, 0, 0, 0.5)"),
        (values.Color(1.5, 2.25, 3.125), "rgb(1.5, 2.25, 3.125)"),
    ],
)
def test_serialize_color(color, text):
    assert values.serialize_color(color) == text
