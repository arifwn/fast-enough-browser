"""Tests for the math functions: ``calc()``, ``min()``, ``max()``, ``clamp()``.

Phase A covers parsing and type checking through ``properties.parse_declaration``
and the public value parsers; the compute tests below cover computed values,
range clamping, infinity/NaN, ``var()`` inside a math function and
``Calc.resolve``.
"""

import math
import random
import sys

import pytest

from fastenough import css
from fastenough.css import _calc, parser, properties, serialize, values
from fastenough.dom import parse

L = values.Length
P = values.Percentage


def declared(name, text):
    return properties.parse_declaration(name, parser.parse_component_value_list(text))


# -- Syntax ------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "calc(1px + 2px)",
        "calc(1px - 2px)",
        "calc( 1px  +  2px )",
        "calc(1px*2)",
        "calc(1px/2)",
        "calc(1px * 2)",
        "calc((1px + 2px) * 3)",
        "calc(calc(1px + 2px) * 3)",
        "calc(min(1px, 2px) + 3px)",
        "CALC(1px + 2px)",
        "Calc(1px + 2px)",
        "Min(1px, 2px)",
        "MAX(1px, 2px)",
        "Clamp(1px, 2px, 3px)",
        "calc(e * 1px)",
        "calc(pi * 1px)",
        "calc(E * 1px)",
        "calc(InFiNiTy * 1px)",
        "calc(-infinity * 1px)",
        "calc(NaN * 1px)",
        "calc(-5 * 1px)",
        "calc(1px - -2px)",
        "calc(-2px)",
        "calc(2 * 3 * 1px)",
        "calc(1px / 2 / 2)",
        "min(1px)",
        "min(1px, 2px)",
        "min(1px, 2px, 3px, 4px)",
        "max(1px, 2px)",
        "clamp(1px, 2px, 3px)",
        # A `none` bound is open (CSS Values 4).
        "clamp(none, 1px, 2px)",
        "clamp(1px, 2px, none)",
        "clamp(none, 1px, none)",
        "clamp(calc(1px + 1px), 2px, calc(3px))",
        "calc(1px + 2px + 3px + 4px)",
        "calc(100% - 38px)",
        "calc(1px * 1px / 1px)",
        "calc(100% / 1px * 1em)",
        "calc(50% * 2)",
    ],
)
def test_valid_math_function_syntax(text):
    assert isinstance(declared("width", text)["width"], values.Calc)


@pytest.mark.parametrize(
    "text",
    [
        # + and - need whitespace on both sides.
        "calc(1px+2px)",
        "calc(1px -2px)",
        "calc(1px- 2px)",
        "calc(1px+ 2px)",
        "calc(- 1px)",
        # Structural errors.
        "calc()",
        "calc(1px,)",
        "calc(1px, 2px)",
        "min()",
        "min(,)",
        "min(1px,)",
        "min(,1px)",
        "clamp(1px, 2px)",
        "clamp(1px, 2px, 3px, 4px)",
        "clamp(1px,,3px)",
        "clamp(1px, none, 2px)",
        "clamp(1px, 2px, auto)",
        "calc(1px +)",
        "calc(+ 1px)",
        "calc(* 1px)",
        "calc(1px *)",
        "calc(1px * * 2px)",
        "calc(1px 2px)",
        "calc(foo(1px))",
        "calc(1px + foo)",
        # A bare - before a paren or a function is not a <calc-value>.
        "calc(-(1px))",
        "calc(1px * -(2px))",
        "calc(1px + min(2px)) )",
    ],
)
def test_invalid_math_function_syntax(text):
    assert declared("width", text) is None


@pytest.mark.parametrize(
    "text", ["calc((1px", "calc(1px", "min(1px, 2px", "clamp((1px), (2px), (3px)"]
)
def test_math_functions_cut_off_at_the_end_of_input_are_closed(text):
    # CSS Syntax closes a function or block the input ends inside, as
    # browsers do, and the serializer writes it closed, so rejecting it
    # broke the serializer's one-pass fixed point (9b review).
    assert declared("width", text) is not None


@pytest.mark.parametrize("text", ["min(1px)", "min(1px, 2px)", "min(1px, 2px, 3px)"])
def test_min_takes_one_or_more_arguments(text):
    assert isinstance(declared("width", text)["width"], values.Calc)


def test_nested_parentheses_and_functions_are_equivalent():
    flat = declared("width", "calc((1px + 2px) * 3)")
    nested = declared("width", "calc(calc(1px + 2px) * 3)")
    assert flat == nested


def test_max_calc_depth_is_allowed_and_one_more_is_not():
    def nest(depth):
        return "calc(" * depth + "1px" + ")" * depth

    assert declared("width", nest(_calc.MAX_CALC_DEPTH)) is not None
    assert declared("width", nest(_calc.MAX_CALC_DEPTH + 1)) is None

    # Each parenthesized block level counts too.
    def parens(depth):
        return "calc(" + "(" * depth + "1px" + ")" * depth + ")"

    assert declared("width", parens(_calc.MAX_CALC_DEPTH - 1)) is not None
    assert declared("width", parens(_calc.MAX_CALC_DEPTH)) is None


# -- Type checking ------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "calc(1px + 1)",
        "calc(1 + 1px)",
        "calc(0 + 1px)",
        "calc(1px * 2px)",
        "calc(2px / 1em)",
        "calc(10deg)",
        "calc(10deg / 10deg)",
        "calc(10s + 1s)",
        "calc(1% * 1%)",
    ],
)
def test_width_rejects_mistyped_math_functions(text):
    assert declared("width", text) is None


@pytest.mark.parametrize(
    "text", ["calc(2 * 1px)", "calc(1px / 2)", "calc(1px * 1px / 1px)"]
)
def test_relaxed_product_rules_accept_unit_cancellation(text):
    assert declared("width", text) is not None


@pytest.mark.parametrize(
    ("name", "text"),
    [
        # Percentages are allowed.
        ("width", "calc(1% + 1px)"),
        ("margin-top", "calc(50% - 1px)"),
        ("font-size", "calc(50% + 1px)"),
        ("line-height", "calc(150% + 1px)"),
        ("text-indent", "calc(10% + 1px)"),
        ("vertical-align", "calc(10% + 1px)"),
        ("word-spacing", "calc(10% + 1px)"),
        ("letter-spacing", "calc(1% + 1px)"),
        # ... and not where the property takes no <length-percentage>.
        ("border-top-width", "calc(1% + 1px)"),
        ("border-spacing", "calc(1% + 1px)"),
        ("font-weight", "calc(1% + 1)"),
    ],
)
def test_percentages_follow_the_property_context(name, text):
    result = declared(name, text)
    if name in (
        "width",
        "margin-top",
        "font-size",
        "line-height",
        "text-indent",
        "vertical-align",
        "word-spacing",
        "letter-spacing",
    ):
        assert isinstance(result[name], values.Calc)
    else:
        assert result is None


def test_a_number_is_not_a_length_and_the_other_way_round():
    assert declared("width", "calc(1 + 1)") is None
    assert declared("font-weight", "calc(1px)") is None
    assert declared("width", "calc(50% / 1px)") is None  # a number, not a width
    assert declared("line-height", "calc(1 + 0.5)") is not None
    assert declared("line-height", "calc(1px + 1%)") is not None
    assert declared("line-height", "calc(1 + 1px)") is None


def test_min_max_clamp_arguments_need_one_consistent_type():
    assert declared("width", "min(1px, 2%)") is not None
    assert declared("width", "min(1px, 2)") is None
    assert declared("width", "max(1%, 2px, 3px)") is not None
    assert declared("width", "clamp(1, 2px, 3px)") is None
    assert declared("font-weight", "clamp(1, 2, 3)") is not None


# -- Every property in scope --------------------------------------------------

# (property, valid math function, mistyped math function)
_LENGTH_PERCENTAGE_PROPERTIES = [
    "width",
    "height",
    "min-width",
    "min-height",
    "max-width",
    "max-height",
    "top",
    "right",
    "bottom",
    "left",
    "margin-top",
    "margin-right",
    "margin-bottom",
    "margin-left",
    "padding-top",
    "padding-right",
    "padding-bottom",
    "padding-left",
    "font-size",
    "text-indent",
    "vertical-align",
    "word-spacing",
    "letter-spacing",
]
_LENGTH_PROPERTIES = [
    "border-top-width",
    "border-right-width",
    "border-bottom-width",
    "border-left-width",
]


@pytest.mark.parametrize("name", _LENGTH_PERCENTAGE_PROPERTIES)
def test_length_percentage_properties_accept_a_math_function(name):
    result = declared(name, "calc(1px + 1%)")
    assert isinstance(result[name], values.Calc)
    assert declared(name, "calc(1 + 1)") is None
    assert declared(name, "calc(1px * 1px)") is None


@pytest.mark.parametrize("name", _LENGTH_PROPERTIES)
def test_length_properties_accept_a_math_function(name):
    result = declared(name, "calc(1px + 2px)")
    assert isinstance(result[name], values.Calc)
    assert declared(name, "calc(1% + 1px)") is None
    assert declared(name, "calc(1 + 1)") is None


def test_border_spacing_accepts_a_math_function_per_component():
    result = declared("border-spacing", "calc(1px + 2px) calc(3px * 2)")
    assert isinstance(result["border-spacing"][0], values.Calc)
    assert isinstance(result["border-spacing"][1], values.Calc)
    assert declared("border-spacing", "calc(1%)") is None
    assert declared("border-spacing", "1px calc(1%)") is None


def test_font_weight_accepts_a_math_function():
    result = declared("font-weight", "calc(200 + 200)")
    assert isinstance(result["font-weight"], values.Calc)
    assert result["font-weight"].minimum == 1.0
    assert result["font-weight"].maximum == 1000.0
    assert declared("font-weight", "calc(1px)") is None
    assert declared("font-weight", "min(400, 700)") is not None
    assert declared("font-weight", "clamp(100, 400, 900)") is not None


def test_line_height_accepts_both_branches():
    assert isinstance(
        declared("line-height", "calc(1 + 0.5)")["line-height"], values.Calc
    )
    assert isinstance(
        declared("line-height", "calc(150% + 1px)")["line-height"], values.Calc
    )
    assert isinstance(
        declared("line-height", "min(1.5, 2)")["line-height"], values.Calc
    )


# -- Shorthands ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "text", "longhand"),
    [
        ("margin", "calc(1px + 1em) 0", "margin-top"),
        ("margin", "min(1px, 2%) max(3px, 4%)", "margin-right"),
        ("padding", "min(1px, 2%)", "padding-left"),
        ("padding", "calc(1px + 2px) calc(3% + 4px) 0 calc(5px / 5)", "padding-right"),
        ("inset", "clamp(1px, 2px, 3px) 0", "top"),
        ("border-width", "calc(1px + 1px) 2px", "border-top-width"),
        ("border", "calc(1px + 1px) solid red", "border-top-width"),
        ("border-top", "calc(2 * 1px) dotted", "border-top-width"),
    ],
)
def test_shorthands_accept_math_functions(name, text, longhand):
    result = declared(name, text)
    assert isinstance(result[longhand], values.Calc)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("margin", "calc(1px + 1) 0"),
        ("padding", "min(1%, 2px) calc(1 + 1)"),
        ("border", "calc(1% + 1px) solid red"),
        ("border", "calc(1 + 1) solid red"),
        ("border-width", "calc(1px + 1px) calc(1% + 1px)"),
    ],
)
def test_shorthands_reject_mistyped_math_functions(name, text):
    assert declared(name, text) is None


def test_a_mixed_shorthand_does_not_apply_its_plain_sign_check_to_a_calc():
    # A negative plain padding is rejected, a math function clamps instead.
    assert declared("padding", "-1px") is None
    result = declared("padding", "calc(-1px)")
    assert isinstance(result["padding-left"], values.Calc)
    assert result["padding-left"].minimum == 0.0


# -- The public value parsers --------------------------------------------------


def test_the_value_parsers_return_a_calc():
    def components(text):
        return parser.parse_component_value_list(text)

    assert isinstance(values.parse_length(components("min(1px, 2px)")), values.Calc)
    assert isinstance(
        values.parse_length_percentage(components("clamp(1%, 2%, 3%)")), values.Calc
    )
    assert isinstance(values.parse_number(components("calc(1 + 1)")), values.Calc)
    assert values.parse_number(components("calc(1px)")) is None
    assert values.parse_length(components("calc(1 + 1)")) is None
    assert values.parse_length(components("CALC(1px)")) is not None
    # Two math functions are not one value.
    assert values.parse_length(components("calc(1px) calc(2px)")) is None


def test_specified_calc_is_hashable_with_a_deterministic_repr():
    first = declared("width", "calc(1px + 2%)")["width"]
    second = declared("width", "calc(1px + 2%)")["width"]
    assert first == second
    assert hash(first) == hash(second)
    assert repr(first) == repr(second)
    assert "Calc(" in repr(first)


def test_a_specified_calc_resolve_raises_for_length_leaves():
    calc = declared("width", "calc(1px + 1%)")["width"]
    with pytest.raises(TypeError):
        calc.resolve(100)


# -- Computed values (Phase B) -------------------------------------------------


def computed(sheet, html="<p>x</p>", viewport=None):
    document = parse(f"<!DOCTYPE html><html><body>{html}</body></html>")
    resolver_args = {"author": css.parse_stylesheet(sheet)}
    if viewport is not None:
        resolver_args["viewport"] = viewport
    resolver = css.StyleResolver(**resolver_args)
    return document, resolver, resolver.computed_style(document.query_selector("p"))


@pytest.mark.parametrize(
    ("sheet", "prop", "expected"),
    [
        ("p { width: calc(10px + 2em); font-size: 20px }", "width", 50.0),
        ("p { font-size: calc(1em + 2px) }", "font-size", 18.0),
        ("p { font-size: calc(50% + 1rem) }", "font-size", 24.0),
        (
            "p { line-height: calc(150% + 1px); font-size: 20px }",
            "line-height",
            31.0,
        ),
        ("p { line-height: calc(1 + 0.5) }", "line-height", values.Number(1.5)),
        # A number-typed calculation is a multiplier, whatever its leaves.
        ("p { line-height: calc(1px / 1px) }", "line-height", values.Number(1.0)),
        (
            "p { line-height: calc(50% / 50%); font-size: 10px }",
            "line-height",
            values.Number(1.0),
        ),
        ("p { width: calc(50%) }", "width", P(50.0)),
        ("p { width: min(50%, 60%) }", "width", None),  # a Calc, see below
        ("p { margin-top: calc(1px + 2%) }", "margin-top", None),
        (
            "p { border-spacing: calc(2px + 3px) calc(1px) }",
            "border-spacing",
            (5.0, 1.0),
        ),
        ("p { font-weight: calc(200 + 200.5) }", "font-weight", 400.5),
        ("p { text-indent: calc(2 * 1em); font-size: 10px }", "text-indent", 20.0),
        ("p { vertical-align: calc(1px + 2%) }", "vertical-align", None),
    ],
)
def test_computed_values(sheet, prop, expected):
    _, _, style = computed(sheet)
    if expected is None:
        assert isinstance(style[prop], values.Calc)
    else:
        assert style[prop] == expected
        assert isinstance(style[prop], type(expected))


def test_em_in_font_size_uses_the_parents_size():
    document, resolver, _ = computed(
        "p { font-size: 10px } span { font-size: calc(2em + 5px) }",
        html="<p><span>x</span></p>",
    )
    span = document.query_selector("span")
    assert resolver.computed_style(span)["font-size"] == 25.0


def test_line_height_percentages_resolve_against_the_own_font_size():
    _, _, style = computed("p { line-height: calc(200% + 1px); font-size: 10px }")
    assert style["line-height"] == 21.0


def test_a_mixed_computed_calc_resolves_against_the_basis():
    _, _, style = computed("p { width: calc(100% - 38px) }")
    value = style["width"]
    assert isinstance(value, values.Calc)
    assert value == values.Calc(("sum", (P(100.0), -38.0)), minimum=0.0)
    assert value.resolve(200) == 162.0
    assert value.resolve(1000) == 962.0


def test_min_max_clamp_stay_computed_calcs_and_resolve():
    _, _, style = computed("p { max-width: min(50%, 200px) }")
    value = style["max-width"]
    assert isinstance(value, values.Calc)
    assert value.resolve(200) == 100.0
    assert value.resolve(1000) == 200.0

    _, _, style = computed("p { width: max(10%, 30px) }")
    assert style["width"].resolve(200) == 30.0
    assert style["width"].resolve(1000) == 100.0

    _, _, style = computed("p { width: clamp(20px, calc(10% + 5px), 200px) }")
    assert style["width"].resolve(200) == 25.0
    assert style["width"].resolve(1000) == 105.0
    # The minimum wins over a smaller maximum.
    _, _, style = computed("p { width: clamp(100px, 50%, 20px) }")
    assert style["width"].resolve(200) == 100.0


def test_viewport_units_resolve_against_the_resolver_viewport():
    _, _, style = computed("p { width: calc(5vw + 10px) }", viewport=(200, 100))
    assert style["width"] == 20.0
    _, _, style = computed("p { width: calc(2vh) }", viewport=(200, 100))
    assert style["width"] == 2.0


def test_computed_min_of_two_percentages_stays_a_calc():
    # A negative basis can flip the comparison, so percentages block min
    # simplification (the draft's simplification note).
    _, _, style = computed("p { margin-top: min(50%, 60%) }")
    assert isinstance(style["margin-top"], values.Calc)
    assert style["margin-top"].resolve(100) == 50.0
    assert style["margin-top"].resolve(-100) == -60.0


# -- Range clamping ------------------------------------------------------------


@pytest.mark.parametrize(
    ("sheet", "prop", "expected"),
    [
        ("p { padding-left: calc(-5px) }", "padding-left", 0.0),
        ("p { width: calc(-10px) }", "width", 0.0),
        ("p { font-size: calc(-5px) }", "font-size", 0.0),
        ("p { line-height: calc(-5) }", "line-height", values.Number(0.0)),
        (
            "p { border-top-width: calc(-5px); border-top-style: solid }",
            "border-top-width",
            0.0,
        ),
        ("p { border-spacing: calc(-5px) }", "border-spacing", (0.0, 0.0)),
        ("p { font-weight: calc(2000) }", "font-weight", 1000.0),
        ("p { font-weight: calc(0.5) }", "font-weight", 1.0),
        ("p { font-weight: calc(-100) }", "font-weight", 1.0),
    ],
)
def test_out_of_range_math_functions_clamp_when_they_resolve(sheet, prop, expected):
    _, _, style = computed(sheet)
    assert style[prop] == expected


def test_a_computed_calc_carries_the_range_into_resolve():
    _, _, style = computed("p { padding-left: calc(10% - 50px) }")
    value = style["padding-left"]
    assert isinstance(value, values.Calc)
    assert value.minimum == 0.0
    assert value.resolve(100) == 0.0
    assert value.resolve(1000) == 50.0


def test_unclamped_properties_keep_negative_calc_results():
    _, _, style = computed("p { margin-top: calc(-10px) }")
    assert style["margin-top"] == -10.0
    _, _, style = computed("p { text-indent: calc(-2%) }")
    assert style["text-indent"] == P(-2.0)


@pytest.mark.parametrize(
    "text", ["calc(-3%)", "calc(max(-3%))", "calc(-1% * 3)", "calc(5% - 8%)"]
)
def test_an_out_of_range_percentage_keeps_its_range(text):
    # A percentage-only result below the property's minimum stays a Calc, so
    # resolve() clamps it; a bare Percentage(-3.0) would lose width's range.
    _, _, style = computed(f"p {{ width: {text} }}")
    value = style["width"]
    assert isinstance(value, values.Calc)
    assert value.resolve(100) == 0.0
    assert value.resolve(0) == 0.0


def test_an_in_range_percentage_still_computes_to_a_percentage():
    _, _, style = computed("p { width: calc(10% - 4%) }")
    assert style["width"] == P(6.0)
    _, _, style = computed("p { margin-left: calc(-3%) }")
    assert style["margin-left"] == P(-3.0)


# -- Infinity and NaN ----------------------------------------------------------


def test_division_by_zero_is_infinity_then_clamped():
    _, _, style = computed("p { width: calc(1px / 0) }")
    assert style["width"] == sys.float_info.max
    _, _, style = computed("p { margin-top: calc(1px / 0) }")
    assert style["margin-top"] == sys.float_info.max
    _, _, style = computed("p { margin-top: calc(-1px / 0) }")
    assert style["margin-top"] == -sys.float_info.max


def test_a_top_level_nan_becomes_zero():
    _, _, style = computed("p { width: calc(NaN * 1px) }")
    assert style["width"] == 0.0
    _, _, style = computed("p { width: calc(0 / 0 * 1px) }")
    assert style["width"] == 0.0
    _, _, style = computed("p { width: calc(infinity * 1px - infinity * 1px) }")
    assert style["width"] == 0.0


def test_infinities_clamp_through_the_range():
    _, _, style = computed("p { padding-left: calc(infinity * 1px) }")
    assert style["padding-left"] == sys.float_info.max
    _, _, style = computed("p { padding-left: calc(-infinity * 1px) }")
    assert style["padding-left"] == 0.0
    _, _, style = computed("p { font-weight: calc(infinity) }")
    assert style["font-weight"] == 1000.0


def test_a_computed_calc_with_infinities_stays_finite_and_resolves_finite():
    _, _, style = computed("p { width: calc(infinity * 1px - 100%) }")
    value = style["width"]
    assert isinstance(value, values.Calc)
    assert value.resolve(200) == sys.float_info.max
    # NaN leaves are censored when the tree is stored.
    _, _, style = computed("p { width: calc(NaN * 1% + 10px) }")
    value = style["width"]
    assert isinstance(value, values.Calc)
    assert value.resolve(200) == 10.0


def test_nested_functions_keep_ieee_values_until_the_top_level():
    # A NaN inside a nested function propagates; only the top level censors.
    _, _, style = computed("p { width: calc(min(NaN * 1px, 5px) + 10px) }")
    assert style["width"] == 0.0
    # A nested min is not clamped to the property's range; only the result is.
    _, _, style = computed("p { width: calc(min(-10px, 5px) + 50px) }")
    assert style["width"] == 40.0
    # A nested clamp applies only its own bounds.
    _, _, style = computed("p { width: calc(clamp(0px, -10px, 100px) + 50px) }")
    assert style["width"] == 50.0


# -- var() inside a math function ----------------------------------------------


def test_var_inside_a_math_function():
    _, _, style = computed("p { --w: 10px; width: calc(var(--w) * 2) }")
    assert style["width"] == 20.0
    _, _, style = computed(
        "p { --w: 10px; --gap: 2px; padding-left: calc(var(--w) + var(--gap)) }"
    )
    assert style["padding-left"] == 12.0


def test_an_invalid_substitution_behaves_as_unset():
    _, _, style = computed("p { width: calc(var(--missing) + 1px) }")
    assert style["width"] == "auto"
    _, _, style = computed("p { width: 55px; width: calc(var(--missing) + 1px) }")
    assert style["width"] == "auto"


def test_a_fallback_inside_a_math_function():
    _, _, style = computed("p { width: calc(var(--missing, 10px) + 5px) }")
    assert style["width"] == 15.0


# -- Style sharing --------------------------------------------------------------


def test_two_elements_with_the_same_calc_share_one_computed_style():
    document, resolver, _ = computed(
        "p { width: calc(100% - 38px) }", html="<p>x</p><p>y</p>"
    )
    first, second = document.query_selector_all("p")
    assert resolver.computed_style(first) is resolver.computed_style(second)


def test_computed_calcs_with_equal_values_share_through_interning():
    document, resolver, _ = computed(
        "p { width: calc(100% - 38px) } p.y { width: calc(100% - 20px - 18px) }",
        html='<p>x</p><p class="y">y</p>',
    )
    first = resolver.computed_style(document.query_selector("p"))
    second = resolver.computed_style(document.query_selector("p.y"))
    assert first is second
    assert hash(first["width"]) == hash(second["width"])


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("name", "negative_zero", "zero", "expected"),
    [
        ("padding-left", "calc(0px * -1)", "0", "0.0"),
        ("margin-left", "calc(-1 * 0px)", "0px", "0.0"),
        ("width", "calc(0% * -1)", "0%", "Percentage(0.0)"),
    ],
)
def test_a_top_level_negative_zero_computes_to_zero_in_any_order(
    name, negative_zero, zero, expected, reverse
):
    # Style sharing treats equal values of one type as one value, so a kept
    # -0.0 would decide the result of a plain zero computed after it.
    order = [negative_zero, zero][:: -1 if reverse else 1]
    html = "".join(f'<p style="{name}: {value}"></p>' for value in order)
    document = parse(html)
    resolver = css.StyleResolver(user_agent=())
    for element in document.query_selector_all("p"):
        value = resolver.computed_style(element)[name]
        assert repr(value) == expected


@pytest.mark.parametrize("reverse", [False, True])
def test_style_sharing_keeps_the_sign_of_a_zero_inside_a_calc(reverse):
    negative = "calc(1px * 1px / min(0%, 0px * -1))"
    positive = "calc(1px * 1px / min(0%, 0px))"
    order = [negative, positive][:: -1 if reverse else 1]
    html = "".join(f'<p style="margin-left: {value}"></p>' for value in order)
    document = parse(html)
    resolver = css.StyleResolver(user_agent=())
    results = {}
    for element, text in zip(document.query_selector_all("p"), order, strict=True):
        value = resolver.computed_style(element)["margin-left"]
        assert isinstance(value, values.Calc)
        results[text] = value.resolve(0)
    assert results[negative] == -sys.float_info.max
    assert results[positive] == sys.float_info.max


def test_calc_equality_tells_the_zeros_apart():
    negative = values.Calc(("sum", (values.Percentage(10.0), -0.0)))
    positive = values.Calc(("sum", (values.Percentage(10.0), 0.0)))
    assert negative != positive
    assert negative == values.Calc(("sum", (values.Percentage(10.0), -0.0)))
    assert hash(negative) == hash(values.Calc(("sum", (values.Percentage(10.0), -0.0))))


# -- A randomized comparison against a reference evaluation --------------------


def _render(node):
    """Render a generated expression tree as one calc() text."""
    kind = node[0]
    if kind == "px":
        return f"{node[1]!r}px"
    if kind == "num":
        return repr(node[1])
    if kind in ("+", "-", "*", "/"):
        return f"({_render(node[1])} {kind} {_render(node[2])})"
    if kind in ("min", "max"):
        return f"{kind}({', '.join(_render(child) for child in node[1])})"
    if kind == "clamp":
        low, value, high = node[1]
        return f"clamp({_render(low)}, {_render(value)}, {_render(high)})"
    raise AssertionError(kind)


def _reference(node):
    kind = node[0]
    if kind == "px":
        return node[1]
    if kind == "num":
        return node[1]
    if kind == "+":
        return _reference(node[1]) + _reference(node[2])
    if kind == "-":
        return _reference(node[1]) - _reference(node[2])
    if kind == "*":
        return _reference(node[1]) * _reference(node[2])
    if kind == "/":
        return _reference(node[1]) / _reference(node[2])
    if kind == "min":
        return min(_reference(child) for child in node[1])
    if kind == "max":
        return max(_reference(child) for child in node[1])
    low, value, high = node[1]
    return max(_reference(low), min(_reference(value), _reference(high)))


_LEAVES = [1.0, 2.0, 3.5, 0.5, 10.0, 7.25]


def _gen_length(rng, depth):
    leaf = lambda: ("px", rng.choice(_LEAVES))
    number = lambda: ("num", rng.choice(_LEAVES))
    if not depth:
        return leaf()
    pick = rng.randrange(11)
    if pick == 0:
        return leaf()
    if pick == 1:
        return ("+", _gen_length(rng, depth - 1), _gen_length(rng, depth - 1))
    if pick == 2:
        return ("-", _gen_length(rng, depth - 1), _gen_length(rng, depth - 1))
    if pick == 3:
        return ("*", _gen_length(rng, depth - 1), number())
    if pick == 4:
        return ("/", _gen_length(rng, depth - 1), ("num", rng.choice([2.0, 4.0, 8.0])))
    if pick == 5:
        return ("*", number(), _gen_length(rng, depth - 1))
    if pick == 6:
        return (
            "min",
            tuple(_gen_length(rng, depth - 1) for _ in range(rng.randrange(1, 4))),
        )
    if pick == 7:
        return (
            "max",
            tuple(_gen_length(rng, depth - 1) for _ in range(rng.randrange(1, 4))),
        )
    if pick in (8, 9):
        return (
            "clamp",
            (
                _gen_length(rng, depth - 1),
                _gen_length(rng, depth - 1),
                _gen_length(rng, depth - 1),
            ),
        )
    return leaf()


def test_randomized_math_functions_match_a_reference_evaluation():
    rng = random.Random(20261205)
    # margin-top has no range, so the reference does not need to clamp.
    for _ in range(300):
        tree = _gen_length(rng, 4)
        text = f"calc({_render(tree)})"
        result = declared("margin-top", text)
        assert result is not None, text
        context = properties.ComputeContext(
            computed={},
            parent=None,
            root_font_size=16.0,
            viewport=(800, 600),
            is_root=False,
        )
        actual = properties.LONGHANDS["margin-top"].compute(
            result["margin-top"], context
        )
        expected = _reference(tree)
        assert isinstance(actual, float), (text, actual)
        assert math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-12), (
            text,
            actual,
            expected,
        )


# -- Step 11a: stepped, trigonometric and exponential functions ----------------


def _computed(name, text, **kwargs):
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(f"p {{ font-size: 10px; {name}: {text} }}"),
        viewport=(800, 600),
        **kwargs,
    )
    return resolver.computed_style(parse("<p>x</p>").query_selector("p"))[name]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("round(12px, 5px)", 10.0),
        ("round(13px, 5px)", 15.0),
        # A tie goes up.
        ("round(12.5px, 5px)", 15.0),
        ("round(nearest, 12px, 5px)", 10.0),
        ("round(up, 11px, 5px)", 15.0),
        ("round(down, 14px, 5px)", 10.0),
        ("round(to-zero, 14px, 5px)", 10.0),
        # A negative step has the same multiples as a positive one.
        ("round(up, 11px, -5px)", 15.0),
        ("round(2.6em, 1em)", 30.0),
        ("calc(1px * round(2.5))", 3.0),
        ("mod(18px, 5px)", 3.0),
        ("mod(-18px, 5px)", 2.0),
        ("mod(18px, -5px)", -2.0),
        ("rem(-18px, 5px)", -3.0),
        ("rem(18px, -5px)", 3.0),
        ("abs(-10px)", 10.0),
        ("abs(10px - 2em)", 10.0),
        ("calc(10px * sign(-3em))", -10.0),
        ("hypot(3px, 4px)", 5.0),
        ("hypot(3em, 4em)", 50.0),
        ("hypot(-2px)", 2.0),
        ("calc(10px * sin(30deg))", 5.0),
        ("calc(10px * cos(0))", 10.0),
        ("calc(10px * tan(45deg))", 10.0),
        ("calc(10px * sin(30deg + 60deg))", 10.0),
        ("calc(10px * asin(1) / 90deg)", 10.0),
        ("calc(10px * acos(1) / 1deg)", 0.0),
        ("calc(10px * atan(1) / 45deg)", 10.0),
        ("calc(10px * atan2(1em, 1em) / 45deg)", 10.0),
        ("calc(1px * pow(2, 3))", 8.0),
        ("calc(1px * sqrt(16))", 4.0),
        ("calc(1px * log(8, 2))", 3.0),
        ("calc(1px * log(e))", 1.0),
        ("calc(1px * exp(0))", 1.0),
        ("clamp(none, 3em, 20px)", 20.0),
        ("clamp(40px, 3em, none)", 40.0),
    ],
)
def test_math_functions_compute(text, expected):
    assert math.isclose(_computed("margin-left", text), expected, abs_tol=1e-9)


@pytest.mark.parametrize(
    "text",
    [
        "round(1px)",  # only a number may omit the step
        "round(1px, 2)",
        "round(sideways, 1px, 2px)",
        "round(up)",
        "round(1px, 2px, 3px)",
        "mod(1px)",
        "rem(1px, 2px, 3px)",
        "abs()",
        "abs(1px, 2px)",
        "sign(1px)",  # a number, not a length
        "calc(1px * sin(1px))",
        "calc(1px * asin(1deg))",
        "calc(1px * atan2(1px, 1deg))",
        "calc(1px * pow(1px, 2))",
        "calc(1px * sqrt(1px))",
        "calc(1px * exp(1%))",
        "calc(1px * log(1, 2, 3))",
        "hypot()",
        "hypot(1px, 2)",
    ],
)
def test_mistyped_math_functions_are_invalid(text):
    assert declared("margin-left", text) is None
    assert not css.supports.supports("margin-left", text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The finite clamp and NaN-to-zero of a top-level result.
        ("round(10px, 0px)", 0.0),
        ("mod(10px, 0px)", 0.0),
        ("calc(1px * sqrt(-1))", 0.0),
        ("calc(1px * asin(2))", 0.0),
        ("calc(1px * log(-1))", 0.0),
        ("calc(1px * pow(1e300, 1e300))", sys.float_info.max),
        ("calc(1px * pow(-1e300, 1e301))", sys.float_info.max),
        ("calc(1px * pow(0, -1))", sys.float_info.max),
        ("calc(1px * pow(-8, 0.5))", 0.0),
        ("calc(1px * exp(1e300))", sys.float_info.max),
        ("calc(1px * log(0))", -sys.float_info.max),
        ("calc(1px * sin(infinity))", 0.0),
        # The tangent asymptotes are exact in degrees.
        ("calc(1px * tan(90deg))", sys.float_info.max),
        ("calc(1px * tan(-90deg))", -sys.float_info.max),
        # An infinite step rounds to a zero or an infinity.
        ("round(5px, infinity * 1px)", 0.0),
        ("round(up, 5px, infinity * 1px)", sys.float_info.max),
        ("round(down, -5px, infinity * 1px)", -sys.float_info.max),
        # A step far below the value's precision leaves the value.
        ("round(5px, 1px * 1e-300)", 5.0),
        ("round(1px * 1e300, 1px * 1e-300)", 1e300),
    ],
)
def test_math_function_edge_values(text, expected):
    assert _computed("margin-left", text) == expected


@pytest.mark.parametrize(
    ("text", "sign"),
    [
        ("mod(-10px, 5px)", 1.0),  # the divisor's sign
        ("rem(-10px, 5px)", -1.0),  # the dividend's sign
        ("round(up, -1px, 5px)", -1.0),
        ("round(down, 1px, 5px)", 1.0),
    ],
)
def test_math_functions_keep_the_sign_of_zero(text, sign):
    # A zero's sign shows as the sign of the infinity it divides into.
    result = _computed("margin-left", f"calc(1px / calc({text} / 1px))")
    assert result == sign * sys.float_info.max


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("opacity", "sin(30deg)", 0.5),
        ("font-weight", "round(449, 100)", 400.0),
        ("z-index", "pow(2, 5)", 32),
        ("flex-grow", "abs(-2)", 2.0),
        ("line-height", "round(2.4)", values.Number(2.0)),
        ("color", "rgb(calc(abs(-10)) 0 0)", values.Color(10, 0, 0)),
        ("color", "hsl(atan(1) 100% 50%)", values.Color(255, 191.25, 0)),
        ("rotate", "atan2(1px, 1px)", None),
    ],
)
def test_math_functions_work_where_calc_does(name, text, expected):
    result = _computed(name, text)
    if expected is None:
        assert result is not None
    else:
        assert result == expected or math.isclose(result, expected, abs_tol=1e-9)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("font-weight", "calc(400 * 1em / 1px)"),
        ("opacity", "calc(1em / 1px)"),
        ("z-index", "calc(1em / 1px)"),
        ("flex-grow", "sign(1em - 1px)"),
        ("filter", "brightness(calc(1em / 1px))"),
        ("rotate", "calc(1deg * 1em / 1px)"),
        ("transition-duration", "calc(1s * 1em / 1px)"),
    ],
)
def test_lengths_in_a_number_compute(name, text):
    # These used to raise: typed arithmetic lets a length into any number.
    assert _computed(name, text) is not None


@pytest.mark.parametrize("name", ["color", "background-color"])
def test_a_font_relative_length_in_a_color_channel_is_invalid(name):
    # Channels are evaluated at parse time, without an element.
    assert declared(name, "rgb(calc(1em / 1px) 0 0)") is None
    assert declared(name, "rgb(calc(1in / 1px) 0 0)") is not None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("round(50%, 10px)", 80.0),
        ("mod(50%, 10px)", 7.0),
        ("abs(-50%)", 77.0),
        ("calc(10px * sign(50% - 10px))", 10.0),
        ("hypot(50%, 10px)", math.hypot(77.0, 10.0)),
        ("calc(min(50%, 10px) * 2)", 20.0),
    ],
)
def test_percentages_stay_until_layout(text, expected):
    result = _computed("width", text)
    assert isinstance(result, values.Calc)
    assert math.isclose(result.resolve(154.0), expected)


@pytest.mark.parametrize(
    ("text", "specified", "computed"),
    [
        # Absolute arguments fold in the specified value (as in Chrome).
        ("round(12px, 5px)", "calc(10px)", "10px"),
        ("abs(-10px)", "calc(10px)", "10px"),
        ("hypot(3px, 4px)", "calc(5px)", "5px"),
        ("clamp(none, 10px, 20px)", "calc(10px)", "10px"),
        ("clamp(none, 1em, 20px)", "min(1em, 20px)", "10px"),
        # Font-relative arguments keep the function.
        ("abs(-2em)", "abs(-2em)", "20px"),
        ("round(nearest, 1em, 1px)", "round(1em, 1px)", "10px"),
        ("round(up, 1em, 3px)", "round(up, 1em, 3px)", "12px"),
        ("mod(7px, 3em)", "mod(7px, 3em)", "7px"),
        ("round(50%, 10px)", "round(50%, 10px)", "round(50%, 10px)"),
        (
            "calc(min(50%, 10px) * 2)",
            "calc(2 * min(50%, 10px))",
            "calc(2 * min(50%, 10px))",
        ),
        (
            "calc(10px * sign(50%))",
            "calc(10px * sign(50%))",
            "calc(10px * sign(50%))",
        ),
    ],
)
def test_math_functions_serialize_and_parse_back(text, specified, computed):
    value = declared("width", text)["width"]
    assert serialize.serialize_specified("width", value) == specified
    again = declared("width", specified)["width"]
    assert serialize.serialize_specified("width", again) == specified

    result = _computed("width", text)
    assert serialize.serialize_computed("width", result) == computed
    round_trip = _computed("width", computed)
    assert serialize.serialize_computed("width", round_trip) == computed


@pytest.mark.parametrize(
    "text",
    [
        "round(var(--a), 5px)",
        "var(--f)",
        "calc(abs(var(--a)) * -1 + 100px)",
    ],
)
def test_var_inside_math_functions(text):
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(
            f"p {{ --a: 12px; --f: hypot(30px, 40px); margin-left: {text} }}"
        )
    )
    style = resolver.computed_style(parse("<p>x</p>").query_selector("p"))
    assert style["margin-left"] in (10.0, 50.0, 88.0)


def test_math_functions_count_towards_the_depth_limit():
    deep = "abs(" * _calc.MAX_CALC_DEPTH + "1px" + ")" * _calc.MAX_CALC_DEPTH
    assert declared("width", deep) is not None
    assert declared("width", f"abs({deep})") is None
