"""Cascade tests, run against a minimal fake tree to keep css independent of dom."""

import random

import pytest

from fastenough import css
from fastenough.css import parser as css_parser
from fastenough.css import properties, values
from fastenough.css.cascade import MatchedRule
from fastenough.css.stylesheet import MediaRule, Origin, StyleRule, SupportsRule
from fastenough.dom import parse

SVG_NAMESPACE = "http://www.w3.org/2000/svg"


def test_monospace_medium_and_explicit_size_inheritance():
    doc = parse("""<div id="default"><span id="mono" style="font-family:monospace">
        <b id="back" style="font-family:serif">x</b></span></div>
        <div style="font-size:20px"><span id="fixed" style="font-family:monospace">x</span></div>
        <span id="medium" style="font-family:monospace;font-size:medium">x</span>
        <span id="list" style="font-family:monospace,serif">x</span>""")
    styles = css.StyleResolver()
    size = lambda ident: styles.computed_style(doc.query_selector("#" + ident))[
        "font-size"
    ]
    assert size("default") == 16
    assert size("mono") == 13
    assert size("back") == 16
    assert size("fixed") == 20
    assert size("medium") == 13
    assert size("list") == 16


def test_style_sharing_keeps_keyword_size_origin():
    doc = parse("""<div style="font-size:medium"><i id="keyword" style="font-family:monospace">x</i></div>
        <div style="font-size:16px"><i id="pixels" style="font-family:monospace">x</i></div>""")
    styles = css.StyleResolver()
    assert styles.computed_style(doc.query_selector("#keyword"))["font-size"] == 13
    assert styles.computed_style(doc.query_selector("#pixels"))["font-size"] == 16


@pytest.mark.parametrize(
    ("parent", "child", "base"),
    [
        ("serif", "monospace", 13),
        ("monospace", "serif", 16),
        ("monospace", "monospace", 13),
    ],
)
@pytest.mark.parametrize(
    ("size", "factor"),
    [("larger", 1.2), ("smaller", 1 / 1.2), ("1em", 1), ("120%", 1.2)],
)
def test_relative_font_size_across_monospace_switch(parent, child, base, size, factor):
    doc = parse(
        f'<div style="font-family:{parent}"><i style="font-family:{child};font-size:{size}">x</i></div>'
    )
    style = css.StyleResolver().computed_style(doc.query_selector("i"))
    assert style["font-size"] == pytest.approx(base * factor)


def test_relative_size_origin_and_explicit_pixels_across_monospace_switch():
    doc = parse("""<div style="font-size:120%"><i id="relative" style="font-family:monospace">x</i></div>
        <div style="font-size:20px"><i id="fixed" style="font-family:monospace;font-size:120%">x</i></div>""")
    resolver = css.StyleResolver()
    assert resolver.computed_style(doc.query_selector("#relative"))[
        "font-size"
    ] == pytest.approx(15.6)
    assert resolver.computed_style(doc.query_selector("#fixed"))[
        "font-size"
    ] == pytest.approx(24)


@pytest.mark.parametrize(
    ("parent", "child", "expected"),
    [
        # Measured in Chrome 158: a math function keeps the parent's size.
        ("serif", "monospace", 18),
        ("monospace", "serif", 15),
    ],
)
def test_calc_font_size_ignores_monospace_switch(parent, child, expected):
    doc = parse(
        f'<div style="font-family:{parent}"><i style="font-family:{child};'
        'font-size:calc(1em + 2px)">x</i></div>'
    )
    style = css.StyleResolver().computed_style(doc.query_selector("i"))
    assert style["font-size"] == pytest.approx(expected)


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
    stylesheet = sheet("p::cue { color: red } p { color: blue }")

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
    and calls alternating between two documents; the answers themselves,
    cascaded and computed, must not notice the order either."""
    rng = random.Random(1234)
    root = _random_tree(rng)
    other_root = _random_tree(rng)
    author = sheet(_random_sheet_texts(rng)[0])
    elements = list(_every_element(root))
    other_elements = list(_every_element(other_root))

    def resolve_all(order):
        resolver = css.StyleResolver(author=author)
        return {
            id(element): (
                dict(resolver.cascaded_values(element)),
                dict(resolver.computed_style(element)),
            )
            for element in order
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
        assert dict(alternating.cascaded_values(mine)) == forward[id(mine)][0]
        assert dict(alternating.computed_style(mine)) == forward[id(mine)][1]
        assert dict(alternating.cascaded_values(other)) == single_other[id(other)][0]
        assert dict(alternating.computed_style(other)) == single_other[id(other)][1]


# Inline style texts for the computed-style comparison below. Some repeat,
# so several elements share one text, and some differ, so two elements with
# the same matched rules can still have different inline styles.
_INLINE_STYLE_POOL = (
    "color: red",
    "color: red",
    "color: blue",
    "font-size: 2em",
    "font-size: 150%",
    "--main: green; color: var(--main)",
    "--main: teal; color: var(--main, orange)",
    "color: var(--gap, purple)",
    "display: inline",
    "display: table-row",
    "color: revert; margin-top: unset",
    "color: inherit",
    "line-height: 1",
    "line-height: 1.0",
    "font-weight: 400",
    "font-weight: 400.0",
    # Roadmap step 9a: the common properties, shorthands included.
    "opacity: 50%",
    "z-index: calc(1 + 1)",
    "cursor: pointer",
    "outline: 2px solid red",
    "font: 12px/1.5 serif",
    "font: menu",
    "flex: 1 2 30px",
    "gap: 1px 2em",
    "place-content: center start",
    # Roadmap step 9b: images, gradients and the full background.
    "background: url(a) no-repeat center / cover",
    "background-position: right 10px bottom 2em",
    "background-size: cover, 50% auto",
    "list-style: none url(a.png)",
    "object-fit: contain",
    "object-position: left bottom",
    # Roadmap step 9d: transforms and the remaining common properties.
    "transform: translateX(2em) rotate(30deg)",
    "transform: none",
    "transform-origin: left top 5px",
    "perspective: 100px",
    "translate: 10% 2em",
    "rotate: 0 0 1 45deg",
    "scale: 50% 2",
    "tab-size: 3",
    "tab-size: 2em",
    "text-overflow: fade(2em) ellipsis",
    "caret-color: red auto",
    "accent-color: currentcolor",
    "appearance: auto",
    "touch-action: pan-left pan-y",
    "aspect-ratio: auto 16/9",
    "will-change: transform, opacity",
)

# Declarations for the same test: custom properties with var() and
# fallbacks, inherited properties in em/rem/percentages, every CSS-wide
# keyword, and display values that blockification changes.
_CASCADE_DECLARATIONS = (
    "--main: #a0b1c2",
    "--main: revert-layer",
    "--gap: 4px",
    "--gap: var(--deep, 12px)",
    "--deep: 1em",
    "--leading: 1.5",
    "color: var(--main, red)",
    "color: var(--absent, blue)",
    "margin-top: var(--gap)",
    "margin-top: var(--gap, 10px)",
    "line-height: var(--leading, 2)",
    "border-color: var(--main, currentcolor)",
    "color: green",
    "color: lab(40% 10 20)",
    "color: color-mix(in srgb, red, blue)",
    "color: revert",
    "color: revert-layer",
    "color: inherit",
    "color: unset",
    "color: initial",
    "font-size: 2em",
    "font-size: 150%",
    "font-size: 1.25rem",
    "font-size: revert",
    "font-size: unset",
    "display: inline",
    "display: table-row",
    "display: inline-block",
    "display: revert-layer",
    "float: left; display: inline",
    "position: absolute; display: inline-table",
    # Roadmap step 9a: the common properties, inherited and not.
    "opacity: var(--gap, 0.5)",
    "cursor: pointer",
    "outline: var(--gap, 1px solid red)",
    "font: 12px/1.5 serif",
    "row-gap: var(--gap, 2px)",
    "z-index: revert-layer",
    "pointer-events: none",
    "flex-flow: column wrap",
    "place-items: center legacy left",
    # The stretch items.
    "box-shadow: 1px 2px inset",
    "text-shadow: red 1px 2px",
    "border-radius: 2px 4px / 1px",
    # Roadmap step 9b: images, gradients and the full background.
    "background: url(a) no-repeat center / cover",
    "background-image: linear-gradient(red, blue)",
    "background-position: right 10px bottom 2em",
    "background-size: cover, 50% auto",
    "background-repeat: repeat-x",
    "background-clip: text",
    "list-style: none url(a.png)",
    "list-style-image: url(b.png)",
    "object-fit: contain",
    "object-position: left bottom",
    # Roadmap step 9d: transforms and the remaining common properties.
    "transform: translateX(2em) rotate(30deg)",
    "transform-origin: left top 5px",
    "perspective: 100px",
    "perspective-origin: right 10px bottom 2em",
    "translate: var(--gap, 10px) 20%",
    "rotate: 0 0 1 45deg",
    "scale: 50% var(--gap, 2)",
    "word-break: break-all",
    "overflow-wrap: anywhere",
    "hyphens: auto",
    "tab-size: calc(1 + 2)",
    "tab-size: 2em",
    "text-overflow: fade(2em) ellipsis",
    "direction: rtl",
    "writing-mode: vertical-rl",
    "caret-color: var(--main, red) auto",
    "accent-color: red",
    "appearance: none",
    "touch-action: pan-left pan-y",
    "aspect-ratio: auto 16/9",
    "will-change: transform, opacity",
    # Roadmap step 9e: transitions and animations.
    "transition: opacity 1s ease 0.5s",
    "transition-property: opacity, transform",
    "transition-duration: calc(1s + 200ms)",
    "transition-timing-function: steps(2, start)",
    "transition-delay: -1s",
    "transition-behavior: allow-discrete",
    "animation: slide 3s infinite alternate both",
    "animation-name: slide, other",
    "animation-duration: auto, 2s",
    "animation-timing-function: cubic-bezier(0.1, 0.2, 0.8, 0.9)",
    "animation-delay: 1s",
    "animation-iteration-count: calc(5 / 2)",
    "animation-direction: alternate-reverse",
    "animation-fill-mode: forwards",
    "animation-play-state: paused",
    "animation-composition: add",
    # Roadmap step 9f: grid layout.
    "grid-template-columns: [a] 100px repeat(2, 1fr) [b]",
    "grid-template-rows: subgrid [x] repeat(auto-fill, [y])",
    "grid-template-areas: 'a a' 'b .'",
    "grid-auto-columns: minmax(10px, 1fr) fit-content(50%)",
    "grid-auto-rows: 20px",
    "grid-auto-flow: column dense",
    "grid-row: 1 / span 2",
    "grid-column: main",
    "grid-area: 1 / main / span 2 / main",
    "grid-template: 'a a' 50px / 1fr 2fr",
    "grid: auto-flow dense 1fr / 100px",
    "grid-gap: 10px 20px",
)


def _add_inline_styles(rng, root):
    """Give some elements a ``style`` attribute, in place."""
    for element in _every_element(root):
        if rng.random() < 0.45:
            element.attributes["style"] = rng.choice(_INLINE_STYLE_POOL)


def _random_cascade_sheet_texts(rng):
    """One or two author sheets over the selector pool, with ``@layer``
    blocks and statement rules mixed into unlayered rules."""
    parts = []
    for _ in range(rng.randint(6, 12)):
        selectors = ", ".join(
            rng.choice(_SELECTOR_POOL) for _ in range(rng.randint(1, 2))
        )
        declarations = []
        for _ in range(rng.randint(1, 3)):
            declaration = rng.choice(_CASCADE_DECLARATIONS)
            if rng.random() < 0.2:
                declaration += " !important"
            declarations.append(declaration)
        parts.append(f"{selectors} {{ {'; '.join(declarations)}; }}")
    if rng.random() < 0.5:
        parts.insert(0, "@layer base, override;")
    if rng.random() < 0.7 and len(parts) >= 2:
        cut = rng.randint(1, len(parts) - 1)
        block = "\n".join(parts[cut:])
        del parts[cut:]
        parts.append(f"@layer base {{\n{block}\n}}")
    if rng.random() < 0.4:
        parts.append(rng.choice(_NESTED_POOL))
    if rng.random() < 0.3:
        cut = rng.randint(1, max(1, len(parts) - 1))
        return ["\n".join(parts[:cut]), "\n".join(parts[cut:])]
    return ["\n".join(parts)]


def _comparable_cascaded(cascaded):
    """Cascaded winners as plain comparable data.

    Inline styles are parsed per resolver, so two resolvers hold different
    token objects for the same text; tuples of component values are
    compared through their serialization.
    """
    out = {}
    for name, declaration in cascaded.items():
        value = declaration.value
        if isinstance(value, properties.PendingSubstitution):
            value = ("pending", value.property, css_parser.source_text(value.value))
        elif name.startswith("--") and isinstance(value, tuple):
            value = css_parser.source_text(value)
        out[name] = (declaration.name, value, declaration.important, declaration.index)
    return out


def _comparable_computed(style):
    """A computed style as a plain dict, custom values serialized.

    Each value is paired with its type, because ``==`` alone cannot tell
    ``1`` from ``1.0`` and style sharing must not swap one for the other.
    """
    out = {}
    for name, value in style.items():
        if name.startswith("--") and isinstance(value, tuple):
            value = css_parser.source_text(value)
        out[name] = (type(value), value)
    return out


@pytest.mark.parametrize("seed", range(200))
def test_computed_and_cascaded_values_match_fresh_resolvers(seed):
    """Style sharing is exact: one shared resolver answers what a fresh
    resolver answers for every single element.

    Random trees of HTML and SVG elements with ids, classes, attributes in
    both spellings, a state hook and inline ``style`` attributes (some
    sharing one text, some not), against random author sheets with custom
    properties, ``var()`` and fallbacks, the CSS-wide keywords, ``@layer``
    blocks and display values that blockification changes, plus the
    user-agent sheet. The reference builds a fresh resolver per element:
    it computes only that element's ancestor chain, where no two elements
    share a parent, so it never hits the sharing caches. Even seeds query
    the shared resolver in document order, odd seeds in a shuffled order.
    """
    rng = random.Random(seed)
    root = _random_tree(rng)
    _add_inline_styles(rng, root)
    texts = _random_cascade_sheet_texts(rng)
    author = [sheet(text) for text in texts]
    assert all(sheet_.dropped_rules == 0 for sheet_ in author)
    user_agent = css.default_stylesheet()
    elements = list(_every_element(root))

    shared = css.StyleResolver(user_agent=user_agent, author=author)
    order = list(elements)
    if seed % 2:
        random.Random(seed + 1).shuffle(order)
    results = {
        id(element): (
            _comparable_cascaded(shared.cascaded_values(element)),
            _comparable_computed(shared.computed_style(element)),
        )
        for element in order
    }

    for element in elements:
        fresh = css.StyleResolver(user_agent=user_agent, author=author)
        cascaded, computed = results[id(element)]
        assert _comparable_cascaded(fresh.cascaded_values(element)) == cascaded, (
            f"seed {seed}, cascaded, element {element.local_name!r} "
            f"{element.attributes!r}\nauthor sheets:\n" + "\n---\n".join(texts)
        )
        assert _comparable_computed(fresh.computed_style(element)) == computed, (
            f"seed {seed}, computed, element {element.local_name!r} "
            f"{element.attributes!r}\nauthor sheets:\n" + "\n---\n".join(texts)
        )


def test_cascaded_values_returns_a_fresh_dict():
    """Callers may mutate the returned dict; the cache behind it must not
    notice, neither for the same element nor for one with the same rules."""
    first = E("p", {"class": "x"})
    second = E("p", {"class": "x"})
    style_resolver = resolver(author=sheet(".x { color: red }"))

    winners = style_resolver.cascaded_values(first)
    winners["color"] = "mutated"
    winners["margin-top"] = "mutated"

    for element in (first, second):
        cascaded = style_resolver.cascaded_values(element)
        assert cascaded["color"].value == values.Color(255, 0, 0)
        assert "margin-top" not in cascaded


def test_identical_siblings_share_one_computed_style_object():
    """The sharing caches give identical siblings one ComputedStyle object;
    its values are still what a fresh resolver computes."""
    children = [E("p", {"class": "x"}) for _ in range(4)]
    E("html", None, E("body", None, *children))
    author = sheet("body { color: red } .x { margin-top: 4px }")
    style_resolver = resolver(author=author)

    styles = [style_resolver.computed_style(child) for child in children]
    assert styles[0] is styles[1]
    assert styles[0] is styles[2] is styles[3]

    fresh = resolver(author=author)
    for child, shared in zip(children, styles, strict=True):
        assert dict(fresh.computed_style(child)) == dict(shared)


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


@pytest.mark.parametrize("reverse", [False, True])
def test_style_sharing_keeps_each_value_type(reverse):
    """``font-weight: 400`` and ``400.0`` compute to ``400`` and ``400.0``,
    equal under ``==`` but of different types; sharing must not hand one
    element the other's value, in either call order. ``line-height: 1`` and
    ``1.0`` used to be the same pair, but since a computed number is
    ``values.Number`` the two compute to one value, and the test pins that
    the int-or-float origin of a number is erased."""
    from fastenough.dom import parse

    document = parse(
        '<p style="line-height: 1"></p><p style="line-height: 1.0"></p>'
        '<p style="font-weight: 400"></p><p style="font-weight: 400.0"></p>'
    )
    paragraphs = document.query_selector_all("p")
    shared = css.StyleResolver()
    for paragraph in reversed(paragraphs) if reverse else paragraphs:
        shared.computed_style(paragraph)
    for paragraph in paragraphs:
        expected = css.StyleResolver().computed_style(paragraph)
        actual = shared.computed_style(paragraph)
        for name in ("line-height", "font-weight"):
            assert type(actual[name]) is type(expected[name])
            assert actual[name] == expected[name]
    leading = [p for p in paragraphs if "line-height" in p.attributes["style"]]
    assert shared.computed_style(leading[0])["line-height"] == values.Number(1.0)
    assert shared.computed_style(leading[1])["line-height"] == values.Number(1.0)


# -- Roadmap step 9e: the @keyframes lookup ---------------------------------------


def test_keyframes_with_the_same_name_use_document_order_within_a_layer():
    author = sheet(
        "@keyframes slide { from { opacity: 0 } }"
        "@keyframes slide { from { opacity: 1 } }"
    )
    resolver = css.StyleResolver(user_agent=(), author=author)
    winner = resolver.keyframes("slide")
    assert winner is not None
    assert winner.rules[0].longhands[0].value == 1


def test_keyframes_in_a_higher_layer_win_and_unlayered_beats_layers():
    author = sheet(
        "@layer base, override;"
        "@layer override { @keyframes slide { from { opacity: 1 } } }"
        "@layer base { @keyframes slide { from { opacity: 2 } } }"
        "@keyframes unlayered { from { opacity: 3 } }"
        "@layer override { @keyframes unlayered { from { opacity: 4 } } }"
    )
    resolver = css.StyleResolver(user_agent=(), author=author)
    assert resolver.keyframes("slide").layer == ("override",)
    assert resolver.keyframes("slide").rules[0].longhands[0].value == 1
    assert resolver.keyframes("unlayered").layer == ()
    assert resolver.keyframes("unlayered").rules[0].longhands[0].value == 3


def test_keyframes_in_false_conditions_do_not_count():
    author = sheet(
        "@media print { @keyframes slide { from { opacity: 1 } } }"
        "@supports (display: bogus) { @keyframes other { from { opacity: 2 } } }"
        "@media screen { @keyframes slide { from { opacity: 3 } } }"
    )
    resolver = css.StyleResolver(user_agent=(), author=author)
    assert resolver.keyframes("slide").rules[0].longhands[0].value == 3
    assert resolver.keyframes("other") is None


def test_keyframes_names_are_case_sensitive_and_quotes_are_equivalent():
    author = sheet(
        "@keyframes Slide { from { opacity: 1 } }"
        '@keyframes "slide" { from { opacity: 2 } }'
    )
    resolver = css.StyleResolver(user_agent=(), author=author)
    assert resolver.keyframes("Slide").rules[0].longhands[0].value == 1
    assert resolver.keyframes("slide").rules[0].longhands[0].value == 2
    assert resolver.keyframes("SLIDE") is None


def test_keyframes_origin_precedence_runs_author_user_user_agent():
    author = sheet("@keyframes slide { from { opacity: 1 } }", Origin.AUTHOR)
    user = sheet("@keyframes slide { from { opacity: 2 } }", Origin.USER)
    agent = sheet("@keyframes slide { from { opacity: 3 } }", Origin.USER_AGENT)
    assert (
        css.StyleResolver(user_agent=agent, user=user, author=author)
        .keyframes("slide")
        .rules[0]
        .longhands[0]
        .value
        == 1
    )
    assert (
        css.StyleResolver(user_agent=agent, user=user)
        .keyframes("slide")
        .rules[0]
        .longhands[0]
        .value
        == 2
    )
    assert (
        css.StyleResolver(user_agent=agent)
        .keyframes("slide")
        .rules[0]
        .longhands[0]
        .value
        == 3
    )


def test_keyframes_returns_none_for_an_unknown_or_absent_name():
    resolver = css.StyleResolver(user_agent=(), author=sheet("@keyframes slide {}"))
    assert resolver.keyframes("slide") is not None
    assert resolver.keyframes("missing") is None
    assert resolver.keyframes(None) is None


def _reference_logical_cascade(resolver, element, writing_mode, direction):
    """Brute-force reference: map logical->physical first, then cascade/rollback."""
    from fastenough.css import cascade as cascade_mod

    l2p = properties.LOGICAL_TO_PHYSICAL[(writing_mode, direction)]
    matched = resolver.matched_rules(element)
    per_phys = {}
    for entry in matched:
        inline = entry.inline
        if not inline:
            origin = entry.origin
            position = resolver._layer_position[origin][entry.layer]
        for decl in entry.longhands:
            target = l2p.get(decl.name, decl.name)
            if inline:
                rank = (
                    cascade_mod._INLINE_IMPORTANT
                    if decl.important
                    else cascade_mod._INLINE_NORMAL
                )
                layer_key = cascade_mod._INLINE_LAYER_KEY
            else:
                rank = (
                    cascade_mod._IMPORTANT_RANK[origin]
                    if decl.important
                    else cascade_mod._NORMAL_RANK[origin]
                )
                layer_key = -position if decl.important else position
            key = (
                rank,
                layer_key,
                entry.specificity,
                entry.sheet_order,
                entry.source_order,
                decl.index,
            )
            per_phys.setdefault(target, []).append(
                (
                    key,
                    decl,
                    inline,
                    None if inline else origin,
                    None if inline else position,
                )
            )

    winners = {}
    for phys, items in per_phys.items():
        # Sort highest precedence first and simulate revert / revert-layer.
        ordered = sorted(items, key=lambda item: item[0], reverse=True)
        min_origin_rank = None
        min_layer_by_origin = {}
        winner = None
        for _key, decl, inline, origin, position in ordered:
            if min_origin_rank is not None:
                o_rank = cascade_mod._REVERT_ORDER.index(
                    Origin.AUTHOR if inline else origin
                )
                if o_rank < min_origin_rank:
                    continue
            eff_origin = Origin.AUTHOR if inline else origin
            if eff_origin in min_layer_by_origin:
                limit = min_layer_by_origin[eff_origin]
                if inline:
                    if limit is None or limit == "rules_only":
                        continue
                else:
                    if limit == "rules_only":
                        pass
                    elif limit is None or decl.important or position >= limit:
                        continue
            val = decl.value
            if val == "revert":
                if eff_origin is Origin.USER_AGENT:
                    winner = decl
                    break
                min_origin_rank = cascade_mod._REVERT_ORDER.index(eff_origin) + 1
                continue
            if val == "revert-layer":
                if inline:
                    if decl.important:
                        # Important inline revert-layer drops inline only.
                        min_layer_by_origin[Origin.AUTHOR] = "rules_only"
                    else:
                        # Normal inline revert-layer drops inline, allows all normal rules.
                        min_layer_by_origin[Origin.AUTHOR] = float("inf")
                    continue
                has_lower = any(
                    not d.important and p < position
                    for _, d, inl, orig, p in ordered
                    if not inl and orig is origin
                )
                if not has_lower:
                    if origin is Origin.USER_AGENT:
                        winner = decl
                        break
                    min_origin_rank = cascade_mod._REVERT_ORDER.index(origin) + 1
                    continue
                min_origin_rank = max(
                    min_origin_rank or 0,
                    cascade_mod._REVERT_ORDER.index(origin),
                )
                min_layer_by_origin[origin] = position
                continue
            winner = decl
            break
        if winner is not None:
            winners[phys] = winner
    return winners


def test_logical_cascade_fuzz_matches_bruteforce_reference():
    import random

    modes = (
        "horizontal-tb",
        "vertical-rl",
        "vertical-lr",
        "sideways-rl",
        "sideways-lr",
    )
    dirs = ("ltr", "rtl")
    selectors = ("*", "p", ".x", "div > p.x", "#t")
    decls_pool = (
        ("margin-top", ("1px", "2px", "3px", "revert", "revert-layer")),
        ("margin-right", ("4px", "5px", "revert", "revert-layer")),
        ("margin-bottom", ("6px", "7px", "revert", "revert-layer")),
        ("margin-left", ("8px", "9px", "revert", "revert-layer")),
        ("margin-block-start", ("10px", "11px", "revert", "revert-layer")),
        ("margin-block-end", ("12px", "13px", "revert", "revert-layer")),
        ("margin-inline-start", ("14px", "15px", "revert", "revert-layer")),
        ("margin-inline-end", ("16px", "17px", "revert", "revert-layer")),
        ("margin-inline", ("20px 21px", "22px")),
        ("width", ("30px", "40px", "revert")),
        ("inline-size", ("50px", "60px", "revert-layer")),
        ("border-top-style", ("solid", "none", "dotted")),
        ("border-block-start-style", ("solid", "none", "dashed")),
        ("border-top-width", ("2px", "4px")),
        ("border-block-start-width", ("6px", "8px")),
    )

    def make_decl(rng):
        prop, vals = rng.choice(decls_pool)
        val = rng.choice(vals)
        imp = " !important" if rng.random() < 0.25 else ""
        return f"{prop}: {val}{imp};"

    def make_sheet(rng, origin, use_layers):
        lines = []
        for _ in range(rng.randint(1, 5)):
            sel = rng.choice(selectors)
            body = " ".join(make_decl(rng) for _ in range(rng.randint(1, 4)))
            rule = f"{sel} {{ {body} }}"
            if use_layers and rng.random() < 0.7:
                layer = rng.choice(("a", "b", "a.sub"))
                lines.append(f"@layer {layer} {{ {rule} }}")
            else:
                lines.append(rule)
        return css.parse_stylesheet("\n".join(lines), origin=origin)

    for seed in range(200):
        rng = random.Random(seed)
        wm = rng.choice(modes)
        d = rng.choice(dirs)
        use_layers = rng.random() < 0.6

        parent = E("div", {"class": "p"})
        child = E("p", {"id": "t", "class": "x"}, parent)
        if rng.random() < 0.4:
            child.attributes["style"] = " ".join(
                make_decl(rng) for _ in range(rng.randint(1, 3))
            )

        mode_sheet = css.parse_stylesheet(
            f"p {{ writing-mode: {wm}; direction: {d}; }}", origin=Origin.AUTHOR
        )
        ua = make_sheet(rng, Origin.USER_AGENT, use_layers)
        user = make_sheet(rng, Origin.USER, use_layers)
        author = [make_sheet(rng, Origin.AUTHOR, use_layers), mode_sheet]
        resolver = css.StyleResolver(user_agent=ua, user=user, author=author)
        style = resolver.computed_style(child)

        ref_winners = _reference_logical_cascade(resolver, child, wm, d)
        l2p = properties.LOGICAL_TO_PHYSICAL[(wm, d)]
        context = properties.ComputeContext(
            computed=dict(style),
            parent=resolver.computed_style(parent),
            root_font_size=16.0,
            viewport=(800.0, 600.0),
            is_root=False,
        )
        for phys in (
            "margin-top",
            "margin-right",
            "margin-bottom",
            "margin-left",
            "width",
            "height",
            "border-top-style",
            "border-right-style",
            "border-bottom-style",
            "border-left-style",
            "border-top-width",
            "border-right-width",
            "border-bottom-width",
            "border-left-width",
        ):
            winner = ref_winners.get(phys)
            if winner is None or winner.value in ("revert", "revert-layer", "unset"):
                expected = properties.LONGHANDS[phys].compute(
                    properties.LONGHANDS[phys].initial, context
                )
            else:
                expected = properties.LONGHANDS[phys].compute(winner.value, context)
            assert style[phys] == expected, (seed, wm, d, phys, style[phys], expected)
        for logical_name, phys_name in l2p.items():
            assert style[logical_name] == style[phys_name], (seed, logical_name)


def test_9i_logical_cascade_fuzz_matches_bruteforce_reference():
    import random

    modes = (
        "horizontal-tb",
        "vertical-rl",
        "vertical-lr",
        "sideways-rl",
        "sideways-lr",
    )
    dirs = ("ltr", "rtl")
    selectors = ("*", "p", ".x", "div > p.x", "#t")
    decls_pool = (
        ("scroll-margin-top", ("1px", "2px", "revert", "revert-layer")),
        ("scroll-margin-right", ("4px", "5px", "revert", "revert-layer")),
        ("scroll-margin-bottom", ("6px", "7px", "revert", "revert-layer")),
        ("scroll-margin-left", ("8px", "9px", "revert", "revert-layer")),
        ("scroll-margin-block-start", ("10px", "11px", "revert", "revert-layer")),
        ("scroll-margin-block-end", ("12px", "13px", "revert", "revert-layer")),
        ("scroll-margin-inline-start", ("14px", "15px", "revert", "revert-layer")),
        ("scroll-margin-inline-end", ("16px", "17px", "revert", "revert-layer")),
        ("scroll-margin-inline", ("20px 21px", "22px")),
        ("overflow-x", ("visible", "hidden", "scroll", "revert")),
        ("overflow-y", ("visible", "clip", "auto", "revert-layer")),
        ("overflow-block", ("hidden", "scroll", "auto")),
        ("overflow-inline", ("visible", "clip", "scroll")),
    )
    group_props = tuple(
        dict.fromkeys(p for p, _ in decls_pool if p != "scroll-margin-inline")
    )

    def make_decl(rng):
        prop, vals = rng.choice(decls_pool)
        val = rng.choice(vals)
        imp = " !important" if rng.random() < 0.25 else ""
        return f"{prop}: {val}{imp};"

    def make_sheet(rng, origin, use_layers):
        lines = []
        for _ in range(rng.randint(1, 5)):
            sel = rng.choice(selectors)
            body = " ".join(make_decl(rng) for _ in range(rng.randint(1, 4)))
            rule = f"{sel} {{ {body} }}"
            if use_layers and rng.random() < 0.7:
                layer = rng.choice(("a", "b", "a.sub"))
                lines.append(f"@layer {layer} {{ {rule} }}")
            else:
                lines.append(rule)
        return css.parse_stylesheet("\n".join(lines), origin=origin)

    for seed in range(100):
        rng = random.Random(seed + 5000)
        wm = rng.choice(modes)
        d = rng.choice(dirs)
        use_layers = seed % 2 == 0

        parent = E("div", {"class": "p"})
        child = E("p", {"id": "t", "class": "x"}, parent)
        if rng.random() < 0.4:
            child.attributes["style"] = " ".join(
                make_decl(rng) for _ in range(rng.randint(1, 3))
            )

        mode_sheet = css.parse_stylesheet(
            f"p {{ writing-mode: {wm}; direction: {d}; }}", origin=Origin.AUTHOR
        )
        ua = make_sheet(rng, Origin.USER_AGENT, use_layers)
        user = make_sheet(rng, Origin.USER, use_layers)
        author = [make_sheet(rng, Origin.AUTHOR, use_layers), mode_sheet]
        resolver = css.StyleResolver(user_agent=ua, user=user, author=author)
        computed = resolver.computed_style(child)

        ref_winners = _reference_logical_cascade(resolver, child, wm, d)
        l2p = properties.LOGICAL_TO_PHYSICAL[(wm, d)]
        context = properties.ComputeContext(
            computed=dict(computed),
            parent=resolver.computed_style(parent),
            root_font_size=16.0,
            viewport=(800.0, 600.0),
            is_root=False,
        )
        expected_values = {}
        for phys in (
            "scroll-margin-top",
            "scroll-margin-right",
            "scroll-margin-bottom",
            "scroll-margin-left",
            "overflow-x",
            "overflow-y",
        ):
            winner = ref_winners.get(phys)
            if winner is None or winner.value in ("revert", "revert-layer", "unset"):
                expected_values[phys] = properties.LONGHANDS[phys].compute(
                    properties.LONGHANDS[phys].initial, context
                )
            else:
                expected_values[phys] = properties.LONGHANDS[phys].compute(
                    winner.value, context
                )
        # CSS Overflow 3: visible computes to auto when the other axis is
        # scrollable (hidden, scroll or auto).
        for axis, other in (("overflow-x", "overflow-y"), ("overflow-y", "overflow-x")):
            if expected_values[axis] == "visible" and expected_values[other] in (
                "hidden",
                "scroll",
                "auto",
            ):
                expected_values[axis] = "auto"
        for phys, expected in expected_values.items():
            assert computed[phys] == expected, (
                seed,
                wm,
                d,
                phys,
                computed[phys],
                expected,
            )
        for log_name, phys_name in l2p.items():
            if log_name in group_props:
                assert computed[log_name] == computed[phys_name]


# -- Step 11a: the all shorthand ---------------------------------------------


def _all_style(sheet, html="<div style='color: red'><button id=t>b</button></div>"):
    resolver = css.StyleResolver(author=css.parse_stylesheet(sheet))
    return resolver.computed_style(parse(html).query_selector("#t"))


def test_all_covers_every_longhand_but_direction_and_unicode_bidi():
    covered = properties.SHORTHANDS["all"].longhands
    assert set(properties.LONGHANDS) - set(covered) == {"direction", "unicode-bidi"}
    assert set(properties.parse_declaration("all", "unset")) == set(covered)
    assert properties.parse_declaration("all", "none") is None
    assert properties.parse_declaration("all", "unset unset") is None
    assert css.supports.supports("all", "revert-layer")
    assert not css.supports.supports("all", "red")


@pytest.mark.parametrize(
    ("sheet", "name", "expected"),
    [
        # Against the user-agent sheet's button rules.
        ("button { all: unset }", "display", "inline"),
        ("button { all: unset }", "padding-left", 0.0),
        ("button { all: unset }", "color", values.Color(255, 0, 0)),
        ("button { all: initial }", "color", values.Color(0, 0, 0)),
        ("button { all: inherit }", "display", "block"),
        ("button { all: revert }", "display", "inline-block"),
        # Order, importance and specificity, both ways round.
        ("button { margin-left: 3px } button { all: unset }", "margin-left", 0.0),
        ("button { all: unset } button { margin-left: 3px }", "margin-left", 3.0),
        ("button { all: unset; margin-left: 3px }", "margin-left", 3.0),
        ("button { margin-left: 3px; all: unset }", "margin-left", 0.0),
        ("button { margin-left: 3px !important; all: unset }", "margin-left", 3.0),
        (
            "button { all: unset !important } #t { margin-left: 3px }",
            "margin-left",
            0.0,
        ),
        ("#t { margin: 3px } button { all: unset }", "margin-left", 3.0),
        # revert rolls back to the user-agent origin for every longhand.
        ("button { margin-left: 3px } #t { all: revert }", "margin-left", 0.0),
        # revert-layer to the layer below.
        (
            (
                "@layer a { button { margin-left: 3px } } "
                "@layer b { button { all: revert-layer } }"
            ),
            "margin-left",
            3.0,
        ),
        (
            "@layer a, b; @layer b { #t { all: unset } } button { width: 4px }",
            "width",
            4.0,
        ),
        # Logical longhands are covered, and pair with physical ones.
        ("#t { margin-inline-start: 5px } button { all: unset }", "margin-left", 5.0),
        ("#t { all: unset } button { margin-inline-start: 5px }", "margin-left", 0.0),
        ("button { margin-left: 5px } #t { all: unset }", "margin-inline-start", 0.0),
        # direction is not covered.
        ("button { direction: rtl } #t { all: initial }", "direction", "rtl"),
        # Through var(), and custom properties are untouched.
        ("button { --a: unset; all: var(--a) }", "display", "inline"),
        (
            "button { margin-left: 3px } button { all: var(--missing) }",
            "margin-left",
            0.0,
        ),
        ("button { --a: 2px; all: unset; margin-left: var(--a) }", "margin-left", 2.0),
    ],
)
def test_all_takes_part_in_the_cascade(sheet, name, expected):
    assert _all_style(sheet)[name] == expected


def test_all_in_the_style_attribute_and_over_presentational_hints():
    assert (
        _all_style("", "<div><button id=t style='all: unset'>b</button></div>")[
            "display"
        ]
        == "inline"
    )
    html = "<table><tr><td id=t width=40>x</td></tr></table>"
    assert _all_style("", html)["width"] == 40.0
    assert _all_style("td { all: unset }", html)["width"] == "auto"


def test_all_on_a_pseudo_element():
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(
            "p::before { content: 'a'; margin-left: 4px } p::before { all: unset }"
        )
    )
    style = resolver.computed_style(parse("<p>x</p>").query_selector("p"), "::before")
    # "normal" computes to "none" on ::before.
    assert (style["content"], style["margin-left"]) == ("none", 0.0)


def test_a_rule_keeps_all_as_one_declaration():
    (rule,) = css.parse_stylesheet("p { all: unset; color: red }").rules
    assert [declaration.name for declaration in rule.longhands] == ["all", "color"]


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ("all: unset", "all: unset;"),
        (
            "margin: 1px; all: unset; color: red",
            "all: unset; color: rgb(255, 0, 0);",
        ),
        (
            "color: red !important; all: unset",
            "color: rgb(255, 0, 0) !important; all: unset;",
        ),
        ("all: unset !important; color: red", "all: unset !important;"),
        ("all: unset; all: revert", "all: revert;"),
        ("all: var(--x); margin: 0", "all: var(--x); margin: 0px;"),
    ],
)
def test_all_serializes_and_parses_back(block, expected):
    def text(source):
        (rule,) = css.parse_stylesheet(f"p {{ {source} }}").rules
        return css.serialize.serialize_rule(rule)

    assert text(block) == f"p {{ {expected} }}"
    assert text(expected) == f"p {{ {expected} }}"


def test_expanded_longhands_fold_back_into_all():
    expanded = properties.parse_declaration("all", "unset")
    block = [
        properties.LonghandDeclaration(name, value, False, 0)
        for name, value in expanded.items()
    ]
    assert css.serialize.serialize_declaration_block(block) == "all: unset;"
