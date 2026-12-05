"""Regression tests: numeric values never become ``inf`` or ``nan``.

``float("1e400")`` is ``inf`` in Python, so a huge literal used to leak into
computed styles, overflow later multiplications, and make ``hsl()`` produce
``nan`` through ``inf % 360``. Both the tokenizer and the computed-value
arithmetic now clamp to the finite float range.
"""

import math

from fastenough import css
from fastenough.css import parser, values
from fastenough.dom import parse


def parse_values(text):
    return parser.parse_component_value_list(text)


def walk_numbers(value):
    """Yield every number inside a computed value."""
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        yield value
    elif isinstance(value, values.Length | values.Percentage):
        yield value.value
    elif isinstance(value, values.Color):
        yield from (value.r, value.g, value.b, value.alpha)
    elif isinstance(value, values.Calc):
        # A computed Calc's leaves are floats and percentages only, and a
        # specified one holds lengths; both must stay finite too.
        yield from (
            bound for bound in (value.minimum, value.maximum) if bound is not None
        )
        yield from _walk_calc(value.expression)
    elif isinstance(value, tuple):
        for item in value:
            yield from walk_numbers(item)


def _walk_calc(node):
    if isinstance(node, float):
        yield node
    elif isinstance(node, values.Length | values.Percentage):
        yield node.value
    elif isinstance(node, tuple):
        for item in node:
            yield from _walk_calc(item)


def resolve(html, style):
    document = parse(f"<!DOCTYPE html><html><body>{html}</body></html>")
    resolver = css.StyleResolver(author=css.parse_stylesheet(style))
    return document, resolver


def test_huge_numbers_are_clamped_at_the_tokenizer():
    for text in ("1e400", "-1e400", "1e999999", "-1e999999"):
        number = values.parse_number(parse_values(text))
        assert number is not None
        assert math.isfinite(number)


def test_huge_lengths_are_clamped_at_the_tokenizer():
    for text in ("1e400px", "-1e400px", "1e999999em"):
        length = values.parse_length(parse_values(text))
        assert length is not None
        assert math.isfinite(length.value)


def test_long_integer_literal_is_clamped():
    text = "9" * 400
    number = values.parse_number(parse_values(text))

    assert isinstance(number, int)
    assert math.isfinite(float(number))


def test_a_400_digit_font_size_does_not_overflow():
    text = "p { font-size: " + "9" * 400 + "px }"
    document, resolver = resolve("<p>x</p>", text)
    style = resolver.computed_style(document.query_selector("p"))

    assert all(math.isfinite(number) for number in walk_numbers(style["font-size"]))


def test_hsl_with_a_huge_hue_is_finite():
    for text in ("hsl(1e400 50% 50%)", "hsl(1e400deg 50% 50%)"):
        color = values.parse_color(parse_values(text))
        assert isinstance(color, values.Color)
        for channel in (color.r, color.g, color.b, color.alpha):
            assert math.isfinite(channel)


def test_computed_style_values_stay_finite_through_em_chains():
    document, resolver = resolve(
        '<p style="font-size: 1e400px"><span>x</span></p>',
        "p span { margin: 1e300em; line-height: 200% }",
    )
    parent = document.query_selector("p")
    child = document.query_selector("span")

    for element in (parent, child):
        style = resolver.computed_style(element)
        for value in style.values():
            for number in walk_numbers(value):
                assert math.isfinite(number)


def test_color_channels_are_always_floats():
    colors = (
        values.parse_color(parse_values("#abc")),
        values.parse_color(parse_values("red")),
        values.parse_color(parse_values("Canvas")),
        values.parse_color(parse_values("rgb(1, 2, 3)")),
        values.SYSTEM_COLORS["canvastext"],
    )

    for color in colors:
        assert isinstance(color, values.Color)
        assert all(
            isinstance(channel, float)
            for channel in (color.r, color.g, color.b, color.alpha)
        )


def test_float_and_int_colors_compare_equal():
    assert values.Color(0, 0, 0) == values.Color(0.0, 0.0, 0.0)


# Math functions (roadmap step 6a): a ComputedStyle never holds inf or nan,
# nested inside a Calc or not.


def test_computed_style_values_stay_finite_through_calc():
    document, resolver = resolve(
        '<p style="font-size: calc(1e400px)"><span>x</span></p>',
        "p span {"
        " width: calc(1e300em * 1e300 + 1%);"
        " line-height: calc(200% + 1e300em);"
        " margin-top: calc(1px / 0);"
        " font-weight: calc(infinity);"
        "}",
    )
    parent = document.query_selector("p")
    child = document.query_selector("span")

    for element in (parent, child):
        style = resolver.computed_style(element)
        for value in style.values():
            for number in walk_numbers(value):
                assert math.isfinite(number)


def test_computed_calcs_with_infinity_and_nan_leaves_stay_finite():
    for sheet in (
        "p { width: calc(infinity * 1% - 10px) }",
        "p { width: calc(NaN * 1% + 10px) }",
        "p { width: calc(infinity * 1px - 100%) }",
        "p { padding-left: calc(-infinity * 1% + 10px) }",
    ):
        document, resolver = resolve("<p>x</p>", sheet)
        style = resolver.computed_style(document.query_selector("p"))
        for value in style.values():
            for number in walk_numbers(value):
                assert math.isfinite(number)
        if isinstance(style["width"], values.Calc):
            assert math.isfinite(style["width"].resolve(200))


def test_calc_results_are_finite_after_every_resolve():
    document, resolver = resolve(
        "<p>x</p>",
        "p { width: calc(infinity * 1% - 10px); padding-left: calc(10% - infinity * 1px) }",
    )
    style = resolver.computed_style(document.query_selector("p"))
    for basis in (0.0, 200.0, -200.0, 1e300):
        for name in ("width", "padding-left"):
            value = style[name]
            assert isinstance(value, values.Calc)
            assert math.isfinite(value.resolve(basis))
