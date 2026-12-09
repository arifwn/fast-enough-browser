"""Tests for the stylesheet object: compilation, dropping and normalization."""

from fastenough import css
from fastenough.css import parser
from fastenough.css.stylesheet import MediaRule, Origin, StyleRule, StyleSheet


def test_parse_stylesheet_compiles_selectors_and_keeps_order():
    sheet = css.parse_stylesheet(
        "p { color: red } @media screen { p { color: blue } } #x { color: green }"
    )

    assert isinstance(sheet, StyleSheet)
    assert sheet.origin is Origin.AUTHOR
    assert sheet.dropped_rules == 0
    assert [type(rule).__name__ for rule in sheet.rules] == [
        "StyleRule",
        "MediaRule",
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


def test_a_forgiving_is_selector_is_kept():
    """Style rules keep the normal list, but :is() items are forgiving."""
    sheet = css.parse_stylesheet(":is(p, :bogus) { color: red }")

    assert sheet.dropped_rules == 0
    (rule,) = sheet.style_rules()
    assert rule.selector_text == ":is(p, :bogus)"


def test_media_rule_holds_its_compiled_children():
    sheet = css.parse_stylesheet(
        "@MEDIA screen and (min-width: 600px) { p { color: red } }"
    )
    (media_rule,) = sheet.rules

    assert isinstance(media_rule, MediaRule)
    assert media_rule.media_text == "screen and (min-width: 600px)"
    assert str(media_rule.media) == "screen and (min-width: 600px)"
    assert media_rule.index == 0
    assert media_rule.source_order == 0
    assert media_rule.parent_rule is None
    (child,) = media_rule.rules
    assert isinstance(child, StyleRule)
    assert child.parent_rule is media_rule
    assert child.index == 0
    assert child.source_order == 1


def test_media_prelude_trailing_comma_and_space_gives_one_not_all():
    sheet = css.parse_stylesheet("@media screen, { p { color: red } }")
    (media_rule,) = sheet.rules

    assert isinstance(media_rule, MediaRule)
    assert str(media_rule.media) == "screen, not all"


def test_nested_media_rules_keep_pre_order_source_numbers():
    sheet = css.parse_stylesheet(
        "a { color: red }"
        "@media screen { b { color: blue } @media (min-width: 1px) { c { color: green } } }"
        "d { color: yellow }"
    )

    assert [rule.source_order for rule in sheet.style_rules()] == [0, 2, 4, 5]
    assert [rule.selector_text for rule in sheet.style_rules()] == [
        "a",
        "b",
        "c",
        "d",
    ]
    outer, inner = sheet.rules[1], sheet.rules[1].rules[1]
    assert isinstance(outer, MediaRule)
    assert isinstance(inner, MediaRule)
    assert inner.parent_rule is outer


def test_statement_media_is_dropped_and_other_at_rules_stay_raw():
    sheet = css.parse_stylesheet(
        "@media screen; @supports (display: grid) { p { color: red } }"
        " @font-face { font-family: x } p { color: blue }"
    )

    assert [type(rule).__name__ for rule in sheet.rules] == [
        "SupportsRule",
        "FontFaceRule",
        "StyleRule",
    ]
    assert [rule.selector_text for rule in sheet.style_rules()] == ["p", "p"]


def test_dropped_rules_inside_media_are_counted():
    sheet = css.parse_stylesheet(
        "@media screen { p::selection { color: red } p { color: blue } }"
    )

    assert sheet.dropped_rules == 1
    assert [rule.selector_text for rule in sheet.style_rules()] == ["p"]


def test_ten_thousand_nested_media_blocks_do_not_recurse():
    depth = 10_000
    sheet = css.parse_stylesheet(
        "@media all {" * depth + "p { color: red }" + "}" * depth
    )

    rules = list(sheet.style_rules())
    assert [rule.selector_text for rule in rules] == ["p"]
    rule = rules[0]
    depth_seen = 0
    while rule is not None:
        rule = rule.parent_rule
        depth_seen += 1
    assert depth_seen == depth + 1  # the style rule itself is the extra step


def test_origin_argument_is_stored():
    sheet = css.parse_stylesheet("p { color: red }", origin=Origin.USER)

    assert sheet.origin is Origin.USER


def test_dropped_invalid_selectors_are_counted():
    sheet = css.parse_stylesheet(
        "p::selection { color: red } p { color: blue } p:hover { color: green }"
        " p:valid { color: black }"
    )

    assert sheet.dropped_rules == 2
    assert [
        rule.selector_text for rule in sheet.rules if isinstance(rule, StyleRule)
    ] == ["p", "p:hover"]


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


def test_nested_rules_are_kept_and_split_declarations():
    (rule,) = css.parse_stylesheet(
        "p { color: red; & span { color: blue } margin: 0 }"
    ).rules

    assert [declaration.name for declaration in rule.declarations] == ["color"]
    assert [type(child).__name__ for child in rule.rules] == [
        "StyleRule",
        "NestedDeclarationsRule",
    ]
    assert [declaration.name for declaration in rule.rules[0].declarations] == ["color"]
    assert [declaration.name for declaration in rule.rules[1].declarations] == [
        "margin"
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


def test_a_rule_with_a_huge_nth_integer_parses_without_raising():
    """CPython refuses 4,300+ digit int() conversion; the selector clamps."""
    big = "9" * 5_000
    sheet = css.parse_stylesheet(f"li:nth-child({big}) {{ color: red }}")

    assert sheet.dropped_rules == 0
    (rule,) = sheet.rules
    assert rule.selector.matches
