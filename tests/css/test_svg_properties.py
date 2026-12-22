import pytest

from fastenough import css
from fastenough.css import properties
from fastenough.css.cascade import StyleResolver
from fastenough.dom import parse


def test_svg_paint_properties_and_inheritance():
    assert properties.parse_declaration("fill", "context-stroke") == {
        "fill": "context-stroke"
    }
    assert properties.parse_declaration("fill", "url(#paint) red") is not None
    assert properties.parse_declaration("stroke-dasharray", "2 3 4") is not None
    assert properties.parse_declaration("stroke-dasharray", "-1 2") is None
    assert properties.parse_declaration("stroke-linejoin", "miter-clip") is not None
    assert properties.parse_declaration("stroke-linejoin", "arcs") is not None
    assert (
        properties.parse_declaration("paint-order", "stroke fill markers") is not None
    )
    assert properties.parse_declaration("marker", "url(#arrow)") == {
        "marker-start": (properties.values.URL("#arrow"), None),
        "marker-mid": (properties.values.URL("#arrow"), None),
        "marker-end": (properties.values.URL("#arrow"), None),
    }
    assert properties.parse_declaration("d", 'path("M 0 0 L 10 10")') == {
        "d": ("path", "M 0 0 L 10 10")
    }


def test_svg_attributes_have_author_presentational_hint_rank():
    document = parse('<svg><g fill="red"><circle cx="10" fill="blue"/></g></svg>')
    circle = document.query_selector("circle")
    resolver = StyleResolver(
        author=css.parse_stylesheet("circle { fill: green } g { stroke-width: 3px }")
    )
    style = resolver.computed_style(circle)
    assert style["fill"] == properties.parse_declaration("fill", "green")["fill"]
    assert style["cx"] == 10
    assert style["stroke-width"] == 3


def test_svg_presentation_attributes_do_not_apply_to_html():
    document = parse('<div fill="red"></div><svg><g cx="10"/></svg>')
    div = document.query_selector("div")
    g = document.query_selector("g")
    assert "fill" not in StyleResolver().cascaded_values(div)
    assert "cx" not in StyleResolver().cascaded_values(g)


def test_svg_presentation_hints_are_author_origin_and_style_overrides():
    document = parse('<svg><circle fill="red" style="fill: blue"/></svg>')
    circle = document.query_selector("circle")
    assert (
        StyleResolver().computed_style(circle)["fill"]
        == properties.parse_declaration("fill", "blue")["fill"]
    )


def test_svg_properties_are_supported_by_supports_parser():
    assert all(
        properties.is_supported(name)
        for name in ("fill", "stroke-width", "d", "stop-color", "vector-effect")
    )


@pytest.mark.slow
@pytest.mark.parametrize("size", [100_000, 200_000])
def test_svg_path_attribute_parsing_scales_linearly(size):
    value = 'path("' + "M0 0 " * size + '")'
    result = properties.parse_declaration("d", value)
    assert result["d"] == ("path", "M0 0 " * size)


@pytest.mark.slow
@pytest.mark.parametrize("size", [50_000, 100_000])
def test_svg_dasharray_parsing_scales_linearly(size):
    result = properties.parse_declaration(
        "stroke-dasharray", " ".join("1" for _ in range(size))
    )
    assert len(result["stroke-dasharray"]) == size
