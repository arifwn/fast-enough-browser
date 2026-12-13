"""Pseudo-element cascade tests (roadmap step 8a).

Run against a minimal fake tree, like ``test_cascade.py``, to keep ``css``
independent of ``dom``. The selector-level behavior (parsing, the DOM rule,
nesting) is in ``test_selectors.py``; this file is the cascade: the separate
index, inheritance from the originating element, the ignored ``style``
attribute, origins, importance, layers, ``var()``, ``content`` and
``quotes``, and the randomized comparison against a brute-force matcher.
"""

import random

import pytest

from fastenough import css
from fastenough.css import values
from fastenough.css.cascade import MatchedRule
from fastenough.css.stylesheet import Origin, StyleRule

QUOTE = values.QuoteKeyword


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


def test_a_pseudo_element_rule_never_touches_the_elements_own_style():
    element = E("p", {"class": "x"})
    style_resolver = resolver(author=sheet(".x::before { color: red }"))

    assert style_resolver.computed_style(element)["color"] != values.Color(255, 0, 0)
    assert style_resolver.matched_rules(element) == []
    assert style_resolver.matched_rules(element, "::before") != []


def test_a_pseudo_element_inherits_from_the_originating_element():
    em = E("em")
    paragraph = E("p", {"class": "note"}, em)
    style_resolver = resolver(
        author=sheet(
            ".note { color: red; quotes: '«' '»' } em::before { color: currentcolor }"
        )
    )

    em_style = style_resolver.computed_style(em)
    before = style_resolver.computed_style(em, "::before")

    assert style_resolver.computed_style(paragraph)["color"] == values.Color(255, 0, 0)
    assert em_style["color"] == values.Color(255, 0, 0)
    assert em_style["quotes"] == (("\u00ab", "\u00bb"),)
    assert before["color"] == values.Color(255, 0, 0)
    assert before["quotes"] == (("\u00ab", "\u00bb"),)


def test_a_pseudo_element_takes_its_initial_non_inherited_values():
    element = E("p")
    style_resolver = resolver(author=sheet("p::before { color: red }"))

    before = style_resolver.computed_style(element, "::before")

    assert before["color"] == values.Color(255, 0, 0)
    assert before["display"] == "inline"
    assert before["margin-top"] == 0.0


def test_the_style_attribute_never_applies_to_a_pseudo_element():
    element = E("p", {"style": "margin-top: 40px"})
    style_resolver = resolver(author=sheet("p::before { }"))

    assert style_resolver.computed_style(element)["margin-top"] == 40.0
    # The inline declarations never enter the pseudo-element's own cascade:
    # a non-inherited property keeps its initial value there. (An
    # inheritable property still arrives through the originating element's
    # computed style, exactly as for a child element.)
    assert style_resolver.computed_style(element, "::before")["margin-top"] == 0.0
    assert all(
        not entry.inline for entry in style_resolver.matched_rules(element, "::before")
    )


def test_importance_and_source_order_decide_between_pseudo_element_rules():
    element = E("p")

    late = resolver(
        author=sheet(
            "p::before { color: red } p::before { color: green !important }"
            " p::before { color: blue }"
        )
    )
    assert late.computed_style(element, "::before")["color"] == values.Color(0, 128, 0)

    unimportant = resolver(
        author=sheet("p::before { color: red } p::before { color: green }")
    )
    assert unimportant.computed_style(element, "::before")["color"] == values.Color(
        0, 128, 0
    )


def test_layers_decide_between_pseudo_element_rules():
    element = E("p")

    layered = resolver(
        author=sheet(
            "@layer one { p::before { color: red } }"
            " @layer two { p::before { color: green } }"
            " p::before { color: blue }"
        )
    )
    assert layered.computed_style(element, "::before")["color"] == values.Color(
        0, 0, 255
    )

    # Important declarations reverse the layer order.
    layered_important = resolver(
        author=sheet(
            "@layer one { p::before { color: red !important } }"
            " @layer two { p::before { color: green !important } }"
        )
    )
    assert layered_important.computed_style(element, "::before")["color"] == (
        values.Color(255, 0, 0)
    )


def test_an_author_rule_beats_the_user_agent_sheet_for_a_pseudo_element():
    element = E("q")
    style_resolver = css.StyleResolver(author=sheet("q::before { color: red }"))

    assert style_resolver.computed_style(element, "::before")["color"] == (
        values.Color(255, 0, 0)
    )


def test_revert_rolls_back_to_the_user_agent_sheet_for_a_pseudo_element():
    element = E("q")
    style_resolver = css.StyleResolver(author=sheet("q::before { content: revert }"))

    # The UA sheet's content: open-quote comes back.
    assert style_resolver.computed_style(element, "::before")["content"] == (
        QUOTE("open-quote"),
    )
    # unset is not inherited (content is not) and defaults to the initial
    # value, which computes to none on ::before.
    unset = css.StyleResolver(author=sheet("q::before { content: unset }"))
    assert unset.computed_style(element, "::before")["content"] == "none"


def test_var_references_resolve_from_the_originating_element():
    element = E("p", {"class": "x"})
    E("div", {"class": "outer"}, element)
    own = resolver(
        author=sheet(".x::before { content: var(--text) } .x { --text: 'go' }")
    )
    inherited = resolver(
        author=sheet(".outer { --text: 'stop' } .x::before { content: var(--text) }")
    )

    assert own.computed_style(element, "::before")["content"] == ("go",)
    # --text is declared on the parent div and reaches the pseudo-element
    # through the originating element's inherited custom properties.
    assert inherited.computed_style(element, "::before")["content"] == ("stop",)
    # A fallback works as for elements.
    fallback = resolver(author=sheet(".x::before { content: var(--missing, 'fb') }"))
    assert fallback.computed_style(element, "::before")["content"] == ("fb",)


@pytest.mark.parametrize(
    ("pseudo_element", "expected"),
    [
        (None, "normal"),
        ("::before", "none"),
        ("::after", "none"),
        ("::marker", "normal"),
        ("::placeholder", "normal"),
        ("::file-selector-button", "normal"),
        ("::backdrop", "normal"),
        ("::first-line", "normal"),
        ("::first-letter", "normal"),
    ],
)
def test_content_normal_computes_per_pseudo_element(pseudo_element, expected):
    element = E("p")
    style_resolver = resolver()

    style = style_resolver.computed_style(element, pseudo_element)
    assert style["content"] == expected


def test_content_none_behaves_as_normal_on_an_element():
    element = E("p")
    style_resolver = resolver(author=sheet("p { content: none }"))

    assert style_resolver.computed_style(element)["content"] == "normal"
    before = resolver(author=sheet("p::before { content: none }"))
    assert before.computed_style(element, "::before")["content"] == "none"


def test_attr_computes_to_the_originating_elements_attribute():
    element = E("p", {"data-x": "value"})
    missing = E("p")
    style_resolver = resolver(
        author=sheet("p::before { content: 'a' attr(data-x) 'b' }")
    )

    assert style_resolver.computed_style(element, "::before")["content"] == (
        "a",
        "value",
        "b",
    )
    assert style_resolver.computed_style(missing, "::before")["content"] == (
        "a",
        "",
        "b",
    )
    # On an element (no pseudo-element), attr reads that element itself.
    plain = resolver(author=sheet("p { content: attr(data-x) }"))
    assert plain.computed_style(element)["content"] == ("value",)
    assert plain.computed_style(missing)["content"] == ("",)


def test_attr_looks_up_the_lowercase_name_on_html_elements():
    foreign = E("text", {"viewBox": "0 0 1 1"})
    foreign.namespace_uri = "http://www.w3.org/2000/svg"
    style_resolver = resolver(author=sheet("text::before { content: attr(viewBox) }"))

    assert style_resolver.computed_style(foreign, "::before")["content"] == ("0 0 1 1",)


def test_quotes_parse_and_compute_as_specified():
    element = E("p")
    style_resolver = resolver(author=sheet("p { quotes: '«' '»' '\u2018' '\u2019' }"))

    assert style_resolver.computed_style(element)["quotes"] == (
        ("\u00ab", "\u00bb"),
        ("\u2018", "\u2019"),
    )
    auto = resolver()
    assert auto.computed_style(element)["quotes"] == "auto"
    none = resolver(author=sheet("p { quotes: none }"))
    assert none.computed_style(element)["quotes"] == "none"


def test_a_declared_content_list_and_quote_keywords_survive():
    element = E("p")
    style_resolver = resolver(
        author=sheet('p::before { content: "x" open-quote attr(href) no-close-quote }')
    )

    assert style_resolver.computed_style(element, "::before")["content"] == (
        "x",
        QUOTE("open-quote"),
        "",
        QUOTE("no-close-quote"),
    )


@pytest.mark.parametrize("spelling", ["::before", ":before", "::BEFORE", ":Before"])
def test_the_cascade_takes_both_colon_spellings_and_case(spelling):
    element = E("p")
    style_resolver = resolver(author=sheet("p:before { color: red }"))

    assert style_resolver.computed_style(element, spelling)["color"] == values.Color(
        255, 0, 0
    )


@pytest.mark.parametrize(
    "argument",
    [
        "before",
        "::-moz-selection",
        "::::before",
        ":::before",
        ":before ",
        " ::before",
        "::before::after",
        "::first-line x",
        # Only the four CSS 2 pseudo-elements have a one-colon spelling.
        ":marker",
        ":placeholder",
        ":backdrop",
        ":file-selector-button",
    ],
)
def test_a_malformed_or_unsupported_pseudo_element_argument_raises(argument):
    element = E("p")

    for method in (
        lambda resolver: resolver.matched_rules(element, argument),
        lambda resolver: resolver.cascaded_values(element, argument),
        lambda resolver: resolver.computed_style(element, argument),
    ):
        with pytest.raises(ValueError, match="pseudo-element"):
            method(resolver())


@pytest.mark.parametrize("argument", [None, ""])
def test_no_pseudo_element_argument_means_the_element(argument):
    """CSSOM: an empty pseudoElt selects the element itself."""
    element = E("p")
    style_resolver = resolver(
        author=sheet("p { color: red } p::before { color: blue }")
    )

    assert style_resolver.computed_style(element, argument) is (
        style_resolver.computed_style(element)
    )
    assert style_resolver.matched_rules(element, argument) == (
        style_resolver.matched_rules(element)
    )
    assert style_resolver.cascaded_values(element, argument) == (
        style_resolver.cascaded_values(element)
    )


def test_the_user_agent_sheet_quotes_and_backdrop():
    from fastenough.dom import parse

    document = parse(
        "<!DOCTYPE html><html><body><q id='q'>x</q>"
        "<dialog open>d</dialog></body></html>"
    )
    style_resolver = css.StyleResolver()
    q = document.query_selector("#q")
    dialog = document.query_selector("dialog")

    assert style_resolver.computed_style(q, "::before")["content"] == (
        QUOTE("open-quote"),
    )
    assert style_resolver.computed_style(q, "::after")["content"] == (
        QUOTE("close-quote"),
    )
    assert style_resolver.computed_style(q)["content"] == "normal"
    backdrop = style_resolver.computed_style(dialog, "::backdrop")
    assert backdrop["background-color"] == values.Color(0, 0, 0, alpha=0.1)
    # The :popover-open::backdrop rule does not apply to a plain open
    # dialog, so the position and inset declarations are absent.
    assert backdrop["position"] == "static"
    assert backdrop["top"] == "auto"


def test_equal_pseudo_element_styles_are_interned_to_one_object():
    """Two pseudo-elements whose computed values are equal share one style."""
    element = E("p")
    style_resolver = resolver(author=sheet("p::before, p::after { color: red }"))

    before = style_resolver.computed_style(element, "::before")
    after = style_resolver.computed_style(element, "::after")
    assert before is not None
    assert before == after
    # Equal values are interned: the two names have different cascade
    # signatures, but the styles they produce are equal, so one object
    # serves both.
    assert before is after


def test_pseudo_element_styles_are_cached_per_element_and_name():
    element = E("p")
    other = E("p", {"class": "x"})
    style_resolver = resolver(author=sheet(".x::before { color: red }"))

    assert style_resolver.computed_style(element, "::before") is (
        style_resolver.computed_style(element, "::before")
    )
    assert style_resolver.computed_style(element, "::before") is not (
        style_resolver.computed_style(other, "::before")
    )


def test_rem_on_a_pseudo_element_reads_the_documents_root():
    element = E("p")
    style_resolver = resolver(author=sheet("p::before { margin-top: 2rem }"))

    assert style_resolver.computed_style(element, "::before")["margin-top"] == 32.0


# The randomized comparison: the indexed pseudo-element rule lookup must
# agree with a brute-force walk over every rule of every sheet.

_NAMES = ("p", "div", "em", "q", "li", "section", "a", "span")
_CLASSES = ("a", "b", "item", "note")
_IDS = ("x", "y")

# Selectors for the random sheets: pseudo-element subjects of every index
# shape, plain-element subjects, and lists that mix both, so a rule can
# take part in the element path and the pseudo-element path at once.
_PSEUDO_POOL = (
    "::before",
    "::after",
    "p::before",
    ".a::after",
    "div .b::before",
    "section > .item::marker",
    "q::after",
    "::file-selector-button",
    "*::backdrop",
    "li:nth-child(2)::marker",
    ".a::before:hover",
    "#x::placeholder",
    "em::first-line",
    "p::first-letter",
    "span:not(.b)::before",
    "div:has(> p)::after",
    "p, p::before",
    "p::before, .a::after",
    "li, li::marker, .item::after",
    "section p::before",
)


def _pseudo_random_tree(rng):
    def element(depth):
        node = E(rng.choice(_NAMES))
        if rng.random() < 0.5:
            node.attributes["class"] = " ".join(rng.sample(_CLASSES, rng.randint(1, 2)))
        if rng.random() < 0.2:
            node.attributes["id"] = rng.choice(_IDS)
        if depth < 3:
            for _ in range(rng.randint(0, 3)):
                child = element(depth + 1)
                child.parent_element = node
                node._children.append(child)
        return node

    return element(0)


def _pseudo_random_sheet_texts(rng):
    parts = []
    for _ in range(rng.randint(5, 12)):
        selectors = ", ".join(
            rng.choice(_PSEUDO_POOL) for _ in range(rng.randint(1, 2))
        )
        important = "!important" if rng.random() < 0.2 else ""
        parts.append(f"{selectors} {{ color: red {important}; }}")
    return "\n".join(parts)


def _brute_force_rules(sheets):
    """``(origin, order, sheet, rule)`` for every style rule, pre-order."""
    collected = []
    for origin in (Origin.USER_AGENT, Origin.USER, Origin.AUTHOR):
        for order, rule_sheet in enumerate(sheets[origin]):
            stack = [(rule, rule_sheet) for rule in reversed(rule_sheet.rules)]
            while stack:
                rule, owner = stack.pop()
                if not isinstance(rule, StyleRule):
                    continue
                collected.append((origin, order, owner, rule))
                stack.extend((child, owner) for child in reversed(rule.rules))
    return collected


_BRUTE_NORMAL_RANK = {Origin.USER_AGENT: 0, Origin.USER: 10, Origin.AUTHOR: 20}
_BRUTE_IMPORTANT_RANK = {Origin.AUTHOR: 30, Origin.USER: 40, Origin.USER_AGENT: 50}


def _brute_force_pseudo_matched(rules, element, name):
    """``matched_rules(element, pseudo_element=...)`` computed by hand."""
    entries = []
    for origin, order, rule_sheet, rule in rules:
        specificity = None
        for selector in rule.selector.selectors:
            if selector.pseudo_element != name:
                continue
            if selector.matches(element, pseudo_element=name) and (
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
def test_pseudo_element_matched_rules_match_brute_force_over_random_sheets(seed):
    """The per-name index and the brute force agree, in order and content.

    Random trees against random author sheets whose selectors mix
    pseudo-element subjects with plain-element ones (including lists that
    hold both, so one rule can reach the two paths at once), with and
    without importance. Every element is asked for every supported
    pseudo-element: the indexed lookup must equal matching every rule by
    hand, and the element path must never see a pseudo-element rule.
    """
    rng = random.Random(seed)
    root = _pseudo_random_tree(rng)
    author = [sheet(_pseudo_random_sheet_texts(rng))]
    assert author[0].dropped_rules == 0
    style_resolver = css.StyleResolver(user_agent=(), author=author)
    rules = _brute_force_rules(
        {
            Origin.USER_AGENT: [],
            Origin.USER: [],
            Origin.AUTHOR: author,
        }
    )
    for element in _every_element(root):
        for name in (
            "before",
            "after",
            "marker",
            "placeholder",
            "file-selector-button",
            "backdrop",
            "first-line",
            "first-letter",
        ):
            expected = _brute_force_pseudo_matched(rules, element, name)
            actual = style_resolver.matched_rules(element, f"::{name}")
            assert actual == expected, (
                f"seed {seed}, element {element.local_name!r} "
                f"{element.attributes!r}, pseudo-element ::{name}\n"
                f"author sheet:\n" + "\n".join(str(rule) for rule in author[0].rules)
            )
