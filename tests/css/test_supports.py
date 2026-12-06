"""Tests for ``@supports`` conditions and ``CSS.supports()``."""

import pytest

from fastenough import css
from fastenough.css import supports
from fastenough.css.stylesheet import MediaRule, SupportsRule
from fastenough.dom import parse

GREEN = css.properties.parse_declaration("color", "green")["color"]
RED = css.properties.parse_declaration("color", "red")["color"]
BLUE = css.properties.parse_declaration("color", "blue")["color"]


@pytest.mark.parametrize(
    "text",
    [
        "(color: green)",
        "(margin: 0 auto)",
        "(color: inherit)",
        "(--anything: x)",
        "(color: var(--x))",
        "selector(p > a)",
        "selector(&)",
        "selector(p:hover)",
        "selector(:has(a))",
        "selector(:has(> a, + b))",
        "selector(q::before)",
        "selector(input::file-selector-button:hover)",
        "selector(:before)",
        "SELECTOR(p)",
        "not (foo: bar)",
        "not (color)",
        "(color: green) and (margin: 0 auto)",
        "(color: green) or (foo: bar)",
        "((color: green))",
        "(color: green) AND (margin: 0)",
        "(color: green)and (margin: 0)",
        "(width: calc(1px + 1%))",
        "(margin: calc(1px + 1em) 0)",
        "(font-size: clamp(12px, 2vw, 100px))",
        "(font-weight: calc(1 + 1))",
    ],
)
def test_true_conditions(text):
    condition = supports.parse_supports_condition(text)

    assert condition is not None
    assert condition.matches is True


@pytest.mark.parametrize(
    "text",
    [
        "(foo: bar)",
        "(color: nonsense)",
        "(color: var(x))",
        "(color)",
        "(1px)",
        "selector(a, b)",
        "selector(p:unknown-thing)",
        "selector(p:valid)",
        "selector(::selection)",
        "selector(::part(x))",
        "selector(p::before span)",
        "selector(:is(p::before))",
        "selector(::before::marker)",
        "selector(:is(:unknown))",
        "selector(:has())",
        "selector(:has(:has(a)))",
        "selector(:has(::before))",
        "selector(:has(:is(:has(a))))",
        "font-tech(x)",
        "foo(x)",
        "and(a)",
        "not (color: green)",
        "(color: green) and (foo: bar)",
        "(foo: bar) or (color: nonsense)",
        "(width: calc(1px + 1))",
        "(width: calc(1px+2px))",
        "(border-top-width: calc(1% + 1px))",
    ],
)
def test_false_conditions(text):
    condition = supports.parse_supports_condition(text)

    assert condition is not None
    assert condition.matches is False


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "color: red",
        "(a: b) and (c: d) or (e: f)",
        "(a: b) and not (c: d)",
        "not",
        "(a: b) trailing",
        "(a: b) and",
        "(a: b) and(c: d)",
        "(a: b) oror (c: d)",
        "(a: b) (c: d)",
    ],
)
def test_invalid_conditions(text):
    assert supports.parse_supports_condition(text) is None


def test_the_nesting_limit():
    def nested(depth):
        return "(" * depth + "color: green" + ")" * depth

    assert supports.parse_supports_condition(
        nested(supports.MAX_CONDITION_DEPTH)
    ).matches
    assert (
        supports.parse_supports_condition(nested(supports.MAX_CONDITION_DEPTH + 1))
        is None
    )


@pytest.mark.parametrize(
    ("text", "normalized"),
    [
        ("(color: green)", "(color: green)"),
        ("NOT (color: green)", "not (color: green)"),
        (
            "(color: green) AND (margin: 0 auto)",
            "(color: green) and (margin: 0 auto)",
        ),
        (
            "((color: green) OR (foo: bar))",
            "((color: green) or (foo: bar))",
        ),
        ("SELECTOR(p > a)", "selector(p > a)"),
    ],
)
def test_condition_serialization(text, normalized):
    assert str(supports.parse_supports_condition(text)) == normalized


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("color: red",), True),
        (("(color: red)",), True),
        (("(color: red) and (margin: 0)",), True),
        (("color", "red"), True),
        (("COLOR", "red"), True),
        (("margin", "0 auto"), True),
        (("--x", "anything"), True),
        (("color", "var(--x)"), True),
        (("color", "var(x)"), False),
        (("foo", "red"), False),
        (("color", "nonsense"), False),
        (("--", "anything"), False),
        ((" width", "5px"), False),
        (("(",), False),
        (("",), False),
    ],
)
def test_css_supports(args, expected):
    assert supports.supports(*args) is expected


def test_only_the_true_block_applies():
    sheet = css.parse_stylesheet(
        "@supports (color: green) { p { color: green } }"
        "@supports (foo: bar) { p { color: red } }"
    )
    document = parse("<p>")
    resolver = css.StyleResolver(author=sheet, user_agent=())

    style = resolver.computed_style(document.query_selector("p"))

    assert [type(rule).__name__ for rule in sheet.rules] == [
        "SupportsRule",
        "SupportsRule",
    ]
    assert [rule.matches for rule in sheet.rules] == [True, False]
    assert style["color"] == GREEN


def test_an_invalid_condition_drops_the_rule_and_counts_it():
    sheet = css.parse_stylesheet(
        "@supports (a: b) and (c: d) or (e: f) { p { color: red } } p { color: blue }"
    )

    assert sheet.dropped_rules == 1
    assert [type(rule).__name__ for rule in sheet.rules] == ["StyleRule"]
    assert [rule.selector_text for rule in sheet.style_rules()] == ["p"]


def test_supports_inside_media_and_media_inside_supports():
    sheet = css.parse_stylesheet(
        "@media screen { @supports (color: green) { p { color: green } } }"
        "@media print { @supports (color: green) { p { color: red } } }"
        "@supports (color: green) { @media (min-width: 2000px)"
        " { p { margin-top: 5px } } }"
    )
    document = parse("<p>")
    paragraph = document.query_selector("p")

    matching = css.StyleResolver(
        author=sheet, user_agent=(), media=css.media.MediaContext(width=3000)
    )
    narrower = css.StyleResolver(
        author=sheet, user_agent=(), media=css.media.MediaContext(width=1000)
    )

    wide = matching.computed_style(paragraph)
    narrow = narrower.computed_style(paragraph)
    assert wide["color"] == GREEN
    assert wide["margin-top"] == 5.0
    assert narrow["color"] == GREEN
    assert narrow["margin-top"] == 0.0


def test_a_rule_inside_supports_keeps_its_document_order():
    sheet = css.parse_stylesheet(
        "@supports (color: green) { p { color: green } } p { color: red }"
    )
    document = parse("<p>")
    resolver = css.StyleResolver(author=sheet, user_agent=())
    supports_rule, later_rule = sheet.rules

    assert isinstance(supports_rule, SupportsRule)
    assert supports_rule.rules[0].source_order < later_rule.source_order
    assert resolver.computed_style(document.query_selector("p"))["color"] == RED


def test_parent_rule_and_style_rules_for_nested_blocks():
    sheet = css.parse_stylesheet(
        "@supports (color: green) { @media screen { p { color: green } } }"
    )
    supports_rule = sheet.rules[0]
    media_rule = supports_rule.rules[0]
    style_rule = media_rule.rules[0]

    assert isinstance(supports_rule, SupportsRule)
    assert isinstance(media_rule, MediaRule)
    assert supports_rule.parent_rule is None
    assert media_rule.parent_rule is supports_rule
    assert style_rule.parent_rule is media_rule
    assert [rule.selector_text for rule in sheet.style_rules()] == ["p"]
    assert [
        supports_rule.source_order,
        media_rule.source_order,
        style_rule.source_order,
    ] == [0, 1, 2]
    assert isinstance(supports_rule.raw, css.parser.AtRule)
