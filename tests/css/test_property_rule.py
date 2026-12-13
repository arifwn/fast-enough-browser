"""``@property`` and registered custom properties (CSS Properties and Values).

Where Chrome 158 differs from the draft, the expected value is Chrome's.
"""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.css import serialize

_PAGE = "<!DOCTYPE html><div id=p><div id=t><i id=c></i></div></div>"


def _rule(name="--x", syntax="<length>", inherits="false", initial="1px"):
    parts = []
    if syntax is not None:
        parts.append(f'syntax: "{syntax}"')
    if inherits is not None:
        parts.append(f"inherits: {inherits}")
    if initial is not None:
        parts.append(f"initial-value: {initial}")
    return f"@property {name} {{ {'; '.join(parts)} }}"


def _resolver(sheet, **kwargs):
    return css.StyleResolver(author=css.parse_stylesheet(sheet), **kwargs)


def _text(sheet, names=("--x",), target="#t", pseudo=None, page=_PAGE):
    document = dom.parse(page)
    style = _resolver(sheet).computed_style(document.query_selector(target), pseudo)
    return [
        serialize.serialize_computed(name, style[name]) if name in style else None
        for name in names
    ]


@pytest.mark.parametrize(
    "text",
    [
        _rule(),
        _rule(syntax="*", initial=None),
        _rule(syntax="*", initial=""),
        _rule(syntax="*", initial="{a} 1em"),
        _rule(syntax=" <length> ", initial="calc(1px + 1in)"),
        _rule(syntax="<length> | auto", initial="auto"),
        _rule(syntax="<length>+", initial="1px 2px"),
        _rule(syntax="<color>#", initial="red, blue"),
        _rule(syntax="<transform-list>", initial="rotate(1deg) scale(2)"),
        _rule(syntax="a | A", initial="A"),
        _rule(syntax="<length-percentage>", initial="calc(50% + 1px)"),
        _rule(syntax="<length>", initial="1vw"),
        _rule(syntax="<image>", initial="linear-gradient(red, blue)"),
        _rule(syntax="<custom-ident>+", initial="a b"),
        _rule(syntax="<url>", initial="url(a.png)"),
        _rule(syntax="<string>", initial="'a'"),
        _rule(syntax="<resolution>", initial="2x"),
        _rule(syntax="<time>", initial="200ms"),
        _rule(syntax="<angle>", initial="1turn"),
        _rule(syntax="<integer>", initial="calc(1.5)"),
    ],
)
def test_valid_rules(text):
    sheet = css.parse_stylesheet(text)
    assert sheet.dropped_rules == 0
    (rule,) = sheet.rules
    assert isinstance(rule, css.PropertyRule)
    written = serialize.serialize_rule(rule)
    again = css.parse_stylesheet(written)
    assert again.dropped_rules == 0, written
    assert serialize.serialize_rule(again.rules[0]) == written


@pytest.mark.parametrize(
    "text",
    [
        _rule(name="x"),
        _rule(name="--"),
        _rule(name="--x, --y"),  # the draft's list, which Chrome 158 has not
        _rule(syntax=None),  # both descriptors are required by Chrome
        _rule(inherits=None),
        _rule(inherits="yes"),
        _rule(initial=None),
        _rule(initial=""),
        _rule(initial="red"),
        _rule(initial="50%"),
        _rule(initial="1em"),
        _rule(initial="1rem"),
        _rule(initial="calc(1em - 1em)"),
        _rule(initial="var(--a)"),
        _rule(initial="env(x, 1px)"),
        _rule(initial="inherit"),
        _rule(initial="1px !important"),
        _rule(syntax="*", initial="var(--a)"),
        _rule(syntax="*", initial="initial"),
        _rule(syntax="<color>", initial="light-dark(red, blue)"),
        _rule(syntax="<angle>", initial="0"),
        _rule(syntax="<integer>", initial="1.5"),
        _rule(syntax="<image>", initial="none"),
        *(
            _rule(syntax=syntax, initial="1px")
            for syntax in (
                "",
                "<foo>",
                "<Length>",
                "< length>",
                "<length> +",
                "<length>|",
                "*|a",
                "a b",
                "inherit",
                "default",
                "<transform-list>+",
                "<length>/**/",
            )
        ),
        "@property --x;",
    ],
)
def test_invalid_rules_are_dropped_and_counted(text):
    sheet = css.parse_stylesheet(text)
    assert (sheet.rules, sheet.dropped_rules) == ([], 1)


def test_unknown_and_invalid_descriptors_are_ignored():
    sheet = css.parse_stylesheet(
        "@property --x { syntax: '<length>'; syntax: '<foo>'; x: y;"
        " inherits: true; inherits: false !important; initial-value: 1px }"
    )
    (rule,) = sheet.rules
    assert (rule.name, rule.syntax, rule.inherits) == ("--x", "<length>", True)


def test_rules_inside_groups_and_style_rules():
    sheet = css.parse_stylesheet(
        f"@layer a {{ @media all {{ {_rule()} }} }} p {{ {_rule()} }}"
    )
    layer, style = sheet.rules
    (rule,) = layer.rules[0].rules
    assert (rule.layer, rule.parent_rule) == (("a",), layer.rules[0])
    assert not isinstance(style.rules[0], css.PropertyRule)


def test_serialize_stylesheet_inlines_imports():
    sheet = css.parse_stylesheet(
        "@import 'a.css';", base_url="x:/", loader=lambda url: _rule()
    )
    text = serialize.serialize_stylesheet(sheet, include_imports=True)
    assert '@property --x { syntax: "<length>";' in text


@pytest.mark.parametrize(
    ("sheet", "expected"),
    [
        (_rule(initial="1px") + _rule(initial="2px"), "2px"),
        # Unlayered beats layered, and the later layer beats the earlier one.
        (_rule(initial="1px") + f"@layer a {{ {_rule(initial='2px')} }}", "1px"),
        (
            (
                f"@layer b, a; @layer a {{ {_rule(initial='1px')} }}"
                f" @layer b {{ {_rule(initial='2px')} }}"
            ),
            "1px",
        ),
        (_rule(initial="1px") + f"@media print {{ {_rule(initial='2px')} }}", "1px"),
        (_rule(initial="1px") + _rule(initial="bad"), "1px"),
    ],
)
def test_which_rule_wins(sheet, expected):
    resolver = _resolver(sheet)
    assert _text(sheet) == [expected]
    value = resolver.registered_property("--x").initial_value
    assert serialize.component_values_text(value, trim=True) == expected


def test_disabled_sheets_do_not_register():
    sheet = css.parse_stylesheet(_rule())
    sheet.disabled = True
    assert css.StyleResolver(author=sheet).registered_property("--x") is None


@pytest.mark.parametrize(
    ("syntax", "value", "expected"),
    [
        ("<length>", "2em", "40px"),
        ("<length>", "calc(1em + 2px)", "22px"),
        ("<length>+", "1em  2px", "20px 2px"),
        ("<length>#", "1em,2px", "20px, 2px"),
        ("<length-percentage>", "calc(50% + 1em)", "calc(50% + 20px)"),
        ("<number>+", "1.50 +2 calc(3*2)", "1.5 2 6"),
        ("<integer>", "calc(1.5)", "2"),
        ("<angle>", "calc(1turn/8)", "45deg"),
        ("<time>", "200ms", "0.2s"),
        ("<color>", "#123", "rgb(17, 34, 51)"),
        ("<color>", "currentcolor", "currentcolor"),
        ("<transform-function>", "translate(1em, 2px)", "translate(20px, 2px)"),
        ("<custom-ident> | <length>", "2em", "40px"),
        ("<custom-ident> | <length>", "a", "a"),
        ("*", "2em", "2em"),
    ],
)
def test_computed_values(syntax, value, expected):
    initial = {"<custom-ident> | <length>": "z", "<color>": "red"}.get(syntax)
    if initial is None:
        initial = {
            "<length>": "0",
            "<length>+": "0",
            "<length>#": "0",
            "<length-percentage>": "0",
            "<number>+": "0",
            "<integer>": "0",
            "<angle>": "0deg",
            "<time>": "0s",
            "<transform-function>": "scale(1)",
            "*": "0",
        }[syntax]
    sheet = _rule(syntax=syntax, inherits="true", initial=initial)
    sheet += f"#t {{ font-size: 20px; --x: {value}; --y: var(--x) }}"
    assert _text(sheet, ("--x", "--y")) == [expected, expected]
    # A child inherits the computed value, not the text.
    assert _text(sheet + "#c { font-size: 1px }", target="#c") == [expected]


@pytest.mark.parametrize(
    ("inherits", "value", "expected"),
    [
        ("true", None, "5px"),
        ("false", None, "1px"),
        ("true", "red", "5px"),
        ("false", "red", "1px"),
        ("true", "var(--none)", "5px"),
        ("true", "", "5px"),
        ("false", "initial", "1px"),
        ("true", "initial", "1px"),
        ("false", "inherit", "5px"),
        ("false", "unset", "1px"),
        ("true", "unset", "5px"),
        ("false", "revert", "1px"),
        ("true", "revert-layer", "5px"),
        # A fallback can give a keyword.
        ("false", "var(--none, inherit)", "5px"),
        ("true", "var(--none, 3px)", "3px"),
    ],
)
def test_inheritance_keywords_and_invalid_values(inherits, value, expected):
    sheet = _rule(inherits=inherits) + "#p { --x: 5px }"
    if value is not None:
        sheet += f"#t {{ --x: {value} }}"
    assert _text(sheet) == [expected]


def test_revert_layer_rolls_back_to_the_earlier_layer():
    sheet = _rule(inherits="true") + (
        "@layer a { #t { --x: 3px } } @layer b { #t { --x: revert-layer } }"
    )
    assert _text(sheet) == ["3px"]


@pytest.mark.parametrize("inherits", ["true", "false"])
def test_the_universal_syntax_can_be_guaranteed_invalid(inherits):
    # As in Chrome, an initial value does not replace an invalid value.
    sheet = _rule(syntax="*", inherits=inherits, initial="i")
    sheet += "#t { --x: var(--none); --y: var(--x, fallback) }"
    assert _text(sheet, ("--x", "--y")) == [None, "fallback"]
    document = dom.parse(_PAGE)
    style = _resolver(sheet).computed_style(document.query_selector("#t"))
    assert "--x" not in style
    assert "--x" not in list(style)
    assert len(style) == len(list(style)) == len(dict(style))
    child = _text(sheet, ("--x",), "#c")
    assert child == ([None] if inherits == "true" else ["i"])


def test_initial_values_are_everywhere_and_shared():
    rules = "".join(_rule(f"--p{n}") for n in range(60))
    document = dom.parse(_PAGE)
    resolver = _resolver(rules + "#t::before { content: 'x' }")
    element = document.query_selector("#t")
    styles = [
        resolver.computed_style(document.query_selector("html")),
        resolver.computed_style(element),
        resolver.computed_style(element, "::before"),
        resolver.computed_style(element, "::backdrop"),
        resolver.computed_style(element, "::selection"),
    ]
    for style in styles:
        assert serialize.serialize_computed("--p59", style["--p59"]) == "1px"
        assert len(style) == len(list(style)) == len(dict(style))
        assert not any(name.startswith("--") for name in style._values)
    assert styles[0]["--p0"] is styles[1]["--p0"]


@pytest.mark.parametrize("inherits", ["true", "false"])
def test_highlights_take_custom_properties_from_the_element(inherits):
    sheet = _rule(inherits=inherits) + "#t { --x: 7px } #t::selection { color: red }"
    assert _text(sheet, pseudo="::selection") == ["7px"]
    # A highlight's child takes them from its own element.
    child = _text(sheet, target="#c", pseudo="::selection")
    assert child == (["7px"] if inherits == "true" else ["1px"])
    declared = sheet + "#t::selection { --x: initial }"
    assert _text(declared, pseudo="::selection") == ["1px"]


@pytest.mark.parametrize(
    ("declarations", "x", "font_size"),
    [
        ("--x: 10em; font-size: var(--x)", "1px", "30px"),
        ("--x: 10em; font-size: var(--x, 50px)", "1px", "30px"),
        ("--x: 10em; --y: var(--x); font-size: var(--y, 5px)", "1px", "30px"),
        ("--x: 2lh; font-size: var(--x)", "1px", "30px"),
        ("--x: 10em; font-size: calc(var(--x) + 1px)", "1px", "30px"),
        ("--x: 10px; font-size: var(--x)", "10px", "10px"),
        # y is not registered, so only its text reaches font-size.
        ("--x: var(--y); --y: 10em; font-size: var(--y)", "3000px", "300px"),
        # The unused fallback still is a reference.
        ("--z: 1px; --x: 1em; font-size: var(--z, var(--x))", "1px", "30px"),
        # Chrome sees no cycle through the shorthand.
        ("--x: 2em; font: var(--x) serif", "60px", "60px"),
    ],
)
def test_font_size_cycles(declarations, x, font_size):
    sheet = _rule(inherits="true") + "#p { font-size: 30px }"
    sheet += f"#t {{ {declarations} }}"
    assert _text(sheet, ("--x", "font-size")) == [x, font_size]


def test_line_height_cycle():
    sheet = _rule() + "#p { line-height: 30px } #t { --x: 2lh; line-height: var(--x) }"
    assert _text(sheet, ("--x", "line-height")) == ["1px", "30px"]
    sheet = _rule() + "#t { --x: 2em; line-height: var(--x) }"
    assert _text(sheet, ("--x", "line-height")) == ["32px", "32px"]


def test_root_units_make_a_cycle_on_the_root_only():
    sheet = _rule() + "html { --x: 2rem; font-size: var(--x) }"
    assert _text(sheet, ("--x", "font-size"), "html") == ["1px", "16px"]
    sheet = _rule() + "#t { --x: 2rem; font-size: var(--x) }"
    assert _text(sheet, ("--x", "font-size")) == ["32px", "32px"]


def test_a_variable_cycle_leaves_the_initial_value():
    sheet = _rule() + "#t { --x: var(--y); --y: var(--x); --z: var(--x, 4px) }"
    assert _text(sheet, ("--x", "--y", "--z")) == ["1px", None, "1px"]


def test_color_reads_a_computed_value():
    sheet = _rule(syntax="<color>", initial="red")
    sheet += "#t { --x: light-dark(green, blue); color: var(--x) }"
    assert _text(sheet, ("--x", "color")) == ["rgb(0, 128, 0)"] * 2
    dark = sheet + "#t { color-scheme: dark }"
    assert _text(dark, ("--x", "color")) == ["rgb(0, 0, 255)"] * 2


def test_values_that_depend_on_the_element_are_not_shared():
    sheet = _rule(syntax="<length>", initial="0") + (
        "div { --x: 2em } .b { font-size: 10px } .c { line-height: 3 }"
    )
    page = "<div class=a></div><div class=b></div><div class=c></div>"
    document = dom.parse("<!DOCTYPE html>" + page)
    resolver = _resolver(sheet)
    found = [
        resolver.computed_style(element)["--x"]
        for element in document.query_selector_all("div")
    ]
    texts = [serialize.serialize_computed("--x", value) for value in found]
    assert texts == ["32px", "20px", "32px"]


@pytest.mark.parametrize(
    ("value", "same"), [("3px", True), ("red", True), ("2em", False)]
)
def test_values_that_depend_on_nothing_are_shared(value, same):
    syntax = "<color>" if value == "red" else "<length>"
    sheet = _rule(syntax=syntax, initial="blue" if value == "red" else "0")
    sheet += f"div {{ --x: {value} }} .b {{ font-size: 10px }}"
    document = dom.parse("<!DOCTYPE html><div></div><div class=b></div>")
    resolver = _resolver(sheet)
    first, second = document.query_selector_all("div")
    a = resolver.computed_style(first)["--x"]
    assert (a is resolver.computed_style(second)["--x"]) is same


def test_supports_takes_any_value():
    assert css.supports.supports("--x", "red")
    assert _text(_rule() + "@supports (--x: red) { #t { --x: 2px } }") == ["2px"]


def test_without_rules_styles_are_plain():
    document = dom.parse(_PAGE)
    resolver = _resolver("#t { --x: 2em }")
    style = resolver.computed_style(document.query_selector("#t"))
    assert type(style) is css.ComputedStyle
