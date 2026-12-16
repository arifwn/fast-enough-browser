"""``-webkit-text-fill-color`` (Compat Standard, renderer step 6d-2b)."""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.css import properties, serialize, supports, values

NAME = "-webkit-text-fill-color"


@pytest.mark.parametrize(
    ("written", "serialized"),
    [
        ("red", "rgb(255, 0, 0)"),
        ("currentcolor", "currentcolor"),
        ("transparent", "rgba(0, 0, 0, 0)"),
        ("oklch(0.5 0.1 20)", "oklch(0.5 0.1 20)"),
    ],
)
def test_parse_and_serialize(written, serialized):
    value = properties.parse_declaration(NAME, written)[NAME]
    assert serialize.serialize_specified(NAME, value) == serialized


def test_invalid_values_are_rejected():
    assert properties.parse_declaration(NAME, "1px") is None
    assert properties.parse_declaration(NAME, "red blue") is None


def test_supports():
    assert supports.supports(NAME, "transparent")


def computed(html: str, selector: str):
    document = dom.parse(html)
    resolver = css.StyleResolver(author=css.document_stylesheets(document))
    return resolver.computed_style(document.query_selector(selector))[NAME]


def test_initial_value_is_currentcolor():
    assert computed("<p>x</p>", "p") == "currentcolor"


def test_currentcolor_is_inherited_as_the_keyword():
    html = "<div style='color:red'><p style='color:blue'>x</p></div>"
    assert computed(html, "p") == "currentcolor"


def test_a_colour_is_inherited():
    html = f"<div style='{NAME}:lime'><p style='color:blue'>x</p></div>"
    assert computed(html, "p") == values.Color(0, 255, 0)
