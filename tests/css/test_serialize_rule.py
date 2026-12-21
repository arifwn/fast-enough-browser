"""Serialization of rules and style sheets (roadmap step 7b).

CSSOM's "serialize a CSS rule" and a whole sheet: a hand table per rule
type with the exact expected text, a structure round trip (the reparsed
sheet has the same rule tree and serializes to the same text) over
hand-written sheets, a randomized generator and the user-agent sheet,
cascade equivalence between a sheet and its serialization, and the
inlining of loaded imports for the CSS inliner.
"""

import random

import pytest

from fastenough import css
from fastenough.css import parser as css_parser
from fastenough.css import serialize
from fastenough.css.media import MediaContext
from fastenough.css.stylesheet import (
    AnonymousLayer,
    ContainerRule,
    ImportRule,
    KeyframeRule,
    KeyframesRule,
    LayerBlockRule,
    LayerStatementRule,
    MediaRule,
    NamespaceRule,
    NestedDeclarationsRule,
    Origin,
    ScopeRule,
    StyleRule,
    SupportsRule,
)

# -- The hand table ---------------------------------------------------------------

RULE_CASES = [
    # A style rule without nested rules is one line, whatever it holds.
    ("a { color: red }", "a { color: rgb(255, 0, 0); }"),
    ("a { }", "a { }"),
    ("a { bogus: x; }", "a { }"),
    ("a { color: red !important }", "a { color: rgb(255, 0, 0) !important; }"),
    ("a { color: red; margin: 0 }", "a { color: rgb(255, 0, 0); margin: 0px; }"),
    # With nested rules the declarations and each child take their own
    # line, two spaces in, and the closing brace a newline of its own.
    (
        "a { color: red; b { color: blue } }",
        "a {\n  color: rgb(255, 0, 0);\n  & b { color: rgb(0, 0, 255); }\n}",
    ),
    (
        "a { b { color: blue } }",
        "a {\n  & b { color: rgb(0, 0, 255); }\n}",
    ),
    # A nested rule's selector serializes absolutized; declarations after
    # a nested rule become the nested declarations rule, which is its
    # declaration block alone.
    (
        ".a { & span { color: red } top: 1px }",
        ".a {\n  & span { color: rgb(255, 0, 0); }\n  top: 1px;\n}",
    ),
    # An empty nested declarations rule is skipped, as CSSOM filters the
    # empty strings out of a group; an empty nested style rule stays,
    # as WPT's nested-declarations-cssom.html shows ("& { }").
    (
        ".a { & { } color: red }",
        ".a {\n  & { }\n  color: rgb(255, 0, 0);\n}",
    ),
    # The indent is the spec's fixed two spaces, not cumulative: every
    # child's first line is indented once and its own lines stay relative
    # to itself (CSSOM issue 5494, the browsers' output).
    (
        "@media all { @media all { p { color: red } } }",
        "@media all {\n  @media all {\n  p { color: rgb(255, 0, 0); }\n}\n}",
    ),
    # Conditional and layer blocks.
    ("@media print { }", "@media print { }"),
    ("@media { p { color: red } }", "@media {\n  p { color: rgb(255, 0, 0); }\n}"),
    (
        "@media screen and (min-width: 100px) { p { color: red } }",
        ("@media screen and (min-width: 100px) {\n  p { color: rgb(255, 0, 0); }\n}"),
    ),
    (
        "@supports (color: red) { p { color: red } }",
        "@supports (color: red) {\n  p { color: rgb(255, 0, 0); }\n}",
    ),
    (
        "@supports (display: bogus) { }",
        "@supports (display: bogus) { }",
    ),
    ("@layer a { }", "@layer a { }"),
    ("@layer { }", "@layer { }"),
    (
        "@layer outer { @layer foo { div { color: red } } }",
        "@layer outer {\n  @layer foo {\n  div { color: rgb(255, 0, 0); }\n}\n}",
    ),
    ("@layer a.b, c;", "@layer a.b, c;"),
    # A style rule nested inside a conditional keeps its absolute selector.
    (
        ".a { @media print { b { color: red } color: blue } }",
        (
            ".a {\n"
            "  @media print {\n"
            "  & b { color: rgb(255, 0, 0); }\n"
            "  color: rgb(0, 0, 255);\n"
            "}\n}"
        ),
    ),
    # Imports: the URL, then layer, supports and media as written forms.
    ('@import "a.css";', '@import url("a.css");'),
    ('@import "a.css" print;', '@import url("a.css") print;'),
    ('@import "a.css" layer;', '@import url("a.css") layer;'),
    ('@import "a.css" layer(base);', '@import url("a.css") layer(base);'),
    (
        '@import "a.css" layer(base) supports(display: flex) print;',
        '@import url("a.css") layer(base) supports(display: flex) print;',
    ),
    (
        "@import url(a.css) screen and (min-width: 10px);",
        '@import url("a.css") screen and (min-width: 10px);',
    ),
    # Raw at-rules keep their source prelude and block.
    ('@charset "utf-8";', '@charset "utf-8";'),
    (
        "@font-face { font-family: X; src: url(x.woff); }",
        '@font-face { font-family: "X"; src: url("x.woff"); }',
    ),
    (
        "@namespace svg url(http://www.w3.org/2000/svg);",
        '@namespace svg url("http://www.w3.org/2000/svg");',
    ),
    (
        "@keyframes slide { from { opacity: 0 } }",
        "@keyframes slide {\n  0% { opacity: 0; }\n}",
    ),
    (
        "@-webkit-keyframes slide { 50%, to { opacity: 0.5 } }",
        "@keyframes slide {\n  50%, 100% { opacity: 0.5; }\n}",
    ),
    (
        "@container (width > 1px) { .a { color: red } }",
        "@container (width > 1px) {\n  .a { color: rgb(255, 0, 0); }\n}",
    ),
    ("@bogus x { }", "@bogus x { }"),
    ("@bogus;", "@bogus;"),
]


@pytest.mark.parametrize(("source", "expected"), RULE_CASES)
def test_serialize_rule_table(source, expected):
    (rule,) = css.parse_stylesheet(source).rules

    assert serialize.serialize_rule(rule) == expected


@pytest.mark.parametrize(("source", "expected"), RULE_CASES)
def test_the_rule_table_reparses(source, expected):
    """The one rule's text parses back and serializes identically."""
    (rule,) = css.parse_stylesheet(source).rules
    text = serialize.serialize_rule(rule)
    reparsed = css.parse_stylesheet(text)

    assert serialize.serialize_stylesheet(reparsed) == text


# -- The sheet round trip ---------------------------------------------------------


def _layer(path):
    """A layer path with anonymous segments as a positional marker."""
    return tuple(
        "<anon>" if isinstance(part, AnonymousLayer) else part for part in path
    )


def _describe_rule(rule):
    """A canonical descriptor of one rule, ignoring the source's dropped
    constructs and the identity of anonymous layers.

    Values are compared through their declaration block's text, because
    raw component values hold token objects that never compare across
    parses.
    """
    if isinstance(rule, (NestedDeclarationsRule, StyleRule)):
        block = serialize.serialize_declaration_block(rule.longhands)
    if isinstance(rule, NestedDeclarationsRule):
        return ("declarations", block) if block else None
    if isinstance(rule, StyleRule):
        return (
            "style",
            serialize.serialize_selector(rule.selector),
            block,
            _describe_rules(rule.rules),
        )
    if isinstance(rule, MediaRule):
        return ("media", str(rule.media), _describe_rules(rule.rules))
    if isinstance(rule, SupportsRule):
        return ("supports", str(rule.condition), _describe_rules(rule.rules))
    if isinstance(rule, LayerBlockRule):
        return ("layer", _layer(rule.layer), _describe_rules(rule.rules))
    if isinstance(rule, ContainerRule):
        return (
            "container",
            rule.condition_text,
            _layer(rule.layer),
            _describe_rules(rule.rules),
        )
    if isinstance(rule, ScopeRule):
        return (
            "scope",
            None if rule.start is None else serialize.serialize_selector(rule.start),
            None if rule.end is None else serialize.serialize_selector(rule.end),
            _layer(rule.layer),
            _describe_rules(rule.rules),
        )
    if isinstance(rule, LayerStatementRule):
        return ("layer-statement", tuple(_layer(path) for path in rule.layers))
    if isinstance(rule, KeyframesRule):
        return (
            "keyframes",
            _layer(rule.layer),
            rule.name,
            tuple(
                (
                    keyframe.offsets,
                    serialize.serialize_declaration_block(keyframe.longhands),
                )
                for keyframe in rule.rules
            ),
        )
    if isinstance(rule, NamespaceRule):
        return ("namespace", rule.prefix, rule.uri)
    if isinstance(rule, ImportRule):
        described = (
            "import",
            rule.href,
            _layer(rule.layer) if rule.layer is not None else None,
            str(rule.supports) if rule.supports is not None else None,
            str(rule.media),
        )
        if rule.stylesheet is not None:
            return (*described, _describe_rules(rule.stylesheet.rules))
        return (*described, None)
    if isinstance(rule, css.FontFaceRule):
        return (
            "font-face",
            _layer(rule.layer),
            tuple(sorted(rule.descriptors.items())),
        )
    if isinstance(rule, css_parser.AtRule):
        prelude = serialize.component_values_text(rule.prelude).strip()
        if rule.content is None:
            return ("at", rule.name, prelude)
        return (
            "at",
            rule.name,
            prelude,
            serialize.component_values_text(rule.content).strip(),
        )
    raise AssertionError(f"unknown rule {rule!r}")


def _describe_rules(rules):
    return [
        described for described in map(_describe_rule, rules) if described is not None
    ]


def _round_trip(source, *, origin=Origin.AUTHOR, loader=None):
    """Parse, serialize, reparse: the structure matches and it is a fixed
    point as text."""
    sheet = css.parse_stylesheet(source, origin=origin, loader=loader)
    text = serialize.serialize_stylesheet(sheet)
    reparsed = css.parse_stylesheet(text, origin=origin, loader=loader)
    again = serialize.serialize_stylesheet(reparsed)
    assert _describe_rules(sheet.rules) == _describe_rules(reparsed.rules), text
    assert again == text
    return sheet, reparsed, text


HAND_WRITTEN_SHEETS = [
    # Nesting with mixed and trailing declarations, and a nested group rule.
    """
    .a { color: black; & span { color: red; } background: silver; }
    .b { & { --x: 1; } --y: 2; }
    .c { @media print { color: red; .d { color: blue; } } }
    """,
    # Layers: named, dotted, anonymous and nested blocks, plus statements.
    """
    @layer one, two.three;
    @layer one { p { color: red; } }
    @layer outer { @layer inner { p { color: blue; } } }
    @layer { p { color: green; } }
    """,
    # Conditionals, nested and top-level, with true and false conditions.
    """
    @media screen { p { color: red; } }
    @media print and (min-width: 100px) { p { color: blue; } @media all { p { margin: 0; } } }
    @supports (color: red) { p { color: green; } }
    @supports (display: bogus) { p { color: black; } }
    @supports not (color: red) { p { margin-top: 1px; } }
    """,
    # Imports under a loader: layers, conditions, media and nested ones.
    """
    @import "one.css";
    @import "two.css" print;
    @import "three.css" layer(base) supports(display: flex) screen;
    @import "four.css" layer;
    @import "five.css" layer(outer.inner);
    p { color: red; }
    """,
    # Raw at-rules of every kind this engine keeps.
    """
    @charset "utf-8";
    @namespace svg url(http://www.w3.org/2000/svg);
    @font-face { font-family: X; src: url(x.woff); }
    @keyframes slide { from { opacity: 0 } to { opacity: 1 } }
    @container (width > 1px) { .a { color: red; } }
    @bogus prelude { p { color: red; } }
    """,
    # @scope rules in all prelude shapes, nesting, and direct declarations.
    """
    @scope (.foo) { --x: 1; .b { color: blue; } > .c { color: green; } }
    @scope to (.lim) { :scope .x { color: red; } & .y { color: tan; } }
    @scope (.a) to (.b) { @layer inner { .c { color: purple; } } }
    @scope { p { color: navy; } }
    @scope (.empty) { }
    .outer { @scope (.inner) { .leaf { color: teal; } } }
    """,
    # Empty rules of every kind, and important, custom and var() values.
    """
    a { } @media print { } @layer x { } @layer { }
    p { --x: 1; --y: var(--x); color: var(--missing, blue) !important; margin: 0 !important; }
    """,
]

IMPORT_FILES = {
    "one.css": "p { color: red; }",
    "two.css": "p { margin: 0; }",
    "three.css": "div { color: green; } @layer inner { div { color: black; } }",
    "four.css": "span { color: purple; }",
    "five.css": "@import 'one.css'; p { color: teal; }",
}


def _loader(url):
    return IMPORT_FILES[url]


def _nested_loader(url):
    return {"five.css": IMPORT_FILES["five.css"], "one.css": IMPORT_FILES["one.css"]}[
        url
    ]


@pytest.mark.parametrize("source", HAND_WRITTEN_SHEETS)
def test_hand_written_sheets_round_trip(source):
    _round_trip(source, loader=_loader)


@pytest.mark.parametrize("source", HAND_WRITTEN_SHEETS)
def test_hand_written_sheets_keep_the_cascade(source):
    """The reparsed sheet cascades the same as the original."""
    sheet, reparsed, _ = _round_trip(source, loader=_loader)
    _assert_same_cascade(sheet, reparsed)


def test_imports_round_trip_without_a_loader_too():
    """Without a loader the imports stay as rules, unloaded, and the
    serialization is still a fixed point."""
    _round_trip(HAND_WRITTEN_SHEETS[3])


# -- The randomized sheet generator ------------------------------------------------

_SELECTORS = (
    "p",
    "div",
    "span",
    "li",
    "*.a",
    ".a",
    ".b",
    "#one",
    "#two",
    "[data-x]",
    "[data-x=v]",
    "[title=" + '"2"' + "]",
    "div > .a",
    ".a + .b",
    ".a ~ li",
    "ul li",
    "p, div",
    "li:nth-child(odd)",
    "li:nth-last-child(2n+1 of .a)",
    "p:first-child",
    "p:empty",
    ":root",
    "a:any-link",
    "input:disabled",
    "li:nth-child(even of .b)",
    "p:is(.a, .b)",
    "p:not(.a)",
    "p:has(> .a)",
    "p:has(.b)",
    "div:where(.a, #one)",
    # Pseudo-element subjects (roadmap step 8a), including a list that
    # mixes an element item with pseudo-element ones.
    ".a::before",
    "q::after",
    "p, p::before, p::after",
    "::file-selector-button:hover",
    "li::marker",
    "div .b::backdrop",
)

_DECLARATIONS = (
    "color: red",
    "color: green !important",
    "margin: 0",
    "margin: 1px 2px",
    "content: open-quote",
    'content: "x" attr(data-x) no-close-quote',
    "content: normal",
    "content: none",
    "quotes: '\u00ab' '\u00bb'",
    "quotes: auto",
    "margin-top: 3px",
    "padding: 4px",
    "--x: 1",
    "--y: var(--x)",
    "color: var(--x, blue)",
    "border: 1px solid red",
    "width: calc(1px + 2%)",
    "display: none",
    "overflow: hidden",
    "line-height: 1.5",
    "font-family: Arial, serif",
    "background-color: rgb(1 2 3)",
    "color: oklch(50% 0.1 200)",
    "background-color: color(display-p3 1 0 0 / 50%)",
    "border-color: color-mix(in oklab, red, blue)",
    "color: lab(50% 20 -30)",
    "background-image: linear-gradient(red, oklch(50% 0.1 200))",
    "color: revert-layer",
    "top: 1px",
    # Roadmap step 9a: the common properties, shorthands included.
    "opacity: 0.5",
    "opacity: 50%",
    "z-index: 3",
    "z-index: calc(1 + 1)",
    "pointer-events: none",
    "cursor: pointer",
    "cursor: url(a.png) 2 3, wait",
    "outline: auto",
    "outline: 2px solid red",
    "outline-offset: 2px",
    "font: 12px/1.5 Arial, serif",
    "font: menu",
    "font-width: condensed",
    "font-stretch: 50%",
    "flex: 1",
    "flex: none",
    "flex-flow: column wrap",
    "order: 2",
    "gap: 1px 2em",
    "justify-content: safe center",
    "align-items: self-start",
    "place-content: center start",
    "place-items: center",
    "place-self: auto left",
    "justify-items: legacy left",
    "align-content: last baseline",
    # The stretch items.
    "border-radius: 1px 2px / 3px",
    "box-shadow: 1px 2px 3px red",
    "text-shadow: red 1px 2px",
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
)

_MEDIA = (
    "",
    "all",
    "print",
    "screen",
    "(min-width: 100px)",
    "screen and (max-width: 50px)",
)

_SUPPORTS = (
    "(color: red)",
    "(display: grid)",
    "(color: red) and (display: block)",
    "not (color: red)",
    "selector(a > .b)",
    "(display: bogus)",
)


def _declarations(rng):
    count = rng.randint(1, 3)
    return "; ".join(rng.choice(_DECLARATIONS) for _ in range(count))


def _style_rule(rng, depth=0):
    """One style rule with random nested contents."""
    selector = ", ".join(rng.choice(_SELECTORS) for _ in range(rng.randint(1, 2)))
    # Declarations need their semicolons, or the parser reads them as the
    # prelude of a rule and drops it; rules delimit themselves.
    items = [("decls", _declarations(rng))]
    for _ in range(rng.randint(0, 2 if depth < 2 else 0)):
        pick = rng.random()
        if pick < 0.4:
            items.append(
                (
                    "rule",
                    rng.choice(("& span", ".child", "> .direct", "&"))
                    + " { "
                    + _declarations(rng)
                    + " }",
                )
            )
        elif pick < 0.6:
            items.append(
                (
                    "rule",
                    "@media "
                    + rng.choice(_MEDIA)
                    + " { "
                    + _style_rule(rng, depth + 1)
                    + " }",
                )
            )
        elif pick < 0.8:
            items.append(
                (
                    "rule",
                    "@supports "
                    + rng.choice(_SUPPORTS)
                    + " { "
                    + _style_rule(rng, depth + 1)
                    + " }",
                )
            )
        else:
            # Trailing declarations become a nested declarations rule.
            items.append(("decls", _declarations(rng)))
    parts = [text + ";" if kind == "decls" else text for kind, text in items]
    return f"{selector} {{ {' '.join(parts)} }}"


def _sheet_text(rng):
    parts = []
    if rng.random() < 0.3:
        parts.append("@layer first, second.x;")
    for _ in range(rng.randint(3, 8)):
        pick = rng.random()
        if pick < 0.55:
            parts.append(_style_rule(rng))
        elif pick < 0.7:
            parts.append(
                "@media " + rng.choice(_MEDIA) + " { " + _style_rule(rng) + " }"
            )
        elif pick < 0.8:
            parts.append(
                "@supports " + rng.choice(_SUPPORTS) + " { " + _style_rule(rng) + " }"
            )
        elif pick < 0.9:
            parts.append(
                "@layer "
                + rng.choice(("a", "b.c", "c"))
                + " { "
                + _style_rule(rng)
                + " }"
            )
        else:
            parts.append(
                rng.choice(
                    (
                        "@font-face { font-family: X; src: url(x.woff); }",
                        "@keyframes slide { from { opacity: 0 } }",
                        "@bogus prelude { p { color: red } }",
                    )
                )
            )
    return "\n".join(parts)


@pytest.mark.parametrize("seed", range(200))
def test_a_random_sheet_round_trips(seed):
    rng = random.Random(seed)
    source = _sheet_text(rng)
    sheet, _, _ = _round_trip(source)

    assert sheet.dropped_rules == 0


@pytest.mark.parametrize("seed", range(60))
def test_a_random_sheet_keeps_the_cascade(seed):
    rng = random.Random(seed)
    sheet, reparsed, _ = _round_trip(_sheet_text(rng))

    _assert_same_cascade(sheet, reparsed)


def test_the_user_agent_sheet_round_trips():
    sheet = css.default_stylesheet()
    text = serialize.serialize_stylesheet(sheet)
    reparsed = css.parse_stylesheet(text, origin=Origin.USER_AGENT)
    again = serialize.serialize_stylesheet(reparsed)

    assert _describe_rules(sheet.rules) == _describe_rules(reparsed.rules)
    assert again == text


# -- Cascade equivalence ----------------------------------------------------------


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


def _random_tree(rng):
    def element(depth):
        name = rng.choice(("p", "div", "span", "li", "ul", "a"))
        attributes = {}
        if rng.random() < 0.5:
            attributes["class"] = rng.choice(("a", "b", "a b"))
        if rng.random() < 0.2:
            attributes["id"] = rng.choice(("one", "two"))
        if rng.random() < 0.3:
            attributes[rng.choice(("data-x", "title"))] = rng.choice(("v", "2"))
        if name == "a" and rng.random() < 0.6:
            attributes["href"] = "x"
        children = []
        if depth < 3:
            for _ in range(rng.randrange(4)):
                children.append(element(depth + 1))
        return FakeElement(name, attributes, *children)

    return element(0)


def _every_element(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node._children))


def _cascaded_view(resolver, element, pseudo_element=None):
    """Names, values (through their serialization) and importance, without
    the index field, which the two parses never share."""
    return {
        name: (
            str(serialize.serialize_specified(name, declaration.value)),
            declaration.important,
        )
        for name, declaration in resolver.cascaded_values(
            element, pseudo_element
        ).items()
    }


def _assert_same_cascade(first, second, media=None):
    tree = _random_tree(random.Random(99))
    one = css.StyleResolver(author=first, user_agent=(), media=media)
    two = css.StyleResolver(author=second, user_agent=(), media=media)
    for element in _every_element(tree):
        assert _cascaded_view(one, element) == _cascaded_view(two, element)


@pytest.mark.parametrize("seed", range(60))
def test_a_random_sheet_cascades_identically_after_a_round_trip(seed):
    """Every element's cascaded values survive serialize + reparse, and so
    do the values of each element's pseudo-elements."""
    rng = random.Random(seed)
    sheet, reparsed, _ = _round_trip(_sheet_text(rng))
    elements = list(_every_element(_random_tree(rng)))

    one = css.StyleResolver(author=sheet, user_agent=())
    two = css.StyleResolver(author=reparsed, user_agent=())
    for element in elements:
        assert _cascaded_view(one, element) == _cascaded_view(two, element)
        for pseudo_element in ("::before", "::after", "::marker", "::backdrop"):
            assert _cascaded_view(one, element, pseudo_element) == _cascaded_view(
                two, element, pseudo_element
            ), f"seed {seed}: {pseudo_element} on {element!r}"


# -- Inlining loaded imports ------------------------------------------------------


ROOT_WITH_IMPORTS = """
@import "five.css" layer(outer.inner);
@import "one.css";
@import "two.css" print;
@import "three.css" layer(base) supports(display: flex) screen;
@import "four.css" layer;
p { color: red; }
"""

INLINED_IMPORTS_TEXT = """\
@import url("five.css") layer(outer.inner);
@import url("one.css");
@import url("two.css") print;
@import url("three.css") layer(base) supports(display: flex) screen;
@import url("four.css") layer;
p { color: rgb(255, 0, 0); }"""


def test_serialize_stylesheet_writes_the_import_rules():
    sheet = css.parse_stylesheet(ROOT_WITH_IMPORTS, loader=_loader)

    assert serialize.serialize_stylesheet(sheet) == INLINED_IMPORTS_TEXT


def test_serialize_stylesheet_inlines_loaded_imports():
    """The CSS inliner's view: every import after the last kept one is
    replaced by its sheet, wrapped so the meaning stays the same.

    ``five.css`` imports ``one.css``, so it is kept as an ``@import`` rule;
    the imports after it are inlined: the plain one as its rules, the
    media-limited one in an ``@media`` wrap, the layered and conditional
    one in ``@media``/``@supports``/``@layer`` wraps with the media list
    outermost, and the anonymous layer as a bare ``@layer`` block.
    """
    sheet = css.parse_stylesheet(ROOT_WITH_IMPORTS, loader=_loader)
    text = serialize.serialize_stylesheet(sheet, include_imports=True)

    assert text == (
        '@import url("five.css") layer(outer.inner);\n'
        "p { color: rgb(255, 0, 0); }\n"
        "@media print {\n"
        "  p { margin: 0px; }\n"
        "}\n"
        "@media screen {\n"
        "  @supports (display: flex) {\n"
        "  @layer base {\n"
        "  div { color: rgb(0, 128, 0); }\n"
        "  @layer inner {\n"
        "  div { color: rgb(0, 0, 0); }\n"
        "}\n"
        "}\n"
        "}\n"
        "}\n"
        "@layer {\n"
        "  span { color: rgb(128, 0, 128); }\n"
        "}\n"
        "p { color: rgb(255, 0, 0); }"
    )
    # The output parses back (kept imports still load) and is a fixed point.
    reparsed = css.parse_stylesheet(text, loader=_loader)
    assert serialize.serialize_stylesheet(reparsed) == text


def test_inlined_imports_cascade_the_same():
    """Layered, conditional and media-limited imports all keep the cascade,
    in a media context that matches and one that does not."""
    loader_files = {
        "one.css": "p { color: red; } @layer inner { p { color: blue; } }",
        "two.css": "p { margin-top: 2px; }",
        "three.css": "div { color: green; }",
        "empty.css": "",
        "anon.css": "p { color: teal; }",
    }

    def loader(url):
        return loader_files[url]

    root = (
        '@import "one.css" layer(base) supports(display: flex);\n'
        '@import "two.css" print;\n'
        '@import "three.css" layer(x) supports(color: red) screen;\n'
        '@import "empty.css" layer(gone);\n'
        '@import "anon.css" layer;\n'
        "div { padding-top: 1px; }"
    )
    original = css.parse_stylesheet(root, loader=loader)
    text = serialize.serialize_stylesheet(original, include_imports=True)
    # No import is kept here, so none stays in the text.
    assert "@import" not in text
    inlined = css.parse_stylesheet(text, loader=loader)

    tree = FakeElement(
        "div", {"class": "a"}, FakeElement("p", {"id": "one"}, FakeElement("span"))
    )
    for media in (MediaContext(), MediaContext(media_type="print")):
        one = css.StyleResolver(author=original, user_agent=(), media=media)
        two = css.StyleResolver(author=inlined, user_agent=(), media=media)
        for element in _every_element(tree):
            assert _cascaded_view(one, element) == _cascaded_view(two, element)
        # An anonymous layer is a fresh occurrence per parse, so the
        # orders are compared with it as a positional marker.
        assert [_layer(path) for path in one.layer_order()] == [
            _layer(path) for path in two.layer_order()
        ]


def test_a_failed_import_pins_the_imports_before_it():
    """An import that did not load stays as a rule (its layer is declared
    even then), and inlined content before it would drop it on reparse."""
    loaded = {"one.css": "p { color: red; }"}

    def loader(url):
        if url == "one.css":
            return loaded["one.css"]
        return None

    root = '@import "one.css";\n@import "gone.css" layer(z);\n@import "one.css" print;'
    original = css.parse_stylesheet(root, loader=loader)
    text = serialize.serialize_stylesheet(original, include_imports=True)

    assert text == (
        '@import url("one.css");\n'
        '@import url("gone.css") layer(z);\n'
        "@media print {\n"
        "  p { color: rgb(255, 0, 0); }\n"
        "}"
    )
    reparsed = css.parse_stylesheet(text, loader=loader)
    assert serialize.serialize_stylesheet(reparsed, include_imports=True) == text


def test_an_import_inside_an_import_is_kept():
    """``five.css`` imports ``one.css``; nothing is inlined before it."""

    def loader(url):
        return {
            "five.css": "@import 'one.css'; p { color: teal; }",
            "one.css": "p { color: red; }",
        }[url]

    original = css.parse_stylesheet(
        '@import "five.css"; p { margin: 0; }', loader=loader
    )
    text = serialize.serialize_stylesheet(original, include_imports=True)

    assert text == '@import url("five.css");\np { margin: 0px; }'


def test_an_empty_import_with_no_conditions_vanishes():
    """An empty imported sheet with no layer, condition or media has no
    observable effect, so nothing is emitted for it."""
    original = css.parse_stylesheet(
        '@import "empty.css"; p { color: red; }',
        loader=lambda url: "",
    )
    text = serialize.serialize_stylesheet(original, include_imports=True)

    assert text == "p { color: rgb(255, 0, 0); }"


def test_an_empty_import_with_a_layer_declares_it():
    """The empty sheet's layer is declared even when there is nothing in
    it, as the resolver indexes a matching import."""
    original = css.parse_stylesheet(
        '@import "empty.css" layer(gone); p { color: red; }',
        loader=lambda url: "",
    )
    text = serialize.serialize_stylesheet(original, include_imports=True)
    reparsed = css.parse_stylesheet(text)

    assert text == "@layer gone { }\np { color: rgb(255, 0, 0); }"
    resolver = css.StyleResolver(author=reparsed, user_agent=())
    assert [_layer(path) for path in resolver.layer_order()] == [("gone",)]


def test_inlined_imports_rebase_relative_urls():
    """An inlined sheet's relative URLs are resolved against its own URL, so
    they name the same resources from the importing sheet."""
    imported = (
        '@font-face { font-family: F; src: url(f.woff) format("woff"),'
        ' local("X"), url("/abs.woff"); }'
        ' p { --bg: url(i.png) url(#frag) image-set("a.png" 1x, url(b.png) 2x);'
        " margin: var(--m, url(../x.png)); }"
    )
    files = {"http://h/s/a.css": imported}
    sheet = css.parse_stylesheet(
        '@import "s/a.css" layer(x);', base_url="http://h/r.css", loader=files.get
    )
    text = serialize.serialize_stylesheet(sheet, include_imports=True)
    assert 'src: url("http://h/s/f.woff") format(woff),' in text
    assert 'local("X")' in text
    assert 'url("http://h/abs.woff")' in text
    assert 'url("http://h/s/i.png") url(#frag)' in text
    assert 'image-set("http://h/s/a.png" 1x, url("http://h/s/b.png") 2x)' in text
    assert 'var(--m, url("http://h/x.png"))' in text
    # Without a base URL the resolved URL stays relative to the root sheet.
    sheet = css.parse_stylesheet(
        '@import "s/a.css";', loader=lambda url: files["http://h/" + url]
    )
    text = serialize.serialize_stylesheet(sheet, include_imports=True)
    assert 'src: url("s/f.woff")' in text
    assert 'url("s/i.png")' in text
    # Only inlining rebases: the plain serialization keeps the source text.
    nested = css.parse_stylesheet(imported)
    assert 'url("f.woff")' in serialize.serialize_stylesheet(nested)


def test_inlined_imports_rebase_a_validated_background_image():
    """A validated background-image URL is still rebased when its import is
    inlined: the image value keeps the URL string, and the serializer applies
    the same base as for raw component values."""
    files = {"http://h/s/a.css": "p { background-image: url(bg.png) }"}
    sheet = css.parse_stylesheet(
        '@import "s/a.css";', base_url="http://h/r.css", loader=files.get
    )
    text = serialize.serialize_stylesheet(sheet, include_imports=True)
    assert text == 'p { background-image: url("http://h/s/bg.png"); }'
    # Without inlining the URL stays as written.
    assert 'url("bg.png")' in serialize.serialize_stylesheet(sheet.rules[0].stylesheet)

    # The same through the background shorthand: the round-trip check
    # compares URLs through their rebased text, so the shorthand survives.
    files = {"http://h/s/a.css": "p { background: url(bg.png) no-repeat }"}
    sheet = css.parse_stylesheet(
        '@import "s/a.css";', base_url="http://h/r.css", loader=files.get
    )
    text = serialize.serialize_stylesheet(sheet, include_imports=True)
    assert text == 'p { background: url("http://h/s/bg.png") no-repeat; }'


# -- Roadmap step 9e: @keyframes --------------------------------------------------


def test_keyframes_rule_holds_its_keyframes_and_drops_important():
    sheet = css.parse_stylesheet(
        "@keyframes slide {"
        " from { opacity: 0 }"
        " 50%, 75% { opacity: 0.5; color: red !important }"
        " to { opacity: 1 }"
        " 120% { opacity: 0 }"
        " 0 { opacity: 0 }"
        "}"
    )
    (rule,) = sheet.rules
    assert isinstance(rule, KeyframesRule)
    assert rule.name == "slide"
    assert rule.layer == ()
    assert [keyframe.offsets for keyframe in rule.rules] == [
        (0.0,),
        (50.0, 75.0),
        (100.0,),
    ]
    middle = rule.rules[1]
    assert isinstance(middle, KeyframeRule)
    assert middle.parent_rule is rule
    # !important is invalid inside keyframes and is dropped.
    assert [declaration.name for declaration in middle.declarations] == ["opacity"]
    assert [longhand.name for longhand in middle.longhands] == ["opacity"]


def test_webkit_keyframes_alias_parses_as_keyframes():
    sheet = css.parse_stylesheet("@-webkit-keyframes slide { from { opacity: 0 } }")
    (rule,) = sheet.rules
    assert isinstance(rule, KeyframesRule)
    assert rule.name == "slide"


@pytest.mark.parametrize(
    ("source", "dropped"),
    [
        ("@keyframes none { from { opacity: 0 } }", 1),
        ("@keyframes initial { from { opacity: 0 } }", 1),
        ("@keyframes default { from { opacity: 0 } }", 1),
        ("@keyframes { from { opacity: 0 } }", 1),
        ("@keyframes foo bar { from { opacity: 0 } }", 1),
    ],
)
def test_invalid_keyframes_names_drop_and_count_the_rule(source, dropped):
    sheet = css.parse_stylesheet(source)
    assert sheet.dropped_rules == dropped
    assert not any(isinstance(rule, KeyframesRule) for rule in sheet.rules)


def test_keyframes_names_may_be_strings_including_reserved_words():
    sheet = css.parse_stylesheet(
        '@keyframes "none" { from { opacity: 0 } }'
        '@keyframes "initial" { from { opacity: 0 } }'
    )
    assert sheet.dropped_rules == 0
    assert [rule.name for rule in sheet.rules] == ["none", "initial"]


def test_keyframes_inside_conditionals_and_layers_keep_their_path():
    sheet = css.parse_stylesheet(
        "@media screen { @layer a { @keyframes slide { from { opacity: 0 } } } }"
    )
    (media_rule,) = sheet.rules
    (layer_rule,) = media_rule.rules
    (keyframes,) = layer_rule.rules
    assert keyframes.layer == ("a",)
    assert keyframes.parent_rule is layer_rule


def test_keyframes_inside_a_style_rule_stay_raw():
    sheet = css.parse_stylesheet("a { @keyframes slide { from { opacity: 0 } } }")
    (rule,) = sheet.rules
    (child,) = rule.rules
    assert isinstance(child, css_parser.AtRule)
    assert child.name == "keyframes"


def test_keyframes_serialization_with_unsupported_declarations():
    source = "@keyframes slide { 0% { opacity: 0; contain: layout } to { opacity: 1 }}"
    sheet = css.parse_stylesheet(source)
    assert serialize.serialize_stylesheet(sheet) == (
        "@keyframes slide {\n  0% { opacity: 0; }\n  100% { opacity: 1; }\n}"
    )
    assert serialize.serialize_stylesheet(sheet, include_unsupported=True) == (
        "@keyframes slide {\n"
        "  0% { opacity: 0; contain: layout; }\n"
        "  100% { opacity: 1; }\n"
        "}"
    )


def test_keyframes_round_trip_through_a_sheet():
    source = (
        '@layer a { @keyframes "my name" { from, 50% { opacity: 0 }'
        " to { opacity: 1 } } }"
    )
    _sheet, reparsed, serialized = _round_trip(source)
    assert serialize.serialize_stylesheet(reparsed) == serialized
    (layer,) = reparsed.rules
    (keyframes,) = layer.rules
    assert isinstance(keyframes, KeyframesRule)
    assert keyframes.name == "my name"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Chrome 158 CSSScopeRule.cssText prelude shapes (empty uses " { }" as
        # MediaRule/SupportsRule/LayerBlockRule do in serialize.py).
        (
            "@scope (.foo) { p { color: red; } }",
            "@scope (.foo) {\n  p { color: rgb(255, 0, 0); }\n}",
        ),
        (
            "@scope to (.bar) { p { color: red; } }",
            "@scope to (.bar) {\n  p { color: rgb(255, 0, 0); }\n}",
        ),
        (
            "@scope (.foo) to (.bar) { p { color: red; } }",
            "@scope (.foo) to (.bar) {\n  p { color: rgb(255, 0, 0); }\n}",
        ),
        ("@scope { p { color: red; } }", "@scope {\n  p { color: rgb(255, 0, 0); }\n}"),
        ("@scope (.foo) { }", "@scope (.foo) { }"),
        ("@scope { }", "@scope { }"),
        (
            "@scope (.foo) { > span { color: blue; } :scope a { color: green; } & b { color: yellow; } }",
            "@scope (.foo) {\n  > span { color: rgb(0, 0, 255); }\n  :scope a { color: rgb(0, 128, 0); }\n  & b { color: rgb(255, 255, 0); }\n}",
        ),
        (
            "@scope (.a) { color: red; .b { p { color: blue; } > span { color: green; } } }",
            "@scope (.a) {\n  color: rgb(255, 0, 0);\n  .b {\n  & p { color: rgb(0, 0, 255); }\n  & > span { color: rgb(0, 128, 0); }\n}\n}",
        ),
        (
            ".a { @scope (.b) { p { color: red; } } }",
            ".a {\n  @scope (& .b) {\n  p { color: rgb(255, 0, 0); }\n}\n}",
        ),
    ],
)
def test_scope_serialization_forms(source, expected):
    sheet = css.parse_stylesheet(source)
    assert serialize.serialize_stylesheet(sheet) == expected
    _round_trip(source)


def test_scope_serialization_flags_include_unsupported_and_imports():
    sheet = css.parse_stylesheet(
        '@import "scope_sub.css";',
        loader=lambda url: (
            "@scope (.foo) { color: red; contain: layout; .b { bogus: 1; color: blue; } }"
        ),
    )
    default_out = serialize.serialize_stylesheet(sheet, include_imports=True)
    assert default_out == (
        "@scope (.foo) {\n  color: rgb(255, 0, 0);\n  .b { color: rgb(0, 0, 255); }\n}"
    )
    unsupported_out = serialize.serialize_stylesheet(
        sheet, include_imports=True, include_unsupported=True
    )
    assert unsupported_out == (
        "@scope (.foo) {\n  color: rgb(255, 0, 0); contain: layout;\n"
        "  .b { bogus: 1; color: rgb(0, 0, 255); }\n}"
    )
