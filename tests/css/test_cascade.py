"""Cascade tests, run against a minimal fake tree to keep css independent of dom."""

import random

import pytest

from fastenough import css
from fastenough.css import values
from fastenough.css.cascade import MatchedRule
from fastenough.css.stylesheet import MediaRule, Origin, StyleRule, SupportsRule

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


def resolver(**stylesheets):
    stylesheets.setdefault("user_agent", ())
    return css.StyleResolver(**stylesheets)


def color(element, **stylesheets):
    style = resolver(**stylesheets).computed_style(element)
    return values.serialize_color(style["color"])


RED = "rgb(255, 0, 0)"
BLUE = "rgb(0, 0, 255)"
GREEN = "rgb(0, 128, 0)"


def test_origin_order_from_user_agent_to_author():
    element = E("p")
    ua = sheet("p { color: red }", Origin.USER_AGENT)
    user = sheet("p { color: blue }", Origin.USER)
    author = sheet("p { color: green }", Origin.AUTHOR)

    assert color(element, user_agent=ua, user=user, author=author) == GREEN
    assert color(element, user_agent=ua, user=user) == BLUE
    assert color(element, user_agent=ua) == RED


@pytest.mark.parametrize(
    ("sheets", "expected"),
    [
        pytest.param(
            {
                "user_agent": "p { color: red !important }",
                "user": "p { color: blue !important }",
                "author": "p { color: green !important }",
            },
            RED,
            id="all-important",
        ),
        pytest.param(
            {
                "user_agent": "p { color: red }",
                "user": "p { color: blue !important }",
                "author": "p { color: green !important }",
            },
            BLUE,
            id="user-important-beats-author-important",
        ),
        pytest.param(
            {
                "user_agent": "p { color: red }",
                "user": "p { color: blue }",
                "author": "p { color: green !important }",
            },
            GREEN,
            id="author-important-beats-normal",
        ),
        pytest.param(
            {
                "user_agent": "p { color: red }",
                "user": "p { color: blue }",
                "author": "p { color: green }",
            },
            GREEN,
            id="author-normal-beats-user-normal",
        ),
        pytest.param(
            {
                "user_agent": "p { color: red !important }",
                "author": "p { color: green !important }",
            },
            RED,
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
    element = E("p", {"id": "x", "style": "color: red"})

    assert color(element, author=sheet("#x { color: blue }")) == RED


def test_important_rule_beats_normal_inline_style():
    element = E("p", {"id": "x", "style": "color: red"})

    assert color(element, author=sheet("#x { color: blue !important }")) == BLUE


def test_inline_important_beats_author_important():
    element = E("p", {"id": "x", "style": "color: red !important"})

    assert color(element, author=sheet("#x { color: blue !important }")) == RED


def test_user_important_beats_inline_important():
    element = E("p", {"id": "x", "style": "color: red !important"})

    assert (
        color(
            element,
            user=sheet("p { color: green !important }", Origin.USER),
            author=sheet("#x { color: blue !important }"),
        )
        == GREEN
    )


def test_user_agent_important_beats_inline_important():
    element = E("p", {"id": "x", "style": "color: red !important"})

    assert (
        color(
            element,
            user_agent=sheet("p { color: blue !important }", Origin.USER_AGENT),
            author=sheet("#x { color: blue !important }"),
        )
        == BLUE
    )


def test_specificity_uses_the_most_specific_matching_selector_in_the_list():
    # The first rule matches with p (0,0,1) and #x (1,0,0); .c comes later but
    # has lower specificity, so the list rule must win.
    element = E("p", {"id": "x", "class": "c"})

    assert (
        color(
            element,
            author=sheet("p, #x { color: red } .c { color: blue }"),
        )
        == RED
    )


def test_source_order_within_a_stylesheet():
    element = E("p")

    assert color(element, author=sheet("p { color: red } p { color: blue }")) == BLUE


def test_source_order_across_stylesheets():
    element = E("p")
    first = sheet("p { color: red }")
    second = sheet("p { color: blue }")

    assert color(element, author=[first, second]) == BLUE
    assert color(element, author=[second, first]) == RED


def test_last_duplicate_declaration_wins():
    element = E("p")

    assert color(element, author=sheet("p { color: red; color: blue }")) == BLUE


def test_dropped_invalid_selectors_do_not_take_part():
    element = E("p")
    stylesheet = sheet("p::before { color: red } p { color: blue }")

    assert stylesheet.dropped_rules == 1
    assert color(element, author=stylesheet) == BLUE
    assert [
        entry.rule.index for entry in resolver(author=stylesheet).matched_rules(element)
    ] == [1]


def test_matched_rules_include_the_inline_style_last():
    element = E("p", {"id": "x", "style": "color: red"})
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


def test_rule_index_matches_brute_force_with_nested_rules():
    span = E("span", {"class": "b"})
    div = E("div", {"id": "target", "class": "a b", "data-x": ""}, span)
    section = E("section", None, div)
    body = E("body", None, section)
    html = E("html", None, body)

    author = sheet(
        "section {\n"
        "  color: a;\n"
        "  & > div { color: b }\n"
        "  & { color: c }\n"
        "  .a { color: d }\n"
        "  @media all { & { color: e } }\n"
        "}\n"
        "div, span { & { color: f } }\n"
        "#target, section { & .b { color: g } }\n"
    )
    style_resolver = resolver(author=author)
    elements = [html, body, section, div, span]

    for element in elements:
        expected = {
            id(rule) for rule in author.style_rules() if rule.selector.matches(element)
        }
        actual = {
            id(entry.rule)
            for entry in style_resolver.matched_rules(element)
            if entry.rule is not None
        }
        assert actual == expected, element


class HookElement(FakeElement):
    """A fake element whose ``pseudo_class_state`` hook answers from a dict.

    A missing name means ``None``, "ask the default", which is false for
    the interaction states.
    """

    def __init__(self, local_name, attributes=None, *children):
        super().__init__(local_name, attributes, *children)
        self.hook_answers = {}

    def pseudo_class_state(self, name):
        return self.hook_answers.get(name)


def test_the_state_bucket_needs_the_hook():
    """A rule whose subject is an interaction pseudo-class is only fetched
    for an element that has the ``pseudo_class_state`` hook."""
    plain = E("p")
    hooked = HookElement("p")
    hooked.hook_answers["hover"] = True
    hooked_default = HookElement("p")
    hooked_false = HookElement("p")
    hooked_false.hook_answers["hover"] = False
    style_resolver = resolver(author=sheet(":hover { color: red }"))

    assert style_resolver.matched_rules(plain) == []
    assert [
        entry.rule.selector_text for entry in style_resolver.matched_rules(hooked)
    ] == [":hover"]
    assert style_resolver.matched_rules(hooked_default) == []
    assert style_resolver.matched_rules(hooked_false) == []

    # A type in front of the state keeps the type key: every p is a
    # candidate and the match itself rejects the ones without the hook.
    typed = resolver(author=sheet("p:focus-visible { color: red }"))
    hooked_focus = HookElement("p")
    hooked_focus.hook_answers["focus-visible"] = True
    assert typed.matched_rules(plain) == []
    assert typed.matched_rules(hooked) == []
    assert [
        entry.rule.selector_text for entry in typed.matched_rules(hooked_focus)
    ] == ["p:focus-visible"]


# The cascade ranks, restated so the brute-force reference below does not
# read them out of the module under test.
_BRUTE_NORMAL_RANK = {Origin.USER_AGENT: 0, Origin.USER: 10, Origin.AUTHOR: 20}
_BRUTE_IMPORTANT_RANK = {Origin.AUTHOR: 30, Origin.USER: 40, Origin.USER_AGENT: 50}

_HTML_NAMES = (
    "body",
    "div",
    "p",
    "ul",
    "li",
    "a",
    "h2",
    "h3",
    "table",
    "td",
    "section",
    "span",
    "dir",
    "dl",
    "menu",
    "ol",
)
# Foreign names that share a lowercased form with HTML names, so a type
# bucket fetches them and the full match must reject them.
_FOREIGN_NAMES = ("svg", "text", "a", "foreignObject", "h1", "rect")
_IDS = ("target", "x", "card-1")
_CLASSES = ("a", "b", "card", "item", "bench-1")

_SELECTOR_POOL = (
    # :is() type lists, as the subject and as an ancestor.
    ":is(dir, dl, menu, ol, ul)",
    ":is(a, area)",
    ":is(table, td)",
    ":is(dir, dl, menu, ol, ul) :is(dir, dl, menu, ol, ul)",
    ":is(div, .a)",
    ":is(*) .a",
    # :heading, :link and :visited subjects.
    ":heading",
    ":heading(2)",
    ":heading(6, 7, 8, 9)",
    ":heading(7)",
    ":link",
    ":visited",
    "a:any-link",
    # Attribute-only subjects, in both spellings.
    "[hidden]",
    "[popover]",
    "[data-bench='2']",
    "[data-bench]",
    "[viewBox]",
    "[viewbox]",
    "[hidden] p",
    # State-only subjects, and state elsewhere.
    ":hover",
    ":focus-visible",
    ":autofill",
    "div:hover p",
    # Universal subjects.
    "*",
    ":not(a)",
    ":has(p)",
    # Descendant and sibling combinators over ids, classes and types.
    "div p",
    ".card .item",
    "section > .card",
    "#target + .item",
    "li ~ li",
    ".a > .b + .c .d",
    ".x ~ .y > .z",
    "ul .item",
    "table td",
    "svg text",
    "svg > text",
    "foreignObject [viewBox]",
    # :not() and :has().
    "td:not(.item)",
    "div:has(.item)",
    "section:has(> p)",
    "li:not(:last-child)",
)

_NESTED_POOL = (
    "section { color: a; & .item { color: b } }",
    "div { & { color: c } }",
    ":is(a, area) { & { color: d } }",
    "[hidden] { & { color: e } }",
    ":heading(2) { & + p { color: f } }",
    "svg { & text { color: g } }",
    "ul { & > :nth-child(2) { color: h } }",
    ".card { &:hover { color: i } }",
)


def _random_attributes(rng, foreign):
    """Attributes in the spellings each namespace keeps (ADR 0011)."""
    attributes = {}
    if rng.random() < 0.35:
        attributes["id"] = rng.choice(_IDS)
    if rng.random() < 0.5:
        attributes["class"] = " ".join(rng.sample(_CLASSES, rng.randint(1, 3)))
    # A foreign element keeps the spelling as written, and the matcher
    # reads it case-sensitively, so [hidden] misses an element that spells
    # it differently, while [viewBox] and [viewbox] split by spelling.
    for name, foreign_name, value in (
        ("hidden", "Hidden", ""),
        ("popover", "POPOVER", ""),
        ("data-bench", "Data-Bench", str(rng.randint(0, 3))),
        ("viewbox", "viewBox", "0 0 10 10"),
    ):
        if rng.random() < 0.3:
            key = foreign_name if foreign and rng.random() < 0.5 else name
            attributes[key] = value
    return attributes


def _random_tree(rng):
    """A random fake tree: HTML and SVG elements, ids, classes, attributes
    in both spellings, and some elements with a state hook."""

    def element(depth):
        foreign = rng.random() < 0.25
        name = rng.choice(_FOREIGN_NAMES if foreign else _HTML_NAMES)
        attributes = _random_attributes(rng, foreign)
        if rng.random() < 0.3:
            node = HookElement(name, attributes)
            for state in ("hover", "focus-visible"):
                node.hook_answers[state] = rng.choice((None, False, True))
        else:
            node = E(name, attributes)
        if foreign:
            node.namespace_uri = SVG_NAMESPACE
        if depth < 3:
            for _ in range(rng.randint(0, 3)):
                child = element(depth + 1)
                child.parent_element = node
                node._children.append(child)
        return node

    return element(0)


def _random_sheet_texts(rng):
    """One or two author sheets drawn from the selector pool."""
    parts = []
    for _ in range(rng.randint(5, 12)):
        selectors = ", ".join(
            rng.choice(_SELECTOR_POOL) for _ in range(rng.randint(1, 2))
        )
        important = "!important" if rng.random() < 0.2 else ""
        parts.append(f"{selectors} {{ color: red {important}; }}")
    if rng.random() < 0.6:
        parts.append(rng.choice(_NESTED_POOL))
    if rng.random() < 0.3:
        cut = rng.randint(1, max(1, len(parts) - 1))
        return ["\n".join(parts[:cut]), "\n".join(parts[cut:])]
    return ["\n".join(parts)]


def _brute_force_rules(sheets, media):
    """``(origin, order, sheet, rule)`` for every rule the resolver indexes.

    The walk mirrors ``StyleResolver._index_sheet``: origins in the order
    the resolver reads them, pre-order within a sheet, and only matching
    ``@media``/``@supports`` blocks descended into.
    """
    collected = []
    for origin in (Origin.USER_AGENT, Origin.USER, Origin.AUTHOR):
        for order, rule_sheet in enumerate(sheets[origin]):
            stack = [(rule, rule_sheet) for rule in reversed(rule_sheet.rules)]
            while stack:
                rule, owner = stack.pop()
                if isinstance(rule, MediaRule):
                    if rule.media.matches(media):
                        stack.extend((child, owner) for child in reversed(rule.rules))
                    continue
                if isinstance(rule, SupportsRule):
                    if rule.matches:
                        stack.extend((child, owner) for child in reversed(rule.rules))
                    continue
                if not isinstance(rule, StyleRule):
                    continue
                collected.append((origin, order, owner, rule))
                stack.extend((child, owner) for child in reversed(rule.rules))
    return collected


def _brute_force_matched_rules(rules, element):
    """``matched_rules`` computed by hand: match every rule, then sort."""
    entries = []
    for origin, order, rule_sheet, rule in rules:
        specificity = None
        for selector in rule.selector.selectors:
            if selector.matches(element) and (
                specificity is None or selector.specificity > specificity
            ):
                specificity = selector.specificity
        if specificity is None:
            continue
        important = any(item.important for item in rule.declarations)
        rank = (_BRUTE_IMPORTANT_RANK if important else _BRUTE_NORMAL_RANK)[origin]
        entries.append(
            (
                rank,
                specificity,
                order,
                rule.source_order,
                MatchedRule(
                    rule_sheet,
                    rule,
                    rule.index,
                    specificity,
                    tuple(rule.declarations),
                    origin,
                    order,
                    longhands=rule.longhands,
                    source_order=rule.source_order,
                ),
            )
        )
    entries.sort(key=lambda entry: entry[:4])
    return [entry[4] for entry in entries]


def _every_element(root):
    stack = [root]
    while stack:
        element = stack.pop()
        yield element
        stack.extend(element.element_children())


@pytest.mark.parametrize("seed", range(300))
def test_matched_rules_match_brute_force_over_random_sheets(seed):
    """The rule index and the brute force agree, in order and content.

    Random trees of HTML and SVG elements (ids, classes, attributes in
    both spellings, some with a ``pseudo_class_state`` hook) against
    random author sheets drawn from a pool that covers every ``index_keys``
    rule, plus the user-agent sheet. The ancestor filter runs inside
    ``matched_rules``, so this comparison covers it too.
    """
    rng = random.Random(seed)
    root = _random_tree(rng)
    author = [sheet(text) for text in _random_sheet_texts(rng)]
    assert all(sheet_.dropped_rules == 0 for sheet_ in author)
    user_agent = css.default_stylesheet()
    style_resolver = css.StyleResolver(user_agent=user_agent, author=author)
    rules = _brute_force_rules(
        {
            Origin.USER_AGENT: [user_agent],
            Origin.USER: [],
            Origin.AUTHOR: author,
        },
        style_resolver.media,
    )
    for element in _every_element(root):
        expected = _brute_force_matched_rules(rules, element)
        actual = style_resolver.matched_rules(element)
        assert actual == expected, (
            f"seed {seed}, element {element.local_name!r} "
            f"{element.attributes!r}\nauthor sheets:\n"
            + "\n---\n".join(str(rule) for rule in author.rules)
        )


def test_cascaded_values_do_not_depend_on_call_order():
    """The ancestor path serves any call order: document, reverse, random,
    and calls alternating between two documents."""
    rng = random.Random(1234)
    root = _random_tree(rng)
    other_root = _random_tree(rng)
    author = sheet(_random_sheet_texts(rng)[0])
    elements = list(_every_element(root))
    other_elements = list(_every_element(other_root))

    def resolve_all(order):
        resolver = css.StyleResolver(author=author)
        return {
            id(element): dict(resolver.cascaded_values(element)) for element in order
        }

    forward = resolve_all(elements)
    assert forward == resolve_all(reversed(elements))
    shuffled = list(elements)
    rng.shuffle(shuffled)
    assert forward == resolve_all(shuffled)

    # Two documents alternating on one resolver: each answer must match
    # the one-document result for the same element.
    single_other = resolve_all(other_elements)
    alternating = css.StyleResolver(author=author)
    for mine, other in zip(elements, other_elements, strict=False):
        assert dict(alternating.cascaded_values(mine)) == forward[id(mine)]
        assert dict(alternating.cascaded_values(other)) == single_other[id(other)]


def test_custom_property_case_is_preserved_through_the_cascade():
    element = E("p", {"style": "--Foo: inline; COLOR: red"})

    cascaded = resolver(author=sheet("p { --Bar: rule; color: blue }")).cascaded_values(
        element
    )

    assert cascaded["--Foo"].value[0].value == "inline"
    assert cascaded["--Bar"].value[0].value == "rule"
    assert "COLOR" not in cascaded
    assert cascaded["color"].value == values.Color(255, 0, 0)


def test_the_user_agent_sheet_hides_closed_popovers():
    """The popover rule compiles again now that :popover-open is known.

    Run against a dom document with the default user-agent sheet, because the
    rule lives there.
    """
    from fastenough.dom import parse

    document = parse(
        "<html><body><div popover></div><div></div>"
        "<dialog popover open></dialog></body></html>"
    )
    style_resolver = css.StyleResolver()

    def display(selector):
        return style_resolver.computed_style(document.query_selector(selector))[
            "display"
        ]

    assert display("div[popover]") == "none"
    assert display("body > div:not([popover])") == "block"
    assert display("dialog") != "none"


def test_a_has_rule_styles_exactly_the_elements_that_match():
    """``div:has(> p)`` reaches the rule index like any other selector."""
    body = E(
        "body",
        None,
        E("div", None, E("p")),
        E("div", None, E("span"), E("p")),
        E("section", None, E("p")),
    )
    div_one, div_two, section = body._children
    author = sheet("div:has(> p) { color: red }")

    assert color(div_one, author=author) == RED
    assert color(div_two, author=author) == RED
    assert color(section, author=author) != RED
