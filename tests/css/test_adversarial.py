"""Hostile CSS: deep nesting and exponential selector matching.

Every public entry point must survive input-controlled nesting without a
``RecursionError``, and selector matching must stay polynomial. These tests
use 10,000-level nesting, which is far past any real stylesheet.
"""

import gc
import random
import time

import pytest

from fastenough import css
from fastenough.css import media, parser, properties, selectors, supports, values
from fastenough.dom import parse

DEPTH = 10_000
PAIRS = [("(", ")"), ("[", "]"), ("{", "}"), ("f(", ")")]


def _deep(open_text, close_text, closed):
    text = open_text * DEPTH
    return text + close_text * DEPTH if closed else text


def _attribute_style(nesting):
    return parse(f'<p style="color: {nesting}">')


@pytest.mark.parametrize(("open_text", "close_text"), PAIRS)
@pytest.mark.parametrize("closed", [True, False], ids=["closed", "unclosed"])
def test_deep_nesting_survives_every_entry_point(open_text, close_text, closed):
    nesting = _deep(open_text, close_text, closed)

    # A selector prelude, a declaration value and an @media prelude.
    css.parse_stylesheet(nesting + "{color:red}")
    css.parse_stylesheet("p{color:" + nesting + "}")
    css.parse_stylesheet("@media " + nesting + "{p{color:red}}")
    css.parse_stylesheet("p{--x:" + nesting + "}")

    # The same value in a style attribute, through the cascade.
    document = _attribute_style(nesting)
    css.StyleResolver(user_agent=()).computed_style(document.query_selector("p"))

    # Serialization and the media parser.
    component_values = parser.parse_component_value_list(nesting)
    assert isinstance(parser.source_text(component_values), str)
    queries = media.parse_media_query_list(nesting)
    str(queries)
    queries.matches(media.MediaContext())

    # Property and typed-value entry points.
    properties.parse_declaration("color", nesting)
    values.parse_color(nesting)


@pytest.mark.parametrize(("open_text", "close_text"), PAIRS)
def test_repr_of_deep_nesting_does_not_recurse(open_text, close_text):
    nesting = (open_text * 20_000) + (close_text * 20_000)
    text = repr(parser.parse_component_value_list(nesting))

    assert text.startswith("[")
    assert text.endswith("]")


def test_repr_of_shallow_values_is_unchanged():
    value = parser.parse_component_value_list("f(a [b] {c})")

    assert repr(value) == (
        "[Function('f', [IdentToken('a'), WhitespaceToken(' '), "
        "SimpleBlock('[]', [IdentToken('b')], closed=True), WhitespaceToken(' '), "
        "SimpleBlock('{}', [IdentToken('c')], closed=True)], closed=True)]"
    )


@pytest.mark.parametrize("function", ["is", "not", "where"])
@pytest.mark.parametrize("depth", [33, DEPTH])
def test_logical_pseudo_classes_deeper_than_the_limit_raise(function, depth):
    text = (f":{function}(" * depth) + "p" + (")" * depth)

    with pytest.raises(selectors.SelectorError):
        selectors.compile(text)


@pytest.mark.parametrize("function", ["is", "not", "where"])
def test_logical_pseudo_classes_at_the_limit_still_compile(function):
    text = (
        (f":{function}(" * selectors.MAX_NESTING_DEPTH)
        + "p"
        + (")" * selectors.MAX_NESTING_DEPTH)
    )

    selector = selectors.compile(text)

    assert selector.matches(_node("p"))


def test_a_deep_selector_matches_without_recursion():
    document = parse("<div>" * 3_000 + "<p></p>" + "</div>" * 3_000)
    paragraph = document.query_selector("p")
    selector = selectors.compile(" ".join(["div"] * 3_000 + ["p"]))

    assert selector.matches(paragraph) is True


def test_descendant_backtracking_is_not_exponential():
    tree = parse("<div>" * 40 + "<span></span>" + "</div>" * 40)
    span = tree.query_selector("span")
    selector = selectors.compile("p " + "div " * 6 + "span")

    def run():
        return selector.matches(span)

    assert run() is False
    assert _best_time(run) < 0.05


def test_matching_scales_with_the_number_of_compounds():
    tree = parse("<div>" * 400 + "<span></span>" + "</div>" * 400)
    span = tree.query_selector("span")

    def measure(count):
        selector = selectors.compile("p " + "div " * count + "span")
        return _best_time(lambda: selector.matches(span))

    short = measure(10)
    long = measure(40)

    assert long < short * 8, f"4x the compounds took {long / short:.1f}x as long"


def test_media_prelude_parsing_scales_linearly():
    def measure(length):
        source = "(" * (length // 2) + "width" + ")" * (length // 2)
        return _best_time(lambda: media.parse_media_query_list(source))

    short = measure(10_000)
    long = measure(40_000)

    assert long < short * 6, f"4x the prelude took {long / short:.1f}x as long"


# Equivalence with the previous recursive matcher.


def _reference_match(selector, index, element):
    """The recursive matcher this step replaced, kept as a reference."""
    if not selectors._match_compound(selector.compounds[index], element):
        return False
    if index == 0:
        return True

    combinator = selector.combinators[index - 1]
    if combinator == ">":
        parent = element.parent_element
        return parent is not None and _reference_match(selector, index - 1, parent)
    if combinator == " ":
        ancestor = element.parent_element
        while ancestor is not None:
            if _reference_match(selector, index - 1, ancestor):
                return True
            ancestor = ancestor.parent_element
        return False
    if combinator == "+":
        sibling = element.previous_element_sibling
        return sibling is not None and _reference_match(selector, index - 1, sibling)
    sibling = element.previous_element_sibling
    while sibling is not None:
        if _reference_match(selector, index - 1, sibling):
            return True
        sibling = sibling.previous_element_sibling
    return False


class _Node:
    __slots__ = ("_children", "attributes", "local_name", "parent_element")

    def __init__(self, local_name, attributes=None):
        self.local_name = local_name
        self.attributes = dict(attributes or {})
        self.parent_element = None
        self._children = []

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


def _node(local_name, attributes=None, children=()):
    node = _Node(local_name, attributes)
    for child in children:
        child.parent_element = node
        node._children.append(child)
    return node


def _tree(rng, depth=0):
    """A random tree: up to three children, a tag, a class and sometimes an id."""
    attributes = {}
    classes = [name for name in ("a", "b", "c") if rng.random() < 0.35]
    if classes:
        attributes["class"] = " ".join(classes)
    if rng.random() < 0.2:
        attributes["id"] = rng.choice(["one", "two", "three"])
    children = []
    if depth < 8:
        for _ in range(rng.randrange(4)):
            children.append(_tree(rng, depth + 1))
    return _node(rng.choice(["div", "p", "span"]), attributes, children)


def _walk(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node._children))


def _simple(rng):
    choice = rng.random()
    if choice < 0.2:
        return rng.choice(["div", "p", "span"])
    if choice < 0.35:
        return "*"
    if choice < 0.65:
        return "." + rng.choice(["a", "b", "c"])
    if choice < 0.85:
        tag = rng.choice(["div", "p", "span"])
        return f"{tag}.{rng.choice(['a', 'b', 'c'])}"
    return "#" + rng.choice(["one", "two", "three"])


def _compound(rng):
    text = _simple(rng)
    if rng.random() < 0.2:
        function = rng.choice(["is", "not"])
        text += f":{function}({_simple(rng)})"
    return text


def _selector(rng):
    parts = [_compound(rng)]
    for _ in range(rng.randrange(5)):
        parts.append(rng.choice([" ", " > ", " + ", " ~ "]))
        parts.append(_compound(rng))
    return "".join(parts)


@pytest.mark.parametrize("seed", range(50))
def test_the_iterative_matcher_agrees_with_the_recursive_reference(seed):
    rng = random.Random(seed)
    root = _tree(rng)
    nodes = list(_walk(root))
    for _ in range(40):
        compiled = selectors.compile(_selector(rng))
        for complex_selector in compiled.selectors:
            index = len(complex_selector.compounds) - 1
            for node in nodes:
                expected = _reference_match(complex_selector, index, node)
                assert complex_selector.matches(node) is expected


def _best_time(operation, runs=5):
    best = None
    gc.disable()
    try:
        for _ in range(runs):
            gc.collect()
            start = time.perf_counter()
            operation()
            elapsed = time.perf_counter() - start
            if best is None or elapsed < best:
                best = elapsed
    finally:
        gc.enable()
    return best


# var() substitution.


def _style_of(html, source, selector="p"):
    document = parse(html)
    resolver = css.StyleResolver(author=css.parse_stylesheet(source), user_agent=())
    return resolver.computed_style(document.query_selector(selector))


def test_a_10000_deep_custom_property_chain_resolves():
    declarations = ["--v0: 1"]
    for index in range(1, DEPTH):
        declarations.append(f"--v{index}: var(--v{index - 1})")
    source = "p { " + "; ".join(declarations) + " }"

    style = _style_of("<p>", source)

    assert parser.source_text(style[f"--v{DEPTH - 1}"]) == "1"


def test_a_10000_long_cycle_is_invalid():
    declarations = [
        f"--v{index}: var(--v{(index + 1) % DEPTH})" for index in range(DEPTH)
    ]
    source = "p { " + "; ".join(declarations) + "; color: var(--v0, green) }"

    style = _style_of("<p>", source)

    assert f"--v{DEPTH - 1}" not in style
    assert style["color"] == properties.parse_declaration("color", "green")["color"]


def test_10000_nested_fallbacks():
    value = "red"
    for index in reversed(range(DEPTH)):
        value = f"var(--m{index}, {value})"

    style = _style_of("<p>", "p { color: " + value + " }")

    assert style["color"] == properties.parse_declaration("color", "red")["color"]


@pytest.mark.parametrize("wrapper", ["(", "f("])
def test_var_buried_under_10000_nested_blocks_and_functions(wrapper):
    closing = ")" * DEPTH
    nesting = wrapper * DEPTH + "var(--x)" + closing

    style = _style_of("<p>", "p { --x: red; color: " + nesting + " }")

    # The substituted value is nested blocks, which is not a color, so the
    # declaration is invalid at computed-value time. The point is no recursion.
    assert style["color"] == properties.parse_declaration("color", "black")["color"]


def test_a_50_kb_custom_property_still_substitutes():
    big = "a " * 25_000 + "a"
    source = "p { --big: " + big + "; --copy: var(--big) }"

    style = _style_of("<p>", source)

    assert "--copy" in style
    assert properties.component_size(style["--copy"]) >= 50_000


def test_billion_laughs_is_bounded():
    declarations = ["--p1: lol"]
    for index in range(2, 31):
        declarations.append(f"--p{index}: var(--p{index - 1}) var(--p{index - 1})")
    source = "* { " + "; ".join(declarations) + "; color: var(--p30, green) }"
    sheet = css.parse_stylesheet(source)
    document = parse("<p></p>" * 1_000)
    elements = document.query_selector_all("p")

    def run():
        resolver = css.StyleResolver(author=sheet, user_agent=())
        for element in elements:
            resolver.computed_style(element)

    elapsed = _best_time(run, runs=3)

    style = css.StyleResolver(author=sheet, user_agent=()).computed_style(elements[0])
    assert "--p30" not in style
    assert style["color"] == properties.parse_declaration("color", "green")["color"]
    assert elapsed < 5.0, f"billion laughs took {elapsed:.2f}s"


def _big_var_case(elements):
    big = "a " * 25_000 + "a"
    source = ":root { --big: " + big + " } * { --copy: var(--big) }"
    sheet = css.parse_stylesheet(source)
    document = parse("<p></p>" * elements)
    nodes = document.query_selector_all("p")

    def run():
        resolver = css.StyleResolver(author=sheet, user_agent=())
        for node in nodes:
            resolver.computed_style(node)

    return run


def test_the_big_custom_property_case_scales_linearly():
    small = _best_time(_big_var_case(200))
    large = _best_time(_big_var_case(800))

    assert large < small * 8, f"{large:.3f}s versus {small:.3f}s"


def test_deeply_nested_supports_parentheses_are_invalid_fast():
    nesting = "(" * 20_000

    def run():
        assert supports.parse_supports_condition(nesting) is None
        assert supports.supports(nesting) is False
        css.parse_stylesheet("@supports " + nesting + " { p { color: red } }")

    assert _best_time(run, runs=1) < 5.0


def test_deeply_nested_supports_not_is_invalid_fast():
    nesting = "not (" * 20_000

    def run():
        assert supports.parse_supports_condition(nesting) is None
        assert supports.supports(nesting) is False
        css.parse_stylesheet("@supports " + nesting + " { p { color: red } }")

    assert _best_time(run, runs=1) < 5.0


def test_twenty_thousand_nested_supports_blocks_do_not_recurse():
    depth = 20_000
    source = "@supports (color: green) {" * depth + "p { color: red }" + "}" * depth

    sheet = css.parse_stylesheet(source)

    assert [rule.selector_text for rule in sheet.style_rules()] == ["p"]


def test_selector_with_deep_logical_nesting_is_false():
    depth = 20_000
    text = "selector(" + ":is(" * depth + "p" + ")" * depth + ")"

    condition = supports.parse_supports_condition(text)

    assert condition is not None
    assert condition.matches is False
    assert supports.supports(text) is False
