"""light-dark() (CSS Color 5) and color-scheme (CSS Color Adjust 1)."""

import pytest

from fastenough import dom
from fastenough.css import StyleResolver, document_stylesheets, properties, values
from fastenough.css import serialize as css_serialize
from fastenough.css.media import MediaContext

LIGHT = values.Color(1, 1, 1)
DARK = values.Color(2, 2, 2)


def computed(html, selector, prefers="light"):
    document = dom.parse(html)
    resolver = StyleResolver(
        author=document_stylesheets(document),
        media=MediaContext(prefers_color_scheme=prefers),
    )
    return resolver.computed_style(document.query_selector(selector))


@pytest.mark.parametrize(
    ("scheme", "prefers", "expected"),
    [
        (None, "light", LIGHT),
        (None, "dark", LIGHT),
        ("normal", "dark", LIGHT),
        ("light dark", "light", LIGHT),
        ("light dark", "dark", DARK),
        ("dark light", "light", LIGHT),
        ("dark", "light", DARK),
        ("only dark", "light", DARK),
        ("light", "dark", LIGHT),
        ("--custom", "dark", LIGHT),
    ],
)
def test_used_scheme(scheme, prefers, expected):
    rule = f":root {{ color-scheme: {scheme} }}" if scheme else ""
    html = (
        f"<style>{rule} p {{ color: light-dark(rgb(1,1,1), rgb(2,2,2)) }}</style><p>x"
    )
    assert computed(html, "p", prefers)["color"] == expected


def test_color_scheme_inherits_and_light_dark_resolves_everywhere():
    html = (
        "<style>div { color-scheme: dark }"
        " p { background-color: light-dark(red, rgb(2,2,2));"
        " border: solid light-dark(red, rgb(2,2,2));"
        " box-shadow: 1px 1px light-dark(red, rgb(2,2,2));"
        " outline-color: color-mix(in srgb, light-dark(red, rgb(2,2,2)) 100%, red);"
        " color: light-dark(red, light-dark(blue, rgb(2,2,2))) }</style>"
        "<div><p>x</div>"
    )
    style = computed(html, "p")
    assert style["color-scheme"] == ("dark",)
    assert style["background-color"] == DARK
    assert style["border-top-color"] == DARK
    assert style["box-shadow"][0][4] == DARK
    # color-mix() resolves its light-dark() argument with the same scheme.
    assert style["outline-color"] == values.ColorFunction(
        "srgb", (2 / 255, 2 / 255, 2 / 255), 1.0
    )
    assert style["color"] == DARK


def test_light_dark_with_currentcolor():
    html = "<style>p { color: rgb(2,2,2); border-color: light-dark(currentcolor, red) }</style><p>x"
    assert computed(html, "p")["border-top-color"] == DARK


@pytest.mark.parametrize(
    "text",
    [
        "light-dark(red)",
        "light-dark(red, blue, green)",
        "light-dark(red, 1px)",
        "light-dark()",
    ],
)
def test_invalid_light_dark(text):
    assert properties.parse_declaration("color", text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("normal", "normal"),
        ("light dark", ("light", "dark")),
        ("LIGHT", ("light",)),
        ("only light", ("light", "only")),
        ("dark only", ("dark", "only")),
        ("foo dark", ("foo", "dark")),
        ("normal dark", None),
        ("only", None),
        ("light only dark", None),
        ("only light only", None),
        ("light 1px", None),
        ("inherit dark", None),
    ],
)
def test_parse_color_scheme(text, expected):
    parsed = properties.parse_declaration("color-scheme", text)
    if expected is None:
        assert parsed is None
    else:
        assert parsed == {"color-scheme": expected}


def test_serialize():
    value = properties.parse_declaration("color", "light-dark(red, currentcolor)")[
        "color"
    ]
    assert css_serialize.serialize_specified("color", value) == (
        "light-dark(rgb(255, 0, 0), currentcolor)"
    )
    scheme = properties.parse_declaration("color-scheme", "only dark")["color-scheme"]
    assert css_serialize.serialize_specified("color-scheme", scheme) == "dark only"


def _contains_unresolved(value):
    if isinstance(value, (values.LightDark, values.ColorMix)):
        return True
    if isinstance(value, tuple):
        return any(_contains_unresolved(item) for item in value)
    if hasattr(value, "__dataclass_fields__"):
        return any(
            _contains_unresolved(getattr(value, name))
            for name in value.__dataclass_fields__
        )
    return False


def test_every_color_property_resolves_light_dark():
    from fastenough.css import Origin, parse_stylesheet

    names = [
        name
        for name in properties.LONGHANDS
        if properties.parse_declaration(name, "light-dark(red, blue)") is not None
        or properties.parse_declaration(name, "1px 1px light-dark(red, blue)")
        is not None
    ]
    assert "color" in names
    assert "border-top-color" in names
    declarations = []
    for name in names:
        value = "light-dark(red, blue)"
        if properties.parse_declaration(name, value) is None:
            value = "1px 1px light-dark(red, blue)"
        declarations.append(f"{name}: {value}")
    document = dom.parse("<p>x")
    sheet = parse_stylesheet("p { " + "; ".join(declarations) + " }", Origin.AUTHOR)
    resolver = StyleResolver(author=(sheet,))
    style = resolver.computed_style(document.query_selector("p"))
    unresolved = [name for name in names if _contains_unresolved(style[name])]
    assert unresolved == []
