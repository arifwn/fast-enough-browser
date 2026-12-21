"""Computed values, inheritance and defaulting, integrated with ``dom``."""

from collections.abc import Mapping

import pytest

from fastenough import css
from fastenough.css import serialize, values
from fastenough.dom import parse


class FakeElement:
    """Tiny element protocol implementation for the deep-tree test."""

    __slots__ = ("_attributes", "local_name", "parent_element")

    def __init__(self, local_name="div", parent_element=None, attributes=None):
        self.local_name = local_name
        self.parent_element = parent_element
        self._attributes = attributes or {}

    def get_attribute(self, name):
        return self._attributes.get(name)

    def element_children(self):
        return iter(())

    previous_element_sibling = None
    next_element_sibling = None


def resolve(html, style="", **resolver_kwargs):
    document = parse(f"<!DOCTYPE html><html><body>{html}</body></html>")
    resolver = css.StyleResolver(author=css.parse_stylesheet(style), **resolver_kwargs)
    return document, resolver


def test_computed_style_is_a_read_only_mapping_of_every_longhand():
    from fastenough.css import properties

    document, resolver = resolve("<p>x</p>")
    style = resolver.computed_style(document.query_selector("p"))

    assert isinstance(style, Mapping)
    assert set(properties.LONGHANDS) <= set(style)
    with pytest.raises(TypeError):
        style["color"] = values.Color(1, 2, 3)


def test_h1_under_the_default_root():
    document, resolver = resolve("<h1>x</h1>")
    style = resolver.computed_style(document.query_selector("h1"))

    assert style["font-size"] == 32.0
    assert style["margin-top"] == 0.67 * 32
    assert style["margin-bottom"] == 0.67 * 32
    assert style["font-weight"] == 700
    assert style["display"] == "block"


def test_p_margins_are_one_em():
    document, resolver = resolve("<p>x</p>")
    style = resolver.computed_style(document.query_selector("p"))

    assert style["margin-top"] == 16.0
    assert style["margin-bottom"] == 16.0


def test_small_inside_h1_uses_the_parent_font_size():
    document, resolver = resolve("<h1>x <small>y</small></h1>")
    small = resolver.computed_style(document.query_selector("small"))

    assert small["font-size"] == 32.0 / 1.2
    assert small["font-weight"] == 700


def test_em_and_rem_chains():
    style = """
      html { font-size: 10px }
      .outer { font-size: 2em; width: 2em }
      .inner { font-size: 150%; margin-left: 2rem; width: 3em }
    """
    document, resolver = resolve(
        '<div class="outer"><p class="inner">x</p></div>', style
    )
    outer = resolver.computed_style(document.query_selector(".outer"))
    inner = resolver.computed_style(document.query_selector(".inner"))

    assert outer["font-size"] == 20.0
    assert outer["width"] == 40.0
    assert inner["font-size"] == 30.0
    assert inner["width"] == 90.0
    assert inner["margin-left"] == 20.0


def _two_rem_documents():
    """Two documents with different root font sizes, one shared resolver."""
    first = parse('<html style="font-size:20px"><body><p id=a style="width:1rem">')
    second = parse('<html style="font-size:2rem"><body><p id=b style="width:1rem">')
    resolver = css.StyleResolver()
    return first, second, resolver


def test_the_root_font_size_is_per_document():
    """``rem`` follows each document's root, not the resolver's last root.

    The root's own ``font-size: 2rem`` refers to the initial font size
    (CSS Values 4), and a descendant's ``rem`` follows its own root.
    """
    first, second, resolver = _two_rem_documents()

    assert resolver.computed_style(first.document_element)["font-size"] == 20.0
    assert resolver.computed_style(second.document_element)["font-size"] == 32.0
    assert resolver.computed_style(first.query_selector("#a"))["width"] == 20.0
    assert resolver.computed_style(second.query_selector("#b"))["width"] == 32.0


def test_the_root_font_size_is_per_document_in_reverse_order():
    first, second, resolver = _two_rem_documents()

    assert resolver.computed_style(second.document_element)["font-size"] == 32.0
    assert resolver.computed_style(first.document_element)["font-size"] == 20.0
    assert resolver.computed_style(second.query_selector("#b"))["width"] == 32.0
    assert resolver.computed_style(first.query_selector("#a"))["width"] == 20.0


def test_the_root_font_size_survives_alternating_calls():
    first, second, resolver = _two_rem_documents()

    for _ in range(2):
        assert resolver.computed_style(first.document_element)["font-size"] == 20.0
        assert resolver.computed_style(second.document_element)["font-size"] == 32.0
        assert resolver.computed_style(first.query_selector("#a"))["width"] == 20.0
        assert resolver.computed_style(second.query_selector("#b"))["width"] == 32.0


def test_value_equal_children_keep_their_own_roots():
    """Children of different roots can have equal computed values; they must
    still not be treated as one style, or a descendant's ``rem`` would
    follow the wrong root (the style interner keys on the root font size,
    which the values alone do not determine)."""
    first = parse(
        '<html style="font-size:20px"><body>'
        '<p style="font-size:16px"><span id=a style="width:1rem">'
        "</span></p></body></html>"
    )
    second = parse(
        '<html style="font-size:40px"><body>'
        '<p style="font-size:16px"><span id=b style="width:1rem">'
        "</span></p></body></html>"
    )
    resolver = css.StyleResolver()

    # The two paragraphs compute equal values (their font-size is explicit),
    # but they live under different roots.
    first_p = first.query_selector_all("p")[0]
    second_p = second.query_selector_all("p")[0]
    assert dict(resolver.computed_style(first_p)) == dict(
        resolver.computed_style(second_p)
    )

    assert resolver.computed_style(first.query_selector("#a"))["width"] == 20.0
    assert resolver.computed_style(second.query_selector("#b"))["width"] == 40.0


def test_percentages_stay_percentages_except_font_size_and_line_height():
    style = """
      .box { width: 50%; margin-left: 10%; }
      .text { font-size: 200%; line-height: 150%; }
    """
    document, resolver = resolve('<div class="box"><p class="text">x</p></div>', style)
    box = resolver.computed_style(document.query_selector(".box"))
    text = resolver.computed_style(document.query_selector(".text"))

    assert box["width"] == values.Percentage(50)
    assert box["margin-left"] == values.Percentage(10)
    assert text["font-size"] == 32.0
    assert text["line-height"] == 48.0


def test_line_height_number_is_inherited_as_a_number():
    style = ".parent { font-size: 20px; line-height: 1.5 } .child { font-size: 40px }"
    document, resolver = resolve(
        '<div class="parent"><p class="child">x</p></div>', style
    )

    # A number is a multiplier each child applies to its own font size, so
    # it inherits as values.Number, not as pixels.
    assert resolver.computed_style(document.query_selector(".parent"))[
        "line-height"
    ] == values.Number(1.5)
    assert resolver.computed_style(document.query_selector(".child"))[
        "line-height"
    ] == values.Number(1.5)


def test_absolute_and_viewport_lengths_compute_to_pixels():
    style = ".x { margin-top: 1in; margin-left: 2.54cm; padding-top: 12pt; padding-left: 10vw; padding-right: 10vh; padding-bottom: 10vmin }"
    document, resolver = resolve('<div class="x">x</div>', style, viewport=(1000, 500))
    style = resolver.computed_style(document.query_selector(".x"))

    assert style["margin-top"] == 96.0
    assert style["margin-left"] == 96.0
    assert style["padding-top"] == 16.0
    assert style["padding-left"] == 100.0
    assert style["padding-right"] == 50.0
    assert style["padding-bottom"] == 50.0


def test_ex_and_ch_are_half_an_em():
    style = ".x { font-size: 20px; margin-top: 2ex; margin-left: 2ch }"
    document, resolver = resolve('<div class="x">x</div>', style)
    style = resolver.computed_style(document.query_selector(".x"))

    assert style["margin-top"] == 20.0
    assert style["margin-left"] == 20.0


def test_color_is_inherited_and_currentcolor_resolves_in_other_properties():
    style = """
      .parent { color: red; border: 3px solid currentcolor }
      .child { background-color: currentcolor }
    """
    document, resolver = resolve(
        '<div class="parent"><p class="child">x</p></div>', style
    )
    parent = resolver.computed_style(document.query_selector(".parent"))
    child = resolver.computed_style(document.query_selector(".child"))

    assert parent["color"] == values.Color(255, 0, 0)
    assert parent["border-top-color"] == values.Color(255, 0, 0)
    assert child["color"] == values.Color(255, 0, 0)
    assert child["background-color"] == values.Color(255, 0, 0)


def test_currentcolor_on_color_means_inherit():
    style = ".parent { color: blue } .child { color: currentcolor }"
    document, resolver = resolve(
        '<div class="parent"><p class="child">x</p></div>', style
    )

    assert resolver.computed_style(document.query_selector(".child"))["color"] == (
        values.Color(0, 0, 255)
    )


def test_links_use_the_linktext_system_color():
    document, resolver = resolve('<a href="/x">x</a>')

    assert resolver.computed_style(document.query_selector("a"))["color"] == (
        values.Color(0, 0, 238)
    )


def test_bolder_and_lighter_follow_the_spec_table():
    style = ".bold { font-weight: bolder } .light { font-weight: lighter }"
    document, resolver = resolve(
        '<b class="bold"><b class="bold">x</b></b>'
        '<b style="font-weight: 700"><b class="light">y</b></b>',
        style,
    )
    outer, inner = document.query_selector_all("b")[:2]

    assert resolver.computed_style(outer)["font-weight"] == 700
    assert resolver.computed_style(inner)["font-weight"] == 900
    light = document.query_selector(".light")
    assert resolver.computed_style(light)["font-weight"] == 400


def test_floats_and_absolute_positioning_blockify_display():
    style = """
      .float { float: left; display: inline }
      .absolute { position: absolute; display: inline-block }
      .fixed { position: fixed; display: inline-table }
      .row { display: table-row; position: absolute }
    """
    document, resolver = resolve(
        '<div class="float">a</div><div class="absolute">b</div>'
        '<div class="fixed">c</div><div class="row">d</div>',
        style,
    )

    assert (
        resolver.computed_style(document.query_selector(".float"))["display"] == "block"
    )
    assert (
        resolver.computed_style(document.query_selector(".absolute"))["display"]
        == "block"
    )
    assert (
        resolver.computed_style(document.query_selector(".fixed"))["display"] == "table"
    )
    assert (
        resolver.computed_style(document.query_selector(".row"))["display"] == "block"
    )


def test_position_absolute_and_fixed_force_float_none():
    style = """
      .abs-left { position: absolute; float: left; display: inline }
      .abs-start { position: absolute; float: inline-start; display: inline }
      .fix-right { position: fixed; float: right; display: inline-block }
      .fix-end { position: fixed; float: inline-end; display: inline }
      .rel-left { position: relative; float: left }
      .sticky-start { position: sticky; float: inline-start }
      .static-end { position: static; float: inline-end }
      .rtl { direction: rtl }
    """
    document, resolver = resolve(
        '<div class="abs-left"></div><div class="abs-start"></div>'
        '<div class="fix-right"></div><div class="fix-end"></div>'
        '<div class="rel-left"></div><div class="sticky-start"></div>'
        '<div class="static-end"></div>'
        '<div class="rtl"><div class="abs-start"></div></div>',
        style,
    )
    for cls in (".abs-left", ".abs-start", ".fix-right", ".fix-end"):
        st = resolver.computed_style(document.query_selector(cls))
        assert st["float"] == "none"
        assert st["display"] == "block"
        assert serialize.serialize_computed("float", st["float"]) == "none"

    rtl_abs = resolver.computed_style(document.query_selector(".rtl .abs-start"))
    assert rtl_abs["float"] == "none"
    assert rtl_abs["display"] == "block"

    assert (
        resolver.computed_style(document.query_selector(".rel-left"))["float"] == "left"
    )
    assert (
        resolver.computed_style(document.query_selector(".sticky-start"))["float"]
        == "inline-start"
    )
    assert (
        resolver.computed_style(document.query_selector(".static-end"))["float"]
        == "inline-end"
    )


def test_hidden_is_display_none():
    document, resolver = resolve("<div hidden>x</div><div>y</div>")

    assert (
        resolver.computed_style(document.query_selector("[hidden]"))["display"]
        == "none"
    )
    assert (
        resolver.computed_style(document.query_selector("div:not([hidden])"))["display"]
        == "block"
    )


def test_border_width_is_zero_without_a_border_style():
    style = ".solid { border: 1px solid } .bare { border-width: 1px }"
    document, resolver = resolve(
        '<div class="solid">a</div><div class="bare">b</div>', style
    )

    assert (
        resolver.computed_style(document.query_selector(".solid"))["border-top-width"]
        == 1.0
    )
    assert (
        resolver.computed_style(document.query_selector(".bare"))["border-top-width"]
        == 0.0
    )


def test_border_width_keywords_compute_to_pixels():
    style = ".x { border: thin solid; border-bottom-width: thick }"
    document, resolver = resolve('<div class="x">x</div>', style)
    style = resolver.computed_style(document.query_selector(".x"))

    assert style["border-top-width"] == 1.0
    assert style["border-bottom-width"] == 5.0


# -- Roadmap step 9a: the common properties -----------------------------------------


def test_opacity_clamps_and_does_not_inherit():
    document, resolver = resolve(
        '<div class="parent" style="opacity: 1.5">x<span>y</span></div>', ""
    )

    assert resolver.computed_style(document.query_selector(".parent"))["opacity"] == 1.0
    # opacity is not inherited; the span takes its initial value.
    assert resolver.computed_style(document.query_selector("span"))["opacity"] == 1.0


def test_cursor_and_pointer_events_inherit():
    document, resolver = resolve(
        '<p style="cursor: wait; pointer-events: none"><span>x</span></p>', ""
    )

    assert resolver.computed_style(document.query_selector("span"))["cursor"] == "wait"
    assert (
        resolver.computed_style(document.query_selector("span"))["pointer-events"]
        == "none"
    )


def test_the_font_shorthand_resets_line_height():
    style = ".outer { line-height: 3 } .inner { font: 12px serif }"
    document, resolver = resolve(
        '<div class="outer"><p class="inner">x</p></div>', style
    )

    # The font shorthand resets line-height to normal even though the
    # longhand inherits.
    assert resolver.computed_style(document.query_selector(".inner"))[
        "line-height"
    ] == ("normal")
    assert (
        resolver.computed_style(document.query_selector(".inner"))["font-size"] == 12.0
    )


def test_font_width_computes_to_a_percentage_and_inherits():
    document, resolver = resolve(
        '<p style="font-width: condensed"><span>x</span></p>', ""
    )

    assert resolver.computed_style(document.query_selector("p"))[
        "font-width"
    ] == values.Percentage(75)
    assert resolver.computed_style(document.query_selector("span"))[
        "font-width"
    ] == values.Percentage(75)


def test_outline_and_gap_compute():
    style = """
      .x { outline: 4px solid red; gap: 2px 3px }
      .y { outline: auto; row-gap: thin }
    """
    document, resolver = resolve('<div class="x">a</div><p class="y">b</p>', style)
    x = resolver.computed_style(document.query_selector(".x"))
    y = resolver.computed_style(document.query_selector(".y"))

    assert x["outline-width"] == 4.0
    assert x["outline-color"] == values.Color(255, 0, 0)
    assert (x["row-gap"], x["column-gap"]) == (2.0, 3.0)
    # outline: auto keeps the color keyword and zeroes the width.
    assert y["outline-style"] == "auto"
    assert y["outline-color"] == "auto"
    assert y["outline-width"] == 0.0
    assert y["row-gap"] == 1.0


def test_flex_and_alignment_compute_as_specified():
    style = ".x { flex: 1 2 30px; place-items: center; order: 2 }"
    document, resolver = resolve('<div class="x">x</div>', style)
    style = resolver.computed_style(document.query_selector(".x"))

    assert (style["flex-grow"], style["flex-shrink"]) == (1, 2)
    assert style["flex-basis"] == 30.0
    assert style["order"] == 2
    assert style["align-items"] == "center"
    assert style["justify-items"] == "center"


def test_z_index_math_function_rounds_half_towards_infinity():
    document, resolver = resolve('<p style="z-index: calc(1.5)">x</p>', "")
    assert resolver.computed_style(document.query_selector("p"))["z-index"] == 2


def test_css_wide_keywords():
    style = """
      .parent { color: red; margin-top: 5px }
      .initial { color: initial; margin-top: initial }
      .inherit { color: inherit; margin-top: inherit }
      .unset-color { color: unset }
      .unset-margin { margin-top: unset }
      .revert { color: revert }
    """
    document, resolver = resolve(
        '<div class="parent">'
        '<p class="initial">a</p><p class="inherit">b</p>'
        '<p class="unset-color">c</p><p class="unset-margin">d</p>'
        '<p class="revert">e</p></div>',
        style,
    )

    def computed(selector, name):
        return resolver.computed_style(document.query_selector(selector))[name]

    assert computed(".initial", "color") == values.Color(0, 0, 0)
    assert computed(".initial", "margin-top") == 0.0
    assert computed(".inherit", "color") == values.Color(255, 0, 0)
    assert computed(".inherit", "margin-top") == 5.0
    assert computed(".unset-color", "color") == values.Color(255, 0, 0)
    assert computed(".unset-margin", "margin-top") == 0.0
    # revert is treated as unset for now.
    assert computed(".revert", "color") == values.Color(255, 0, 0)


def test_custom_properties_inherit_with_raw_values():
    style = ".parent { --X: 1px }"
    document, resolver = resolve(
        '<div class="parent"><p class="child">x</p></div>', style
    )
    parent = resolver.computed_style(document.query_selector(".parent"))
    child = resolver.computed_style(document.query_selector(".child"))

    assert parent["--X"][0].source_text == "1px"
    assert child["--X"][0].source_text == "1px"


def test_computed_style_is_cached_by_element_identity():
    document, resolver = resolve("<p>x</p>")
    element = document.query_selector("p")

    assert resolver.computed_style(element) is resolver.computed_style(element)


def test_deep_tree_does_not_recurse():
    root = FakeElement("html")
    node = root
    for _ in range(100_000):
        node = FakeElement("div", node)
    resolver = css.StyleResolver(user_agent=())

    style = resolver.computed_style(node)

    assert style["display"] == "inline"
    assert style["font-size"] == 16.0


# -- Roadmap step 9b: images, gradients and the full background --------------------


def test_computed_gradients_resolve_lengths_colors_and_angles():
    document, resolver = resolve(
        "<p class='a'>x</p>",
        ".a { color: red; background-image:"
        " linear-gradient(0.25turn, currentcolor 10%, blue 2em); }",
    )
    gradient = resolver.computed_style(document.query_selector(".a"))[
        "background-image"
    ][0]
    assert isinstance(gradient, values.LinearGradient)
    assert gradient.direction == 90.0
    assert gradient.stops[0].color == values.Color(255, 0, 0)
    assert gradient.stops[0].positions == (values.Percentage(10),)
    assert gradient.stops[1].positions == (32.0,)


def test_computed_conic_gradient_resolves_angles_and_positions():
    document, resolver = resolve(
        "<p class='a'>x</p>",
        ".a { background-image:"
        " conic-gradient(from 0.5turn at right 10px bottom 2em,"
        " red 90deg, blue 50%); }",
    )
    gradient = resolver.computed_style(document.query_selector(".a"))[
        "background-image"
    ][0]
    assert isinstance(gradient, values.ConicGradient)
    assert gradient.angle == 180.0
    assert gradient.stops[0].positions == (90.0,)
    assert gradient.stops[1].positions == (values.Percentage(50),)
    x, y = gradient.position.x, gradient.position.y
    assert x == values.Calc(("sum", (values.Percentage(100.0), -10.0)))
    assert y == values.Calc(("sum", (values.Percentage(100.0), -32.0)))


def test_computed_radial_gradient_resolves_its_size():
    document, resolver = resolve(
        "<p class='a'>x</p>",
        ".a { background-image:"
        " radial-gradient(circle 2em at right 10px top 0%, red, blue); }",
    )
    gradient = resolver.computed_style(document.query_selector(".a"))[
        "background-image"
    ][0]
    assert isinstance(gradient, values.RadialGradient)
    assert gradient.shape == "circle"
    assert gradient.size == (32.0,)
    assert gradient.position == values.Position(
        values.Calc(("sum", (values.Percentage(100.0), -10.0))),
        values.Percentage(0.0),
    )


def test_computed_positions_are_offsets_from_the_top_left():
    document, resolver = resolve(
        "<p class='a'>x</p>",
        ".a { background-position: left top, right 10px bottom 2em, 50% 25%;"
        " object-position: right 10% bottom 20%; }",
    )
    style = resolver.computed_style(document.query_selector(".a"))
    assert style["background-position-x"] == (
        values.Percentage(0.0),
        values.Calc(("sum", (values.Percentage(100.0), -10.0))),
        values.Percentage(50.0),
    )
    assert style["background-position-y"] == (
        values.Percentage(0.0),
        values.Calc(("sum", (values.Percentage(100.0), -32.0))),
        values.Percentage(25.0),
    )
    assert style["object-position"] == values.Position(
        values.Percentage(90.0), values.Percentage(80.0)
    )


def test_computed_background_lists_keep_the_specified_length():
    document, resolver = resolve(
        "<p class='a'>x</p>",
        ".a { background-image: url(a), none;"
        " background-position: right 10px bottom 2em;"
        " background-size: cover, 2em 50%, auto 10%; }",
    )
    style = resolver.computed_style(document.query_selector(".a"))
    assert len(style["background-image"]) == 2
    assert len(style["background-position-x"]) == 1
    assert len(style["background-position-y"]) == 1
    assert len(style["background-size"]) == 3
    assert style["background-size"] == (
        "cover",
        (32.0, values.Percentage(50.0)),
        ("auto", values.Percentage(10.0)),
    )


def test_list_style_image_inherits_but_background_image_does_not():
    document, resolver = resolve(
        "<div class='parent'><p class='child'>x</p></div>",
        ".parent { list-style-image: linear-gradient(red, blue);"
        " background-image: url(a); }",
    )
    parent = resolver.computed_style(document.query_selector(".parent"))
    child = resolver.computed_style(document.query_selector(".child"))
    assert child["list-style-image"] == parent["list-style-image"]
    assert isinstance(child["list-style-image"], values.LinearGradient)
    assert child["background-image"] == ("none",)


# -- Step 9c: modern colors, currentcolor and color-mix() -----------------------


def test_non_srgb_color_stays_in_its_space():
    document, resolver = resolve("<p>x</p>", "p { color: oklch(50% 0.1 200 / 75%) }")
    style = resolver.computed_style(document.query_selector("p"))
    assert style["color"] == values.ColorFunction("oklch", (0.5, 0.1, 200), 0.75)


def test_non_srgb_color_inherits_into_currentcolor_users():
    document, resolver = resolve(
        "<div class='parent'><p class='child'>x</p></div>",
        ".parent { color: lab(40% 20 -30);"
        " border-color: currentcolor;"
        " box-shadow: 0 0 0 currentcolor;"
        " background-image: linear-gradient(red, currentcolor); }",
    )
    parent = resolver.computed_style(document.query_selector(".parent"))
    color = values.ColorFunction("lab", (40, 20, -30))
    assert parent["color"] == color
    assert parent["border-top-color"] == color
    assert parent["box-shadow"][0][4] == color
    assert parent["background-image"][0].stops[1].color == color


def test_color_mix_resolves_currentcolor_at_compute_time():
    document, resolver = resolve(
        "<div class='parent'><p class='child'>x</p></div>",
        ".parent { color: red }"
        ".child { color: color-mix(in srgb, currentcolor 50%, blue) }",
    )
    child = resolver.computed_style(document.query_selector(".child"))
    # The color property's currentcolor is the inherited (parent) color, and
    # a mix in srgb computes to color(srgb ...) (CSS Color 5 §11.1).
    assert child["color"] == values.ColorFunction("srgb", (0.5, 0, 0.5))


def test_color_mix_computes_to_its_interpolation_space():
    document, resolver = resolve(
        "<p>x</p>", "p { background-color: color-mix(in oklab, red, blue) }"
    )
    style = resolver.computed_style(document.query_selector("p"))
    mixed = style["background-color"]
    assert isinstance(mixed, values.ColorFunction)
    assert mixed.space == "oklab"
    assert mixed.channels[0] == pytest.approx(0.5400, abs=1e-3)


def test_modern_color_in_a_gradient_stop_and_a_shadow():
    document, resolver = resolve(
        "<p>x</p>",
        "p { background-image: linear-gradient(red, oklch(50% 0.1 200));"
        " box-shadow: 1px 2px 3px color(display-p3 1 0 0); }",
    )
    style = resolver.computed_style(document.query_selector("p"))
    assert style["background-image"][0].stops[1].color == values.ColorFunction(
        "oklch", (0.5, 0.1, 200)
    )
    assert style["box-shadow"][0][4] == values.ColorFunction("display-p3", (1, 0, 0))


def test_equal_modern_colors_share_a_computed_style():
    document, resolver = resolve(
        "<p class='a'>x</p><p class='b'>y</p>",
        "p { color: lab(50% 20 -30); background-color: color-mix(in srgb, red, blue) }",
    )
    first = resolver.computed_style(document.query_selector(".a"))
    second = resolver.computed_style(document.query_selector(".b"))
    assert first is second


def test_missing_and_zero_channels_do_not_share_a_computed_style():
    document, resolver = resolve(
        "<p class='missing'>x</p><p class='zero'>y</p>",
        ".missing { color: color(srgb none 0 0) }.zero { color: color(srgb 0 0 0) }",
    )
    missing = resolver.computed_style(document.query_selector(".missing"))
    zero = resolver.computed_style(document.query_selector(".zero"))
    assert missing is not zero
    assert missing["color"] != zero["color"]


def test_gradient_angles_take_math_functions():
    document, resolver = resolve(
        "<p>x</p>",
        "p { background-image:"
        " linear-gradient(calc(45deg + 10deg), red, blue),"
        " conic-gradient(from calc(10deg * 2) at center, red, blue); }",
    )
    images = resolver.computed_style(document.query_selector("p"))["background-image"]
    assert images[0].direction == pytest.approx(55)
    assert images[1].angle == pytest.approx(20)


# -- Roadmap step 9e: transitions and animations --------------------------------


def test_times_compute_to_seconds():
    document, resolver = resolve(
        "<p>x</p>",
        "p { transition-duration: calc(1s + 200ms), 250ms; animation-delay: -1.5s; }",
    )
    style = resolver.computed_style(document.query_selector("p"))
    assert style["transition-duration"] == (1.2, 0.25)
    assert style["animation-delay"] == (-1.5,)


def test_time_math_clamps_to_the_duration_range():
    document, resolver = resolve(
        "<p>x</p>", "p { transition-duration: calc(-1s), max(200ms, 1s); }"
    )
    style = resolver.computed_style(document.query_selector("p"))
    assert style["transition-duration"] == (0.0, 1.0)


def test_time_lists_keep_their_specified_length_and_do_not_inherit():
    document, resolver = resolve(
        "<div><p>x</p></div>",
        "div { transition-duration: 1s, 2s; animation-name: a, b; }",
    )
    parent = resolver.computed_style(document.query_selector("div"))
    child = resolver.computed_style(document.query_selector("p"))
    assert parent["transition-duration"] == (1.0, 2.0)
    assert parent["animation-name"] == ("a", "b")
    assert child["transition-duration"] == (0.0,)
    assert child["animation-name"] == (None,)


def test_easing_functions_compute_as_specified():
    document, resolver = resolve(
        "<p>x</p>",
        "p { transition-timing-function: ease, step-end,"
        " cubic-bezier(0.1, 0.2, 0.8, 0.9), steps(2, jump-none),"
        " linear(0, 0.5 25% 75%, 1); }",
    )
    style = resolver.computed_style(document.query_selector("p"))
    assert style["transition-timing-function"] == (
        "ease",
        values.Steps(1, "end"),
        values.CubicBezier(0.1, 0.2, 0.8, 0.9),
        values.Steps(2, "jump-none"),
        values.LinearEasing(((0.0, None), (0.5, 25.0), (0.5, 75.0), (1.0, None))),
    )


def test_animation_iteration_count_math_rounds_and_clamps():
    document, resolver = resolve(
        "<p>x</p>",
        "p { animation-iteration-count: calc(5 / 2), calc(-1), infinite; }",
    )
    style = resolver.computed_style(document.query_selector("p"))
    assert style["animation-iteration-count"] == (2.5, 0.0, "infinite")


def test_animation_duration_auto_stays_a_keyword():
    document, resolver = resolve("<p>x</p>", "p { animation-duration: auto, 2s; }")
    style = resolver.computed_style(document.query_selector("p"))
    assert style["animation-duration"] == ("auto", 2.0)


def test_the_new_values_are_hashable_and_shared_by_equal_elements():
    document, resolver = resolve(
        "<div><p>a</p><p>b</p></div>",
        "p { transition-duration: calc(1s + 200ms);"
        " transition-timing-function: steps(2, start);"
        " animation-name: slide; animation-delay: 1s; }",
    )
    first, second = document.query_selector_all("p")
    one = resolver.computed_style(first)
    other = resolver.computed_style(second)
    assert one is other
    assert hash(one["transition-timing-function"][0]) == hash(values.Steps(2, "start"))


def test_grid_computed_values_and_sharing():
    document, resolver = resolve(
        "<div class=a><p>1</p><p>2</p></div>",
        "p { font-size: 16px;"
        " grid-template-columns: [a] 2em calc(1em + 10%) repeat(calc(1 + 1), 10px) -0fr calc(-2fr);"
        " grid-template-rows: subgrid repeat(calc(1 + 2), [x]);"
        " grid-template-areas: 'a  a' 'b  ..';"
        " grid-auto-columns: minmax(1em, 1fr) fit-content(2em);"
        " grid-auto-flow: row dense;"
        " grid-row-start: calc(0);"
        " grid-row-end: span calc(0);"
        " grid-column-start: span calc(0) foo; }",
    )
    first, second = document.query_selector_all("p")
    one = resolver.computed_style(first)
    other = resolver.computed_style(second)
    assert one is other

    cols = one["grid-template-columns"]
    assert cols.tracks[0] == 32.0
    assert isinstance(cols.tracks[1], values.Calc)
    assert cols.tracks[2] == values.TrackRepeat(
        2, values.GridTrackList(((), ()), (10.0,))
    )
    assert cols.tracks[3] == values.Flex(0.0)
    assert cols.tracks[4] == values.Flex(0.0)
    assert str(cols.tracks[3].value) == "0.0"

    rows = one["grid-template-rows"]
    assert rows == values.GridSubgrid((values.TrackRepeat(3, (("x",),)),))
    assert one["grid-template-areas"] == ("a a", "b .")
    assert one["grid-auto-columns"] == (
        values.TrackMinMax(16.0, values.Flex(1.0)),
        values.TrackFitContent(32.0),
    )
    assert one["grid-auto-flow"] == "dense"
    assert one["grid-row-start"] == values.GridLine(False, 1, None)
    assert one["grid-row-end"] == values.GridLine(True, 1, None)
    assert one["grid-column-start"] == values.GridLine(True, None, "foo")
    assert hash(cols) == hash(other["grid-template-columns"])
    assert hash(rows) == hash(other["grid-template-rows"])
    assert hash(one["grid-row-start"]) == hash(values.GridLine(False, 1, None))


@pytest.mark.parametrize(
    ("writing_mode", "direction", "bs", "be", "is_", "ie", "inline_dim", "block_dim"),
    [
        ("horizontal-tb", "ltr", "top", "bottom", "left", "right", "width", "height"),
        ("horizontal-tb", "rtl", "top", "bottom", "right", "left", "width", "height"),
        ("vertical-rl", "ltr", "right", "left", "top", "bottom", "height", "width"),
        ("vertical-rl", "rtl", "right", "left", "bottom", "top", "height", "width"),
        ("sideways-rl", "ltr", "right", "left", "top", "bottom", "height", "width"),
        ("sideways-rl", "rtl", "right", "left", "bottom", "top", "height", "width"),
        ("vertical-lr", "ltr", "left", "right", "top", "bottom", "height", "width"),
        ("vertical-lr", "rtl", "left", "right", "bottom", "top", "height", "width"),
        ("sideways-lr", "ltr", "left", "right", "bottom", "top", "height", "width"),
        ("sideways-lr", "rtl", "left", "right", "top", "bottom", "height", "width"),
    ],
)
def test_logical_mapping_across_all_writing_modes(
    writing_mode, direction, bs, be, is_, ie, inline_dim, block_dim
):
    document = parse("<!DOCTYPE html><html><body><div></div></body></html>")
    sheet = css.parse_stylesheet(
        f"""
        div {{
            writing-mode: {writing_mode};
            direction: {direction};
            inline-size: 11px;
            block-size: 22px;
            min-inline-size: 3px;
            min-block-size: 4px;
            max-inline-size: 55px;
            max-block-size: 66px;
            margin-block-start: 1px;
            margin-block-end: 2px;
            margin-inline-start: 3px;
            margin-inline-end: 4px;
            padding-block-start: 5px;
            padding-block-end: 6px;
            padding-inline-start: 7px;
            padding-inline-end: 8px;
            inset-block-start: 9px;
            inset-block-end: 10px;
            inset-inline-start: 11px;
            inset-inline-end: 12px;
            border-block-start: 1px solid red;
            border-block-end: 2px dashed blue;
            border-inline-start: 3px dotted green;
            border-inline-end: 4px double black;
            border-start-start-radius: 1px;
            border-start-end-radius: 2px;
            border-end-start-radius: 3px;
            border-end-end-radius: 4px;
        }}
        """
    )
    style = css.StyleResolver(user_agent=(), author=sheet).computed_style(
        document.query_selector("div")
    )
    assert style[inline_dim] == 11.0
    assert style["inline-size"] == 11.0
    assert style[block_dim] == 22.0
    assert style["block-size"] == 22.0
    assert style[f"min-{inline_dim}"] == 3.0
    assert style[f"min-{block_dim}"] == 4.0
    assert style[f"max-{inline_dim}"] == 55.0
    assert style[f"max-{block_dim}"] == 66.0

    assert style[f"margin-{bs}"] == 1.0
    assert style[f"margin-{be}"] == 2.0
    assert style[f"margin-{is_}"] == 3.0
    assert style[f"margin-{ie}"] == 4.0
    assert style["margin-inline-start"] == 3.0

    assert style[f"padding-{bs}"] == 5.0
    assert style[f"padding-{be}"] == 6.0
    assert style[f"padding-{is_}"] == 7.0
    assert style[f"padding-{ie}"] == 8.0

    assert style[bs] == 9.0
    assert style[be] == 10.0
    assert style[is_] == 11.0
    assert style[ie] == 12.0

    assert style[f"border-{bs}-width"] == 1.0
    assert style[f"border-{be}-style"] == "dashed"
    assert style[f"border-{is_}-color"] == values.Color(0.0, 128.0, 0.0, 1.0)
    assert style[f"border-{ie}-width"] == 4.0
    assert style["border-inline-start-width"] == 3.0

    l2p = css.properties.LOGICAL_TO_PHYSICAL[(writing_mode, direction)]
    assert style[l2p["border-start-start-radius"]] == (1.0, 1.0)
    assert style[l2p["border-start-end-radius"]] == (2.0, 2.0)
    assert style[l2p["border-end-start-radius"]] == (3.0, 3.0)
    assert style[l2p["border-end-end-radius"]] == (4.0, 4.0)


def test_logical_and_physical_cascade_order_and_inherit():
    document = parse(
        "<!DOCTYPE html><html><body>"
        '<div class="ltr"><p class="p"></p></div>'
        '<div class="rtl"><p class="p"></p></div>'
        "</body></html>"
    )
    sheet = css.parse_stylesheet(
        """
        div.ltr { direction: ltr; margin-inline-start: 15px; }
        div.rtl { direction: rtl; margin-inline-start: 15px; }
        p.p {
            margin-inline-start: 1px;
            margin-left: 2px;
            margin-inline-end: 3px;
        }
        """
    )
    resolver = css.StyleResolver(user_agent=(), author=sheet)
    ltr_p, rtl_p = document.query_selector_all("p")
    ltr_style = resolver.computed_style(ltr_p)
    rtl_style = resolver.computed_style(rtl_p)

    # LTR: margin-inline-start -> margin-left, beaten by later margin-left: 2px.
    assert ltr_style["margin-left"] == 2.0
    assert ltr_style["margin-inline-start"] == 2.0
    assert ltr_style["margin-right"] == 3.0
    assert ltr_style["margin-inline-end"] == 3.0

    # RTL: margin-inline-end -> margin-left, beats earlier margin-left: 2px.
    assert rtl_style["margin-left"] == 3.0
    assert rtl_style["margin-inline-end"] == 3.0
    assert rtl_style["margin-right"] == 1.0
    assert rtl_style["margin-inline-start"] == 1.0
    # Elements with identical rules but different inherited direction do not share.
    assert ltr_style is not rtl_style


def test_logical_inherit_reads_parents_logical_property():
    document = parse(
        "<!DOCTYPE html><html><body>"
        '<div class="parent"><p class="child"></p></div>'
        "</body></html>"
    )
    sheet = css.parse_stylesheet(
        """
        .parent { direction: ltr; margin-inline-start: 20px; margin-right: 99px; }
        .child { direction: rtl; margin-inline-start: inherit; }
        """
    )
    resolver = css.StyleResolver(user_agent=(), author=sheet)
    child = resolver.computed_style(document.query_selector(".child"))
    # Child is rtl so margin-inline-start maps to margin-right, but `inherit`
    # inherits the parent's margin-inline-start (20px), not parent's margin-right.
    assert child["margin-inline-start"] == 20.0
    assert child["margin-right"] == 20.0


def test_logical_var_and_border_width_zeroing():
    document = parse("<!DOCTYPE html><html><body><div></div></body></html>")
    sheet = css.parse_stylesheet(
        """
        div {
            --m: 12px 24px;
            --dir: rtl;
            direction: var(--dir);
            margin-inline: var(--m);
            border-inline-start-width: 5px;
            border-right-style: solid;
            border-inline-end-width: 5px;
            border-inline-end-style: none;
        }
        """
    )
    style = css.StyleResolver(user_agent=(), author=sheet).computed_style(
        document.query_selector("div")
    )
    assert style["margin-right"] == 12.0
    assert style["margin-left"] == 24.0
    # border-right-style: solid + border-inline-start-width (rtl -> right): 5px.
    assert style["border-right-width"] == 5.0
    assert style["border-inline-start-width"] == 5.0
    # border-inline-end-style: none zeroes border-left-width.
    assert style["border-left-width"] == 0.0
    assert style["border-inline-end-width"] == 0.0


def test_user_agent_rtl_list_gets_right_padding():
    document = parse("<!DOCTYPE html><html><body><ul><li>x</li></ul></body></html>")
    sheet = css.parse_stylesheet("ul { direction: rtl; }")
    style = css.StyleResolver(author=sheet).computed_style(
        document.query_selector("ul")
    )
    assert style["padding-right"] == 40.0
    assert style["padding-left"] == 0.0
    assert style["padding-inline-start"] == 40.0


def test_9h_computed_values_and_font_reset():
    document = parse(
        "<!DOCTYPE html><html><body>"
        '<div id="a" data-x="hi"><span id="b">x</span></div>'
        '<p id="c"></p><p id="d"></p>'
        "</body></html>"
    )
    sheet = css.parse_stylesheet(
        """
        #a {
            color: rgb(10, 20, 30);
            filter: blur() brightness(50%) grayscale(200%) hue-rotate(1turn) drop-shadow(1em 2px);
            backdrop-filter: opacity(150%) saturate(200%) blur(calc(1px + 1em));
            counter-reset: sec reversed(item);
            counter-increment: sec calc(1.4 + 0.1);
            counter-set: item -2;
            font-kerning: none;
            font-variant-numeric: tabular-nums;
            font-palette: --brand;
            font-synthesis-weight: none;
            font-feature-settings: "smcp" on, "liga" off, "smcp" calc(1 + 1);
            font-variation-settings: "wght" 700, "opsz" 16, "wght" 500;
            font-size-adjust: cap-height calc(0.25 + 0.25);
            font-language-override: "normal";
        }
        #b {
            font: 12px serif;
        }
        #a::before {
            content: counter(sec) url(a.png) / attr(data-x) counter(sec);
        }
        #c { list-style-type: "disc"; }
        #d { list-style-type: disc; }
        """
    )
    resolver = css.StyleResolver(user_agent=(), author=sheet)
    a = resolver.computed_style(document.query_selector("#a"))
    assert a["filter"] == (
        values.FilterFunction("blur", (0.0,)),
        values.FilterFunction("brightness", (0.5,)),
        values.FilterFunction("grayscale", (1.0,)),
        values.FilterFunction("hue-rotate", (360.0,)),
        values.FilterFunction(
            "drop-shadow", (16.0, 2.0, 0.0, values.Color(10.0, 20.0, 30.0, 1.0))
        ),
    )
    assert a["backdrop-filter"] == (
        values.FilterFunction("opacity", (1.0,)),
        values.FilterFunction("saturate", (2.0,)),
        values.FilterFunction("blur", (17.0,)),
    )
    assert a["counter-reset"] == (("sec", 0, False), ("item", None, True))
    assert a["counter-increment"] == (("sec", 2),)
    assert a["counter-set"] == (("item", -2),)
    assert a["font-feature-settings"] == (("liga", 0), ("smcp", 2))
    assert a["font-variation-settings"] == (("opsz", 16.0), ("wght", 500.0))
    assert a["font-size-adjust"] == ("cap-height", 0.5)
    assert a["font-language-override"] == ("normal",)

    # font shorthand resets font-kerning, font-variant-numeric, etc.,
    # but does NOT reset font-palette or font-synthesis-weight.
    b = resolver.computed_style(document.query_selector("#b"))
    assert b["font-kerning"] == "auto"
    assert b["font-variant-numeric"] == "normal"
    assert b["font-feature-settings"] == "normal"
    assert b["font-palette"] == "--brand"
    assert b["font-synthesis-weight"] == "none"

    before = resolver.computed_style(document.query_selector("#a"), "::before")
    assert before["content"] == values.ContentWithAlt(
        (values.CounterValue("sec", "decimal"), values.URL("a.png")),
        ("hi", values.CounterValue("sec", "decimal")),
    )

    # Style interner keeps distinct types/arguments separate.
    c = resolver.computed_style(document.query_selector("#c"))
    d = resolver.computed_style(document.query_selector("#d"))
    assert c is not d
    assert c["list-style-type"] == values.MarkerString("disc")
    assert d["list-style-type"] == "disc"


def test_9h_interner_distinguishes_filter_and_font_language_override():
    document = parse(
        "<!DOCTYPE html><html><body>"
        '<p id="p1"></p><p id="p2"></p><p id="p3"></p><p id="p4"></p>'
        "</body></html>"
    )
    sheet = css.parse_stylesheet(
        """
        #p1 { filter: blur(1px); font-language-override: normal; }
        #p2 { filter: blur(2px); font-language-override: "normal"; }
        #p3 { filter: brightness(0); }
        #p4 { filter: brightness(-0.0); }
        """
    )
    resolver = css.StyleResolver(user_agent=(), author=sheet)
    p1 = resolver.computed_style(document.query_selector("#p1"))
    p2 = resolver.computed_style(document.query_selector("#p2"))
    p3 = resolver.computed_style(document.query_selector("#p3"))
    p4 = resolver.computed_style(document.query_selector("#p4"))
    assert p1 is not p2
    assert p1["font-language-override"] == "normal"
    assert p2["font-language-override"] == ("normal",)
    assert p3["filter"] != p4["filter"] or p3["filter"][0].arguments[0] == 0.0


def test_9i_computed_values_and_interner():
    document = parse(
        "<!DOCTYPE html><html><body>"
        '<div id="parent">'
        '<p id="p1"></p><p id="p2"></p><p id="p3"></p><p id="p4"></p>'
        "</div></body></html>"
    )
    sheet = css.parse_stylesheet(
        """
        #parent {
            scrollbar-color: rgb(1, 2, 3) rgb(4, 5, 6);
            text-orientation: upright;
        }
        #p1 {
            clip-path: rect(10px 20% auto 5px);
            shape-image-threshold: 2.5;
            overflow-clip-margin: border-box calc(-5px);
        }
        #p2 {
            clip-path: rect(10px 20% auto 6px);
        }
        #p3 {
            clip-path: xywh(10% 20% 30% 40% round 0px);
        }
        #p4 {
            clip-path: circle(at bottom right);
            shape-outside: ellipse(1em 2em at center);
            font-size: 10px;
        }
        """
    )
    resolver = css.StyleResolver(user_agent=(), author=sheet)
    p1 = resolver.computed_style(document.query_selector("#p1"))
    p2 = resolver.computed_style(document.query_selector("#p2"))
    p3 = resolver.computed_style(document.query_selector("#p3"))
    p4 = resolver.computed_style(document.query_selector("#p4"))

    # Sibling interner: differing in one shape argument produces distinct styles.
    assert p1 is not p2
    assert p1["clip-path"] != p2["clip-path"]

    # Inherited scrollbar-color & text-orientation.
    assert p1["scrollbar-color"] == values.ScrollbarColor(
        values.Color(1, 2, 3, 1.0), values.Color(4, 5, 6, 1.0)
    )
    assert p1["text-orientation"] == "upright"

    # Clamping.
    assert p1["shape-image-threshold"] == 1.0
    assert p1["overflow-clip-margin"] == values.OverflowClipMargin("border-box", 0.0)

    # rect() and xywh() compute to InsetShape.
    assert isinstance(p1["clip-path"], values.InsetShape)
    assert p1["clip-path"].top == 10.0
    assert p1["clip-path"].right == values.Percentage(80.0)
    assert p1["clip-path"].bottom == values.Percentage(0.0)
    assert p1["clip-path"].left == 5.0

    assert p3["clip-path"] == values.InsetShape(
        values.Percentage(20.0),
        values.Percentage(60.0),
        values.Percentage(40.0),
        values.Percentage(10.0),
        None,
    )

    # circle() / ellipse() positions and lengths.
    assert p4["clip-path"] == values.CircleShape(
        "closest-side",
        values.Position(values.Percentage(100.0), values.Percentage(100.0)),
    )
    assert p4["shape-outside"] == values.EllipseShape(
        10.0,
        20.0,
        values.Position(values.Percentage(50.0), values.Percentage(50.0)),
    )


def _style_of_t(html, style):
    document, resolver = resolve(html, style)
    return resolver.computed_style(document.query_selector("#t"))


@pytest.mark.parametrize(
    ("declarations", "expected"),
    [
        # CSS Overflow 3 section 3.1: visible computes to auto when the
        # other axis is scrollable (hidden, scroll or auto).
        ("overflow-x: visible; overflow-y: hidden", ("auto", "hidden")),
        ("overflow-x: scroll", ("scroll", "auto")),
        ("overflow: visible auto", ("auto", "auto")),
        # clip is not scrollable and never changes: one axis clip and the
        # other scrollable is a single-axis scroll container.
        ("overflow-x: clip; overflow-y: scroll", ("clip", "scroll")),
        ("overflow-x: visible; overflow-y: clip", ("visible", "clip")),
        ("overflow: visible", ("visible", "visible")),
        ("overflow: clip", ("clip", "clip")),
        # The logical properties take part through their physical axes.
        ("writing-mode: vertical-rl; overflow-block: hidden", ("hidden", "auto")),
        ("overflow-inline: auto", ("auto", "auto")),
    ],
)
def test_overflow_visible_computes_to_auto_beside_a_scrollable_axis(
    declarations, expected
):
    style = _style_of_t('<div id="t"></div>', f"#t {{ {declarations} }}")
    assert (style["overflow-x"], style["overflow-y"]) == expected
    if "vertical" in declarations:
        assert style["overflow-block"] == "hidden"
        assert style["overflow-inline"] == "auto"
    else:
        assert style["overflow-inline"] == style["overflow-x"]
        assert style["overflow-block"] == style["overflow-y"]


def test_overflow_fixup_on_an_inherited_value():
    # inherit takes the parent's computed overflow-x, already fixed up to
    # auto beside the parent's scroll, and that auto is scrollable, so the
    # child's own visible overflow-y computes to auto as well.
    style = _style_of_t(
        '<div id="p"><span id="t"></span></div>',
        "#p { overflow-y: scroll } #t { overflow-x: inherit; overflow-y: visible }",
    )
    assert (style["overflow-x"], style["overflow-y"]) == ("auto", "auto")


@pytest.mark.parametrize(
    "container_display", ["flex", "inline-flex", "grid", "inline-grid"]
)
@pytest.mark.parametrize(
    ("child_display", "expected"),
    [
        ("inline", "block"),
        ("inline-block", "block"),
        ("inline-flex", "flex"),
        ("inline-grid", "grid"),
        ("inline-table", "table"),
    ],
)
def test_flex_and_grid_children_blockify(container_display, child_display, expected):
    style = _style_of_t(
        '<div id="c"><span id="t">x</span></div>',
        f"#c {{ display: {container_display}; }} #t {{ display: {child_display}; }}",
    )
    assert style["display"] == expected


def test_flex_and_grid_contents_preserves_and_blockifies_descendants():
    html = (
        '<div id="flex"><div id="c1" style="display:contents">'
        '<div id="c2" style="display:contents"><span id="s1">a</span></div>'
        "</div></div>"
        '<div id="blk"><div id="c3" style="display:contents">'
        '<span id="s2">b</span></div></div>'
    )
    document, resolver = resolve(
        html,
        "#flex { display: flex; } #blk { display: block; }",
    )
    c1 = resolver.computed_style(document.query_selector("#c1"))
    c3 = resolver.computed_style(document.query_selector("#c3"))
    s1 = resolver.computed_style(document.query_selector("#s1"))
    s2 = resolver.computed_style(document.query_selector("#s2"))
    assert c1["display"] == "contents"
    assert c3["display"] == "contents"
    assert c1 is not c3
    assert s1["display"] == "block"
    assert s2["display"] == "inline"


def test_flex_pseudo_elements_blockify_and_none_contents_do_not():
    html = (
        '<div id="flex">'
        '<span id="none">x</span>'
        '<span id="contents"><em id="inner">y</em></span>'
        "</div>"
        '<div id="blk"><span id="bspan">z</span></div>'
    )
    document, resolver = resolve(
        html,
        "#flex { display: flex; }"
        "#flex::before { content: 'a'; display: inline; }"
        "#flex::after { content: 'b'; display: inline-flex; }"
        "#none { display: none; }"
        "#contents { display: contents; }"
        "#contents::before { content: 'c'; display: inline-block; }"
        "#blk { display: block; }",
    )
    assert (
        resolver.computed_style(document.query_selector("#none"))["display"] == "none"
    )
    assert (
        resolver.computed_style(document.query_selector("#contents"))["display"]
        == "contents"
    )
    assert (
        resolver.computed_style(document.query_selector("#inner"))["display"] == "block"
    )
    assert (
        resolver.computed_style(document.query_selector("#flex"), "::before")["display"]
        == "block"
    )
    assert (
        resolver.computed_style(document.query_selector("#flex"), "::after")["display"]
        == "flex"
    )
    assert (
        resolver.computed_style(document.query_selector("#contents"), "::before")[
            "display"
        ]
        == "block"
    )
    assert (
        resolver.computed_style(document.query_selector("#bspan"))["display"]
        == "inline"
    )


# -- HTML 15.3.8: th centres unless the parent's text-align was set -----------------


def _th_align(html, selector="th", **kwargs):
    from fastenough import dom

    document = dom.parse(html)
    resolver = css.StyleResolver(**kwargs)
    return resolver.computed_style(document.query_selector(selector))["text-align"]


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ("<table><tr><th>x", "center"),
        ("<table><tr align=left><th>x", "-webkit-left"),
        ('<table style="text-align:right"><tr><th>x', "right"),
        ("<table><tbody align=right><tr><th>x", "-webkit-right"),
        ('<table><tr style="text-align:start"><th>x', "center"),
        ("<table><tr><th align=right>x", "-webkit-right"),
        ('<table><tr><th style="text-align:left">x', "left"),
        (
            '<table><tr style="text-align:right"><th style="text-align:inherit">x',
            "right",
        ),
        ('<table><tr style="text-align:right"><th style="text-align:unset">x', "right"),
        ("<table><tr><th style='text-align:unset'>x", "start"),
        ("<table><tr><td>x", "start"),
    ],
)
def test_th_text_align(html, expected):
    assert _th_align(html, "th, td") == expected


def test_author_th_rules():
    from fastenough import dom

    for text, expected in [
        ("th { text-align: left }", "left"),
        ("th { text-align: revert }", "center"),
    ]:
        document = dom.parse("<table><tr><th>x")
        resolver = css.StyleResolver(author=css.parse_stylesheet(text))
        style = resolver.computed_style(document.query_selector("th"))
        assert style["text-align"] == expected


def test_th_pseudo_element_inherits_from_th():
    from fastenough import dom

    document = dom.parse("<table><tr><th>x")
    resolver = css.StyleResolver(
        author=css.parse_stylesheet("th::before { content: 'a' }")
    )
    th = document.query_selector("th")
    assert resolver.computed_style(th, "::before")["text-align"] == "center"


def test_th_without_a_parent_style_centres():
    from fastenough.css import properties

    context = properties.ComputeContext({}, None, 16.0, (800.0, 600.0), True)
    prop = properties.LONGHANDS["text-align"]
    assert prop.compute(properties.INTERNAL_TH_CENTER, context) == "center"


def test_th_and_td_do_not_share_computed_styles():
    from fastenough import dom

    document = dom.parse(
        "<table><tr align=right><th id=a>x<td id=b>y</tr>"
        "<tr><th id=c>x<td id=d>y</table>"
    )
    resolver = css.StyleResolver()
    values = [
        resolver.computed_style(document.query_selector("#" + i))["text-align"]
        for i in "abcd"
    ]
    assert values == ["-webkit-right", "-webkit-right", "center", "start"]


def test_th_stays_start_without_a_user_agent_sheet():
    assert _th_align("<table><tr><th>x", user_agent=()) == "start"


def test_th_parent_computed_from_match_parent_is_compared_by_computed_value():
    # The tr computes to left, which is not the initial value.
    html = '<table><tr style="text-align:match-parent"><th>x'
    assert _th_align(html) == "left"


@pytest.mark.parametrize(
    ("parent", "expected"),
    [
        ("", "left"),
        ("direction:rtl", "right"),
        ("text-align:end", "right"),
        ("text-align:end;direction:rtl", "left"),
        ("text-align:center", "center"),
        ("text-align:right", "right"),
        ("text-align:justify;direction:rtl", "justify"),
    ],
)
def test_match_parent_resolves_against_the_parent(parent, expected):
    # li has text-align: match-parent in the user-agent sheet. Its own
    # direction does not matter, and its children inherit the result.
    html = f'<ul style="{parent}"><li style="direction:ltr"><p>x'
    assert _th_align(html, "li") == expected
    assert _th_align(html, "p") == expected


def test_match_parent_on_the_root_computes_to_start():
    html = '<html style="text-align:match-parent;direction:rtl"><p>x'
    assert _th_align(html, "html") == "start"


@pytest.mark.parametrize("keyword", ["-internal-th-center", "-internal-table-align"])
def test_internal_keyword_is_rejected_outside_user_agent_sheets(keyword):
    from fastenough import dom
    from fastenough.css import properties, supports

    assert properties.parse_declaration("text-align", keyword) is None
    assert properties.declaration_status("text-align", keyword) == "invalid value"
    assert not supports.supports("text-align", keyword)
    assert not supports.supports(f"(text-align: {keyword})")

    sheet = css.parse_stylesheet(f"p {{ text-align: {keyword} }}")
    assert sheet.rules[0].longhands == ()
    user = css.parse_stylesheet(
        f"p {{ text-align: {keyword} }}", css.stylesheet.Origin.USER
    )
    assert user.rules[0].longhands == ()
    supports_sheet = css.parse_stylesheet(
        f"@supports (text-align: {keyword}) {{ p {{ color: red }} }}"
    )
    # The @supports condition is false, so the block never applies.
    document = dom.parse("<p>x")
    resolver = css.StyleResolver(author=supports_sheet)
    p = document.query_selector("p")
    assert (
        resolver.computed_style(p)["color"]
        == css.StyleResolver().computed_style(p)["color"]
    )

    document = dom.parse(f'<table><tr><th style="text-align:{keyword}">x')
    th = document.query_selector("th")
    assert css.StyleResolver().computed_style(th)["text-align"] == "center"
    document = dom.parse(f'<table><tr align=left><th style="text-align:{keyword}">x')
    th = document.query_selector("th")
    assert css.StyleResolver().computed_style(th)["text-align"] == "-webkit-left"


def test_th_serializes_as_an_ordinary_value():
    from fastenough import dom

    document = dom.parse("<table><tr><th>x")
    th = document.query_selector("th")
    style = css.StyleResolver().computed_style(th)
    assert serialize.serialize_computed("text-align", style["text-align"]) == "center"


def test_user_agent_sheet_round_trips_with_the_keyword():
    text = serialize.serialize_stylesheet(css.default_stylesheet())
    assert "text-align: -internal-th-center" in text
    again = css.parse_stylesheet(text, css.stylesheet.Origin.USER_AGENT)
    assert serialize.serialize_stylesheet(again) == text


# -- Step 11a: the remaining length units -------------------------------------


def _styles(html, style, **kwargs):
    document, resolver = resolve(html, style, viewport=(800, 600), **kwargs)
    return lambda selector: resolver.computed_style(document.query_selector(selector))


@pytest.mark.parametrize("prefix", ["", "s", "l", "d"])
@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        ("vw", 80.0),
        ("vh", 60.0),
        ("vi", 80.0),
        ("vb", 60.0),
        ("vmin", 60.0),
        ("vmax", 80.0),
    ],
)
def test_the_small_large_and_dynamic_viewport_units(prefix, unit, expected):
    # There is no moving browser toolbar, so all four forms are the viewport.
    text = f"width: 10{prefix}{unit}"
    assert css.supports.supports("width", f"10{prefix}{unit}")
    assert _styles("<p>x</p>", f"p {{ {text} }}")("p")["width"] == expected


@pytest.mark.parametrize("mode", ["vertical-rl", "vertical-lr", "sideways-rl"])
def test_vi_and_vb_follow_the_elements_writing_mode(mode):
    style = _styles(
        "<div><p>x</p></div>",
        # Also in the properties computed before the others.
        f"div {{ writing-mode: {mode} }} p {{ width: 10vi; height: 10vb; "
        "font-size: 1vi; line-height: 1vb }",
    )("p")
    assert (style["width"], style["height"]) == (60.0, 80.0)
    assert (style["font-size"], style["line-height"]) == (6.0, 8.0)


@pytest.mark.parametrize(
    ("unit", "factor"),
    # The fallbacks for absent font metrics: ascent 0.8em, ideograph 1em.
    [("ex", 0.5), ("ch", 0.5), ("cap", 0.8), ("ic", 1.0)],
)
def test_font_relative_units_without_metrics(unit, factor):
    at = _styles(
        "<p>x</p>",
        f"html {{ font-size: 20px }} p {{ font-size: 10px; width: 10{unit}; "
        f"height: 10r{unit} }}",
    )
    assert at("p")["width"] == 100.0 * factor
    assert at("p")["height"] == 200.0 * factor


@pytest.mark.parametrize(
    ("line_height", "pixels"),
    [("normal", 12.0), ("2", 20.0), ("17px", 17.0), ("150%", 15.0)],
)
def test_lh_is_the_used_line_height(line_height, pixels):
    at = _styles(
        "<p>x</p>",
        f"p {{ font-size: 10px; line-height: {line_height}; width: 2lh }}",
    )
    assert at("p")["width"] == 2 * pixels


def test_lh_in_the_font_properties_refers_to_the_parent():
    at = _styles(
        "<div><p>x</p></div>",
        "div { font-size: 10px; line-height: 3 } "
        "p { font-size: 1lh; line-height: 2lh; width: 1lh }",
    )
    assert at("p")["font-size"] == 30.0
    assert at("p")["line-height"] == 60.0
    assert at("p")["width"] == 60.0


def test_lh_and_rlh_on_the_root_start_from_the_initial_values():
    at = _styles(
        "<p>x</p>",
        "html { font-size: 2lh; line-height: 2rlh; width: 1rlh; height: 1lh }"
        " p { width: 1rlh; line-height: 1px }",
    )
    # 2 * (16px * 1.2), then 2 * the initial line height again.
    assert at("html")["font-size"] == 38.4
    assert at("html")["line-height"] == 38.4
    assert at("html")["width"] == at("html")["height"] == 38.4
    assert at("p")["width"] == 38.4


def test_rem_on_the_root_element_is_its_own_font_size_outside_font_size():
    at = _styles(
        "<p>x</p>",
        "html { font-size: 2rem; margin-left: 1rem; line-height: 2rem }"
        " p { margin-left: 1rem }",
    )
    assert at("html")["font-size"] == 32.0
    assert at("html")["margin-left"] == 32.0
    assert at("html")["line-height"] == 64.0
    assert at("p")["margin-left"] == 32.0


def test_lh_does_not_share_styles_between_different_parents_or_roots():
    document, resolver = resolve(
        "<div class=a><p>x</p></div><div class=b><p>x</p></div>",
        ".a { line-height: 20px } .b { line-height: 30px } p { width: 1lh }",
    )
    widths = [
        resolver.computed_style(p)["width"] for p in document.query_selector_all("p")
    ]
    assert widths == [20.0, 30.0]

    sheet = css.parse_stylesheet("p { width: 1rlh } .tall { line-height: 50px }")
    resolver = css.StyleResolver(author=sheet)
    first = parse("<html><body><p>x</p>")
    second = parse("<html class=tall><body><p>x</p>")
    assert resolver.computed_style(first.query_selector("p"))["width"] == 19.2
    assert resolver.computed_style(second.query_selector("p"))["width"] == 50.0


def test_lh_on_a_pseudo_element_and_through_var():
    document, resolver = resolve(
        "<p>x</p>",
        "p { line-height: 25px; --h: 2lh; width: var(--h) }"
        " p::before { content: 'a'; width: 1lh }",
    )
    element = document.query_selector("p")
    assert resolver.computed_style(element)["width"] == 50.0
    assert resolver.computed_style(element, "::before")["width"] == 25.0


@pytest.mark.parametrize(
    "value",
    ["1xvw", "1svx", "1rvw"],
)
def test_unknown_units_stay_invalid(value):
    assert not css.supports.supports("width", value)


@pytest.mark.parametrize(
    "value",
    ["1cqw", "1cqh", "1cqi", "1cqb", "1cqmin", "1cqmax"],
)
def test_container_units_are_supported(value):
    assert css.supports.supports("width", value)


def test_the_new_units_serialize_as_written():
    for text in ("1.5lvmax", "2rlh", "3dvi"):
        rule = css.parse_stylesheet(f"p {{ width: {text.upper()} }}").rules[0]
        assert f"width: {text};" in serialize.serialize_rule(rule)


_CURRENTCOLOR_INITIAL_PROPS = (
    "border-top-color",
    "border-right-color",
    "border-bottom-color",
    "border-left-color",
    "border-block-start-color",
    "border-block-end-color",
    "border-inline-start-color",
    "border-inline-end-color",
    "outline-color",
    "text-decoration-color",
)


def test_fast_path_recomputes_currentcolor_initial_values():
    doc = parse(
        "<!doctype html>"
        "<div style='color:red'>"
        "<span id=s>x</span>"
        "<p id=p style='margin:0'>y</p>"
        "<span id=b style='color:blue'><i id=i>z</i></span>"
        "</div>"
        "<ul><li id=li style='color:purple'>item</li></ul>"
    )
    sheet = css.parse_stylesheet("p::before { content: 'hi' }")
    resolver = css.StyleResolver(author=[*css.document_stylesheets(doc), sheet])
    red = values.Color(255, 0, 0)
    blue = values.Color(0, 0, 255)
    purple = values.Color(128, 0, 128)

    s_style = resolver.computed_style(doc.query_selector("#s"))
    p_style = resolver.computed_style(doc.query_selector("#p"))
    b_style = resolver.computed_style(doc.query_selector("#b"))
    i_style = resolver.computed_style(doc.query_selector("#i"))
    before_style = resolver.computed_style(doc.query_selector("#p"), "::before")
    marker_style = resolver.computed_style(doc.query_selector("#li"), "::marker")

    for prop in _CURRENTCOLOR_INITIAL_PROPS:
        assert s_style[prop] == red
        assert p_style[prop] == red
        assert b_style[prop] == blue
        assert i_style[prop] == blue
        assert before_style[prop] == red
        assert marker_style[prop] == purple


def test_fast_path_preserves_explicit_border_color_over_inherited_color():
    doc, resolver = resolve(
        "<div style='color:red; writing-mode:vertical-rl'>"
        "<span id=s style='border-top-color:green'>x</span>"
        "</div>"
    )
    style = resolver.computed_style(doc.query_selector("#s"))
    assert style["border-top-color"] == values.Color(0, 128, 0)
    assert style["border-inline-start-color"] == values.Color(0, 128, 0)
    assert style["border-right-color"] == values.Color(255, 0, 0)
    assert style["outline-color"] == values.Color(255, 0, 0)
    assert style["text-decoration-color"] == values.Color(255, 0, 0)


def test_fast_path_matches_slow_path_on_random_documents():
    import random

    decls = (
        "color: red",
        "color: blue",
        "color: currentcolor",
        "font-size: 18px",
        "font-size: 1.5em",
        "writing-mode: vertical-rl",
        "writing-mode: horizontal-tb",
        "direction: rtl",
        "direction: ltr",
        "border-top-color: orange",
        "border-left-color: currentcolor",
        "border-block-start-color: pink",
        "border: 1px solid yellow",
        "outline: 2px dotted cyan",
        "outline-style: auto",
        "text-decoration-color: magenta",
        "text-decoration: underline wavy teal",
        "margin: 4px",
        "display: flex",
        "display: contents",
    )
    tags = ("div", "span", "p", "ul", "li", "b")
    pseudos = (None, "::before", "::after", "::marker")

    def build_node(rng, depth):
        tag = rng.choice(tags)
        attrs = []
        if rng.random() < 0.5:
            attrs.append(f"class='c{rng.randrange(5)}'")
        if rng.random() < 0.5:
            chosen = "; ".join(rng.choice(decls) for _ in range(rng.randint(1, 3)))
            attrs.append(f"style='{chosen}'")
        attr_text = (" " + " ".join(attrs)) if attrs else ""
        if depth <= 0:
            return f"<{tag}{attr_text}>x</{tag}>"
        children = "".join(build_node(rng, depth - 1) for _ in range(rng.randint(1, 2)))
        return f"<{tag}{attr_text}>{children}</{tag}>"

    for seed in range(25):
        rng = random.Random(seed)
        body = build_node(rng, 3)
        rules = [
            f".c{k} {{ {'; '.join(rng.choice(decls) for _ in range(rng.randint(1, 2)))} }}"
            for k in range(5)
        ]
        for pe in ("before", "after", "marker"):
            extra = "; ".join(rng.choice(decls) for _ in range(rng.randint(0, 2)))
            rules.append(
                f"p::{pe}, li::{pe}, .c{rng.randrange(5)}::{pe} {{ content: '*'; {extra} }}"
            )
        sheet = css.parse_stylesheet("\n".join(rules))
        doc = parse(f"<!doctype html><html><body>{body}</body></html>")
        fast_resolver = css.StyleResolver(author=sheet)
        slow_resolver = css.StyleResolver(author=sheet)
        slow_resolver._fast_path = False
        for el in doc.query_selector_all("*"):
            for pe in pseudos:
                fast_style = fast_resolver.computed_style(el, pe)
                slow_style = slow_resolver.computed_style(el, pe)
                for prop in css.properties.LONGHANDS:
                    vf, vs = fast_style[prop], slow_style[prop]
                    assert vf == vs, (
                        f"seed={seed} tag={el.local_name} pe={pe} prop={prop}: {vf!r} != {vs!r}"
                    )
                    assert type(vf) is type(vs), (
                        f"seed={seed} tag={el.local_name} pe={pe} prop={prop}: {type(vf)} != {type(vs)}"
                    )
