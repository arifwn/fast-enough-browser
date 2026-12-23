import time

import pytest

from fastenough import css
from fastenough.css import properties
from fastenough.css.cascade import StyleResolver
from fastenough.css.serialize import serialize_computed, serialize_specified
from fastenough.dom import parse


@pytest.mark.parametrize(
    "name", ["fill", "stroke", "stop-color", "flood-color", "lighting-color"]
)
def test_svg_currentcolor_uses_element_color(name):
    document = parse(f'<svg><g style="color: green; {name}: currentColor"/></svg>')
    style = StyleResolver().computed_style(document.query_selector("g"))
    assert (
        serialize_computed(name, style[name], color=style["color"]) == "rgb(0, 128, 0)"
    )


@pytest.mark.parametrize(
    "name", ["fill-opacity", "stroke-opacity", "stop-opacity", "flood-opacity"]
)
@pytest.mark.parametrize(("value", "expected"), [("150%", "1"), (".3", "0.3")])
def test_svg_opacity_serializes_as_number(name, value, expected):
    document = parse(f'<svg><g style="{name}: {value}"/></svg>')
    style = StyleResolver().computed_style(document.query_selector("g"))
    assert serialize_computed(name, style[name]) == expected


@pytest.mark.parametrize(
    "value",
    [
        "none",
        "red",
        "context-fill",
        "url(#g)",
        "url(#g) none",
        "url(#g) red",
        "url(#g) currentcolor",
    ],
)
def test_svg_paint_serializes_specified_and_computed(value):
    specified = properties.parse_declaration("fill", value)["fill"]
    assert serialize_specified("fill", specified)
    document = parse(f'<svg><g style="color: green; fill: {value}"/></svg>')
    style = StyleResolver().computed_style(document.query_selector("g"))
    text = serialize_computed("fill", style["fill"], color=style["color"])
    assert text
    if value == "url(#g) currentcolor":
        assert text == 'url("#g") rgb(0, 128, 0)'


def test_svg_dasharray_and_font_size_presentation_attributes():
    document = parse(
        '<svg><text font-size="20" stroke-dasharray="1,2,3">x</text></svg>'
    )
    style = StyleResolver().computed_style(document.query_selector("text"))
    assert serialize_computed("font-size", style["font-size"]) == "20px"
    assert (
        serialize_computed("stroke-dasharray", style["stroke-dasharray"])
        == "1px, 2px, 3px"
    )
    for value in (",1", "1,", "1,,2"):
        assert properties.parse_declaration("stroke-dasharray", value) is None


def test_svg_text_unitless_spacing_and_baseline():
    document = parse(
        '<svg><text font-size="20" letter-spacing="2" word-spacing="3" baseline-shift="4"/></svg>'
    )
    style = StyleResolver().computed_style(document.query_selector("text"))
    assert [
        serialize_computed(name, style[name])
        for name in ("font-size", "letter-spacing", "word-spacing", "baseline-shift")
    ] == ["20px", "2px", "3px", "4px"]
    document = parse('<svg><text style="baseline-shift: baseline"/></svg>')
    style = StyleResolver().computed_style(document.query_selector("text"))
    assert serialize_computed("baseline-shift", style["baseline-shift"]) == "0px"


def test_svg_path_attribute_truncates_and_css_rejects_errors():
    document = parse('<svg><path d="M0 0 l10 10 h5 z L10"/></svg>')
    style = StyleResolver().computed_style(document.query_selector("path"))
    assert serialize_computed("d", style["d"]) == 'path("M 0 0 L 10 10 H 15 Z")'
    assert properties.parse_declaration("d", 'path("M0 0 L10")') is None


def test_svg_path_implicit_numbers_and_arc_flags():
    path = properties.parse_declaration("d", 'path("M.5.5 1e2 2 a1 1 0 00 1 1z")')["d"]
    assert (
        serialize_specified("d", path)
        == 'path("M 0.5 0.5 L 100 2 A 1 1 0 0 0 101 3 Z")'
    )


def test_svg_path_all_commands_and_invalid_css():
    path = properties.parse_declaration(
        "d", 'path("M1 2 h3 v4 c1 2 3 4 5 6 s1 2 3 4 q1 2 3 4 t5 6 a1 2 30 01 7 8 z")'
    )["d"]
    assert serialize_computed("d", path) == (
        'path("M 1 2 H 4 V 6 C 5 8 7 10 9 12 S 10 14 12 16 '
        'Q 13 18 15 20 T 20 26 A 1 2 30 0 1 27 34 Z")'
    )
    for data in ("L1 2", "M0 0 L,1 2", "M0 0 A1 1 0 2 0 3 4", "M0 0 X1 2"):
        assert properties.parse_declaration("d", f'path("{data}")') is None


@pytest.mark.parametrize(
    "attribute",
    [
        "matrix(1 0 0 1 2 3)",
        "translate(1, 2) scale(3 4)",
        "skewX(30)skewY(-10)",
        "rotate(4e1)",
    ],
)
def test_svg_transform_attribute_forms(attribute):
    document = parse(f'<svg><g transform="{attribute}"/></svg>')
    assert (
        StyleResolver().computed_style(document.query_selector("g"))["transform"]
        != "none"
    )


def test_svg_transform_attribute():
    document = parse('<svg><g transform="rotate(45 10 10)translate(1)scale(2)"/></svg>')
    style = StyleResolver().computed_style(document.query_selector("g"))
    assert serialize_computed("transform", style["transform"]) == (
        "translate(10px, 10px) rotate(45deg) translate(-10px, -10px) "
        "translate(1px) scale(2)"
    )
    document = parse('<svg><g transform="rotate(45 10)"/></svg>')
    assert (
        StyleResolver().computed_style(document.query_selector("g"))["transform"]
        == "none"
    )


def test_svg_transform_attribute_is_ignored_on_stops_and_gradients():
    document = parse(
        '<svg><linearGradient transform="scale(2)"><stop transform="scale(2)"/></linearGradient></svg>'
    )
    resolver = StyleResolver()
    for element in document.query_selector_all("linearGradient, stop"):
        assert resolver.computed_style(element)["transform"] == "none"


def test_svg_vector_effect_and_baseline_shift_do_not_inherit():
    document = parse(
        '<svg><g vector-effect="non-scaling-stroke" baseline-shift="2px"><rect/></g></svg>'
    )
    style = StyleResolver().computed_style(document.query_selector("rect"))
    assert style["vector-effect"] == "none"
    assert serialize_computed("baseline-shift", style["baseline-shift"]) == "0px"


@pytest.mark.parametrize(
    ("tag", "attribute"),
    [
        ("rect", "height"),
        ("rect", "rx"),
        ("ellipse", "ry"),
        ("image", "width"),
        ("foreignObject", "height"),
    ],
)
@pytest.mark.parametrize("value", ["bad", "auto"])
def test_svg_invalid_geometry_attribute_computes_to_zero(tag, attribute, value):
    document = parse(f'<svg><{tag} {attribute}="{value}"/></svg>')
    style = StyleResolver().computed_style(document.query_selector(tag))
    assert serialize_computed(attribute, style[attribute]) == "0px"


def test_svg_paint_properties_and_inheritance():
    assert properties.parse_declaration("fill", "context-stroke") == {
        "fill": "context-stroke"
    }
    assert properties.parse_declaration("fill", "url(#paint) red") is not None
    assert properties.parse_declaration("stroke-dasharray", "2 3 4") is not None
    assert properties.parse_declaration("stroke-dasharray", "-1 2") is None
    assert properties.parse_declaration("stroke-dasharray", "-1%") is None
    assert properties.parse_declaration("marker-start", "red") is None
    assert properties.parse_declaration("r", "-1px") is None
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
    path = properties.parse_declaration("d", 'path("M 0 0 L 10 10")')["d"]
    assert serialize_specified("d", path) == 'path("M 0 0 L 10 10")'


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


def _attribute_parse_time(tag, name, value):
    document = parse(f'<svg><{tag} {name}="{value}"/></svg>')
    element = document.query_selector(tag)
    start = time.perf_counter()
    style = StyleResolver().computed_style(element)
    return time.perf_counter() - start, style


@pytest.mark.slow
def test_svg_path_attribute_parsing_scales_linearly():
    small, _ = _attribute_parse_time("path", "d", "M0 0 " * 100_000)
    large, style = _attribute_parse_time("path", "d", "M0 0 " * 200_000)
    assert len(style["d"].commands) == 200_000
    assert large < small * 5


@pytest.mark.slow
def test_svg_dasharray_attribute_parsing_scales_linearly():
    small, _ = _attribute_parse_time("g", "stroke-dasharray", "1," * 49_999 + "1")
    large, style = _attribute_parse_time("g", "stroke-dasharray", "1," * 99_999 + "1")
    assert len(style["stroke-dasharray"]) == 100_000
    assert large < small * 5


@pytest.mark.slow
def test_svg_transform_attribute_parsing_scales_linearly():
    small, _ = _attribute_parse_time("g", "transform", "scale(2)" * 5_000)
    large, style = _attribute_parse_time("g", "transform", "scale(2)" * 10_000)
    assert len(style["transform"]) == 10_000
    assert large < small * 5


@pytest.mark.parametrize(
    "name", ["fill", "stroke", "stop-color", "flood-color", "lighting-color"]
)
def test_currentcolor_inheritance_uses_descendant_color_and_shares(name):
    document = parse(
        f'<svg><g style="{name}:currentcolor;color:red"><rect id="a" style="{name}:inherit;color:blue"/><rect id="b" style="{name}:inherit;color:blue"/><rect id="c" style="{name}:inherit;color:orange"/></g></svg>'
    )
    resolver = StyleResolver()
    a, b, c = (
        resolver.computed_style(document.query_selector("#" + key)) for key in "abc"
    )
    assert a is b
    assert serialize_computed(name, a[name], color=a["color"]) == "rgb(0, 0, 255)"
    assert serialize_computed(name, c[name], color=c["color"]) == "rgb(255, 165, 0)"


def test_inherited_url_currentcolor_fallback():
    document = parse(
        '<svg><g fill="url(#p) currentColor"><rect style="color:blue"/></g></svg>'
    )
    style = StyleResolver().computed_style(document.query_selector("rect"))
    assert (
        serialize_computed("fill", style["fill"], color=style["color"])
        == 'url("#p") rgb(0, 0, 255)'
    )


def test_svg_display_fixups_and_style_sharing():
    document = parse(
        '<svg><g><rect id="a" style="writing-mode:vertical-rl"/><rect id="b" style="writing-mode:vertical-rl"/><text id="t" style="display:inline">x</text><rect id="r" style="display:inline"/></g></svg>'
    )
    resolver = StyleResolver()
    a, b, text, rect = (
        resolver.computed_style(document.query_selector("#" + key))
        for key in ("a", "b", "t", "r")
    )
    assert a is b
    assert a["display"] == "inline-block"
    assert text["display"] == "block"
    assert rect["display"] == "inline"


def test_orthogonal_display_for_html_svg_and_pseudo_elements():
    document = parse("""<div style="writing-mode:vertical-rl"><span id="a" style="writing-mode:vertical-lr"></span></div>
    <div><span id="b" style="writing-mode:vertical-rl"></span><svg>
    <text id="c" style="display:inline-flex"></text><foreignObject id="d" style="display:inline"></foreignObject>
    <g id="e" style="writing-mode:vertical-rl"></g><g style="writing-mode:vertical-rl"><g id="f" style="writing-mode:vertical-lr"></g></g>
    </svg></div><span id="p"></span>""")
    sheet = css.parse_stylesheet(
        '#p::before { content: "x"; writing-mode: vertical-rl }'
    )
    resolver = StyleResolver(author=sheet)
    for name, expected in zip(
        "abcdef",
        (
            "inline-block",
            "inline-block",
            "block",
            "block",
            "inline-block",
            "inline-block",
        ),
        strict=False,
    ):
        assert (
            resolver.computed_style(document.query_selector("#" + name))["display"]
            == expected
        )
    assert (
        resolver.computed_style(document.query_selector("#p"), "::before")["display"]
        == "inline"
    )


@pytest.mark.parametrize("tag", ["text", "foreignObject"])
@pytest.mark.parametrize(
    "display",
    [
        "inline",
        "inline-block",
        "inline-flex",
        "inline-grid",
        "inline-table",
        "inline list-item",
        "ruby",
        "contents",
        "none",
    ],
)
def test_svg_text_display_adjustments(tag, display):
    document = parse(f'<svg><{tag} style="display:{display}"></{tag}></svg>')
    style = StyleResolver().computed_style(document.query_selector(tag))
    assert style["display"] == ("none" if display in ("contents", "none") else "block")


@pytest.mark.parametrize(
    ("prop", "val", "expected"),
    [
        ("cx", "3", "3px"),
        ("cy", "-4", "-4px"),
        ("r", "5", "5px"),
        ("rx", "6", "6px"),
        ("ry", "7", "7px"),
        ("x", "8", "8px"),
        ("y", "-9", "-9px"),
        ("stroke-width", "2", "2px"),
        ("stroke-dashoffset", "-3", "-3px"),
        ("stroke-dasharray", "4 5", "4px, 5px"),
        ("baseline-shift", "-6", "-6px"),
        ("stroke-width", "calc(2 + 3)", "5px"),
    ],
)
def test_svg_unitless_lengths_in_stylesheet_inline_and_supports(prop, val, expected):
    assert properties.parse_declaration(prop, val) is not None
    assert css.supports.supports(prop, val)

    ss_doc = parse(
        f"<style>rect {{ {prop}: {val}; }} @supports ({prop}: {val}) {{ #s {{ opacity: 0.5; }} }}</style>"
        "<svg><rect id='r'/><rect id='s'/></svg>"
    )
    resolver = StyleResolver(
        author=css.parse_stylesheet(ss_doc.query_selector("style").text_content)
    )
    assert (
        serialize_computed(
            prop, resolver.computed_style(ss_doc.query_selector("#r"))[prop]
        )
        == expected
    )
    assert resolver.computed_style(ss_doc.query_selector("#s"))["opacity"] == 0.5

    in_doc = parse(f"<svg><rect id='r' style='{prop}: {val};'/></svg>")
    in_style = StyleResolver().computed_style(in_doc.query_selector("#r"))
    assert serialize_computed(prop, in_style[prop]) == expected


@pytest.mark.parametrize(
    ("prop", "val"),
    [
        ("r", "-5"),
        ("rx", "-5"),
        ("ry", "-5"),
        ("stroke-width", "-2"),
        ("stroke-dasharray", "-4 5"),
        ("width", "10"),
        ("height", "11"),
        ("font-size", "12"),
        ("letter-spacing", "2"),
        ("word-spacing", "3"),
    ],
)
def test_svg_and_shared_properties_reject_invalid_unitless_numbers(prop, val):
    assert properties.parse_declaration(prop, val) is None
    assert not css.supports.supports(prop, val)
    doc = parse(
        f"<style>#d, #r {{ {prop}: {val}; }} @supports ({prop}: {val}) {{ #s {{ opacity: 0.5; }} }}</style>"
        "<div id='d'></div><svg><rect id='r'/><rect id='s'/></svg>"
    )
    resolver = StyleResolver(
        author=css.parse_stylesheet(doc.query_selector("style").text_content)
    )
    assert resolver.computed_style(doc.query_selector("#s"))["opacity"] == 1.0
    if prop in ("width", "height"):
        assert resolver.computed_style(doc.query_selector("#d"))[prop] == "auto"


def test_html_width_height_still_reject_unitless_outside_quirks():
    doc = parse("<!DOCTYPE html><div id='a' style='width: 100; height: 50'></div>")
    assert doc.mode == "no-quirks"
    style = StyleResolver(document_mode=doc.mode).computed_style(
        doc.query_selector("#a")
    )
    assert style["width"] == "auto"
    assert style["height"] == "auto"

    quirks_doc = parse("<div id='a' style='width: 100; height: 50'></div>")
    assert quirks_doc.mode == "quirks"
    qstyle = StyleResolver(document_mode=quirks_doc.mode).computed_style(
        quirks_doc.query_selector("#a")
    )
    assert qstyle["width"] == 100.0
    assert qstyle["height"] == 50.0


def test_svg_negative_rx_ry_presentational_hints_and_css():
    doc = parse(
        "<svg>"
        "<rect id='a' rx='-5' ry='30'/>"
        "<rect id='b' rx='-5' ry='-10'/>"
        "<rect id='c' rx='-10%' ry='20%'/>"
        "<ellipse id='d' rx='-5' ry='30'/>"
        "<rect id='e' style='rx: -5; ry: 30'/>"
        "<rect id='f' style='rx: -5px; ry: 30px'/>"
        "</svg>"
    )
    resolver = StyleResolver()
    for node_id, exp_rx, exp_ry in (
        ("a", "-5px", "30px"),
        ("b", "-5px", "-10px"),
        ("c", "-10%", "20%"),
        ("d", "-5px", "30px"),
        ("e", "auto", "30px"),
        ("f", "auto", "30px"),
    ):
        st = resolver.computed_style(doc.query_selector("#" + node_id))
        assert serialize_computed("rx", st["rx"]) == exp_rx
        assert serialize_computed("ry", st["ry"]) == exp_ry
