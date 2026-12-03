"""Media evaluation in the cascade."""

import pytest

from fastenough import css
from fastenough.css import values
from fastenough.css.media import MediaContext
from fastenough.css.stylesheet import Origin


class FakeElement:
    """Smallest object implementing the element protocol."""

    def __init__(self, local_name, attributes=None, *children):
        self.local_name = local_name
        self.attributes = dict(attributes or {})
        self.parent_element = None
        self._children = list(children)
        for child in children:
            child.parent_element = self

    def get_attribute(self, name):
        return self.attributes.get(name)

    def element_children(self):
        return iter(self._children)

    previous_element_sibling = None
    next_element_sibling = None


def E(name, attributes=None, *children):
    return FakeElement(name, attributes, *children)


def sheet(text, origin=Origin.AUTHOR):
    return css.parse_stylesheet(text, origin=origin)


def resolver(**arguments):
    arguments.setdefault("user_agent", ())
    return css.StyleResolver(**arguments)


def color(element, text):
    return values.serialize_color(
        resolver(author=sheet(text)).computed_style(element)["color"]
    )


RED = "rgb(255, 0, 0)"
GREEN = "rgb(0, 128, 0)"
BLACK = "rgb(0, 0, 0)"


def test_a_rule_inside_a_matching_media_block_applies():
    assert color(E("p"), "@media all { p { color: red } }") == RED


def test_a_media_block_with_a_whitespace_only_prelude_applies():
    assert color(E("p"), "@media { p { color: red } }") == RED
    assert color(E("p"), "@media /* x */ { p { color: red } }") == RED


def test_a_rule_inside_a_non_matching_media_block_does_not_apply():
    assert color(E("p"), "@media print { p { color: red } }") == BLACK


def test_nested_media_blocks_need_every_query_to_match():
    text = "@media screen { @media (min-width: 600px) { p { color: red } } }"

    assert color(E("p"), text) == RED
    narrow = resolver(author=sheet(text), viewport=(500, 600))
    assert values.serialize_color(narrow.computed_style(E("p"))["color"]) == BLACK


def test_source_order_across_a_media_block():
    before = "@media all { p { color: red } } p { color: green }"
    after = "p { color: green } @media all { p { color: red } }"

    assert color(E("p"), before) == GREEN
    assert color(E("p"), after) == RED


def test_media_type_comes_from_the_context():
    text = "@media screen { p { color: red } } @media print { p { color: blue } }"
    element = E("p")

    screen = resolver(author=sheet(text))
    printed = resolver(author=sheet(text), media=MediaContext(media_type="print"))

    assert values.serialize_color(screen.computed_style(element)["color"]) == RED
    assert values.serialize_color(printed.computed_style(element)["color"]) == (
        "rgb(0, 0, 255)"
    )


def test_min_width_uses_the_viewport():
    text = "@media (min-width: 800px) { p { color: red } }"

    wide = resolver(author=sheet(text), viewport=(1000, 600))
    narrow = resolver(author=sheet(text), viewport=(600, 600))

    assert values.serialize_color(wide.computed_style(E("p"))["color"]) == RED
    assert values.serialize_color(narrow.computed_style(E("p"))["color"]) == BLACK


def test_viewport_and_media_must_agree():
    with pytest.raises(ValueError, match="viewport and media"):
        css.StyleResolver(
            viewport=(800, 600), media=MediaContext(width=1024, height=768)
        )

    resolver = css.StyleResolver(
        viewport=(1024, 768), media=MediaContext(width=1024, height=768)
    )
    assert resolver.viewport == (1024, 768)


def test_media_context_is_the_single_source_of_truth_for_the_viewport():
    media = MediaContext(width=800, height=600)
    style_resolver = css.StyleResolver(media=media)

    assert style_resolver.media is media
    assert style_resolver.viewport == (800, 600)


def test_matched_rules_expose_their_media_chain():
    style_resolver = resolver(author=sheet("@media all { p { color: red } }"))
    (entry,) = [
        item for item in style_resolver.matched_rules(E("p")) if not item.inline
    ]

    assert entry.rule.parent_rule is not None
    assert entry.rule.parent_rule.media_text == "all"
    assert entry.source_order == entry.rule.source_order


def test_ten_thousand_nested_media_blocks_index_and_apply():
    depth = 10_000
    text = "@media all {" * depth + "p { color: red }" + "}" * depth
    element = E("p")

    style_resolver = resolver(author=sheet(text))
    style = style_resolver.computed_style(element)

    assert values.serialize_color(style["color"]) == RED


def test_media_rules_that_do_not_match_are_not_indexed():
    style_resolver = resolver(
        author=sheet("@media print { p { color: red } } p { color: green }")
    )

    assert [
        entry.rule.selector_text for entry in style_resolver.matched_rules(E("p"))
    ] == ["p"]


def test_the_user_agent_noscript_rule_needs_scripting_to_match():
    from fastenough.dom import parse

    document = parse("<!DOCTYPE html><html><body><noscript>x</noscript></body></html>")
    element = document.query_selector("noscript")

    default = css.StyleResolver().computed_style(element)
    with_scripting = css.StyleResolver(media=MediaContext(scripting="enabled"))
    enabled = with_scripting.computed_style(element)

    assert default["display"] != "none"
    assert enabled["display"] == "none"
