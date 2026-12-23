"""Serialization of selectors (roadmap step 7b).

CSSOM's "serialize a selector" over compiled selectors: a hand table
covering every filter kind, combinator, escape, case and ``An+B`` form,
plus the nesting spec's absolutization; a randomized round trip checked
for idempotence and for matching the same elements; and the user-agent
sheet.
"""

import random

import pytest

from fastenough import css
from fastenough.css import selectors, serialize
from fastenough.dom import parse

# -- The hand table -------------------------------------------------------------

SELECTOR_CASES = [
    # Type selectors keep their written case; escapes are decoded at parse
    # and re-escaped canonically.
    ("a", "a"),
    ("DIV", "DIV"),
    (r"\64 iv", "div"),
    ("*", "*"),
    ("*.warning", "*.warning"),
    # Combinators: one space for the descendant, spaces around the rest.
    ("div span", "div span"),
    ("div>span", "div > span"),
    ("div  +  span", "div + span"),
    ("div ~ span", "div ~ span"),
    ("* b", "* b"),
    # A list is joined with ", ".
    ("h1, h2", "h1, h2"),
    ("a, div > .x, #y", "a, div > .x, #y"),
    # ids and classes through the identifier idiom.
    ("#main", "#main"),
    (r".\31 23", r".\31 23"),
    (".foo.bar", ".foo.bar"),
    ("a.foo#bar", "a.foo#bar"),
    # Attribute selectors: the name as written, the value as a string,
    # " i" for the flag, the "s" spelling dropped (CSSOM has no case for it).
    ("[a]", "[a]"),
    ("[DATA-X]", "[DATA-X]"),
    ("[a=b]", '[a="b"]'),
    ('[a="b"]', '[a="b"]'),
    ("[a~=b]", '[a~="b"]'),
    ("[a|=b]", '[a|="b"]'),
    ("[a^=b]", '[a^="b"]'),
    ("[a$=b]", '[a$="b"]'),
    ("[a*=b]", '[a*="b"]'),
    ("[data-x=v i]", '[data-x="v" i]'),
    ("[data-x=v s]", '[data-x="v"]'),
    ('[data-x="1" i]', '[data-x="1" i]'),
    ('[title="a\\"b"]', '[title="a\\"b"]'),
    # No-argument pseudo-classes keep their written spelling and case.
    ("a:root", "a:root"),
    ("a:scope", "a:scope"),
    ("a:empty", "a:empty"),
    ("a:first-child", "a:first-child"),
    ("a:last-child", "a:last-child"),
    ("a:only-child", "a:only-child"),
    ("a:first-of-type", "a:first-of-type"),
    ("a:last-of-type", "a:last-of-type"),
    ("a:only-of-type", "a:only-of-type"),
    ("a:link", "a:link"),
    ("a:any-link", "a:any-link"),
    ("a:visited", "a:visited"),
    ("a:defined", "a:defined"),
    ("a:open", "a:open"),
    ("a:disabled", "a:disabled"),
    ("a:enabled", "a:enabled"),
    ("a:checked", "a:checked"),
    ("a:default", "a:default"),
    ("a:required", "a:required"),
    ("a:optional", "a:optional"),
    ("a:read-write", "a:read-write"),
    ("a:read-only", "a:read-only"),
    ("a:placeholder-shown", "a:placeholder-shown"),
    # Pseudo-elements: CSSOM always writes "::" plus the name, so the
    # legacy spellings come back modernized; the user action pseudo-classes
    # after one keep their place; an unknown -webkit- name is already
    # lowercase, as Selectors 4 section 3.9 requires.
    ("q::before", "q::before"),
    ("q::BEFORE", "q::before"),
    ("q:before", "q::before"),
    (":after", "::after"),
    ("*::marker", "*::marker"),
    ("input::file-selector-button:hover", "input::file-selector-button:hover"),
    ("::file-selector-button:focus-visible", "::file-selector-button:focus-visible"),
    ("dialog::backdrop", "dialog::backdrop"),
    ("input::-webkit-Slider-Thumb", "input::-webkit-slider-thumb"),
    ("li:first-line", "li::first-line"),
    (".a .b::after", ".a .b::after"),
    ("a:hover", "a:hover"),
    ("a:HOVER", "a:HOVER"),
    ("a:active", "a:active"),
    ("a:focus", "a:focus"),
    ("a:focus-visible", "a:focus-visible"),
    ("a:focus-within", "a:focus-within"),
    ("a:target", "a:target"),
    ("a:popover-open", "a:popover-open"),
    ("a:modal", "a:modal"),
    ("a:fullscreen", "a:fullscreen"),
    ("a:autofill", "a:autofill"),
    ("a:-webkit-autofill", "a:-webkit-autofill"),
    (":heading", ":heading"),
    (":HEADING", ":HEADING"),
    # An+B through CSS Syntax 3's rule: the spelling is not kept.
    ("a:nth-child(2n+1)", "a:nth-child(2n+1)"),
    ("a:nth-child(odd)", "a:nth-child(2n+1)"),
    ("a:nth-child(even)", "a:nth-child(2n)"),
    ("a:nth-child(ODD)", "a:nth-child(2n+1)"),
    ("a:nth-child(-n+3)", "a:nth-child(-n+3)"),
    ("a:nth-child(0n+5)", "a:nth-child(5)"),
    ("a:nth-child(n)", "a:nth-child(n)"),
    ("a:nth-child(+n)", "a:nth-child(n)"),
    ("a:nth-child(n+2)", "a:nth-child(n+2)"),
    ("a:nth-child(-n)", "a:nth-child(-n)"),
    ("a:nth-child(5)", "a:nth-child(5)"),
    ("a:nth-child(-5)", "a:nth-child(-5)"),
    ("a:nth-child( 2n + 1 )", "a:nth-child(2n+1)"),
    ("a:nth-child(2n-3)", "a:nth-child(2n-3)"),
    ("a:nth-child(2N)", "a:nth-child(2n)"),
    ("a:nth-last-child(4n)", "a:nth-last-child(4n)"),
    ("a:nth-of-type(3n+1)", "a:nth-of-type(3n+1)"),
    ("a:nth-last-of-type(-2n+4)", "a:nth-last-of-type(-2n+4)"),
    ("a:NTH-CHILD(2)", "a:NTH-CHILD(2)"),
    # An over-long literal clamps at parse, and the clamped value sticks.
    ("a:nth-child(99999999999n)", "a:nth-child(2147483647n)"),
    # of S keeps its list; the "of" keyword is written lowercase.
    ("li:nth-child(2n+1 of .x, #y)", "li:nth-child(2n+1 of .x, #y)"),
    ("li:nth-child(odd of li)", "li:nth-child(2n+1 of li)"),
    ("li:nth-last-child(1 of .a > .b)", "li:nth-last-child(1 of .a > .b)"),
    # Logical pseudo-classes with their lists, the written name and case.
    ("a:not(.b)", "a:not(.b)"),
    ("a:NOT(.b)", "a:NOT(.b)"),
    ("a:is(div, span)", "a:is(div, span)"),
    ("a:where(#x)", "a:where(#x)"),
    ("a:is(:not(.b), .c)", "a:is(:not(.b), .c)"),
    ("a:is(div > .x, *)", "a:is(div > .x, *)"),
    # A forgiving list drops its invalid items at parse, so they are not
    # serialized; an empty or all-dropped list is valid and matches nothing.
    ("a:is(3, .x)", "a:is(.x)"),
    ("a:is(.x, bogus:)", "a:is(.x)"),
    ("a:is()", "a:is()"),
    ("a:where(bogus:)", "a:where()"),
    # :has() with each leading combinator.
    ("a:has(b)", "a:has(b)"),
    ("a:has(> b)", "a:has(> b)"),
    ("a:has(+ b)", "a:has(+ b)"),
    ("a:has(~ b)", "a:has(~ b)"),
    ("a:has(> b, ~ c)", "a:has(> b, ~ c)"),
    ("a:has(b > c)", "a:has(b > c)"),
    ("a:has(:is(.x, .y))", "a:has(:is(.x, .y))"),
    # :heading() sorts its levels (the parse keeps a set).
    (":heading(1)", ":heading(1)"),
    (":heading(2, 1)", ":heading(1, 2)"),
    (":heading(6)", ":heading(6)"),
    # The nesting selector: a bare "&" stays, a written "&" in a compound
    # stays, and CSS Nesting absolutizes a relative selector.
    ("&", "&"),
    ("& > .foo", "& > .foo"),
    ("&.foo", "&.foo"),
    ("div&", "div&"),
    ("& + b", "& + b"),
]


@pytest.mark.parametrize(("text", "expected"), SELECTOR_CASES)
def test_serialize_selector_table(text, expected):
    assert serialize.serialize_selector(selectors.compile(text)) == expected


@pytest.mark.parametrize(("text", "expected"), SELECTOR_CASES)
def test_the_table_is_idempotent(text, expected):
    """Serializing, reparsing and serializing again gives the same text."""
    once = serialize.serialize_selector(selectors.compile(text))
    twice = serialize.serialize_selector(selectors.compile(once))

    assert once == expected
    assert twice == expected


@pytest.mark.parametrize(("text", "expected"), SELECTOR_CASES)
def test_the_table_keeps_specificity(text, expected):
    """Reparsing the serialization keeps every selector's specificity."""
    original = selectors.compile(text)
    reparsed = selectors.compile(serialize.serialize_selector(original))

    assert [item.specificity for item in reparsed.selectors] == [
        item.specificity for item in original.selectors
    ]


def test_serialize_selector_takes_one_complex_selector():
    (complex_selector, _) = selectors.compile("a > .b, c").selectors

    assert serialize.serialize_selector(complex_selector) == "a > .b"


# -- The randomized round trip ---------------------------------------------------


class FakeElement:
    """The element protocol the matcher needs, as in the cascade tests."""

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


_TAGS = ("div", "p", "span", "ul", "li", "h1", "h2", "a", "input", "fieldset")
_CLASSES = ("a", "b", "c")
_IDS = ("one", "two", "three")


def _random_tree(rng):
    """A random tree with ids, classes, attributes and form/link elements."""

    def element(depth):
        name = rng.choice(_TAGS)
        attributes = {}
        if rng.random() < 0.5:
            attributes["class"] = " ".join(
                rng.sample(_CLASSES, rng.randint(1, len(_CLASSES)))
            )
        if rng.random() < 0.25:
            attributes["id"] = rng.choice(_IDS)
        if rng.random() < 0.3:
            attributes[rng.choice(("data-x", "DATA-X", "title"))] = rng.choice(
                ("v", "w", "1", "2")
            )
        if name == "a" and rng.random() < 0.7:
            attributes["href"] = "x"
        if name == "input" and rng.random() < 0.5:
            attributes["disabled"] = ""
        children = []
        if depth < 4:
            for _ in range(rng.randrange(4)):
                children.append(element(depth + 1))
        return FakeElement(name, attributes, *children)

    return element(0)


def _walk(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node._children))


_NTH_FORMS = ("odd", "even", "2n+1", "-n+3", "0n+5", "n", "n+2", "-n", "3", "-1")
_NTH_FUNCTIONS = ("nth-child", "nth-last-child", "nth-of-type", "nth-last-of-type")
# Pseudo-elements for the random generator: the eight supported names, a
# legacy one-colon spelling for the Level 1 and 2 four, a user action
# pseudo-class that may follow one, and an unknown -webkit- name whose
# serialization Selectors 4 section 3.9 pins to lowercase.
_PSEUDO_NAMES = (
    "before",
    "after",
    "marker",
    "placeholder",
    "file-selector-button",
    "backdrop",
    "first-line",
    "first-letter",
)
_LEGACY_PSEUDO_NAMES = ("before", "after", "first-line", "first-letter")
_PSEUDO_ELEMENT_STATES = ("hover", "active", "focus", "focus-within", "focus-visible")


def _compound(rng, depth=0):
    """One random compound: a simple selector then zero or more filters."""
    parts = []
    choice = rng.random()
    if choice < 0.35:
        parts.append(rng.choice(_TAGS))
    elif choice < 0.45:
        parts.append(rng.choice(("div", "DIV", "P")))
    elif choice < 0.5:
        parts.append("*")
    if rng.random() < 0.4:
        parts.append("." + rng.choice(_CLASSES))
    if rng.random() < 0.25:
        parts.append("#" + rng.choice(_IDS))
    if rng.random() < 0.35:
        parts.append(
            rng.choice(("[data-x]", "[data-x=v]", '[data-x="1" i]', '[title="2"]'))
        )
    if rng.random() < 0.45:
        pick = rng.random()
        if pick < 0.3:
            parts.append(
                ":"
                + rng.choice(
                    ("first-child", "last-child", "only-child", "empty", "root")
                )
            )
        elif pick < 0.55:
            parts.append(f":{rng.choice(_NTH_FUNCTIONS)}({rng.choice(_NTH_FORMS)})")
        elif pick < 0.7:
            parts.append(
                ":nth-child("
                + rng.choice(_NTH_FORMS)
                + " of ."
                + rng.choice(_CLASSES)
                + ")"
            )
        elif pick < 0.85 and depth < 3:
            function = rng.choice(("is", "not", "where"))
            parts.append(f":{function}({_compound(rng, depth + 1)})")
        elif depth == 0:
            # A :has() inside a :has() is invalid, so only the outermost
            # compound gets one.
            parts.append(
                ":has(" + rng.choice(("", ">", "+", "~")) + _compound(rng, 1) + ")"
            )
        else:
            parts.append(":" + rng.choice(("first-child", "last-child")))
    if not parts:
        parts.append(rng.choice(_TAGS))
    return "".join(parts)


def _selector(rng):
    parts = [_compound(rng)]
    for _ in range(rng.randrange(4)):
        parts.append(rng.choice((" ", " > ", " + ", " ~ ")))
        parts.append(_compound(rng))
    if rng.random() < 0.3:
        # A pseudo-element ends the last compound (never a middle one),
        # written with either colon spelling where the legacy one exists,
        # optionally followed by user action pseudo-classes.
        if rng.random() < 0.4:
            parts.append(":" + rng.choice(_LEGACY_PSEUDO_NAMES))
        else:
            parts.append("::" + rng.choice(_PSEUDO_NAMES))
        if rng.random() < 0.4:
            parts.append(":" + rng.choice(_PSEUDO_ELEMENT_STATES))
    text = "".join(parts)
    if rng.random() < 0.2:
        # A list of two random complex selectors.
        text += ", " + _compound(rng)
    return text


@pytest.mark.parametrize("seed", range(300))
def test_a_random_selector_round_trips(seed):
    """Idempotent text, and the same matching on a random tree.

    The generator covers every filter kind (ids, classes, attributes,
    argument-less and functional pseudo-classes, ``An+B`` with and without
    ``of S``, logical pseudo-classes, ``:has()`` with each leading
    combinator), every combinator, written case and lists.
    """
    rng = random.Random(seed)
    root = _random_tree(rng)
    nodes = list(_walk(root))
    for _ in range(8):
        text = _selector(rng)
        compiled = selectors.compile(text)
        once = serialize.serialize_selector(compiled)
        reparsed = selectors.compile(once)
        assert serialize.serialize_selector(reparsed) == once, (
            f"seed {seed}: {text!r} -> {once!r}"
        )
        assert [item.specificity for item in reparsed.selectors] == [
            item.specificity for item in compiled.selectors
        ], f"seed {seed}: {text!r} -> {once!r}"
        for node in nodes:
            assert reparsed.matches(node) is compiled.matches(node), (
                f"seed {seed}: {text!r} -> {once!r} on {node!r}"
            )


@pytest.mark.parametrize("seed", range(30))
def test_a_random_nested_selector_serializes_absolutized(seed):
    """CSS Nesting's cssom: a relative selector gets its implied ``&``."""

    parent = selectors.compile("div")
    rng = random.Random(seed)
    for _ in range(10):
        text = rng.choice(
            (
                "> ." + rng.choice(_CLASSES),
                "+ " + rng.choice(_TAGS),
                "~ #" + rng.choice(_IDS),
                "." + rng.choice(_CLASSES),
                "& span",
                "& > p",
                ":hover",
            )
        )
        relative = selectors.compile_relative(text, parent)
        once = serialize.serialize_selector(relative)
        reparsed = selectors.compile_relative(once, parent)

        assert serialize.serialize_selector(reparsed) == once
        assert once.startswith("&")


# -- The user-agent sheet --------------------------------------------------------


def test_every_user_agent_selector_round_trips():
    """Every style rule of the user-agent sheet: a fixed point, the same
    specificity, and the same matching on a sample page."""

    document = parse(
        "<html><head><title>t</title></head><body>"
        "<dialog open><p>text</p></dialog>"
        "<div popover>x</div>"
        "<ul><li>a</li><li>b</li><li>c</li></ul>"
        "<h1>h</h1><h2>h</h2><blockquote>q</blockquote>"
        "<a href='#'>link</a><form><fieldset disabled><input></fieldset></form>"
        "<table><caption>c</caption><tr><td>d</td></tr></table>"
        "<template><div>t</div></template><span></span></body></html>"
    )
    elements = [document.body, *document.body.query_selector_all("*")]
    for rule in css.default_stylesheet().style_rules():
        text = serialize.serialize_selector(rule.selector)
        namespaces = selectors.Namespaces(
            "http://www.w3.org/1999/xhtml", (("svg", "http://www.w3.org/2000/svg"),)
        )
        reparsed = selectors.compile(text, namespaces=namespaces)

        assert serialize.serialize_selector(reparsed) == text
        assert [item.specificity for item in reparsed.selectors] == [
            item.specificity for item in rule.selector.selectors
        ]
        for element in elements:
            assert reparsed.matches(element) is rule.selector.matches(element)


def test_spellings_of_one_selector_compare_equal():
    """The written pseudo-class names are kept for serialization only."""
    assert (
        selectors.compile("li:first-child").selectors[0]
        == (selectors.compile("li:nth-child(1)").selectors[0])
    )


# KELVIN SIGN (U+212A) lowercases to "k" under str.lower(), but selectors
# are ASCII case-insensitive, so it is never the letter k.


def test_a_pseudo_class_name_is_ascii_case_insensitive_only():
    with pytest.raises(selectors.SelectorError):
        selectors.compile(":lin\\212A")


def test_a_type_selector_is_ascii_case_insensitive_only():
    doc = parse("<kbd>k</kbd>")
    assert list(selectors.compile("\\212A bd").select(doc)) == []
    assert len(list(selectors.compile("KBD").select(doc))) == 1


def test_the_i_flag_is_ascii_case_insensitive_only():
    doc = parse("<p data-x=k>k</p>")
    assert list(selectors.compile('[data-x="\\212A" i]').select(doc)) == []
    assert len(list(selectors.compile('[data-x="K" i]').select(doc))) == 1
