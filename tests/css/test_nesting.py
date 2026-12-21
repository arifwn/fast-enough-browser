"""CSS Nesting: nested style rules, group rules and nested declarations rules."""

import random

import pytest

from fastenough import css
from fastenough.css import NestedDeclarationsRule, properties
from fastenough.css.stylesheet import (
    LayerBlockRule,
    MediaRule,
    StyleRule,
)
from fastenough.dom import parse

RED = properties.parse_declaration("color", "red")["color"]
GREEN = properties.parse_declaration("color", "green")["color"]
BLUE = properties.parse_declaration("color", "blue")["color"]
BLACK = properties.parse_declaration("color", "black")["color"]
WHITE = properties.parse_declaration("color", "white")["color"]


def _style(source, html, selector="p"):
    document = parse(html)
    resolver = css.StyleResolver(author=css.parse_stylesheet(source), user_agent=())
    return resolver.computed_style(document.query_selector(selector))


# Spec section 3, nesting style rules.


def test_a_nested_type_selector_is_a_descendant():
    style = _style(
        ".foo { color: green; a { color: blue } }",
        '<div class="foo"><a></a></div>',
        "a",
    )

    assert style["color"] == BLUE


def test_the_nesting_selector_matches_the_parent():
    style = _style(
        ".foo { color: green; &.on { color: blue } }",
        '<div class="foo on"></div>',
        "div",
    )

    assert style["color"] == BLUE


def test_a_nested_selector_without_an_ampersand_is_relative_to_the_parent():
    style = _style(
        ".foo { color: green; .bar { color: blue } }",
        '<div class="foo"><span class="bar"></span></div>',
        "span",
    )

    assert style["color"] == BLUE


def test_a_nested_sibling_combinator():
    style = _style(
        ".foo { + .bar { color: blue } }",
        '<div class="foo"></div><div class="bar"></div>',
        ".bar",
    )

    assert style["color"] == BLUE


def test_the_spec_specificity_example():
    source = "#a, b { & c { color: blue } } .foo c { color: red }"
    style = _style(source, '<b class="foo"><c></c></b>', "c")

    assert style["color"] == BLUE


def test_a_nested_state_pseudo_class_rule_is_kept_but_does_not_apply():
    source = ".foo { color: green; &:hover { color: blue } }"
    sheet = css.parse_stylesheet(source)

    assert sheet.dropped_rules == 0
    (rule,) = sheet.rules
    assert [child.selector_text for child in rule.rules] == ["&:hover"]

    # Without a hook (a dom tree) :hover is false, so the rule stays unused.
    style = _style(source, '<div class="foo"></div>', "div")

    assert style["color"] == GREEN


# Spec section 3.3, nesting other at-rules.


def test_a_nested_media_rule_applies_to_the_parent_selector():
    source = ".foo { color: green; @media (min-width: 1000px) { color: red } }"
    style = _style(source, '<div class="foo"></div>', "div")

    assert style["color"] == RED


def test_a_false_nested_media_rule_leaves_the_parent_declaration():
    source = ".foo { color: green; @media (max-width: 500px) { color: red } }"
    style = _style(source, '<div class="foo"></div>', "div")

    assert style["color"] == GREEN


def test_nested_media_rules_combine_their_conditions():
    source = (
        ".foo { @media (min-width: 1000px) {"
        " @media (min-height: 100px) { color: red } } }"
    )
    style = _style(source, '<div class="foo"></div>', "div")

    assert style["color"] == RED


def test_a_false_inner_nested_media_rule_disables_the_declaration():
    source = (
        ".foo { color: green; @media (min-width: 1000px) {"
        " @media (max-width: 500px) { color: red } } }"
    )
    style = _style(source, '<div class="foo"></div>', "div")

    assert style["color"] == GREEN


def test_the_spec_nested_layer_example():
    source = (
        "html { @layer base { color: green;"
        " @layer support { & body { color: red } } } }"
    )
    sheet = css.parse_stylesheet(source)
    document = parse("<body></body>")
    resolver = css.StyleResolver(author=sheet, user_agent=())

    assert [rule.layer for rule in sheet.style_rules()] == [
        (),
        ("base",),
        ("base", "support"),
    ]
    assert resolver.computed_style(document.query_selector("body"))["color"] == RED


def test_nested_layer_declarations_get_the_extended_path():
    source = ".foo { @layer base { color: red } }"
    sheet = css.parse_stylesheet(source)
    (rule,) = sheet.rules
    (layer,) = rule.rules

    assert isinstance(layer, LayerBlockRule)
    assert layer.layer == ("base",)
    (declarations,) = layer.rules
    assert isinstance(declarations, NestedDeclarationsRule)
    assert declarations.layer == ("base",)


def test_nested_container_and_scope_are_both_indexed():
    source = (
        ".a { @container (min-width: 10px) { color: red }"
        " @scope (&) { .b { color: blue } } }"
    )
    sheet = css.parse_stylesheet(source)
    (rule,) = sheet.rules

    assert [type(child).__name__ for child in rule.rules] == [
        "ContainerRule",
        "ScopeRule",
    ]
    container, scope = rule.rules
    assert list(sheet.style_rules()) == [rule, container.rules[0], scope.rules[0]]


# Spec section 3.4, mixing nesting rules and declarations.


def test_declarations_after_a_nested_rule_come_last():
    style = _style(
        "article { color: green; & { color: blue } color: red }",
        "<article></article>",
        "article",
    )

    assert style["color"] == RED


def test_a_nested_rule_comes_after_its_parent():
    style = _style(
        "article { color: blue; & { color: red } }",
        "<article></article>",
        "article",
    )

    assert style["color"] == RED


def test_where_reduces_the_nesting_specificity_to_zero():
    style = _style(
        "article { color: blue; :where(&) { color: red } }",
        "<article></article>",
        "article",
    )

    assert style["color"] == BLUE


# The nested declarations rule.


def test_declarations_inside_a_nested_group_are_a_nested_declarations_rule():
    source = ".foo { color: black; @media (min-width: 1000px) { color: white } }"
    sheet = css.parse_stylesheet(source)
    (rule,) = sheet.rules
    (media,) = rule.rules

    assert isinstance(media, MediaRule)
    (declarations,) = media.rules
    assert isinstance(declarations, NestedDeclarationsRule)
    assert declarations.selector is rule.selector
    assert declarations.selector_text == ".foo"

    document = parse('<div class="foo"></div>')
    resolver = css.StyleResolver(author=sheet, user_agent=())
    assert resolver.computed_style(document.query_selector("div"))["color"] == WHITE


# Run splitting, as in "consume a block's contents".


def test_a_parse_error_does_not_split_a_run():
    (rule,) = css.parse_stylesheet("p { color: red; foo; color: blue }").rules

    assert [declaration.name for declaration in rule.declarations] == [
        "color",
        "color",
    ]
    assert rule.rules == []


def test_a_qualified_rule_splits_a_run():
    sheet = css.parse_stylesheet("p { color: red; a:b:c {} color: blue }")
    (rule,) = sheet.rules

    assert [declaration.name for declaration in rule.declarations] == ["color"]
    assert [type(child).__name__ for child in rule.rules] == ["NestedDeclarationsRule"]
    assert [declaration.name for declaration in rule.rules[0].declarations] == ["color"]
    assert sheet.dropped_rules == 1


def test_an_at_rule_splits_a_run():
    (rule,) = css.parse_stylesheet("p { color: red; @foo; color: blue }").rules

    assert [declaration.name for declaration in rule.declarations] == ["color"]
    assert [type(child).__name__ for child in rule.rules] == [
        "AtRule",
        "NestedDeclarationsRule",
    ]


def test_declarations_at_both_ends_of_a_nested_group_are_wrapped():
    source = ".foo { @media all { color: red; .x { color: green } color: blue } }"
    (rule,) = css.parse_stylesheet(source).rules
    (media,) = rule.rules

    assert [type(child).__name__ for child in media.rules] == [
        "NestedDeclarationsRule",
        "StyleRule",
        "NestedDeclarationsRule",
    ]
    assert [len(child.declarations) for child in media.rules] == [1, 1, 1]


def test_an_invalid_nested_rule_still_splits_the_run():
    sheet = css.parse_stylesheet("p { color: red; &bad {} color: blue }")
    (rule,) = sheet.rules

    assert sheet.dropped_rules == 1
    assert [declaration.name for declaration in rule.declarations] == ["color"]
    assert [type(child).__name__ for child in rule.rules] == ["NestedDeclarationsRule"]


# dropped_rules.


@pytest.mark.parametrize(
    ("source", "dropped"),
    [
        ("p { &div { color: red } color: blue }", 1),
        ('p { @import "x.css"; color: red }', 1),
        ("p { @supports (color: red) and { color: red } color: blue }", 1),
        ("p { @layer a, b { color: red } color: blue }", 1),
    ],
)
def test_invalid_nested_rules_drop_and_count(source, dropped):
    sheet = css.parse_stylesheet(source)

    assert sheet.dropped_rules == dropped
    (rule,) = sheet.rules
    assert isinstance(rule, StyleRule)
    assert rule.selector_text == "p"


def test_a_dropped_nested_rule_leaves_its_siblings():
    sheet = css.parse_stylesheet("p { &div { color: red } .ok { color: blue } }")
    (rule,) = sheet.rules

    assert sheet.dropped_rules == 1
    assert [child.selector_text for child in rule.rules] == [".ok"]


# Metadata: parent_rule, layer, source_order, rules and style_rules().


def test_nested_rule_metadata_and_document_order():
    source = (
        "section {"
        " color: red;"
        " .a { color: green }"
        " @media all { color: blue; .b { color: black } }"
        " @layer x { .c { color: white } }"
        " }"
    )
    sheet = css.parse_stylesheet(source)
    (section,) = sheet.rules
    nested_a, media, layer = section.rules
    declarations, nested_b = media.rules
    (nested_c,) = layer.rules

    assert isinstance(nested_a, StyleRule)
    assert not isinstance(nested_a, NestedDeclarationsRule)
    assert nested_a.parent_rule is section
    assert media.parent_rule is section
    assert declarations.parent_rule is media
    assert nested_b.parent_rule is media
    assert layer.parent_rule is section
    assert nested_c.parent_rule is layer

    assert [rule.layer for rule in (section, nested_a, declarations)] == [
        (),
        (),
        (),
    ]
    assert layer.layer == ("x",)
    assert nested_c.layer == ("x",)

    assert [rule.source_order for rule in sheet.style_rules()] == [0, 1, 3, 4, 6]
    assert [rule.selector_text for rule in sheet.style_rules()] == [
        "section",
        ".a",
        "section",
        ".b",
        ".c",
    ]
    assert [section.source_order, nested_a.source_order, declarations.source_order] == [
        0,
        1,
        3,
    ]


def test_matched_rules_include_nested_and_nested_declarations_rules():
    sheet = css.parse_stylesheet("p { color: red; & { color: blue } color: green }")
    document = parse("<p></p>")
    paragraph = document.query_selector("p")
    resolver = css.StyleResolver(author=sheet, user_agent=())
    matched = resolver.matched_rules(paragraph)

    assert [entry.rule.selector_text for entry in matched] == ["p", "&", "p"]
    assert [entry.rule.source_order for entry in matched] == [0, 1, 2]
    assert [entry.specificity for entry in matched] == [
        (0, 0, 1),
        (0, 0, 1),
        (0, 0, 1),
    ]
    assert isinstance(matched[-1].rule, NestedDeclarationsRule)
    assert resolver.computed_style(paragraph)["color"] == GREEN


def test_an_anonymous_nested_layer_is_a_distinct_layer():
    sheet = css.parse_stylesheet(".a { @layer { color: red } @layer { color: green } }")
    rules = list(sheet.style_rules())
    first, second = rules[1], rules[2]

    assert first.layer[0] is not second.layer[0]


def test_a_top_level_nesting_selector_means_the_root():
    style = _style("& { color: red }", "<div></div>", "html")

    assert style["color"] == RED


# Randomized equivalence with an independent flattening reference.

ABSOLUTE_SELECTORS = (
    "div",
    ".a",
    ".b",
    "p",
    "span",
    "section",
    ".a > .b",
    "#one",
    "*",
)
RELATIVE_SELECTORS = (
    ".a",
    "&",
    "& > .a",
    "> .a",
    "+ .b",
    "~ .c",
    ":where(&)",
    "&.a",
    ".b&",
    "&&",
    "& + .b",
    ".a &",
    "> &",
)
LANDSCAPE_MEDIA = "(min-width: 1000px)"
NARROW_MEDIA = "(max-width: 500px)"
LAYER_NAMES = ("base", "theme", "util")


class _Declarations:
    def __init__(self, declarations):
        self.declarations = declarations


class _Style:
    def __init__(self, selectors, leading, children):
        self.selectors = selectors
        self.leading = leading
        self.children = children


class _Group:
    def __init__(self, kind, prelude, children):
        self.kind = kind
        self.prelude = prelude
        self.children = children


class _LayerStatement:
    def __init__(self, names):
        self.names = names


def _declarations(rng, count):
    return [
        (
            rng.choice(("color", "background-color")),
            rng.choice(("red", "green", "blue")),
        )
        for _ in range(count)
    ]


def _some_layer_names(rng):
    count = rng.randint(1, 3)
    names = list(LAYER_NAMES)
    rng.shuffle(names)
    return names[:count]


def _make_group(rng, style_depth, group_depth):
    kind = rng.choice(("media", "supports", "layer"))
    if kind == "media":
        prelude = rng.choice((LANDSCAPE_MEDIA, NARROW_MEDIA, "all", "print"))
    elif kind == "supports":
        prelude = rng.choice(("(color: red)", "(foo: bar)"))
    else:
        prelude = rng.choice(LAYER_NAMES)
    children = _make_children(rng, style_depth, group_depth, rng.randint(0, 2))
    return _Group(kind, prelude, children)


def _make_children(rng, style_depth, group_depth, count):
    children = []
    for _ in range(count):
        choice = rng.random()
        if choice < 0.3:
            children.append(_Declarations(_declarations(rng, rng.randint(1, 2))))
        elif style_depth < 4 and choice < 0.75:
            children.append(_make_style(rng, style_depth + 1, group_depth))
        elif group_depth < 2 and choice < 0.92:
            children.append(_make_group(rng, style_depth, group_depth + 1))
        else:
            children.append(_LayerStatement(_some_layer_names(rng)))
    return children


def _make_style(rng, style_depth, group_depth=0):
    pool = ABSOLUTE_SELECTORS if style_depth == 0 else RELATIVE_SELECTORS
    selectors = [rng.choice(pool) for _ in range(rng.randint(1, 3))]
    leading = _declarations(rng, rng.randint(0, 2))
    children = _make_children(rng, style_depth, group_depth, rng.randint(0, 3))
    return _Style(selectors, leading, children)


def _make_top_group(rng):
    kind = rng.choice(("media", "supports", "layer"))
    if kind == "media":
        prelude = rng.choice((LANDSCAPE_MEDIA, NARROW_MEDIA, "all", "print"))
    elif kind == "supports":
        prelude = rng.choice(("(color: red)", "(foo: bar)"))
    else:
        prelude = rng.choice(LAYER_NAMES)
    children = []
    for _ in range(rng.randint(0, 2)):
        choice = rng.random()
        if choice < 0.2:
            children.append(_LayerStatement(_some_layer_names(rng)))
        elif choice < 0.5:
            children.append(_make_top_group(rng))
        else:
            children.append(_make_style(rng, 0))
    return _Group(kind, prelude, children)


def _make_sheet(rng):
    items = []
    if rng.random() < 0.5:
        items.append(_LayerStatement(_some_layer_names(rng)))
    for _ in range(rng.randint(1, 3)):
        if rng.random() < 0.3:
            items.append(_make_top_group(rng))
        else:
            items.append(_make_style(rng, 0))
    return items


def _declaration_text(declarations):
    return " ".join(f"{name}: {value};" for name, value in declarations)


def _render_rule(rule):
    if isinstance(rule, _Declarations):
        return _declaration_text(rule.declarations)
    if isinstance(rule, _LayerStatement):
        return "@layer " + ", ".join(rule.names) + ";"
    if isinstance(rule, _Group):
        inner = " ".join(_render_rule(child) for child in rule.children)
        return f"@{rule.kind} {rule.prelude} {{ {inner} }}"
    body = [_declaration_text(rule.leading)]
    body.extend(_render_rule(child) for child in rule.children)
    return f"{', '.join(rule.selectors)} {{ {' '.join(body)} }}"


def _render_sheet(items):
    return "\n".join(_render_rule(item) for item in items)


def _absolute_item(item, parent_text):
    parent = f":is({parent_text})"
    stripped = item.lstrip()
    if stripped and stripped[0] in ">+~":
        combinator = stripped[0]
        rest = stripped[1:].lstrip().replace("&", parent)
        return f"{parent} {combinator} {rest}"
    if "&" in item:
        return item.replace("&", parent)
    return f"{parent} {item}"


def _absolute_selectors(selectors, parent_text):
    if parent_text is None:
        return ", ".join(selectors)
    return ", ".join(_absolute_item(item, parent_text) for item in selectors)


def _flatten_style(rule, parent_text, out):
    absolute = _absolute_selectors(rule.selectors, parent_text)
    if rule.leading:
        out.append(f"{absolute} {{ {_declaration_text(rule.leading)} }}")
    for child in rule.children:
        if isinstance(child, _Declarations):
            out.append(f"{absolute} {{ {_declaration_text(child.declarations)} }}")
        else:
            _flatten_rule(child, absolute, out)


def _flatten_rule(rule, parent_text, out):
    if isinstance(rule, _Style):
        _flatten_style(rule, parent_text, out)
    elif isinstance(rule, _LayerStatement):
        out.append("@layer " + ", ".join(rule.names) + ";")
    else:
        inner = []
        for child in rule.children:
            if isinstance(child, _Declarations):
                # A nested declarations rule keeps the parent list unwrapped,
                # so per-complex-selector specificity is preserved.
                inner.append(
                    f"{parent_text} {{ {_declaration_text(child.declarations)} }}"
                )
            else:
                _flatten_rule(child, parent_text, inner)
        out.append(f"@{rule.kind} {rule.prelude} {{ {' '.join(inner)} }}")


def _flatten_sheet(items):
    out = []
    for item in items:
        _flatten_rule(item, None, out)
    return "\n".join(out)


class _HtmlElement:
    def __init__(self, local_name, attributes, children):
        self.local_name = local_name
        self.attributes = attributes
        self.children = children


def _make_html_element(rng, depth):
    attributes = {}
    classes = [name for name in ("a", "b", "c") if rng.random() < 0.4]
    if classes:
        attributes["class"] = " ".join(classes)
    if rng.random() < 0.15:
        attributes["id"] = "one"
    children = []
    if depth < 3:
        for _ in range(rng.randrange(3)):
            children.append(_make_html_element(rng, depth + 1))
    return _HtmlElement(
        rng.choice(("div", "span", "p", "section")), attributes, children
    )


def _render_html(element):
    attributes = "".join(
        f' {name}="{value}"' for name, value in element.attributes.items()
    )
    children = "".join(_render_html(child) for child in element.children)
    return f"<{element.local_name}{attributes}>{children}</{element.local_name}>"


def _elements(document):
    root = document.document_element
    stack = [root]
    while stack:
        element = stack.pop()
        yield element
        stack.extend(reversed(list(element.element_children())))


@pytest.mark.parametrize("seed", range(300))
def test_random_nested_sheets_match_the_flattened_reference(seed):
    rng = random.Random(seed)
    document = parse(_render_html(_make_html_element(rng, 0)))
    items = _make_sheet(rng)
    nested_text = _render_sheet(items)
    flat_text = _flatten_sheet(items)

    nested_sheet = css.parse_stylesheet(nested_text)
    flat_sheet = css.parse_stylesheet(flat_text)
    assert nested_sheet.dropped_rules == 0, nested_text
    assert flat_sheet.dropped_rules == 0, flat_text

    nested = css.StyleResolver(author=nested_sheet, user_agent=())
    flat = css.StyleResolver(author=flat_sheet, user_agent=())
    for element in _elements(document):
        expected = dict(flat.computed_style(element))
        actual = dict(nested.computed_style(element))
        assert actual == expected, (
            f"seed {seed}, element {element.local_name} "
            f"{element.get_attribute('class')!r}\nnested:\n{nested_text}\n"
            f"flat:\n{flat_text}"
        )


# CSS Nesting section 4: the nesting selector cannot represent a
# pseudo-element, but a nested declarations rule still shares its
# ancestor's selector (roadmap step 8a).


def _pseudo_style(source, html, selector, pseudo_element):
    document = parse(html)
    resolver = css.StyleResolver(author=css.parse_stylesheet(source), user_agent=())
    return resolver.computed_style(document.query_selector(selector), pseudo_element)


def test_a_nested_declarations_rule_applies_to_the_parents_pseudo_element():
    """``.a::before { color: red }`` wraps no rule, so the declarations are
    the rule's own and apply to the pseudo-element."""
    style = _pseudo_style(
        ".a::before { color: red } .a::before { &:hover { color: blue } }",
        '<div class="a"></div>',
        "div",
        "::before",
    )

    assert style["color"] == RED


def test_a_nested_declarations_rule_under_a_pseudo_element_parent_applies():
    """Declarations that follow a nested rule under a pseudo-element parent
    are a NestedDeclarationsRule sharing the parent's selector object, so
    they apply to the pseudo-element, as CSS Nesting requires."""
    sheet = css.parse_stylesheet(".a::before { & b { color: blue } color: red }")
    (rule, _, _) = sheet.style_rules()
    # The nested rule comes first, the trailing declarations last.
    declarations = rule.rules[1]
    assert isinstance(declarations, NestedDeclarationsRule)
    # The declarations rule shares its ancestor's selector object, so it
    # is indexed like the pseudo-element rule itself.
    assert declarations.selector is rule.selector
    style = _pseudo_style(
        ".a::before { & b { color: blue } color: red }",
        '<div class="a"></div>',
        "div",
        "::before",
    )

    assert style["color"] == RED


def test_the_nesting_selector_under_a_pseudo_element_parent_matches_nothing():
    """``&`` cannot represent a pseudo-element (CSS Nesting section 4), so
    a rule nested under one matches no element and no pseudo-element."""
    source = ".a::before { &:hover { color: blue } }"
    document = parse('<div class="a"></div>')
    resolver = css.StyleResolver(author=css.parse_stylesheet(source), user_agent=())

    assert resolver.matched_rules(document.query_selector("div")) == []
    # The parent rule .a::before matches (it carries no declarations of its
    # own); the nested &:hover rule must not appear.
    entries = resolver.matched_rules(document.query_selector("div"), "::before")
    assert [entry.rule.selector_text for entry in entries] == [".a::before"]
    assert resolver.computed_style(document.query_selector("div"))["color"] != BLUE
    assert (
        resolver.computed_style(document.query_selector("div"), "::before")["color"]
        != BLUE
    )


def test_a_mixed_parent_list_nests_only_through_the_element_items():
    source = ".a, .a::before { & { color: blue } }"
    document = parse('<div class="a"></div>')
    resolver = css.StyleResolver(author=css.parse_stylesheet(source), user_agent=())

    assert resolver.computed_style(document.query_selector("div"))["color"] == BLUE
    # & represents only .a, so the nested rule never enters the
    # pseudo-element's own cascade. The parent rule matches both paths but
    # declares nothing itself; the blue the pseudo-element shows is
    # inherited from the originating element, the only path to it.
    entries = resolver.matched_rules(document.query_selector("div"), "::before")
    assert [entry.rule.selector_text for entry in entries] == [".a, .a::before"]
    assert (
        resolver.computed_style(document.query_selector("div"), "::before")["color"]
        == BLUE
    )


def test_a_nested_pseudo_element_is_a_descendant_of_the_parent():
    """``.a { ::before {} }`` means ``& ::before``: the pseudo-elements of
    .a's descendants, not .a's own (CSS Nesting section 3)."""
    document = parse('<div class="a"><span class="b"></span></div>')
    source = ".a { ::before { color: blue } }"
    resolver = css.StyleResolver(author=css.parse_stylesheet(source), user_agent=())

    assert (
        resolver.computed_style(document.query_selector(".a"), "::before")["color"]
        != BLUE
    )
    assert (
        resolver.computed_style(document.query_selector(".b"), "::before")["color"]
        == BLUE
    )
