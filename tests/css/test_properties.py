"""Tests for the property table in ``fastenough.css.properties``."""

from collections import Counter

import pytest

from fastenough import css
from fastenough.css import properties, values
from fastenough.css.stylesheet import StyleRule

L = values.Length
P = values.Percentage
C = values.Color


VALID = [
    ("display", "block", "block"),
    ("display", "inline-block", "inline-block"),
    ("position", "absolute", "absolute"),
    ("float", "left", "left"),
    ("clear", "both", "both"),
    ("visibility", "collapse", "collapse"),
    ("box-sizing", "border-box", "border-box"),
    ("overflow-x", "auto", "auto"),
    ("overflow-y", "clip", "clip"),
    ("width", "auto", "auto"),
    ("width", "min-content", "min-content"),
    ("height", "50%", P(50)),
    ("min-width", "0", L(0, "px")),
    ("min-height", "12px", L(12, "px")),
    ("max-width", "none", "none"),
    ("max-height", "fit-content", "fit-content"),
    ("top", "auto", "auto"),
    ("right", "-2em", L(-2, "em")),
    ("bottom", "10%", P(10)),
    ("left", "0", L(0, "px")),
    ("margin-top", "auto", "auto"),
    ("margin-right", "-1px", L(-1, "px")),
    ("margin-bottom", "1em", L(1, "em")),
    ("margin-left", "5%", P(5)),
    ("padding-top", "0", L(0, "px")),
    ("padding-right", "1px", L(1, "px")),
    ("padding-bottom", "2em", L(2, "em")),
    ("padding-left", "3%", P(3)),
    ("border-top-width", "thin", "thin"),
    ("border-right-width", "3px", L(3, "px")),
    ("border-bottom-width", "medium", "medium"),
    ("border-left-width", "thick", "thick"),
    ("border-top-style", "dotted", "dotted"),
    ("border-right-style", "hidden", "hidden"),
    ("border-bottom-style", "double", "double"),
    ("border-left-style", "none", "none"),
    ("border-top-color", "red", C(255, 0, 0)),
    ("border-right-color", "currentcolor", "currentcolor"),
    ("border-bottom-color", "#abc", C(170, 187, 204)),
    ("border-left-color", "transparent", C(0, 0, 0, 0)),
    ("color", "CanvasText", C(0, 0, 0)),
    ("background-color", "yellow", C(255, 255, 0)),
    (
        "font-family",
        "'Times New Roman', serif",
        ("Times New Roman", values.GenericFamily("serif")),
    ),
    ("font-family", "Arial Black", ("Arial Black",)),
    # A generic keyword after the first word is an ordinary word.
    ("font-family", "Segoe UI Emoji", ("Segoe UI Emoji",)),
    ("font-family", "Noto Sans Math", ("Noto Sans Math",)),
    ("font-family", "foo serif", ("foo serif",)),
    ("font-family", "MONOSPACE", (values.GenericFamily("monospace"),)),
    ("font-family", '"inherit", "serif"', ("inherit", "serif")),
    (
        "font-family",
        "Helvetica, Verdana, sans-serif",
        ("Helvetica", "Verdana", values.GenericFamily("sans-serif")),
    ),
    ("font-size", "2em", L(2, "em")),
    ("font-size", "large", "large"),
    ("font-style", "italic", "italic"),
    ("font-weight", "bold", "bold"),
    ("font-weight", "350", 350),
    ("line-height", "normal", "normal"),
    ("line-height", "1.5", 1.5),
    ("line-height", "20px", L(20, "px")),
    ("text-align", "match-parent", "match-parent"),
    ("text-indent", "2em", L(2, "em")),
    ("text-transform", "uppercase", "uppercase"),
    ("text-decoration-line", "underline", frozenset({"underline"})),
    (
        "text-decoration-line",
        "underline overline",
        frozenset({"underline", "overline"}),
    ),
    ("text-decoration-line", "none", frozenset()),
    ("text-decoration-style", "wavy", "wavy"),
    ("text-decoration-color", "currentColor", "currentcolor"),
    ("white-space", "pre-wrap", "pre-wrap"),
    ("vertical-align", "super", "super"),
    ("vertical-align", "-2px", L(-2, "px")),
    ("letter-spacing", "normal", "normal"),
    ("letter-spacing", "1px", L(1, "px")),
    ("word-spacing", "20%", P(20)),
    ("list-style-type", "upper-roman", "upper-roman"),
    ("list-style-position", "inside", "inside"),
    ("border-collapse", "collapse", "collapse"),
    ("border-spacing", "2px", (L(2, "px"), L(2, "px"))),
    ("border-spacing", "1px 2em", (L(1, "px"), L(2, "em"))),
    ("caption-side", "bottom", "bottom"),
]


@pytest.mark.parametrize(("name", "text", "expected"), VALID)
def test_valid_longhand_values(name, text, expected):
    assert properties.parse_declaration(name, text) == {name: expected}


INVALID = [
    ("display", "block inline"),
    ("display", "blockify"),
    ("position", "center"),
    ("float", "both"),
    ("clear", "up"),
    ("visibility", "none"),
    ("box-sizing", "padding-box"),
    ("overflow-x", "scroll auto"),
    ("overflow-y", "none"),
    ("width", "-1px"),
    ("height", "none"),
    ("min-width", "-1%"),
    ("min-height", "contents"),
    ("max-width", "-1px"),
    ("max-height", "-1px"),
    ("top", "none"),
    ("right", "auto auto"),
    ("bottom", "1px 2px"),
    ("left", "inherit initial"),
    ("margin-top", "none"),
    ("margin-right", "1px 2px"),
    ("margin-bottom", "auto auto"),
    ("margin-left", "1deg"),
    ("padding-top", "auto"),
    ("padding-right", "-1px"),
    ("padding-bottom", "-1%"),
    ("padding-left", "none"),
    ("border-top-width", "-1px"),
    ("border-right-width", "1%"),
    ("border-bottom-width", "auto"),
    ("border-left-width", "solid"),
    ("border-top-style", "none solid"),
    ("border-right-style", "dotted dashed"),
    ("border-bottom-style", "width"),
    ("border-left-style", "1px"),
    ("border-top-color", "notacolor"),
    ("border-right-color", "1px"),
    ("border-bottom-color", "red blue"),
    ("border-left-color", "solid"),
    ("color", "currentcolor currentcolor"),
    ("background-color", "none"),
    ("font-family", "serif, 1px"),
    ("font-family", "a, , b"),
    # An unquoted name cannot start with a generic or system font keyword,
    # and cannot contain a CSS-wide keyword or `default` anywhere
    # (css-fonts-4 section 2.1.1, as browsers read it).
    ("font-family", "cursive serif"),
    ("font-family", "Emoji One"),
    ("font-family", "caption Pro"),
    ("font-family", "Foo inherit"),
    ("font-family", "Foo default Bar"),
    ("font-family", "FirstName, inherit, LastName"),
    ("font-family", "FirstName, initial, LastName"),
    ("font-family", "FirstName, unset, LastName"),
    ("font-family", "FirstName, revert, LastName"),
    ("font-family", "FirstName, revert-layer, LastName"),
    ("font-family", "default, FirstName, LastName"),
    ("font-family", "caption"),
    ("font-family", "status-bar, serif"),
    ("font-family", '"Lucida" Grande, sans-serif'),
    ("font-family", "Ahem!, sans-serif"),
    ("font-family", "Hawaii 5-0, sans-serif"),
    ("font-size", "-1px"),
    ("font-size", "huge"),
    ("font-style", "oblique 10deg"),
    ("font-weight", "0"),
    ("font-weight", "1001"),
    ("font-weight", "heavy"),
    ("line-height", "-1"),
    ("line-height", "-1px"),
    ("text-align", "middle"),
    ("text-indent", "auto"),
    ("text-transform", "small-caps"),
    ("text-decoration-line", "underline none"),
    ("text-decoration-line", "wavy"),
    ("text-decoration-style", "none"),
    ("text-decoration-color", "1px"),
    ("white-space", "normal nowrap"),
    ("vertical-align", "auto"),
    ("letter-spacing", "10%"),
    ("word-spacing", "1deg"),
    ("list-style-type", "1"),
    ("list-style-position", "middle"),
    ("border-collapse", "none"),
    ("border-spacing", "-1px"),
    ("border-spacing", "1px 2px 3px"),
    ("caption-side", "left"),
]


@pytest.mark.parametrize(("name", "text"), INVALID)
def test_invalid_longhand_values(name, text):
    assert properties.parse_declaration(name, text) is None


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        (
            "margin",
            "1px",
            {
                "margin-top": L(1, "px"),
                "margin-right": L(1, "px"),
                "margin-bottom": L(1, "px"),
                "margin-left": L(1, "px"),
            },
        ),
        (
            "margin",
            "1px 2px",
            {
                "margin-top": L(1, "px"),
                "margin-right": L(2, "px"),
                "margin-bottom": L(1, "px"),
                "margin-left": L(2, "px"),
            },
        ),
        (
            "margin",
            "1px 2px 3px",
            {
                "margin-top": L(1, "px"),
                "margin-right": L(2, "px"),
                "margin-bottom": L(3, "px"),
                "margin-left": L(2, "px"),
            },
        ),
        (
            "padding",
            "1px 2px 3px 4px",
            {
                "padding-top": L(1, "px"),
                "padding-right": L(2, "px"),
                "padding-bottom": L(3, "px"),
                "padding-left": L(4, "px"),
            },
        ),
        (
            "inset",
            "1px auto",
            {
                "top": L(1, "px"),
                "right": "auto",
                "bottom": L(1, "px"),
                "left": "auto",
            },
        ),
        (
            "border-width",
            "thin thick",
            {
                "border-top-width": "thin",
                "border-right-width": "thick",
                "border-bottom-width": "thin",
                "border-left-width": "thick",
            },
        ),
        (
            "overflow",
            "hidden",
            {"overflow-x": "hidden", "overflow-y": "hidden"},
        ),
        (
            "overflow",
            "hidden auto",
            {"overflow-x": "hidden", "overflow-y": "auto"},
        ),
        (
            "list-style",
            "square inside",
            {"list-style-type": "square", "list-style-position": "inside"},
        ),
        (
            "list-style",
            "none",
            {"list-style-type": "none", "list-style-position": "outside"},
        ),
        (
            "text-decoration",
            "underline wavy red",
            {
                "text-decoration-line": frozenset({"underline"}),
                "text-decoration-style": "wavy",
                "text-decoration-color": C(255, 0, 0),
            },
        ),
        (
            "text-decoration",
            "none",
            {
                "text-decoration-line": frozenset(),
                "text-decoration-style": "solid",
                "text-decoration-color": "currentcolor",
            },
        ),
        ("background", "red", {"background-color": C(255, 0, 0)}),
    ],
)
def test_shorthand_expansion(name, text, expected):
    assert properties.parse_declaration(name, text) == expected


BORDER_EXPECTED = {
    f"border-{side}-{part}": value
    for side in ("top", "right", "bottom", "left")
    for part, value in (
        ("width", L(1, "px")),
        ("style", "solid"),
        ("color", C(255, 0, 0)),
    )
}


def test_border_shorthand_expands_to_all_sides():
    assert properties.parse_declaration("border", "1px solid red") == BORDER_EXPECTED


def test_border_shorthand_fills_in_initial_components():
    parsed = properties.parse_declaration("border", "solid")

    assert parsed["border-top-width"] == "medium"
    assert parsed["border-top-style"] == "solid"
    assert parsed["border-top-color"] == "currentcolor"
    assert parsed["border-left-style"] == "solid"


def test_border_side_shorthand_expands_to_one_side():
    assert properties.parse_declaration("border-top", "2px dashed red") == {
        "border-top-width": L(2, "px"),
        "border-top-style": "dashed",
        "border-top-color": C(255, 0, 0),
    }


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("margin", "1px 2px 3px 4px 5px"),
        ("margin", "1px none"),
        ("padding", "-1px"),
        ("border", "1px 2px solid"),
        ("border", "solid dashed"),
        ("border", "notacolor"),
        ("list-style", "url(x.png)"),
        ("list-style", "disc square"),
        ("text-decoration", "none underline"),
        ("background", "red blue"),
        ("background", "url(x.png)"),
        ("overflow", "hidden auto scroll"),
    ],
)
def test_invalid_shorthands(name, text):
    assert properties.parse_declaration(name, text) is None


@pytest.mark.parametrize("keyword", ["initial", "inherit", "unset", "revert"])
def test_css_wide_keywords_on_a_longhand(keyword):
    assert properties.parse_declaration("color", keyword) == {"color": keyword}


@pytest.mark.parametrize("keyword", ["initial", "inherit", "unset", "revert"])
def test_css_wide_keywords_on_a_shorthand(keyword):
    assert properties.parse_declaration("margin", keyword) == {
        "margin-top": keyword,
        "margin-right": keyword,
        "margin-bottom": keyword,
        "margin-left": keyword,
    }


def test_css_wide_keywords_must_be_alone():
    assert properties.parse_declaration("margin", "1px inherit") is None


def test_var_gives_a_pending_substitution():
    from fastenough.css.properties import PendingSubstitution

    pending = properties.parse_declaration("color", "var(--x)")
    assert isinstance(pending["color"], PendingSubstitution)
    assert pending["color"].property == "color"

    margin = properties.parse_declaration("margin", "var(--m) 0")
    values = list(margin.values())
    assert len(values) == 4
    assert all(value is values[0] for value in values)

    assert properties.parse_declaration("margin", "calc(var(--x) + 1px)") is not None
    assert properties.parse_declaration("color", "var(--x, red)") is not None


@pytest.mark.parametrize("value", ["var(--a,)", "var(--a, red, blue)"])
def test_valid_var_fallbacks(value):
    assert properties.parse_declaration("color", value) is not None


@pytest.mark.parametrize(
    "value",
    ["var(foo)", "var()", "var(--a --b)", "var(1)", "var(--a, var(b))"],
)
def test_malformed_var_is_invalid(value):
    assert properties.parse_declaration("color", value) is None


def test_malformed_var_invalidates_a_custom_property():
    assert properties.parse_declaration("--x", "var(foo)") is None


def test_unknown_property_with_var_is_invalid():
    assert properties.parse_declaration("foo-unknown", "var(--x)") is None


def test_custom_properties_keep_raw_values():
    parsed = properties.parse_declaration("--Foo", "some raw value")

    assert list(parsed) == ["--Foo"]
    assert parsed["--Foo"][0].value == "some"


def test_unknown_properties_are_invalid():
    assert properties.parse_declaration("made-up", "value") is None
    assert properties.is_supported("made-up") is False


@pytest.mark.parametrize(
    ("name", "supported"),
    [
        ("display", True),
        ("DISPLAY", True),
        ("margin", True),
        ("border-top-color", True),
        ("--custom", False),
        ("cursor", False),
    ],
)
def test_is_supported(name, supported):
    assert properties.is_supported(name) is supported


def test_later_longhand_beats_an_earlier_shorthand():
    class Element:
        local_name = "p"
        parent_element = None
        previous_element_sibling = None
        next_element_sibling = None

        def __init__(self, style):
            self.style = style

        def get_attribute(self, name):
            return self.style if name == "style" else None

        def element_children(self):
            return iter(())

    def margin_top(style):
        resolver = css.StyleResolver(user_agent=())
        element = Element(style)
        return resolver.cascaded_values(element)["margin-top"].value

    assert margin_top("margin: 1px; margin-top: 5px") == L(5, "px")
    assert margin_top("margin-top: 5px; margin: 0") == L(0, "px")


def test_the_user_agent_sheet_drops_only_unsupported_declarations():
    sheet = css.default_stylesheet()
    dropped = Counter()
    total = 0
    for rule in sheet.rules:
        if not isinstance(rule, StyleRule):
            continue
        for declaration in rule.declarations:
            total += 1
            if (
                properties.parse_declaration(declaration.name, declaration.value)
                is None
            ):
                dropped[declaration.name] += 1

    assert total == 245
    assert sum(dropped.values()) == 23
    assert sorted(dropped) == [
        "align-content",
        "appearance",
        "contain",
        "contain-intrinsic-size",
        "content-visibility",
        "counter-increment",
        "counter-reset",
        "cursor",
        "display-outside",
        "field-sizing",
        "justify-self",
        "object-fit",
        "outline",
        "overflow-clip-margin",
        "pointer-events",
        "text-shadow",
    ]
    # Everything dropped is an unsupported property; the two dialog:modal
    # sizes parse now that the value grammar knows calc() (step 6a), and
    # the five pseudo-element rules' declarations count since their
    # selectors compile (step 8a): content parses on q::before/q::after,
    # and pointer-events (in :popover-open::backdrop) and align-content
    # (in ::file-selector-button) drop as unsupported names.
    assert not any(properties.is_supported(name) for name in dropped)
