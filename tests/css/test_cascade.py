"""Cascade tests, run against a minimal fake tree to keep css independent of dom."""

import pytest

from fastenough import css
from fastenough.css import parser
from fastenough.css.stylesheet import Origin

SVG_NAMESPACE = "http://www.w3.org/2000/svg"


class FakeElement:
    """Smallest object implementing the element protocol, plus attributes."""

    def __init__(self, local_name, attributes=None, *children):
        self.local_name = local_name
        self.attributes = dict(attributes or {})
        self.parent_element = None
        self._children = list(children)
        for child in children:
            child.parent_element = self

    def __repr__(self):
        return f"<{self.local_name} {self.attributes}>"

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


def sheet(text, origin=Origin.AUTHOR):
    return css.parse_stylesheet(text, origin=origin)


def value(declaration):
    return parser.source_text(declaration.value)


def resolver(**stylesheets):
    stylesheets.setdefault("user_agent", ())
    return css.StyleResolver(**stylesheets)


def color(element, **stylesheets):
    return value(resolver(**stylesheets).cascaded_values(element)["color"])


def test_origin_order_from_user_agent_to_author():
    element = E("p")
    ua = sheet("p { color: ua }", Origin.USER_AGENT)
    user = sheet("p { color: user }", Origin.USER)
    author = sheet("p { color: author }", Origin.AUTHOR)

    assert color(element, user_agent=ua, user=user, author=author) == "author"
    assert color(element, user_agent=ua, user=user) == "user"
    assert color(element, user_agent=ua) == "ua"


@pytest.mark.parametrize(
    ("sheets", "expected"),
    [
        pytest.param(
            {
                "user_agent": "p { color: ua !important }",
                "user": "p { color: user !important }",
                "author": "p { color: author !important }",
            },
            "ua",
            id="all-important",
        ),
        pytest.param(
            {
                "user_agent": "p { color: ua }",
                "user": "p { color: user !important }",
                "author": "p { color: author !important }",
            },
            "user",
            id="user-important-beats-author-important",
        ),
        pytest.param(
            {
                "user_agent": "p { color: ua }",
                "user": "p { color: user }",
                "author": "p { color: author !important }",
            },
            "author",
            id="author-important-beats-normal",
        ),
        pytest.param(
            {
                "user_agent": "p { color: ua }",
                "user": "p { color: user }",
                "author": "p { color: author }",
            },
            "author",
            id="author-normal-beats-user-normal",
        ),
        pytest.param(
            {
                "user_agent": "p { color: ua !important }",
                "author": "p { color: author !important }",
            },
            "ua",
            id="ua-important-beats-author-important",
        ),
    ],
)
def test_importance_reverses_origin_order(sheets, expected):
    origins = {
        "user_agent": Origin.USER_AGENT,
        "user": Origin.USER,
        "author": Origin.AUTHOR,
    }
    parsed = {name: sheet(text, origins[name]) for name, text in sheets.items()}

    assert color(E("p"), **parsed) == expected


def test_inline_style_beats_an_id_selector():
    element = E("p", {"id": "x", "style": "color: inline"})

    assert color(element, author=sheet("#x { color: rule }")) == "inline"


def test_important_rule_beats_normal_inline_style():
    element = E("p", {"id": "x", "style": "color: inline"})

    assert color(element, author=sheet("#x { color: rule !important }")) == "rule"


def test_inline_important_beats_author_important():
    element = E("p", {"id": "x", "style": "color: inline !important"})

    assert color(element, author=sheet("#x { color: rule !important }")) == "inline"


def test_user_important_beats_inline_important():
    element = E("p", {"id": "x", "style": "color: inline !important"})

    assert (
        color(
            element,
            user=sheet("p { color: user !important }", Origin.USER),
            author=sheet("#x { color: rule !important }"),
        )
        == "user"
    )


def test_user_agent_important_beats_inline_important():
    element = E("p", {"id": "x", "style": "color: inline !important"})

    assert (
        color(
            element,
            user_agent=sheet("p { color: ua !important }", Origin.USER_AGENT),
            author=sheet("#x { color: rule !important }"),
        )
        == "ua"
    )


def test_specificity_uses_the_most_specific_matching_selector_in_the_list():
    # The first rule matches with p (0,0,1) and #x (1,0,0); .c comes later but
    # has lower specificity, so the list rule must win.
    element = E("p", {"id": "x", "class": "c"})

    assert (
        color(
            element,
            author=sheet("p, #x { color: list } .c { color: class }"),
        )
        == "list"
    )


def test_source_order_within_a_stylesheet():
    element = E("p")

    assert color(element, author=sheet("p { color: first } p { color: second }")) == (
        "second"
    )


def test_source_order_across_stylesheets():
    element = E("p")
    first = sheet("p { color: first }")
    second = sheet("p { color: second }")

    assert color(element, author=[first, second]) == "second"
    assert color(element, author=[second, first]) == "first"


def test_last_duplicate_declaration_wins():
    element = E("p")

    assert color(element, author=sheet("p { color: red; color: blue }")) == "blue"


def test_dropped_invalid_selectors_do_not_take_part():
    element = E("p")
    stylesheet = sheet("p::before { color: red } p { color: blue }")

    assert stylesheet.dropped_rules == 1
    assert color(element, author=stylesheet) == "blue"
    assert [
        entry.rule.index for entry in resolver(author=stylesheet).matched_rules(element)
    ] == [1]


def test_matched_rules_include_the_inline_style_last():
    element = E("p", {"id": "x", "style": "color: inline"})
    stylesheet = sheet("p { color: a } #x { color: b }")
    matched = resolver(author=stylesheet).matched_rules(element)

    assert [entry.rule.index for entry in matched if entry.rule] == [0, 1]
    assert [entry.specificity for entry in matched if entry.rule] == [
        (0, 0, 1),
        (1, 0, 0),
    ]
    inline = matched[-1]
    assert inline.inline is True
    assert inline.stylesheet is None
    assert inline.rule is None
    assert inline.index == 0
    assert inline.specificity == (0, 0, 0)
    assert [declaration.name for declaration in inline.declarations] == ["color"]


def test_rule_index_matches_brute_force_over_every_rule():
    span = E("span")
    div = E("div", {"id": "target", "class": "a b", "data-x": ""}, span)
    section = E("section", None, div)
    body = E("body", None, section)
    html = E("html", None, body)
    foreign = E("foreignObject")
    foreign.namespace_uri = SVG_NAMESPACE

    author = sheet(
        "#target { color: a }\n"
        ".a { color: b }\n"
        ".b { color: c }\n"
        "div { color: d }\n"
        "span { color: e }\n"
        "* { color: f }\n"
        "[data-x] { color: g }\n"
        "section > div { color: h }\n"
        "div.a[data-x] { color: i }\n"
        "foreignObject { color: j }\n"
        "foreignobject { color: k }\n"
        "DIV { color: l }\n"
    )
    style_resolver = resolver(author=author)
    elements = [html, body, section, div, span, foreign]

    for element in elements:
        expected = {
            id(rule)
            for rule in author.rules
            if hasattr(rule, "selector") and rule.selector.matches(element)
        }
        actual = {
            id(entry.rule)
            for entry in style_resolver.matched_rules(element)
            if entry.rule is not None
        }
        assert actual == expected, element

    # The SVG name matches only with its own case.
    assert "foreignObject" in [
        entry.rule.selector_text
        for entry in style_resolver.matched_rules(foreign)
        if entry.rule is not None
    ]
    assert "foreignobject" not in [
        entry.rule.selector_text
        for entry in style_resolver.matched_rules(foreign)
        if entry.rule is not None
    ]


def test_custom_property_case_is_preserved_through_the_cascade():
    element = E("p", {"style": "--Foo: inline; COLOR: red"})

    values = resolver(author=sheet("p { --Bar: rule; color: blue }")).cascaded_values(
        element
    )

    assert values["--Foo"].value[0].value == "inline"
    assert values["--Bar"].value[0].value == "rule"
    assert "COLOR" not in values
    assert value(values["color"]) == "red"
