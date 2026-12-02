"""Tests for the stylesheet object: compilation, dropping and normalization."""

from fastenough import css
from fastenough.css import parser
from fastenough.css.stylesheet import Origin, StyleRule, StyleSheet


def test_parse_stylesheet_compiles_selectors_and_keeps_order():
    sheet = css.parse_stylesheet(
        "p { color: red } @media screen { p { color: blue } } #x { color: green }"
    )

    assert isinstance(sheet, StyleSheet)
    assert sheet.origin is Origin.AUTHOR
    assert sheet.dropped_rules == 0
    assert [type(rule).__name__ for rule in sheet.rules] == [
        "StyleRule",
        "AtRule",
        "StyleRule",
    ]
    assert [rule.index for rule in sheet.rules if isinstance(rule, StyleRule)] == [
        0,
        2,
    ]
    assert [
        rule.selector_text for rule in sheet.rules if isinstance(rule, StyleRule)
    ] == [
        "p",
        "#x",
    ]


def test_origin_argument_is_stored():
    sheet = css.parse_stylesheet("p { color: red }", origin=Origin.USER)

    assert sheet.origin is Origin.USER


def test_dropped_invalid_selectors_are_counted():
    sheet = css.parse_stylesheet(
        "p::before { color: red } p { color: blue } p:hover { color: green }"
    )

    assert sheet.dropped_rules == 2
    assert [
        rule.selector_text for rule in sheet.rules if isinstance(rule, StyleRule)
    ] == ["p"]


def test_declarations_keep_duplicates_and_order():
    (rule,) = [
        rule for rule in css.parse_stylesheet("p { color: red; color: blue }").rules
    ]

    assert [declaration.name for declaration in rule.declarations] == [
        "color",
        "color",
    ]
    assert [
        parser.source_text(declaration.value) for declaration in rule.declarations
    ] == [
        "red",
        "blue",
    ]


def test_property_names_are_lowercased_except_custom_properties():
    (rule,) = [
        rule
        for rule in css.parse_stylesheet(
            "p { COLOR: red; --Foo: Bar; --bar: baz }"
        ).rules
    ]

    assert [declaration.name for declaration in rule.declarations] == [
        "color",
        "--Foo",
        "--bar",
    ]


def test_nested_rules_are_ignored():
    (rule,) = [
        rule
        for rule in css.parse_stylesheet(
            "p { color: red; & span { color: blue } margin: 0 }"
        ).rules
    ]

    assert [declaration.name for declaration in rule.declarations] == [
        "color",
        "margin",
    ]


def test_style_rule_keeps_the_raw_rule_and_selector():
    sheet = css.parse_stylesheet("ul > li.done { color: red }")
    (rule,) = sheet.rules

    assert isinstance(rule, StyleRule)
    assert isinstance(rule.raw, parser.QualifiedRule)
    assert rule.selector.matches  # compiled selector list
    assert parser.source_text(rule.raw.prelude).strip() == "ul > li.done"


def test_default_stylesheet_is_cached_and_user_agent():
    first = css.default_stylesheet()
    second = css.default_stylesheet()

    assert first is second
    assert first.origin is Origin.USER_AGENT
