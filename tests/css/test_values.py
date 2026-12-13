"""Tests for the typed value parsers in ``fastenough.css.values``."""

import math

import pytest

from fastenough import css, dom
from fastenough.css import parser, properties, serialize, values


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


# -- Step 9c: modern colors, color-mix() and math functions in colors -----------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # hwb() converts to sRGB (the legacy serialization family).
        ("hwb(150 20% 10%)", values.Color(51, 229.5, 140.25)),
        ("hwb(0 0% 0%)", values.Color(255, 0, 0)),
        ("hwb(45 40% 80%)", values.Color(85, 85, 85)),
        ("hwb(740deg 20% 30%)", values.Color(178.5, 93.5, 51)),
        # lab()/lch() keep L in 0-100, a/b and C in the 125/150 ranges.
        ("lab(50% 0 0)", values.ColorFunction("lab", (50, 0, 0))),
        ("lab(10 20% -20%)", values.ColorFunction("lab", (10, 25, -25))),
        ("lab(150 0 0)", values.ColorFunction("lab", (100, 0, 0))),
        ("lab(-5 0 0)", values.ColorFunction("lab", (0, 0, 0))),
        ("lch(50% 100% 100)", values.ColorFunction("lch", (50, 150, 100))),
        ("lch(50 -10 100)", values.ColorFunction("lch", (50, 0, 100))),
        ("lch(50% 10 -30)", values.ColorFunction("lch", (50, 10, -30))),
        # oklab()/oklch() keep L in 0-1 and a/b and C in the 0.4 range.
        ("oklab(50% 100% -100%)", values.ColorFunction("oklab", (0.5, 0.4, -0.4))),
        ("oklab(150% 0 0)", values.ColorFunction("oklab", (1, 0, 0))),
        (
            "oklch(50% 100% 0.25turn)",
            values.ColorFunction("oklch", (0.5, 0.4, 90)),
        ),
        ("oklch(50% -0.1 100)", values.ColorFunction("oklch", (0.5, 0, 100))),
        ("oklch(50 0.1 200)", values.ColorFunction("oklch", (1, 0.1, 200))),
        # color() keeps its channels unscaled and unclamped.
        (
            "color(display-p3 1 0.5 0 / 50%)",
            values.ColorFunction("display-p3", (1, 0.5, 0), 0.5),
        ),
        (
            "color(xyz-d50 20% 30% 40%)",
            values.ColorFunction("xyz-d50", (0.2, 0.3, 0.4)),
        ),
        (
            "color(srgb-linear -0.2 1.2 0)",
            values.ColorFunction("srgb-linear", (-0.2, 1.2, 0)),
        ),
        # Missing components stay missing, not zero.
        (
            "lab(none none none / none)",
            values.ColorFunction("lab", (None, None, None), None),
        ),
        ("hwb(20 none 30%)", values.ColorFunction("hwb", (20, None, 30))),
        ("lch(50% none 200)", values.ColorFunction("lch", (50, None, 200))),
        ("color(srgb none 0 0)", values.ColorFunction("srgb", (None, 0, 0))),
        # Names and spaces are ASCII case-insensitive.
        ("LAB(50 0 0)", values.ColorFunction("lab", (50, 0, 0))),
        ("HWB(0 0% 0%)", values.Color(255, 0, 0)),
        ("color(SRGB 1 0 0)", values.ColorFunction("srgb", (1, 0, 0))),
        # Math functions in each numeric channel and in the hue.
        ("rgb(calc(255 / 2) 0 0)", values.Color(127.5, 0, 0)),
        ("rgb(calc(100% / 2) 0 0)", values.Color(127.5, 0, 0)),
        ("hsl(calc(30deg + 10deg) 50% 50%)", values.Color(191.25, 148.75, 63.75)),
        ("hwb(calc(20 + 10) 20% 10%)", values.Color(229.5, 140.25, 51)),
        ("lab(calc(50% + 10%) 0 0)", values.ColorFunction("lab", (60, 0, 0))),
        ("lab(50 calc(10% + 2%) 0)", values.ColorFunction("lab", (50, 15, 0))),
        (
            "oklch(50% calc(0.1 * 2) calc(180 + 20))",
            values.ColorFunction("oklch", (0.5, 0.2, 200)),
        ),
        (
            "color(srgb calc(1 / 2) 0 0 / calc(50%))",
            values.ColorFunction("srgb", (0.5, 0, 0), 0.5),
        ),
        (
            "oklch(50% 0.1 200 / min(100%, 25%))",
            values.ColorFunction("oklch", (0.5, 0.1, 200), 0.25),
        ),
    ],
)
def test_modern_color_forms(text, expected):
    _assert_color(values.parse_color(parse(text)), expected)


def _assert_color(actual, expected, abs=1e-9):
    assert type(actual) is type(expected)
    if isinstance(expected, values.Color):
        assert (
            actual.r,
            actual.g,
            actual.b,
            actual.alpha,
        ) == pytest.approx(
            (expected.r, expected.g, expected.b, expected.alpha), abs=abs
        )
    elif isinstance(expected, values.ColorFunction):
        assert actual.space == expected.space
        if any(item is None for item in expected.channels):
            assert actual.channels == expected.channels
        else:
            assert actual.channels == pytest.approx(expected.channels, abs=abs)
        assert actual.alpha == expected.alpha
    else:  # pragma: no cover - only the two color types are used here
        assert actual == expected


@pytest.mark.parametrize(
    "text",
    [
        # No legacy comma syntax for the new functions.
        "hwb(0, 0%, 0%)",
        "lab(50%, 0, 0)",
        "lch(50%, 10, 200)",
        "oklab(50%, 0, 0)",
        "oklch(50%, 0.1, 200)",
        "color(srgb, 1, 0, 0)",
        # Wrong arity or a broken alpha separator.
        "lab(50% 0)",
        "lab(50% 0 0 0)",
        "lab(50% 0 0 /)",
        "color(srgb 1 0)",
        "color(srgb 1 0 0 0)",
        "color(srgb 1 0 0 / )",
        # Unknown or unsupported color spaces.
        "color(foo 1 0 0)",
        "color(--custom 1 0 0)",
        "color(rec2100-pq 1 0 0)",
        "color()",
        # Wrong channel types and units.
        "lab(50% 0 0px)",
        "lch(50% 10 10px)",
        "hwb(10px 0% 0%)",
        "oklch(50% 0.1 200deg 1)",
        # Maths cannot mix percentages with numbers in a channel.
        "lab(calc(50% + 10) 0 0)",
        "color(srgb calc(1 + 1%) 0 0)",
        # Relative colors are not implemented yet (stretch item 5).
    ],
)
def test_modern_color_forms_reject_invalid(text):
    assert values.parse_color(parse(text)) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("lab(56.200% 0.000 83.600)", "lab(56.2 0 83.6)"),
        ("lab(56.200% 0.000 66.88%)", "lab(56.2 0 83.6)"),
        ("lch(37% 105.0 305.00)", "lch(37 105 305)"),
        ("lch(56.2% 83.6 357.4 /93%)", "lch(56.2 83.6 357.4 / 0.93)"),
        ("oklab(54.0% -0.10 -0.02)", "oklab(0.54 -0.1 -0.02)"),
        # The grammar clamps a number L to its 0-1 range; the spec's
        # serialization example writes 54.0, which contradicts its own
        # "values greater than 1.0 are clamped" sentence.
        ("oklab(0.54 -25% -5%)", "oklab(0.54 -0.1 -0.02)"),
        ("oklch(0.5 0.1 200 / none)", "oklch(0.5 0.1 200 / none)"),
        ("color(rec2020 0.400 0.660 0.340)", "color(rec2020 0.4 0.66 0.34)"),
        (
            "color(prophoto-rgb 0.2804 0.40283 0.42259/85%)",
            "color(prophoto-rgb 0.2804 0.40283 0.42259 / 0.85)",
        ),
        ("color(srgb none 0 0)", "color(srgb none 0 0)"),
        ("color(xyz 0.2 0.3 0.4 / none)", "color(xyz 0.2 0.3 0.4 / none)"),
        ("lab(none none none / none)", "lab(none none none / none)"),
        ("hwb(740deg 20% 30% / 50%)", "rgba(178.5, 93.5, 51, 0.5)"),
        ("hwb(20 none 30%)", "hwb(20 none 30%)"),
        # color-mix(): oklab is the default space and is not written.
        (
            "color-mix(in srgb, red, blue)",
            "color-mix(in srgb, rgb(255, 0, 0), rgb(0, 0, 255))",
        ),
        (
            "color-mix(red, blue)",
            "color-mix(rgb(255, 0, 0), rgb(0, 0, 255))",
        ),
        (
            "color-mix(in oklab, red, blue)",
            "color-mix(rgb(255, 0, 0), rgb(0, 0, 255))",
        ),
        (
            "color-mix(in oklch longer hue, red, blue)",
            "color-mix(in oklch longer hue, rgb(255, 0, 0), rgb(0, 0, 255))",
        ),
        (
            "color-mix(in srgb, red 30%, plum 30%)",
            "color-mix(in srgb, rgb(255, 0, 0) 30%, rgb(221, 160, 221) 30%)",
        ),
        (
            "color-mix(in srgb, red 80%, blue 80%)",
            "color-mix(in srgb, rgb(255, 0, 0), rgb(0, 0, 255))",
        ),
        (
            "color-mix(in srgb, red 20%, blue)",
            "color-mix(in srgb, rgb(255, 0, 0) 20%, rgb(0, 0, 255) 80%)",
        ),
    ],
)
def test_modern_color_serialization(text, expected):
    assert values.serialize_color(values.parse_color(parse(text))) == expected


@pytest.mark.parametrize(
    "text",
    [
        "color-mix()",
        "color-mix(in srgb)",
        "color-mix(in srgb,)",
        "color-mix(, red, blue)",
        "color-mix(in srgb red, blue)",
        "color-mix(in bogus, red, blue)",
        "color-mix(in srgb longer hue, red, blue)",
        "color-mix(in oklch longer, red, blue)",
        "color-mix(in oklch sideways hue, red, blue)",
        "color-mix(in srgb, red 10% 20%, blue)",
        "color-mix(in srgb, red, )",
        "color-mix(in srgb, red -10%, blue)",
        "color-mix(in srgb, red, blue 101% 2%)",
    ],
)
def test_color_mix_rejects_invalid(text):
    assert values.parse_color(parse(text)) is None


_COLOR_SPACES = (
    "srgb",
    "srgb-linear",
    "display-p3",
    "display-p3-linear",
    "a98-rgb",
    "prophoto-rgb",
    "rec2020",
    "xyz",
    "xyz-d50",
    "xyz-d65",
)


@pytest.mark.parametrize("space", _COLOR_SPACES)
def test_predefined_spaces_round_trip_through_xyz(space):
    color = values.Color(12, 200, 99)
    converted = values.convert_color(color, space)
    if space == "srgb":
        assert isinstance(converted, values.Color)
    else:
        assert isinstance(converted, values.ColorFunction)
    back = values.convert_color(converted, "srgb")
    assert isinstance(back, values.Color)
    assert (
        back.r,
        back.g,
        back.b,
    ) == pytest.approx((color.r, color.g, color.b), abs=1e-3)


def test_xyz_reference_values_for_red():
    red = values.Color(255, 0, 0)
    d65 = values.convert_color(red, "xyz").channels
    d50 = values.convert_color(red, "xyz-d50").channels
    assert d65 == pytest.approx((0.4123908, 0.2126390, 0.0193308), abs=1e-6)
    assert d50 == pytest.approx((0.4360657, 0.2224932, 0.0139237), abs=1e-6)


@pytest.mark.parametrize(
    ("text", "space", "expected"),
    [
        # CSS Color 4's published values, from the color-mix() examples.
        ("#008080", "lch", (47.9855, 31.6903, 196.4524)),
        ("#008080", "oklch", (0.5431, 0.0927, 194.7689)),
        ("#808000", "lch", (52.1496, 56.8124, 99.5746)),
        ("#808000", "oklch", (0.5807, 0.1266, 109.7692)),
        ("#ff0000", "lab", (54.2905, 80.8049, 69.8910)),
        ("#ff0000", "lch", (54.2905, 106.8372, 40.8577)),
        ("#ff0000", "oklab", (0.6280, 0.2249, 0.1258)),
        ("#ff0000", "oklch", (0.6280, 0.2577, 29.2339)),
    ],
)
def test_published_conversion_references(text, space, expected):
    color = values.resolve_color(values.parse_color(parse(text)))
    converted = values.convert_color(color, space)
    assert converted.channels == pytest.approx(expected, abs=1e-2)


def test_powerless_hue_becomes_missing_on_conversion():
    white = values.convert_color(values.Color(255, 255, 255), "lch")
    assert white.channels[1] == pytest.approx(0, abs=1e-6)
    assert white.channels[2] is None
    gray = values.convert_color(values.Color(128, 128, 128), "oklch")
    assert gray.channels[2] is None


def _mixed(text):
    return values.resolve_color(values.parse_color(parse(text)))


@pytest.mark.parametrize(
    ("text", "space", "expected"),
    [
        # CSS Color 5's worked examples (§3.3).
        (
            "color-mix(in lch, purple, plum)",
            "lch",
            (51.5117, 52.2151, 325.8412),
        ),
        (
            "color-mix(in lch, peru 40%, palegoldenrod)",
            "lch",
            (79.7256, 40.4480, 84.7710),
        ),
        (
            "color-mix(in lch, teal 65%, olive)",
            "lch",
            (49.4429, 40.4830, 162.5452),
        ),
        (
            "color-mix(in oklch, teal 0%, olive 0%)",
            "oklch",
            (0.5619, 0.10965, 152.3),
        ),
        (
            "color-mix(in oklab, teal, olive, blue)",
            "oklab",
            (0.5253, -0.0550, -0.0720),
        ),
    ],
)
def test_color_mix_worked_examples(text, space, expected):
    color = _mixed(text)
    assert isinstance(color, values.ColorFunction)
    assert color.space == space
    assert color.channels == pytest.approx(expected, abs=0.05)


def test_color_mix_premultiplies_alpha():
    color = _mixed(
        "color-mix(in srgb, rgb(100% 0% 0% / 0.7) 25%, rgb(0% 100% 0% / 0.2))"
    )
    assert color.space == "srgb"
    assert color.channels == pytest.approx((0.53846, 0.46154, 0), abs=1e-4)
    assert color.alpha == pytest.approx(0.325)


def test_color_mix_percentage_normalization_and_alpha_scale():
    # Both percentages scale to a 50-50 mix; the sum below 100% scales alpha.
    color = _mixed("color-mix(in lch, purple 30%, plum 30%)")
    assert color.channels == pytest.approx((51.5117, 52.2151, 325.8412), abs=1e-3)
    assert color.alpha == pytest.approx(0.6)
    over = _mixed("color-mix(in srgb, red 80%, blue 80%)")
    assert over == values.ColorFunction("srgb", (0.5, 0, 0.5))
    zero = _mixed("color-mix(in lch, purple 0%, plum 0%)")
    assert zero.alpha == 0


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("shorter", values.ColorFunction("srgb", (1, 0, 0))),
        ("longer", values.ColorFunction("srgb", (0, 1, 1))),
        ("increasing", values.ColorFunction("srgb", (1, 0, 0))),
        ("decreasing", values.ColorFunction("srgb", (0, 1, 1))),
    ],
)
def test_color_mix_hue_interpolation_methods(method, expected):
    text = f"color-mix(in hsl {method} hue, hsl(350 100% 50%), hsl(10 100% 50%))"
    _assert_color(_mixed(text), expected, abs=0.002)


@pytest.mark.parametrize("space", ["oklch", "lch", "hsl", "hwb"])
def test_color_mix_does_not_premultiply_the_hue(space):
    # Only the non-hue channels are premultiplied, so mixing a translucent
    # color with itself keeps its hue (it once came out as hue / alpha).
    color = {
        "oklch": "oklch(0.6 0.1 100 / 0.5)",
        "lch": "lch(60 30 100 / 0.5)",
        "hsl": "hsl(120 50% 50% / 0.5)",
        "hwb": "hwb(120 20% 30% / 0.5)",
    }[space]
    mixed = _mixed(f"color-mix(in {space}, {color} 30%, {color})")
    same = values.resolve_color(values.parse_color(parse(color)))
    expected = values.convert_color(same, "srgb")
    if space in ("oklch", "lch"):
        assert mixed == values.ColorFunction(space, same.channels, 0.5)
    else:
        assert mixed.space == "srgb"
        assert (*mixed.channels, mixed.alpha) == pytest.approx(
            (expected.r / 255, expected.g / 255, expected.b / 255, 0.5), abs=1e-9
        )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # CSS Color 5 §11.1: the result of a mix is never a legacy rgb() color.
        (
            "color-mix(in srgb, peru 40%, palegoldenrod)",
            "color(srgb 0.881569 0.75451 0.498824)",
        ),
        ("color-mix(in srgb, red, blue)", "color(srgb 0.5 0 0.5)"),
        ("color-mix(in srgb, red)", "color(srgb 1 0 0)"),
        ("color-mix(in hsl, red, blue)", "color(srgb 1 0 1)"),
        ("color-mix(in hwb, red, blue)", "color(srgb 1 0 1)"),
        # An hsl or hwb result with a missing component keeps its function
        # (hwb's missing hue carries to hsl's, its analog).
        (
            "color-mix(in hsl, hwb(none 20% 30%), hwb(none 20% 30%))",
            "hsl(none 55.555556% 45%)",
        ),
        (
            "color-mix(in xyz, color(xyz 0 0 0), color(xyz 1 1 1))",
            "color(xyz-d65 0.5 0.5 0.5)",
        ),
        # Out-of-gamut results are kept, not clamped to sRGB.
        (
            "color-mix(in srgb, color(srgb 1.5 -0.5 0), color(srgb 1.5 -0.5 0))",
            "color(srgb 1.5 -0.5 0)",
        ),
    ],
)
def test_color_mix_result_forms(text, expected):
    assert values.serialize_color(_mixed(text)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("color-mix(in srgb, red calc(-10%), blue)", (0.0, None)),
        ("color-mix(in srgb, red calc(150%), blue)", (100.0, None)),
        ("color-mix(in srgb, red max(20%, 30%), blue)", (30.0, None)),
    ],
)
def test_color_mix_math_percentages_clamp(text, expected):
    mix = values.parse_color(parse(text))
    assert tuple(percent for _color, percent in mix.items) == expected


@pytest.mark.parametrize(
    "text",
    ["color-mix(in srgb, red 101%, blue)", "color-mix(in srgb, red -1%, blue)"],
)
def test_color_mix_literal_percentages_outside_the_range_are_invalid(text):
    assert values.parse_color(parse(text)) is None


def test_color_mix_carries_missing_components():
    both_missing = _mixed(
        "color-mix(in oklch, oklch(50% 0.1 none), oklch(70% 0.1 none))"
    )
    assert both_missing == values.ColorFunction("oklch", (0.6, 0.1, None))
    one_missing = _mixed("color-mix(in oklch, oklch(50% 0.1 none), oklch(70% 0.2 200))")
    assert one_missing.channels == pytest.approx((0.6, 0.15, 200), abs=1e-6)
    # A bare none in rgb() is still read as zero (the legacy form keeps its
    # pre-9c behavior); the color() form is what carries missing components.
    legacy = _mixed(
        "color-mix(in oklab, rgb(none none none / 50%), rgb(none none none / 50%))"
    )
    assert legacy.channels == pytest.approx((0, 0, 0), abs=1e-9)


def test_color_mix_carries_all_missing_components_from_color_function():
    left = values.ColorFunction("srgb", (None, None, None), 0.5)
    right = values.ColorFunction("srgb", (None, None, None), 0.5)
    mixed = values.mix_colors(
        values.ColorMix("oklab", "shorter", ((left, 50.0), (right, 50.0)))
    )
    assert mixed == values.ColorFunction("oklab", (None, None, None), 0.5)


def test_none_versus_zero_is_distinguishable():
    zero = values.parse_color(parse("color(srgb 0 0 0)"))
    missing = values.parse_color(parse("color(srgb none none none)"))
    assert zero != missing
    assert zero.channels != missing.channels
    assert hash(zero) != hash(missing)


# -- Roadmap step 9e: <time> and <easing-function> -------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1s", values.Time(1.0, "s")),
        ("200ms", values.Time(200.0, "ms")),
        ("-1.5s", values.Time(-1.5, "s")),
        ("2S", values.Time(2.0, "s")),
        (
            "calc(1s + 200ms)",
            values.Calc(("sum", (values.Time(1.0, "s"), values.Time(200.0, "ms")))),
        ),
    ],
)
def test_parse_time(text, expected):
    assert values.parse_time(parse(text)) == expected


@pytest.mark.parametrize("text", ["", "0", "1", "1ms 2ms", "1deg", "red"])
def test_parse_time_rejects(text):
    assert values.parse_time(parse(text)) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("linear", "linear"),
        ("ease", "ease"),
        ("EASE-IN-OUT", "ease-in-out"),
        ("step-start", values.Steps(1, "start")),
        ("step-end", values.Steps(1, "end")),
        ("steps(4, start)", values.Steps(4, "start")),
        ("steps(2, jump-end)", values.Steps(2, "end")),
        ("steps(2)", values.Steps(2, "end")),
        ("cubic-bezier(0.1, 0.2, 0.8, 0.9)", values.CubicBezier(0.1, 0.2, 0.8, 0.9)),
        ("cubic-bezier(0, -2, 1, 3)", values.CubicBezier(0, -2, 1, 3)),
        (
            "linear(0, 0.25, 1)",
            values.LinearEasing(((0.0, None), (0.25, None), (1.0, None))),
        ),
        (
            "linear(0, 0.25 25% 75%, 1)",
            values.LinearEasing(((0.0, None), (0.25, 25.0), (0.25, 75.0), (1.0, None))),
        ),
        # && allows the percentages before the number.
        (
            "linear(25% 75% 0.5)",
            values.LinearEasing(((0.5, 25.0), (0.5, 75.0))),
        ),
        # A non-monotonic input progress value is canonicalized now.
        (
            "linear(0 20%, 0.5 10%, 1)",
            values.LinearEasing(((0.0, 20.0), (0.5, 20.0), (1.0, None))),
        ),
    ],
)
def test_parse_easing_function(text, expected):
    (component,) = parse(text)
    assert values.parse_easing_function(component) == expected


@pytest.mark.parametrize(
    "text",
    [
        "steps(0)",
        "steps(0, jump-none)",
        "steps(-1, start)",
        "steps(1, jump-none)",
        "steps(2, middle)",
        "steps()",
        "cubic-bezier(0, 0, 0)",
        "cubic-bezier(2, 0, 0, 1)",
        "cubic-bezier(0, 0, -1, 1)",
        "linear()",
        "linear(0 10% 20% 30%)",
        "linear(50%)",
        # <number> && <percentage>{0,2}: the percentages are one run.
        "linear(50% 0.5 60%)",
    ],
)
def test_parse_easing_function_rejects(text):
    (component,) = parse(text)
    assert values.parse_easing_function(component) is None


# -- Step 11a: relative colors and contrast-color() ---------------------------


def _computed_color(text, currentcolor=None):
    value = values.parse_color(parse(text))
    assert value is not None, text
    resolved = values.resolve_color(value, currentcolor)
    return values.serialize_color(resolved)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The sRGB forms compute to color(srgb), unclamped.
        ("rgb(from red r g b)", "color(srgb 1 0 0)"),
        ("rgba(from red r g b / 50%)", "color(srgb 1 0 0 / 0.5)"),
        ("rgb(from red 300 -10 b / 2)", "color(srgb 1.176471 -0.039216 0)"),
        ("rgb(from red 50% g b)", "color(srgb 0.5 0 0)"),
        ("rgb(from red calc(r*2) g b)", "color(srgb 2 0 0)"),
        ("rgb(from red calc(r * 1%) g b)", "color(srgb 2.55 0 0)"),
        ("rgb(from red R alpha b)", "color(srgb 1 0.003922 0)"),
        ("rgb(from red none g b / none)", "color(srgb none 0 0 / none)"),
        # The origin's alpha is kept when none is given.
        ("rgb(from rgb(0 0 0 / 0.5) r g b)", "color(srgb 0 0 0 / 0.5)"),
        ("hsl(from red h s l)", "color(srgb 1 0 0)"),
        ("hsl(from red calc(h + 180) s l)", "color(srgb 0 1 1)"),
        ("hsl(from red h l l)", "color(srgb 0.75 0.25 0.25)"),
        ("hwb(from red 120deg w b)", "color(srgb 0 1 0)"),
        # A powerless hue stays missing, which keeps the color in hsl().
        ("hsl(from white h s l)", "hsl(none 0% 100%)"),
        ("lab(from lab(50 10 20) l a b / none)", "lab(50 10 20 / none)"),
        ("lab(from lab(50 none 20) l a b)", "lab(50 none 20)"),
        ("lab(from lab(50 none 20) l calc(a + 1) b)", "lab(50 1 20)"),
        # Keywords are clamped to the channel's range too.
        ("lab(from red calc(l + 100) 0 0)", "lab(100 0 0)"),
        ("oklab(from oklab(0.5 0.1 0.1) l b a)", "oklab(0.5 0.1 0.1)"),
        ("oklch(from oklch(0.5 0.1 30) l c calc(h - 400))", "oklch(0.5 0.1 350)"),
        ("color(from red srgb r g b / alpha)", "color(srgb 1 0 0)"),
        ("color(from color(xyz 0.1 0.2 0.3) xyz z y x)", "color(xyz-d65 0.3 0.2 0.1)"),
        ("rgb(from color-mix(in srgb, red, blue) r g b)", "color(srgb 0.5 0 0.5)"),
        ("rgb(from rgb(from red g r b) r g b)", "color(srgb 0 1 0)"),
        ("color-mix(in srgb, rgb(from red r g b), blue)", "color(srgb 0.5 0 0.5)"),
        # contrast-color(): black or white by WCAG contrast.
        ("contrast-color(red)", "rgb(0, 0, 0)"),
        ("contrast-color(#777)", "rgb(0, 0, 0)"),
        ("contrast-color(navy)", "rgb(255, 255, 255)"),
        ("contrast-color(color(srgb 2 2 2))", "rgb(0, 0, 0)"),
    ],
)
def test_relative_and_contrast_colors_compute(text, expected):
    assert _computed_color(text) == expected


def test_a_relative_color_with_currentcolor_waits_for_it():
    green = values.Color(0, 128, 0)
    assert _computed_color("rgb(from currentcolor r g b)", green) == (
        "color(srgb 0 0.501961 0)"
    )
    assert (
        _computed_color("contrast-color(currentcolor)", green) == "rgb(255, 255, 255)"
    )


@pytest.mark.parametrize(
    "text",
    [
        "rgb(from red r g)",
        "rgb(from red, r, g, b)",
        "rgb(from red l g b)",
        "rgb(from red r g b alpha)",
        "rgb(from red r g 1deg)",
        "hsl(from red 50% s l)",
        "rgb(from nope r g b)",
        "rgb(from r g b)",
        "color(from red r g b)",
        "color(from red xyz r g b)",
        "color(from red lab r g b)",
        "rgb(from red calc(r + h) g b)",
        "rgb(from red calc(r + 1%) g b)",
        "rgb(from red calc(r * 1em / 1px) g b)",
        "contrast-color()",
        "contrast-color(red, blue)",
    ],
)
def test_invalid_relative_colors(text):
    assert values.parse_color(parse(text)) is None


@pytest.mark.parametrize(
    "text",
    [
        "rgb(from rgb(255, 0, 0) calc(2 * r) g b / 0.5)",
        "hsl(from currentcolor calc(180 + h) s 50% / alpha)",
        "hwb(from rgb(1, 2, 3) 90deg w b)",
        "color(from rgb(255, 0, 0) display-p3 r g b)",
        "lch(from lab(1 2 3) l c calc(-400 + h) / none)",
        "contrast-color(rgb(from currentcolor r g b))",
    ],
)
def test_relative_colors_serialize_and_parse_back(text):
    value = values.parse_color(parse(text))
    assert values.serialize_color(value) == text
    assert values.parse_color(parse(values.serialize_color(value))) == value


def test_relative_colors_nest_up_to_the_color_depth_limit():
    def nested(depth):
        return "rgb(from " * depth + "red" + " r g b)" * depth

    assert (
        values.parse_color(parse(nested(values.MAX_COLOR_FUNCTION_DEPTH))) is not None
    )
    assert (
        values.parse_color(parse(nested(values.MAX_COLOR_FUNCTION_DEPTH + 1))) is None
    )


def test_prophoto_gray_is_neutral():
    # ProPhoto is a D50 space, so converting needs a chromatic adaptation.
    white = values.convert_color(values.Color(255, 255, 255), "prophoto-rgb")
    assert all(abs(channel - 1.0) < 1e-3 for channel in white.channels)


# -- Step 11a: image-set() ----------------------------------------------------


@pytest.mark.parametrize(
    ("value", "specified", "computed"),
    [
        ('image-set("a.png" 1x, "b.png" 2x)',
         'image-set(url("a.png") 1x, url("b.png") 2x)',
         'image-set(url("a.png") 1dppx, url("b.png") 2dppx)'),
        ("image-set(url(a))", 'image-set(url("a") 1x)', 'image-set(url("a") 1dppx)'),
        ('-webkit-image-set(url("a") 1X)', 'image-set(url("a") 1x)',
         'image-set(url("a") 1dppx)'),
        ('image-set("a" type("image/webp") 192dpi)',
         'image-set(url("a") 192dpi type("image/webp"))',
         'image-set(url("a") 2dppx type("image/webp"))'),
        # A math function is evaluated at once, and clamped when computed.
        ('image-set("a" calc((1 + 1) * 1x))', 'image-set(url("a") calc(2dppx))',
         'image-set(url("a") 2dppx)'),
        ('image-set("a" calc(1x * 2))', 'image-set(url("a") calc(2dppx))',
         'image-set(url("a") 2dppx)'),
        ('image-set("a" calc(-1x))', 'image-set(url("a") calc(-1dppx))',
         'image-set(url("a") 0dppx)'),
        ('image-set("a" 0x)', 'image-set(url("a") 0x)', 'image-set(url("a") 0dppx)'),
        ("image-set(linear-gradient(red, blue) 2x)",
         "image-set(linear-gradient(rgb(255, 0, 0), rgb(0, 0, 255)) 2x)",
         "image-set(linear-gradient(rgb(255, 0, 0), rgb(0, 0, 255)) 2dppx)"),
    ],
)  # fmt: skip
def test_image_set(value, specified, computed):
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(f"p {{ --v: {value}; background-image: var(--v) }}")
    )
    style = resolver.computed_style(dom.parse("<p>x</p>").query_selector("p"))
    parsed = properties.parse_declaration("background-image", value)
    text = serialize.serialize_specified("background-image", parsed["background-image"])
    assert text == specified
    assert properties.parse_declaration("background-image", text) == parsed
    assert (
        serialize.serialize_computed("background-image", style["background-image"])
        == computed
    )
    assert css.supports.supports("background-image", value)


@pytest.mark.parametrize(
    "value",
    [
        "image-set()",
        'image-set("a",)',
        'image-set("a" -1x)',
        'image-set("a" 1x 2x)',
        'image-set("a" type(image/png))',
        'image-set("a" type("a") type("b"))',
        'image-set("a" 100%)',
        'image-set("a" calc(1x + 1))',
        'image-set("a" calc(1deg))',
        'image-set("a" calc([1] * 1x))',
        "image-set(none)",
        'image-set(image-set("a" 1x) 1x)',
        "cross-fade(url(a), url(b))",
    ],
)
def test_image_set_invalid(value):
    assert values.parse_image(parser.parse_component_value_list(value)) is None
    assert not css.supports.supports("background-image", value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("mask-image", 'image-set("a" 2x)'),
        ("list-style-image", 'image-set("a" 2x)'),
        ("shape-outside", 'image-set("a" 2x)'),
        ("content", 'image-set("a" 2x) "t"'),
        ("background", 'image-set("a" 2x) no-repeat'),
        ("list-style", 'image-set("a" 2x) inside'),
    ],
)
def test_image_set_wherever_an_image_is_allowed(name, value):
    assert properties.parse_declaration(name, value) is not None


@pytest.mark.parametrize(
    ("options", "resolution", "types", "chosen"),
    [
        ('"a" 1x, "b" 2x, "c" 3x', 1.0, (), "a"),
        ('"a" 1x, "b" 2x, "c" 3x', 1.5, (), "b"),
        ('"a" 3x, "b" 2x', 1.0, (), "b"),
        ('"a" 1x, "b" 2x', 4.0, (), "b"),
        ('"a" 1x, "b" 1x', 1.0, (), "a"),
        ('"a" 0x, "b" 2x', 1.0, (), "b"),
        ('"a" type("image/webp"), "b" 2x', 1.0, ("image/png",), "b"),
        ('"a" type("IMAGE/PNG; q=1"), "b" 2x', 1.0, ("image/png",), "a"),
        ('"a" type("image/webp")', 1.0, (), None),
    ],
)
def test_select_image_option(options, resolution, types, chosen):
    image = values.parse_image(
        parser.parse_component_value_list(f"image-set({options})")
    )
    option = css.select_image_option(image, resolution, types)
    assert (None if option is None else option.image.value) == chosen


def test_image_set_urls_resolve_against_their_sheet():
    sheet = css.parse_stylesheet(
        'p { background-image: image-set("a.png" 2x) }',
        base_url="https://example.com/css/s.css",
    )
    resolver = css.StyleResolver(author=sheet)
    style = resolver.computed_style(dom.parse("<p>x</p>").query_selector("p"))
    (image,) = style["background-image"]
    assert image.options[0].image.base == "https://example.com/css/s.css"


@pytest.mark.parametrize(
    ("value", "computed"),
    [
        # Out of gamut, with the lightness of white but not gray.
        ("hsl(from color(srgb 1.5 0.5 0.5) h s l)", "hsl(none 0% 100%)"),
        ("color(srgb 1e308 0 0)", None),
        ("lab(50% 1e308 0)", None),
        ("hwb(from hsl(from red h 1e200 1e300) h w b)", None),
        ("hsl(from red h calc(s * 1e300) calc(l * 1e300))", None),
    ],
)
def test_extreme_colors_compute_and_serialize(value, computed):
    style = css.StyleResolver(
        author=css.parse_stylesheet(f"p {{ color: {value} }}")
    ).computed_style(dom.parse("<p>x</p>").query_selector("p"))
    text = serialize.serialize_computed("color", style["color"])
    assert "inf" not in text
    assert "nan" not in text
    assert properties.parse_declaration("color", text) is not None
    assert computed is None or text == computed


def test_an_overflowing_angle_is_clamped():
    assert math.isfinite(values.angle_to_degrees(values.Angle(1e308, "turn")))


@pytest.mark.parametrize("name", ["text-overflow", "shape-image-threshold"])
def test_initial_value_round_trips(name):
    initial = properties.LONGHANDS[name].initial
    text = serialize.serialize_computed(name, initial)
    assert properties.parse_declaration(name, text) == {name: initial}
