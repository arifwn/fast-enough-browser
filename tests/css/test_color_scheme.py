"""System colors under the light and dark used color schemes (colors 1)."""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.css import properties, values
from fastenough.css.media import MediaContext

# Chrome 158 on Linux, ``getComputedStyle`` under an emulated dark preference
# with ``color-scheme: dark`` (docs/modules/css.md).
DARK = {
    "canvas": (18, 18, 18),
    "canvastext": (255, 255, 255),
    "linktext": (158, 158, 255),
    "visitedtext": (208, 173, 240),
    "activetext": (255, 0, 0),
    "buttonface": (107, 107, 107),
    "buttontext": (255, 255, 255),
    "buttonborder": (255, 255, 255),
    "field": (59, 59, 59),
    "fieldtext": (255, 255, 255),
    "graytext": (128, 128, 128),
    "highlight": (0, 65, 198, 0.8),
    "highlighttext": (255, 255, 255),
    "mark": (255, 255, 0),
    "marktext": (0, 0, 0),
    "selecteditem": (153, 200, 255),
    "selecteditemtext": (59, 59, 59),
    "accentcolor": (0, 117, 255),
    "accentcolortext": (255, 255, 255),
    "threedface": (107, 107, 107),
}


def _style(html, selector="#t", scheme="dark", pseudo=None):
    document = dom.parse(html)
    resolver = css.StyleResolver(
        user_agent=css.default_stylesheet(),
        author=css.document_stylesheets(document),
        media=MediaContext(prefers_color_scheme=scheme),
    )
    return resolver.computed_style(document.query_selector(selector), pseudo)


def test_every_system_color_has_a_dark_value():
    assert set(DARK) == set(values.SYSTEM_COLORS)


@pytest.mark.parametrize("name", sorted(DARK))
def test_system_color_follows_the_used_scheme(name):
    html = f'<div id=t style="color: {name}">x</div>'
    dark = _style("<style>:root{color-scheme: dark}</style>" + html)["color"]
    assert dark == values.Color(*DARK[name])
    assert type(dark) is values.Color
    # A page without ``color-scheme`` stays light under a dark preference.
    light = _style(html)["color"]
    assert light == values.SYSTEM_COLORS[name].light
    assert type(light) is values.Color


def test_specified_values_serialize_as_the_light_color():
    value = css.properties.parse_declaration("color", _tokens("Canvas"))
    from fastenough.css import serialize

    assert (
        serialize.serialize_specified("color", value["color"]) == "rgb(255, 255, 255)"
    )


def _tokens(text):
    from fastenough.css import parser

    return parser.parse_component_value_list(text)


@pytest.mark.parametrize(
    ("root", "preference", "text"),
    [
        ("dark", "light", (255, 255, 255)),
        ("dark", "dark", (255, 255, 255)),
        ("light", "dark", (0, 0, 0)),
        ("light dark", "light", (0, 0, 0)),
        ("light dark", "dark", (255, 255, 255)),
        ("normal", "dark", (0, 0, 0)),
    ],
)
def test_initial_color_and_scheme_choice(root, preference, text):
    html = f"<style>:root{{color-scheme: {root}}}</style><p id=t>x</p>"
    assert _style(html, scheme=preference)["color"] == values.Color(*text)


def test_media_query_applies_only_under_dark():
    html = (
        "<style>@media (prefers-color-scheme: dark) { p { color: red } }</style>"
        "<p id=t>x</p>"
    )
    assert _style(html)["color"] == values.Color(255, 0, 0)
    assert _style(html, scheme="light")["color"] == values.Color(0, 0, 0)


def test_light_dark_needs_the_color_scheme():
    html = (
        "<style>:root{color-scheme: light dark}"
        "p{color: light-dark(Canvas, CanvasText)}</style><p id=t>x</p>"
    )
    assert _style(html)["color"] == values.Color(255, 255, 255)
    assert _style(html, scheme="light")["color"] == values.Color(255, 255, 255)


def test_nested_scheme_keeps_inherited_color():
    html = (
        "<div style='color-scheme: dark' id=n><p id=t>x</p>"
        "<p id=u style='color: CanvasText'>y</p>"
        "<p id=v style='color: initial'>z</p></div>"
    )
    assert _style(html)["color"] == values.Color(0, 0, 0)
    assert _style(html, "#u")["color"] == values.Color(255, 255, 255)
    assert _style(html, "#v")["color"] == values.Color(255, 255, 255)


@pytest.mark.parametrize(
    "declaration",
    [
        "color: var(--a)",
        "color: color-mix(in srgb, Canvas, Canvas)",
        "color: rgb(from Canvas r g b)",
        "color: var(--typed)",
    ],
)
def test_system_colors_inside_other_values(declaration):
    html = (
        "<style>:root{color-scheme: dark; --a: Canvas}"
        "@property --typed {syntax: '<color>'; inherits: false;"
        "initial-value: red}"
        f"#t{{--typed: Canvas; {declaration}}}</style><p id=t>x</p>"
    )
    color = _style(html)["color"]
    assert values.convert_color(color, "srgb") is not None
    rgb = (
        (color.r, color.g, color.b)
        if isinstance(color, values.Color)
        else tuple(channel * 255 for channel in color.channels)
    )
    assert rgb == pytest.approx((18, 18, 18), abs=0.01)


def test_registered_property_does_not_mix_the_schemes():
    # The two elements declare the same tokens and differ only in their scheme.
    html = (
        "<style>@property --c {syntax: '<color>'; inherits: false;"
        "initial-value: red} p{--c: Canvas; color: var(--c)}"
        "#t{color-scheme: dark}</style><p id=u>y</p><p id=t>x</p>"
    )
    assert _style(html, "#u")["color"] == values.Color(255, 255, 255)
    assert _style(html)["color"] == values.Color(18, 18, 18)


def test_a_system_color_is_still_a_valid_initial_value():
    html = (
        "<style>@property --c {syntax: '<color>'; inherits: false;"
        "initial-value: Canvas} p{color: var(--c)}</style><p id=t>x</p>"
    )
    assert _style(html)["color"] == values.Color(255, 255, 255)


def test_highlight_and_pseudo_element_follow_the_scheme():
    html = "<style>:root{color-scheme: dark}</style><p id=t>x</p>"
    assert _style(html, pseudo="::before")["color"] == values.Color(255, 255, 255)
    assert _style(html, pseudo="::selection")["color"] == values.Color(255, 255, 255)


def test_no_system_color_survives_computation():
    declarations = []
    for name in properties.LONGHANDS:
        for text in ("Canvas", "0 0 Canvas"):
            if properties.declaration_status(name, _tokens(text)) is None:
                declarations.append(f"{name}: {text}")
                break
    html = (
        "<style>:root{color-scheme: dark}</style>"
        f'<p id=t style="{";".join(declarations)}">x</p>'
    )
    style = _style(html)
    assert len(declarations) > 10
    stack = [style[name] for name in properties.LONGHANDS]
    while stack:
        value = stack.pop()
        assert type(value) is not values.SystemColor
        if isinstance(value, tuple):
            stack.extend(value)
        elif hasattr(value, "__dataclass_fields__"):
            stack.extend(getattr(value, f) for f in value.__dataclass_fields__)
