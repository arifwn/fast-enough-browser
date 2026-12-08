"""Real ``revert`` and ``revert-layer``, including custom properties."""

import random

import pytest

from fastenough import css
from fastenough.css import parser, values
from fastenough.css.stylesheet import Origin

GREEN = "rgb(0, 128, 0)"
RED = "rgb(255, 0, 0)"


class FakeElement:
    """Smallest object implementing the element protocol, plus attributes."""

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

    def _sibling(self, step):
        if self.parent_element is None:
            return None
        siblings = self.parent_element._children
        index = next(i for i, node in enumerate(siblings) if node is self) + step
        return siblings[index] if 0 <= index < len(siblings) else None

    @property
    def previous_element_sibling(self):
        return self._sibling(-1)

    @property
    def next_element_sibling(self):
        return self._sibling(1)


def E(name, attributes=None, *children):
    return FakeElement(name, attributes, *children)


def _child(name="div", attributes=None):
    """A non-root element, so the root blockification does not hide display."""
    parent = E("section", None, E(name, attributes))
    return parent._children[0]


def sheet(text, origin=Origin.AUTHOR):
    return css.parse_stylesheet(text, origin=origin)


def resolver(**stylesheets):
    return css.StyleResolver(**stylesheets)


def color(element, **stylesheets):
    style = resolver(**stylesheets).computed_style(element)
    return values.serialize_color(style["color"])


def test_author_revert_rolls_back_to_the_user_agent_sheet():
    style = resolver(
        author=sheet("div { display: inline } div { display: revert }")
    ).computed_style(_child())

    assert style["display"] == "block"


def test_a_revert_that_is_not_needed_keeps_the_author_value():
    style = resolver(author=sheet("div { display: inline }")).computed_style(_child())

    assert style["display"] == "inline"


def test_a_shorthand_revert_rolls_back_every_longhand():
    style = resolver(author=sheet("p { margin: revert }")).computed_style(E("p"))

    assert [style[f"margin-{side}"] for side in ("top", "right", "bottom", "left")] == [
        16.0,
        0.0,
        16.0,
        0.0,
    ]


def test_author_revert_falls_back_to_the_user_sheet():
    element = E("p")

    assert (
        color(
            element,
            user=sheet("p { color: green }"),
            author=sheet("p { color: red } p { color: revert }"),
        )
        == GREEN
    )


def test_an_important_author_revert_rolls_back_past_normal_author_rules():
    element = E("p")

    assert (
        color(
            element,
            user=sheet("p { color: green }"),
            author=sheet("p { color: red } p { color: revert !important }"),
        )
        == GREEN
    )


def test_a_normal_author_revert_does_not_beat_an_important_author_rule():
    element = E("p")

    assert (
        color(
            element,
            author=sheet("p { color: red !important } p { color: revert }"),
        )
        == RED
    )


def test_an_inline_revert_rolls_back_to_the_user_agent_sheet():
    element = _child(attributes={"style": "display: revert"})
    style = resolver(author=sheet("div { display: inline }")).computed_style(element)

    assert style["display"] == "block"


def test_an_author_revert_with_no_earlier_origin_defaults():
    parent = E("div", {"style": "color: green"}, E("p"))
    child = parent._children[0]
    style = resolver(
        user_agent=(), author=sheet("p { color: revert; margin-top: revert }")
    ).computed_style(child)

    assert values.serialize_color(style["color"]) == GREEN
    assert style["margin-top"] == 0.0


def test_a_user_revert_rolls_back_to_the_user_agent_sheet():
    style = resolver(user=sheet("div { display: revert }")).computed_style(_child())

    assert style["display"] == "block"


def test_a_user_agent_revert_behaves_as_unset():
    style = resolver(
        user_agent=sheet("div { display: revert }", origin=Origin.USER_AGENT)
    ).computed_style(_child())

    assert style["display"] == "inline"


def test_a_chain_of_reverts_lands_on_the_user_agent_value():
    style = resolver(
        user=sheet("div { display: revert }"),
        author=sheet("div { display: revert }"),
    ).computed_style(_child())

    assert style["display"] == "block"


def test_revert_layer_without_layers_behaves_like_revert():
    element = E("p")

    assert (
        color(
            element,
            user=sheet("p { color: green }"),
            author=sheet("p { color: red } p { color: revert-layer }"),
        )
        == GREEN
    )


def test_revert_layer_shorthand_rolls_back_to_the_user_agent_sheet():
    style = resolver(
        author=sheet("div { display: inline } div { display: revert-layer }")
    ).computed_style(_child())

    assert style["display"] == "block"


def test_initial_on_a_custom_property_leaves_it_absent():
    parent = E("div", {"style": "--x: 1px"}, E("p"))
    child = parent._children[0]
    style = resolver(user_agent=(), author=sheet("p { --x: initial }")).computed_style(
        child
    )

    assert "--x" not in style


def test_initial_on_a_custom_property_at_the_root_leaves_it_absent():
    style = resolver(user_agent=(), author=sheet("p { --x: initial }")).computed_style(
        E("p")
    )

    assert "--x" not in style


@pytest.mark.parametrize("keyword", ["inherit", "unset", "INHERIT", "UnSeT"])
def test_custom_property_inherit_keywords_copy_the_parent_value(keyword):
    parent = E("div", {"style": "--x: 1px"}, E("p"))
    child = parent._children[0]
    style = resolver(
        user_agent=(), author=sheet(f"p {{ --x: {keyword} }}")
    ).computed_style(child)

    assert parser.source_text(style["--x"]) == "1px"


@pytest.mark.parametrize("keyword", ["inherit", "unset"])
def test_custom_property_inherit_keywords_at_the_root_leave_it_absent(keyword):
    style = resolver(
        user_agent=(), author=sheet(f"p {{ --x: {keyword} }}")
    ).computed_style(E("p"))

    assert "--x" not in style


def test_author_revert_on_a_custom_property_rolls_back_to_the_user_sheet():
    style = resolver(
        user=sheet("p { --x: 1px }"),
        author=sheet("p { --x: revert }"),
    ).computed_style(E("p"))

    assert parser.source_text(style["--x"]) == "1px"


def test_a_custom_property_with_extra_tokens_stays_raw():
    parent = E("div", {"style": "--x: 1px"}, E("p"))
    child = parent._children[0]
    style = resolver(
        user_agent=(), author=sheet("p { --x: inherit foo }")
    ).computed_style(child)

    assert parser.source_text(style["--x"]) == "inherit foo"


# A brute-force comparison against a literal, slow implementation.


_NORMAL = {Origin.USER_AGENT: 0, Origin.USER: 10, Origin.AUTHOR: 20}
_IMPORTANT = {Origin.AUTHOR: 30, Origin.USER: 40, Origin.USER_AGENT: 50}
_INLINE_NORMAL = 25
_INLINE_IMPORTANT = 35
_REVERT = ("revert", "revert-layer")


def _key(entry, declaration):
    origin = Origin.AUTHOR if entry.inline else entry.origin
    if entry.inline:
        rank = _INLINE_IMPORTANT if declaration.important else _INLINE_NORMAL
    else:
        rank = (_IMPORTANT if declaration.important else _NORMAL)[origin]
    return (
        rank,
        entry.specificity,
        entry.sheet_order,
        entry.source_order,
        declaration.index,
    )


def _best(rules, name, origins):
    best = None
    for entry in rules:
        origin = Origin.AUTHOR if entry.inline else entry.origin
        if origin not in origins:
            continue
        for declaration in entry.longhands:
            if declaration.name != name:
                continue
            key = _key(entry, declaration)
            if best is None or key > best[0]:
                best = (key, origin, declaration)
    return None if best is None else (best[1], best[2])


def _reference_cascaded_values(resolver, element):
    """Rescan the matched rules per property and roll back literally."""
    rules = resolver.matched_rules(element)
    names = {declaration.name for entry in rules for declaration in entry.longhands}
    result = {}
    for name in names:
        origins = {Origin.AUTHOR, Origin.USER, Origin.USER_AGENT}
        best = _best(rules, name, origins)
        while best is not None:
            origin, declaration = best
            value = declaration.value
            if origin is Origin.USER_AGENT or value not in _REVERT:
                result[name] = declaration
                break
            if origin is Origin.AUTHOR:
                origins = {Origin.USER, Origin.USER_AGENT}
            else:
                origins = {Origin.USER_AGENT}
            best = _best(rules, name, origins)
    return result


def _canonical(declaration):
    value = declaration.value
    if isinstance(value, list):
        return ("raw", parser.source_text(value))
    return ("value", value)


_PROPERTIES = [
    ("display", ("inline", "block", "none")),
    ("color", ("red", "green", "blue")),
    ("margin-top", ("0", "1px", "2px")),
    ("margin", ("1px", "2px")),
    ("--x", ("1px", "2px", "foo")),
]


def _random_declaration(rng):
    name, choices = rng.choice(_PROPERTIES)
    value = rng.choice(choices)
    if rng.random() < 0.35:
        value = rng.choice(["revert", "revert-layer", "initial", "inherit", "unset"])
    important = " !important" if rng.random() < 0.25 else ""
    return f"{name}: {value}{important}"


def _random_sheet(rng):
    rules = []
    for _ in range(rng.randrange(4)):
        selector = rng.choice(["p", "div", "*", ".x", "p.x"])
        declarations = "; ".join(
            _random_declaration(rng) for _ in range(rng.randrange(4))
        )
        rules.append(f"{selector} {{{declarations}}}")
    return "\n".join(rules)


def test_cascaded_values_agrees_with_a_literal_reference():
    for seed in range(300):
        rng = random.Random(seed)
        child = E("p", {"class": "x"})
        E("div", {"class": "x"}, child)
        if rng.random() < 0.3:
            child.attributes["style"] = _random_declaration(rng)
        sheets = {
            "user_agent": sheet(_random_sheet(rng), origin=Origin.USER_AGENT),
            "user": sheet(_random_sheet(rng), origin=Origin.USER),
            "author": sheet(_random_sheet(rng), origin=Origin.AUTHOR),
        }
        resolver = css.StyleResolver(**sheets)

        actual = {
            name: _canonical(declaration)
            for name, declaration in resolver.cascaded_values(child).items()
        }
        expected = {
            name: _canonical(declaration)
            for name, declaration in _reference_cascaded_values(resolver, child).items()
        }

        assert actual == expected, f"seed {seed}"


def test_revert_across_logical_and_physical_pair():
    ua = sheet("p { margin-left: 10px; }", origin=Origin.USER_AGENT)
    author = sheet(
        "p { margin-left: 50px; margin-inline-start: revert; }",
        origin=Origin.AUTHOR,
    )
    rtl = sheet("p { direction: rtl; }", origin=Origin.AUTHOR)
    el = E("p")

    ltr_style = resolver(user_agent=ua, author=author).computed_style(el)
    assert ltr_style["margin-left"] == 10.0
    assert ltr_style["margin-inline-start"] == 10.0

    # In RTL, margin-inline-start maps to margin-right, so reverting it does
    # not revert margin-left.
    rtl_style = resolver(user_agent=ua, author=(author, rtl)).computed_style(el)
    assert rtl_style["margin-left"] == 50.0
    assert rtl_style["margin-right"] == 0.0
    assert rtl_style["margin-inline-start"] == 0.0
