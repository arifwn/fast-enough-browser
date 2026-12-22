"""Hostile CSS: deep nesting and exponential selector matching.

Every public entry point must survive input-controlled nesting without a
``RecursionError``, and selector matching must stay polynomial. These tests
use 10,000-level nesting, which is far past any real stylesheet.
"""

import gc
import operator
import random
import time

import pytest

from fastenough import css, dom, renderer
from fastenough.css import (
    media,
    parser,
    properties,
    selectors,
    serialize,
    supports,
    values,
)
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


@pytest.mark.slow
def test_media_prelude_parsing_scales_linearly():
    def measure(length):
        source = "(" * (length // 2) + "width" + ")" * (length // 2)
        return _best_time(lambda: media.parse_media_query_list(source))

    short = measure(10_000)
    long = measure(40_000)

    assert long < short * 6, f"4x the prelude took {long / short:.1f}x as long"


# Equivalence with the previous recursive matcher.


def _reference_match(selector, index, element, cache=None):
    """The recursive matcher this step replaced, kept as a reference."""
    if cache is None:
        cache = {}
    if not selectors._match_compound(selector.compounds[index], element, cache):
        return False
    if index == 0:
        return True

    combinator = selector.combinators[index - 1]
    if combinator == ">":
        parent = element.parent_element
        return parent is not None and _reference_match(
            selector, index - 1, parent, cache
        )
    if combinator == " ":
        ancestor = element.parent_element
        while ancestor is not None:
            if _reference_match(selector, index - 1, ancestor, cache):
                return True
            ancestor = ancestor.parent_element
        return False
    if combinator == "+":
        sibling = element.previous_element_sibling
        return sibling is not None and _reference_match(
            selector, index - 1, sibling, cache
        )
    sibling = element.previous_element_sibling
    while sibling is not None:
        if _reference_match(selector, index - 1, sibling, cache):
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


def _nested_compound(rng, depth):
    text = _simple(rng)
    if depth < 3 and rng.random() < 0.3:
        function = rng.choice(["is", "not", "where"])
        text += f":{function}({_nested_selector(rng, depth + 1)})"
    return text


def _nested_selector(rng, depth=0):
    parts = [_nested_compound(rng, depth)]
    for _ in range(rng.randrange(4)):
        parts.append(rng.choice([" ", " > ", " + ", " ~ "]))
        parts.append(_nested_compound(rng, depth))
    return "".join(parts)


@pytest.mark.parametrize("seed", range(30))
def test_nested_logical_selectors_agree_with_the_recursive_reference(seed):
    rng = random.Random(seed)
    root = _tree(rng)
    nodes = list(_walk(root))
    for _ in range(20):
        compiled = selectors.compile(_nested_selector(rng))
        for complex_selector in compiled.selectors:
            index = len(complex_selector.compounds) - 1
            for node in nodes:
                expected = _reference_match(complex_selector, index, node)
                assert complex_selector.matches(node) is expected


@pytest.mark.parametrize("seed", range(30))
def test_a_shared_cache_agrees_with_a_fresh_cache(seed):
    rng = random.Random(seed)
    root = _tree(rng)
    nodes = list(_walk(root))
    for _ in range(20):
        compiled = selectors.compile(_nested_selector(rng))
        shared = {}
        for complex_selector in compiled.selectors:
            for node in nodes:
                fresh = complex_selector.matches(node)
                assert complex_selector.matches(node, shared) is fresh
        for node in nodes:
            assert compiled.matches(node, shared) is compiled.matches(node)


def test_a_fresh_call_sees_dom_changes():
    document = parse("<div class='a'><p></p></div>")
    paragraph = document.query_selector("p")
    selector = selectors.compile(":is(.b p)")

    assert selector.matches(paragraph) is False
    document.query_selector("div").set_attribute("class", "b")
    assert selector.matches(paragraph) is True


def _inner_nesting_case(depth, wrappers):
    """The bug from CSS Nesting: ``.a { .b { ... } }`` repeated."""
    tree = parse('<div class="b">' * depth + "</div>" * depth)
    leaf = tree.query_selector_all("div")[-1]
    text = ".a .b"
    for _ in range(wrappers):
        text = f":is({text}) .b"
    return tree, leaf, selectors.compile(text).selectors[0]


@pytest.mark.slow
def test_nested_logical_matching_is_not_exponential():
    _, leaf, selector = _inner_nesting_case(200, 3)

    elapsed = _best_time(lambda: selector.matches(leaf))

    assert elapsed < 0.3, f"k=3, d=200 took {elapsed:.2f}s"


@pytest.mark.slow
def test_nested_logical_matching_at_depth_eight():
    _, leaf, selector = _inner_nesting_case(200, 8)

    elapsed = _best_time(lambda: selector.matches(leaf))

    assert elapsed < 0.75, f"k=8, d=200 took {elapsed:.2f}s"


@pytest.mark.slow
def test_one_shared_cache_serves_every_element():
    tree, _, selector = _inner_nesting_case(200, 8)
    elements = tree.query_selector_all("div")

    def run():
        cache = {}
        for element in elements:
            selector.matches(element, cache)

    elapsed = _best_time(run)

    assert elapsed < 1.0, f"matching {len(elements)} elements took {elapsed:.2f}s"


@pytest.mark.slow
def test_nested_logical_matching_is_polynomial_in_depth():
    def measure(depth):
        _, leaf, selector = _inner_nesting_case(depth, 3)
        return _best_time(lambda: selector.matches(leaf))

    short = measure(50)
    long = measure(200)

    assert long < short * 24, f"4x the depth took {long / short:.1f}x as long"


# The shared-parent DAG that nesting makes easy to build.


def _dag_selectors(levels=31):
    parent = selectors.compile("div")
    start = time.perf_counter()
    for _ in range(levels):
        parent = selectors.compile_relative("& &, & & &, .x", parent)
    return parent, time.perf_counter() - start


@pytest.mark.slow
def test_a_shared_parent_dag_compiles_quickly():
    parent, elapsed = _dag_selectors()
    last = parent.selectors[0]

    assert elapsed < 0.1, f"compiling 31 levels took {elapsed:.3f}s"
    assert _best_time(lambda: repr(last)) < 0.1
    assert _best_time(lambda: operator.eq(last, last)) < 0.1
    assert _best_time(lambda: hash(last)) < 0.1
    assert _best_time(lambda: last.specificity) < 0.1
    assert _best_time(lambda: last.rightmost_keys()) < 0.1


def _dag_document(elements):
    return parse("<div>" * 5 + "<div class='x'></div>" * elements + "</div>" * 5)


def _match_dag_tree(parent, elements):
    document = _dag_document(elements)
    nodes = document.query_selector_all("div")

    def run():
        cache = {}
        for node in nodes:
            for selector in parent.selectors:
                selector.matches(node, cache)

    return _best_time(run, runs=3)


@pytest.mark.slow
def test_the_shared_parent_dag_matches_in_linear_time():
    parent, _ = _dag_selectors()
    small = _match_dag_tree(parent, 250)
    large = _match_dag_tree(parent, 1_000)

    assert large < 10.0, f"matching 1,000 elements took {large:.2f}s"
    assert large < small * 10, f"4x the elements took {large / small:.1f}x as long"


# Nested rules in the stylesheet.


@pytest.mark.parametrize("closed", [True, False], ids=["closed", "unclosed"])
def test_twenty_thousand_nested_style_rules(closed):
    depth = 20_000
    source = ".a {" * depth + "color: red" + ("}" * depth if closed else "")

    def run():
        sheet = css.parse_stylesheet(source)
        assert len(list(sheet.style_rules())) == selectors.MAX_NESTING_DEPTH + 1

    assert _best_time(run, runs=1) < 1.0


def test_twenty_thousand_nested_media_rules_inside_a_style_rule():
    depth = 20_000
    source = ".a {" + "@media all {" * depth + "color: red" + "}" * depth + "}"
    document = parse('<div class="a"></div>')

    def run():
        sheet = css.parse_stylesheet(source)
        resolver = css.StyleResolver(author=sheet, user_agent=())
        resolver.computed_style(document.query_selector("div"))

    assert _best_time(run, runs=1) < 1.0


def _nested_dag_stylesheet(levels=31):
    inner = "color: black;"
    for _ in range(levels):
        inner = "& &, & & &, .x { color: red; " + inner + " }"
    return "div { color: red; " + inner + " }"


@pytest.mark.slow
def test_the_shared_parent_dag_through_a_stylesheet():
    source = _nested_dag_stylesheet()

    start = time.perf_counter()
    sheet = css.parse_stylesheet(source)
    elapsed = time.perf_counter() - start
    assert elapsed < 0.5, f"parsing the DAG sheet took {elapsed:.2f}s"

    def resolve(elements):
        document = parse(
            "<div>" * 5 + "<div class='x'></div>" * elements + "</div>" * 5
        )
        nodes = document.query_selector_all("div")

        def run():
            resolver = css.StyleResolver(author=sheet, user_agent=())
            for node in nodes:
                resolver.computed_style(node)

        return _best_time(run, runs=3)

    small = resolve(250)
    large = resolve(1_000)

    assert large < 15.0, f"computing 1,000 elements took {large:.2f}s"
    assert large < small * 10, f"4x the elements took {large / small:.1f}x as long"


def test_the_original_bug_through_nesting():
    depth = 200
    html = '<div class="a">' + '<div class="b">' * depth + "</div>" * depth + "</div>"
    document = parse(html)
    elements = document.query_selector_all("div")

    def run():
        resolver = css.StyleResolver(
            author=css.parse_stylesheet(".a { .b { .b { .b { color: red } } } }"),
            user_agent=(),
        )
        for element in elements:
            resolver.computed_style(element)

    assert _best_time(run, runs=3) < 1.0


def test_many_sibling_nested_rules_scale_linearly():
    def measure(count):
        source = ".a {" + ".x { color: red }" * count + "}"
        return _best_time(lambda: css.parse_stylesheet(source), runs=1)

    small = measure(500)
    large = measure(2_000)

    assert large < small * 10, f"4x the rules took {large / small:.1f}x as long"


def test_many_sibling_hover_rules_scale_linearly():
    """2,000 real nested selectors with a state pseudo-class, now compiled.

    Before the state pseudo-classes existed this used ``div:hover0`` and
    friends, which are dropped; the rules here compile and stay indexed.
    """

    def measure(count):
        source = (
            ".a {"
            + "".join(f"div:hover.x{i} {{ color: red }}" for i in range(count))
            + "}"
        )
        return _best_time(lambda: css.parse_stylesheet(source), runs=1)

    small = measure(500)
    large = measure(2_000)

    assert large < small * 10, f"4x the rules took {large / small:.1f}x as long"


def test_many_sibling_unknown_pseudo_class_rules_scale_linearly():
    """The old hover shape: a failed declaration attempt reads a value first."""

    def measure(count):
        source = (
            ".a {"
            + "".join(f"div:hover{i} {{ color: red }}" for i in range(count))
            + "}"
        )
        return _best_time(lambda: css.parse_stylesheet(source), runs=1)

    small = measure(500)
    large = measure(2_000)

    assert large < small * 10, f"4x the rules took {large / small:.1f}x as long"


def test_many_sibling_block_value_declarations_scale_linearly():
    """Invalid declarations whose value starts with a {}-block, not an ident."""

    def measure(count):
        source = ".a {" + "a:{x} b:{y}" * count + "}"
        return _best_time(lambda: css.parse_stylesheet(source), runs=1)

    small = measure(500)
    large = measure(2_000)

    assert large < small * 10, f"4x the rules took {large / small:.1f}x as long"


def test_many_sibling_nested_rules_are_correct():
    count = 200
    source = ".a {" + ".x { color: red }" * count + "}"
    sheet = css.parse_stylesheet(source)
    (rule,) = sheet.rules

    assert len(rule.rules) == count
    assert all(child.selector_text == ".x" for child in rule.rules)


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


@pytest.mark.slow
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


@pytest.mark.slow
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


# Sibling access and :nth-* over one long list, which was cubic before the
# index hint and the position tables.


def _sibling_list(count):
    return parse("<ul>" + "<li></li>" * count + "</ul>")


def _best_select_time(count, text, runs=3):
    document = _sibling_list(count)
    selector = selectors.compile(text)

    def run():
        list(selector.select(document))

    return _best_time(run, runs=runs)


@pytest.mark.slow
@pytest.mark.parametrize(
    "text",
    [
        "li:nth-child(2n)",
        "li:nth-last-of-type(3)",
        "li:last-child",
        "li + li",
        "li ~ li",
    ],
)
def test_sibling_selectors_scale_linearly(text):
    small = _best_select_time(2_000, text)
    large = _best_select_time(8_000, text)

    assert large < small * 6, f"4x the siblings took {large / small:.1f}x as long"


@pytest.mark.slow
def test_the_two_rule_sibling_cascade_scales_linearly():
    def measure(count):
        document = _sibling_list(count)
        sheet = css.parse_stylesheet(
            "li:nth-child(odd) { color: red } li:last-child { color: blue }"
        )
        elements = document.query_selector_all("li")

        def run():
            resolver = css.StyleResolver(author=sheet, user_agent=())
            for element in elements:
                resolver.computed_style(element)

        return _best_time(run, runs=3)

    small = measure(2_000)
    large = measure(8_000)

    assert large < small * 6, f"4x the siblings took {large / small:.1f}x as long"


# Deeply nested state derivation (ADR 0014): the disabled-fieldset and
# contenteditable ancestor walks are memoized and iterative, so 10,000-deep
# chains stay linear instead of quadratic, and one deep computation walks
# the chain without recursing.


def _deep_chain(name, attributes, depth, bottom=None):
    """A chain of ``depth`` elements, every one carrying the attributes."""
    root = dom.Element(name, dict(attributes))
    current = root
    for _ in range(depth - 1):
        child = dom.Element(name, dict(attributes))
        current.append(child)
        current = child
    if bottom is not None:
        current.append(dom.Element(bottom))
    return root


def _deep_inherited_chain(name, attributes, depth):
    """The same, but only the outermost element carries the attributes."""
    root = dom.Element(name, dict(attributes))
    current = root
    for _ in range(depth - 1):
        child = dom.Element(name)
        current.append(child)
        current = child
    return root


def _deepest(root):
    current = root
    children = list(current.element_children())
    while children:
        current = children[0]
        children = list(current.element_children())
    return current


@pytest.mark.slow
def test_ten_thousand_deep_disabled_fieldsets_scale_linearly():
    def measure(count):
        root = _deep_chain("fieldset", {"disabled": ""}, count, bottom="input")
        disabled = selectors.compile(":disabled")
        read_write = selectors.compile(":read-write")

        def run():
            list(disabled.select(root))
            list(read_write.select(root))

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < 2.0, f"the 10,000-deep chain took {large:.2f}s"
    assert large < small * 6, f"4x the depth took {large / small:.1f}x as long"


@pytest.mark.slow
def test_a_disabled_fieldset_ancestor_scales_linearly():
    """The memo adversary: without it every fieldset walks its whole chain."""

    def measure(count):
        root = _deep_inherited_chain("fieldset", {"disabled": ""}, count)
        disabled = selectors.compile("fieldset:disabled")

        def run():
            list(disabled.select(root))

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < 2.0, f"the 10,000-deep chain took {large:.2f}s"
    assert large < small * 6, f"4x the depth took {large / small:.1f}x as long"


@pytest.mark.slow
def test_ten_thousand_deep_editability_scales_linearly():
    def measure(count):
        root = _deep_inherited_chain("div", {"contenteditable": "true"}, count)
        read_write = selectors.compile("div:read-write")

        def run():
            list(read_write.select(root))

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < 2.0, f"the 10,000-deep chain took {large:.2f}s"
    assert large < small * 6, f"4x the depth took {large / small:.1f}x as long"


@pytest.mark.slow
def test_one_deep_state_walk_does_not_recurse():
    """One D and one editability computation over 10,000 ancestors, cold cache.

    Only the outermost element carries the state, so the deepest element's
    answer needs the whole chain, and a recursive walk would overflow the
    stack long before 10,000.
    """
    fieldsets = _deep_inherited_chain("fieldset", {"disabled": ""}, 10_000)

    assert selectors.compile("fieldset:disabled").matches(_deepest(fieldsets)) is True

    divs = _deep_inherited_chain("div", {"contenteditable": "true"}, 10_000)

    assert selectors.compile("div:read-write").matches(_deepest(divs)) is True


@pytest.mark.slow
@pytest.mark.parametrize(
    ("build", "selector"),
    [
        pytest.param(
            lambda n: "<fieldset disabled>" + "<input>" * n + "</fieldset>",
            ":disabled",
            id="fieldset-inputs",
        ),
        pytest.param(
            lambda n: "<select>" + "<div><option>x" * n + "</select>",
            "option:disabled",
            id="select-div-option",
        ),
        pytest.param(
            lambda n: "<select>" + "<div><optgroup>" * n + "</select>",
            "optgroup:enabled",
            id="select-div-optgroup",
        ),
    ],
)
def test_form_state_over_long_lists_scales_linearly(build, selector):
    """The first-legend, nearest-select and option-boundary walks are memoized.

    The parser lets a ``div`` nest inside a ``select``, so repeated
    ``<div><option>`` pairs form one deep chain. Before the memo, every
    child of a disabled fieldset rescanned its siblings for a legend, and
    every option or optgroup walked its whole ancestor chain, so 4x the
    input cost 16x the time.
    """

    def measure(count):
        document = parse(build(count))
        compiled = selectors.compile(selector)

        def run():
            list(compiled.select(document))

        return _best_time(run, runs=3)

    small = measure(2_000)
    large = measure(8_000)

    assert large < small * 6, f"4x the elements took {large / small:.1f}x as long"


# Forgiving :is()/:where() lists must stay linear: a dropped item costs one
# failed parse attempt and one scan to its end, and nesting levels are capped,
# so an item is re-scanned at most once per level.


def test_forgiving_lists_scale_linearly():
    def measure(items):
        text = ":is(" + ":bogus, " * items + ".a)"
        return _best_time(lambda: selectors.compile(text), runs=1)

    small = measure(5_000)
    large = measure(20_000)

    assert large < small * 6, f"4x the items took {large / small:.1f}x as long"


def test_nested_forgiving_lists_scale_linearly():
    """Every enclosing :is() re-parses the level below it; 32 levels are a constant."""

    def measure(items):
        text = ":is(" + ":bogus, " * items + ".a)"
        for _ in range(selectors.MAX_NESTING_DEPTH - 1):
            text = f":is({text}, .x)"
        return _best_time(lambda: selectors.compile(text), runs=1)

    small = measure(2_000)
    large = measure(8_000)

    assert large < small * 6, f"4x the items took {large / small:.1f}x as long"


# :nth-child(An+B of S) reuses the position-table machinery per parent and S,
# and :empty looks at the element itself only.


@pytest.mark.slow
def test_nth_of_s_scales_linearly():
    def measure(count):
        document = parse("<ul>" + "<li class='x'></li>" * count + "</ul>")
        selector = selectors.compile("li:nth-child(2n of .x)")

        def run():
            list(selector.select(document))

        return _best_time(run, runs=3)

    small = measure(2_000)
    large = measure(8_000)

    assert large < small * 6, f"4x the siblings took {large / small:.1f}x as long"


@pytest.mark.slow
def test_deeply_nested_nth_of_s_stays_bounded():
    """32 nested of-S levels over 2,000 siblings, every level matching."""
    depth = selectors.MAX_NESTING_DEPTH
    text = ":nth-child(n of " * depth + ".x" + ")" * depth
    document = parse("<ul>" + "<li class='x'></li>" * 2_000 + "</ul>")
    selector = selectors.compile(text)

    def run():
        list(selector.select(document))

    elapsed = _best_time(run, runs=3)

    assert elapsed < 2.0, f"{depth} nested of-S levels took {elapsed:.2f}s"


@pytest.mark.slow
def test_empty_scales_linearly_over_a_deep_chain():
    def measure(count):
        root = _deep_chain("div", {}, count)
        selector = selectors.compile("div:empty")

        def run():
            list(selector.select(root))

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the depth took {large / small:.1f}x as long"


# :has() matching (5d): the left-to-right fill over one shared memo, so an
# anchor's answer is computed once per (item, element), never per anchor and
# subtree. The fill is iterative, so deep chains and long sibling lists
# cannot overflow the stack either.


def _deep_ab_chain(count):
    """A chain of ``count`` divs, class ``a`` near the top, ``b`` at the bottom.

    Every div between the .a and the .b looks at the whole chain below it
    when the .b is the only candidate, which is the shape that defeats a
    per-anchor subtree search.
    """
    root = dom.Element("div")
    current = root
    for index in range(count - 2):
        child = dom.Element("div", {"class": "a"} if index == 1 else None)
        current.append(child)
        current = child
    current.append(dom.Element("div", {"class": "b"}))
    return root


@pytest.mark.slow
@pytest.mark.parametrize(
    ("build", "text"),
    [
        pytest.param(
            lambda n: _deep_chain("div", {}, n, bottom="span"),
            "div:has(span)",
            id="descendant-span",
        ),
        pytest.param(_deep_ab_chain, "div:has(.a .b)", id="descendant-a-b"),
    ],
)
def test_deep_has_chains_scale_linearly(build, text):
    def measure(count):
        root = build(count)
        selector = selectors.compile(text)

        def run():
            list(selector.select(root))

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < 2.0, f"the 10,000-deep chain took {large:.2f}s"
    assert large < small * 6, f"4x the depth took {large / small:.1f}x as long"


@pytest.mark.slow
@pytest.mark.parametrize("text", ["li:has(~ .x)", "li:has(+ .x)"])
def test_sibling_has_over_a_long_list_scales_linearly(text):
    def measure(count):
        document = parse(
            "<ul>" + "<li></li>" * (count - 1) + "<li class='x'></li></ul>"
        )
        selector = selectors.compile(text)

        def run():
            list(selector.select(document))

        return _best_time(run, runs=3)

    small = measure(2_000)
    large = measure(8_000)

    assert large < small * 6, f"4x the siblings took {large / small:.1f}x as long"


def test_has_on_a_balanced_tree_scales_linearly():
    def build(depth):
        def node(level):
            element = dom.Element("div")
            if level:
                for _ in range(4):
                    element.append(node(level - 1))
            return element

        return node(depth)

    def measure(depth):
        root = build(depth)
        selector = selectors.compile("*:has(*)")

        def run():
            list(selector.select(root))

        return _best_time(run, runs=3)

    small = measure(5)  # 1,365 elements
    large = measure(6)  # 5,461 elements

    assert large < small * 6, f"4x the elements took {large / small:.1f}x as long"


def test_has_over_a_wide_child_list_scales_linearly():
    def measure(count):
        document = parse("<ul>" + "<li class='x'></li>" * count + "</ul>")
        selector = selectors.compile(":has(> .x)")

        def run():
            list(selector.select(document))

        return _best_time(run, runs=3)

    small = measure(2_000)
    large = measure(8_000)

    assert large < small * 6, f"4x the children took {large / small:.1f}x as long"


# Math functions: the nesting cap and long flat sums (roadmap step 6a).


def test_10000_deep_calc_nesting_is_invalid_quickly():
    depth = 10_000
    text = "calc(" * depth + "1px" + ")" * depth

    start = time.perf_counter()
    assert properties.parse_declaration("width", text) is None
    elapsed = time.perf_counter() - start

    assert elapsed < 5.0, f"{depth} nested calc() functions took {elapsed:.1f}s"

    # The same shape through the cascade's inline-style path and unclosed.
    document = parse(f'<p style="width: {text}">')
    style = css.StyleResolver(user_agent=()).computed_style(
        document.query_selector("p")
    )
    assert style["width"] == "auto"


def test_10000_deep_min_nesting_is_invalid_quickly():
    depth = 10_000
    text = "min(1px, " * depth + "1px" + ")" * depth

    start = time.perf_counter()
    assert properties.parse_declaration("width", text) is None
    elapsed = time.perf_counter() - start

    assert elapsed < 5.0, f"{depth} nested min() functions took {elapsed:.1f}s"


def test_deeply_nested_parentheses_inside_one_calc():
    depth = 10_000
    text = "calc(" + "(" * depth + "1px" + ")" * depth + ")"

    start = time.perf_counter()
    assert properties.parse_declaration("width", text) is None
    elapsed = time.perf_counter() - start

    assert elapsed < 5.0, f"{depth} nested parentheses took {elapsed:.1f}s"


@pytest.mark.slow
def test_a_100000_term_sum_parses_and_computes():
    count = 100_000
    text = "calc(1px" + " + 1px" * (count - 1) + ")"
    result = properties.parse_declaration("width", text)

    assert isinstance(result["width"], values.Calc)
    context = properties.ComputeContext(
        computed={},
        parent=None,
        root_font_size=16.0,
        viewport=(800, 600),
        is_root=False,
    )
    assert properties.LONGHANDS["width"].compute(result["width"], context) == float(
        count
    )


@pytest.mark.slow
def test_a_long_flat_sum_stays_linear():
    def measure(count):
        text = "calc(1px" + " + 1px" * (count - 1) + ")"

        def run():
            result = properties.parse_declaration("width", text)
            context = properties.ComputeContext(
                computed={},
                parent=None,
                root_font_size=16.0,
                viewport=(800, 600),
                is_root=False,
            )
            properties.LONGHANDS["width"].compute(result["width"], context)

        return _best_time(run, runs=3)

    small = measure(25_000)
    large = measure(100_000)

    assert large < small * 8, f"4x the terms took {large / small:.1f}x as long"


# Serialization (roadmap step 7a).


@pytest.mark.slow
def test_a_100000_term_flat_calc_sum_serializes_linearly():
    def measure(count):
        text = "calc(1px" + " + 1px" * (count - 1) + ")"
        value = properties.parse_declaration("width", text)["width"]

        def run():
            assert serialize.serialize_specified("width", value) == (f"calc({count}px)")

        return _best_time(run, runs=3)

    small = measure(25_000)
    large = measure(100_000)

    assert large < small * 8, f"4x the terms took {large / small:.1f}x as long"


@pytest.mark.slow
def test_a_100000_component_custom_property_serializes_linearly():
    def measure(count):
        items = parser.parse_component_value_list(" 2" * count)
        value = tuple(items)

        def run():
            serialize.component_values_text(value)

        return _best_time(run, runs=3)

    small = measure(25_000)
    large = measure(100_000)

    assert large < small * 8, f"4x the values took {large / small:.1f}x as long"


def test_a_10000_family_font_family_list_serializes_linearly():
    def measure(count):
        text = "Arial," * (count - 1) + "Arial"
        value = properties.parse_declaration("font-family", text)["font-family"]

        def run():
            serialize.serialize_specified("font-family", value)

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 8, f"4x the families took {large / small:.1f}x as long"


def test_a_32_deep_math_function_serializes():
    depth = 32
    text = "calc(" * depth + "1px" + ")" * depth
    value = properties.parse_declaration("width", text)["width"]

    assert serialize.serialize_specified("width", value) == "calc(1px)"

    deeper = properties.parse_declaration("width", "calc(" * 33 + "1px" + ")" * 33)
    assert deeper is None


def test_deep_component_value_nesting_serializes_without_recursion():
    for open_text, close_text in PAIRS:
        nesting = _deep(open_text, close_text, True)
        items = parser.parse_component_value_list(nesting)
        assert serialize.component_values_text(items) == nesting
        unclosed = parser.parse_component_value_list(open_text * DEPTH)
        assert isinstance(serialize.component_values_text(unclosed), str)


@pytest.mark.slow
def test_a_100000_component_block_serializes_linearly():
    """A declaration block whose longhands came from many shorthands."""

    def measure(count):
        text = "p {" + "margin: 1px; " * count + "}"
        sheet = css.parse_stylesheet(text)
        (rule,) = sheet.style_rules()

        def run():
            assert serialize.serialize_declaration_block(rule.longhands) == (
                "margin: 1px;"
            )

        return _best_time(run, runs=3)

    small = measure(25_000)
    large = measure(100_000)

    assert large < small * 8, f"4x the declarations took {large / small:.1f}x as long"


@pytest.mark.slow
def test_a_10000_declaration_block_of_unknown_properties_serializes_linearly():
    """Keeping unsupported declarations (roadmap step 9a) stays linear in
    the number of declarations and never recurses."""

    def build(count):
        # Seven distinct unknown names, values with functions included.
        style = "; ".join(
            f"bogus-{index % 7}: translate({index % 5}px)" for index in range(count)
        )
        rule = css.parse_stylesheet(f"p {{ {style} }}").rules[0]
        assert len(rule.declarations) == count

        def run():
            text = serialize.serialize_declaration_list(
                rule.declarations, include_unsupported=True
            )
            assert text.count(";") == count

        return _best_time(run, runs=3)

    small = build(2_500)
    large = build(10_000)

    assert large < small * 8, f"4x the declarations took {large / small:.1f}x as long"


def test_serialization_never_prints_unbounded_numbers():
    """A computed style clamps its values, so no serialization can print
    ``inf``, ``nan`` or a negative zero."""
    source = (
        "p { margin-top: 1e300em; width: calc(infinity% * 1px);"
        " line-height: calc(1 / 0 * 0px) }"
    )
    style = _style_of("<p>x</p>", source)
    for name in ("margin-top", "width", "line-height"):
        text = serialize.serialize_computed(name, style[name])
        assert "inf" not in text
        assert "nan" not in text
        assert not text.startswith("-0")


# Serialization of rules, style sheets and selectors (roadmap step 7b).
# ``serialize_rule`` walks nested rules with an explicit stack like the
# parser, and the flat two-space indent keeps the text linear in depth.


def test_10000_nested_media_blocks_serialize_linearly():
    def measure(depth):
        source = "@media all {" * depth + "p { color: red }" + "}" * depth
        sheet = css.parse_stylesheet(source)

        def run():
            serialize.serialize_stylesheet(sheet)

        return _best_time(run, runs=1)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 8, f"4x the depth took {large / small:.1f}x as long"


def test_10000_nested_media_blocks_serialize_without_recursion():
    depth = 10_000
    source = "@media all {" * depth + "p { color: red }" + "}" * depth
    sheet = css.parse_stylesheet(source)

    text = serialize.serialize_stylesheet(sheet)

    assert text.count("@media") == depth
    # The flat indent keeps the text proportional to the depth.
    assert len(text) < depth * 40
    # The text parses back and is a fixed point.
    reparsed = css.parse_stylesheet(text)
    assert serialize.serialize_stylesheet(reparsed) == text


def test_a_10000_deep_style_rule_input_serializes():
    """The ``&`` depth cap drops nested style rules past 33 levels, so the
    input is 10,000 rules deep but the surviving chain is shallow; both the
    parse and the serialization stay linear in the input."""
    depth = 10_000
    source = ".a {" * depth + "color: red" + "}" * depth
    sheet = css.parse_stylesheet(source)
    assert len(list(sheet.style_rules())) == selectors.MAX_NESTING_DEPTH + 1

    text = serialize.serialize_stylesheet(sheet)

    assert text.count("{") == selectors.MAX_NESTING_DEPTH + 1
    assert serialize.serialize_stylesheet(css.parse_stylesheet(text)) == text


@pytest.mark.slow
def test_10000_nested_child_rules_serialize_linearly():
    """A style rule with 10,000 nested children, the width the ``&`` cap
    does not bound."""

    def measure(count):
        source = ".a {" + ".x { color: red }" * count + "}"
        sheet = css.parse_stylesheet(source)

        def run():
            serialize.serialize_stylesheet(sheet)

        return _best_time(run, runs=1)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 8, f"4x the children took {large / small:.1f}x as long"


def test_a_10000_item_selector_list_serializes_linearly():
    def measure(count):
        text = ", ".join(f".c{index}" for index in range(count))
        (rule,) = css.parse_stylesheet(text + " { color: red }").rules

        def run():
            serialize.serialize_rule(rule)

        return _best_time(run, runs=1)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 8, f"4x the items took {large / small:.1f}x as long"


def test_a_selector_at_the_logical_depth_cap_serializes():
    depth = selectors.MAX_NESTING_DEPTH
    text = ":is(" * depth + "p" + ")" * depth + " { color: red }"
    (rule,) = css.parse_stylesheet(text).rules

    out = serialize.serialize_rule(rule)

    assert out == ":is(" * depth + "p" + ")" * depth + (" { color: rgb(255, 0, 0); }")
    assert serialize.serialize_stylesheet(css.parse_stylesheet(out)) == out


def test_selector_serialization_scales_with_logical_depth():
    def measure(depth):
        text = ":is(" * depth + "p" + ")" * depth + " { color: red }"
        (rule,) = css.parse_stylesheet(text).rules

        def run():
            serialize.serialize_rule(rule)

        return _best_time(run, runs=3)

    small = measure(8)
    large = measure(32)

    assert large < small * 12, f"4x the depth took {large / small:.1f}x as long"


# Pseudo-element selectors (roadmap step 8a): thousands of rules, long
# mixed lists, and nothing quadratic in the cascade or the serializer.


@pytest.mark.slow
def test_10000_pseudo_element_rules_parse_and_drop_nothing_quickly():
    count = 10_000
    parts = [f".c{index}::before {{ color: red }}" for index in range(count)]

    start = time.perf_counter()
    sheet = css.parse_stylesheet("\n".join(parts))
    elapsed = time.perf_counter() - start

    assert sheet.dropped_rules == 0
    assert elapsed < 5.0, f"{count} pseudo-element rules took {elapsed:.1f}s"


def test_a_10000_item_forgiving_list_of_pseudo_elements_parses_quickly():
    count = 10_000
    text = ":is(" + ", ".join("::before" for _ in range(count)) + ")"

    start = time.perf_counter()
    compiled = selectors.compile(text)
    elapsed = time.perf_counter() - start

    # Every item is dropped (a pseudo-element is invalid inside :is()), the
    # list is valid and matches nothing, and the scan stays linear.
    assert elapsed < 5.0, f"{count} dropped items took {elapsed:.1f}s"
    assert compiled.matches(dom.parse("<p>x</p>").query_selector("p")) is False


@pytest.mark.slow
def test_the_element_path_stays_cheap_with_pseudo_element_rules():
    """The element path never sees the pseudo-element index, so an element
    pass costs the same whatever the pseudo-element rule count."""

    def measure(count):
        parts = [f".c{index}::before {{ color: red }}" for index in range(count)]
        sheet = css.parse_stylesheet("\n".join(parts))
        document = parse("<p class='c0'>x</p>")
        element = document.query_selector("p")
        resolver = css.StyleResolver(user_agent=(), author=sheet)

        def run():
            resolver.computed_style(element)

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 4, (
        f"4x the pseudo-element rules made the element pass "
        f"{large / small:.1f}x as long"
    )


@pytest.mark.slow
def test_one_pseudo_element_query_stays_linear_in_the_rule_count():
    def measure(count):
        parts = [f".c{index}::before {{ color: red }}" for index in range(count)]
        sheet = css.parse_stylesheet("\n".join(parts))
        document = parse("<p class='c0'>x</p>")
        element = document.query_selector("p")
        resolver = css.StyleResolver(user_agent=(), author=sheet)

        def run():
            resolver.computed_style(element, "::before")

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 8, (
        f"4x the pseudo-element rules made one query {large / small:.1f}x as long"
    )


def test_a_long_mixed_selector_list_serializes_linearly():
    def measure(count):
        items = []
        for index in range(count):
            items.append(f".c{index}")
            items.append(f".c{index}::before")
        text = ", ".join(items) + " { color: red }"
        (rule,) = css.parse_stylesheet(text).rules

        def run():
            serialize.serialize_rule(rule)

        return _best_time(run, runs=1)

    small = measure(1_250)
    large = measure(5_000)

    assert large < small * 8, f"4x the items took {large / small:.1f}x as long"


@pytest.mark.slow
def test_a_long_mixed_selector_list_matches_and_never_matches_elements():
    count = 10_000
    items = []
    for index in range(count):
        items.append(f".c{index}")
        items.append(f".c{index}::after")
    list_text = ", ".join(items)
    sheet = css.parse_stylesheet(list_text + " { color: red }")
    assert sheet.dropped_rules == 0
    (rule,) = sheet.rules
    document = parse(f"<p class='c{count - 1}'>x</p>")
    element = document.query_selector("p")

    # The element matches through its class item; the pseudo-element items
    # never match an element, and the one that fits does as a pseudo-element.
    assert rule.selector.matches(element) is True
    assert rule.selector.matches(element, pseudo_element="after") is True
    assert rule.selector.matches(element, pseudo_element="before") is False
    # The DOM rule over the pseudo-element items alone: no element is one.
    assert (
        document.query_selector_all(", ".join(f".c{i}::after" for i in range(count)))
        == []
    )


# -- Roadmap step 9b: huge gradients and background layer lists --------------------


@pytest.mark.slow
def test_a_gradient_with_10000_stops_parses_and_serializes_linearly():
    def measure(count):
        stops = ", ".join(
            f"rgb({index % 256} 0 0) {index % 100}%" for index in range(count)
        )
        text = "linear-gradient(" + stops + ")"

        def run():
            parsed = properties.parse_declaration("background-image", text)
            serialize.serialize_specified(
                "background-image", parsed["background-image"]
            )

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the stops took {large / small:.1f}x as long"


@pytest.mark.slow
def test_a_background_with_10000_layers_parses_and_serializes_linearly():
    def measure(count):
        text = ", ".join("url(a) no-repeat" for _ in range(count)) + ", red"

        def run():
            parsed = properties.parse_declaration("background", text)
            serialize.serialize_shorthand("background", parsed)

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the layers took {large / small:.1f}x as long"


# Roadmap step 9c: modern colors and color-mix().


def test_nested_color_mix_is_capped_not_recursion_error():
    def nested(depth):
        value = "red"
        for _ in range(depth):
            value = f"color-mix(in srgb, {value}, blue)"
        return value

    for depth in (1, 5, 30):
        assert properties.parse_declaration("color", nested(depth)) is not None
    # The cap is MAX_COLOR_FUNCTION_DEPTH (32); deeper input is invalid, never
    # a RecursionError.
    assert properties.parse_declaration("color", nested(40)) is None
    assert properties.parse_declaration("color", nested(DEPTH)) is None


def test_a_long_calc_chain_in_a_color_channel_is_iterative():
    terms = " + ".join(["1"] * DEPTH)
    declaration = properties.parse_declaration("color", f"rgb(calc({terms}) 0 0)")
    assert declaration is not None
    assert declaration["color"] == values.Color(255, 0, 0)


def test_ten_thousand_oklch_declarations_scale_linearly():
    document = parse("<p>x</p>")

    def measure(count):
        source = "p {" + "color: oklch(50% 0.1 200);" * count + "}"

        def run():
            resolver = css.StyleResolver(
                author=css.parse_stylesheet(source), user_agent=()
            )
            resolver.computed_style(document.query_selector("p"))

        return _best_time(run, runs=1)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 10, f"4x the declarations took {large / small:.1f}x as long"


@pytest.mark.slow
def test_a_wide_color_mix_scales_linearly():
    # The item stack once popped from the front of a list, which made a mix of
    # n colors quadratic.
    def measure(count):
        text = "color-mix(in oklch, " + ", ".join(["red", "blue"] * (count // 2)) + ")"
        mix = values.parse_color(parser.parse_component_value_list(text))
        return _best_time(lambda: values.resolve_color(mix), runs=3)

    small = measure(10_000)
    large = measure(40_000)
    assert large < small * 6, f"4x the colors took {large / small:.1f}x as long"


# -- Roadmap step 9d: huge transform and will-change lists ---------------------------


@pytest.mark.slow
def test_a_transform_with_10000_functions_parses_computes_and_serializes_linearly():
    def measure(count):
        text = " ".join(
            f"translateX({index % 100}px) rotate({index % 360}deg)"
            for index in range(count)
        )
        sheet = css.parse_stylesheet("p { transform: " + text + " }")
        document = parse("<p>x</p>")

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            style = resolver.computed_style(document.query_selector("p"))
            serialize.serialize_computed("transform", style["transform"])

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the functions took {large / small:.1f}x as long"


@pytest.mark.slow
def test_a_will_change_with_10000_idents_parses_computes_and_serializes_linearly():
    def measure(count):
        text = ", ".join(f"prop{index}" for index in range(count))
        sheet = css.parse_stylesheet("p { will-change: " + text + " }")
        document = parse("<p>x</p>")

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            style = resolver.computed_style(document.query_selector("p"))
            serialize.serialize_computed("will-change", style["will-change"])

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the idents took {large / small:.1f}x as long"


def test_deep_math_inside_a_transform_argument_is_capped_not_a_recursion_error():
    depth = 40
    text = "translateX(" + "calc(" * depth + "1px" + ")" * depth + ")"
    assert properties.parse_declaration("transform", text) is None
    text = "translateX(" + "calc(" * 32 + "1px" + ")" * 32 + ")"
    assert properties.parse_declaration("transform", text) is not None


# -- Roadmap step 9e: huge transition and animation lists, and @keyframes ------


@pytest.mark.slow
def test_a_transition_with_10000_items_parses_computes_and_serializes_linearly():
    def measure(count):
        text = ", ".join(
            f"prop{index} {index % 10}ms ease {index % 10}ms" for index in range(count)
        )
        sheet = css.parse_stylesheet("p { transition: " + text + " }")
        document = parse("<p>x</p>")

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            style = resolver.computed_style(document.query_selector("p"))
            for name in (
                "transition-property",
                "transition-duration",
                "transition-timing-function",
                "transition-delay",
                "transition-behavior",
            ):
                serialize.serialize_computed(name, style[name])

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the items took {large / small:.1f}x as long"


@pytest.mark.slow
def test_an_animation_name_list_with_10000_names_parses_and_serializes_linearly():
    def measure(count):
        text = ", ".join(f"slide{index}" for index in range(count))
        sheet = css.parse_stylesheet("p { animation-name: " + text + " }")
        document = parse("<p>x</p>")

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            style = resolver.computed_style(document.query_selector("p"))
            serialize.serialize_computed("animation-name", style["animation-name"])

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the names took {large / small:.1f}x as long"


def test_a_keyframes_rule_with_10000_keyframes_parses_serializes_and_looks_up():
    def measure(count):
        blocks = " ".join(
            f"{index / count * 100}% {{ opacity: {index % 2} }}"
            for index in range(count)
        )
        source = "@keyframes big { " + blocks + " }"

        def run():
            sheet = css.parse_stylesheet(source)
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            assert resolver.keyframes("big") is not None
            serialize.serialize_stylesheet(sheet)

        return _best_time(run, runs=1)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the keyframes took {large / small:.1f}x as long"


@pytest.mark.slow
def test_linear_easing_with_10000_stops_parses_and_serializes_linearly():
    def measure(count):
        text = (
            "linear("
            + ", ".join(
                f"{index / count} {index / count * 100}%" for index in range(count)
            )
            + ")"
        )
        source = "p { transition-timing-function: " + text + " }"

        def run():
            sheet = css.parse_stylesheet(source)
            (rule,) = sheet.style_rules()
            value = rule.longhands[0].value
            serialize.serialize_specified("transition-timing-function", value)

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)

    assert large < small * 6, f"4x the stops took {large / small:.1f}x as long"


def test_deep_math_inside_a_time_is_capped_not_a_recursion_error():
    depth = 40
    text = "calc(" * depth + "1s" + ")" * depth
    assert properties.parse_declaration("transition-duration", text) is None
    text = "calc(" * 32 + "1s" + ")" * 32
    assert properties.parse_declaration("transition-duration", text) is not None


@pytest.mark.slow
def test_large_grid_track_list_is_linear():
    def measure(count):
        tracks = " ".join(f"{i + 1}px" for i in range(count))
        source = "p { grid-template-columns: " + tracks + " }"

        def run():
            sheet = css.parse_stylesheet(source)
            (rule,) = sheet.style_rules()
            value = rule.longhands[0].value
            serialize.serialize_specified("grid-template-columns", value)

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 6, f"4x the tracks took {large / small:.1f}x as long"


@pytest.mark.slow
def test_large_grid_repeat_is_linear():
    def measure(count):
        tracks = " ".join(f"{i + 1}px" for i in range(count))
        source = "p { grid-template-columns: repeat(4, " + tracks + ") }"

        def run():
            sheet = css.parse_stylesheet(source)
            (rule,) = sheet.style_rules()
            value = rule.longhands[0].value
            serialize.serialize_specified("grid-template-columns", value)

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 6, f"4x the repeat tracks took {large / small:.1f}x as long"


@pytest.mark.slow
def test_large_grid_template_areas_is_linear():
    def measure(rows):
        row = '"' + " ".join(f"c{i}" for i in range(100)) + '"'
        source = "p { grid-template-areas: " + " ".join([row] * rows) + " }"

        def run():
            sheet = css.parse_stylesheet(source)
            (rule,) = sheet.style_rules()
            value = rule.longhands[0].value
            serialize.serialize_specified("grid-template-areas", value)

        return _best_time(run, runs=3)

    small = measure(250)
    large = measure(1_000)
    assert large < small * 6, f"4x the area rows took {large / small:.1f}x as long"


@pytest.mark.slow
def test_large_grid_template_ascii_art_is_linear():
    def measure(rows):
        body = " ".join(f'"r{i}" 10px' for i in range(rows))
        source = "p { grid-template: " + body + " / 100px }"

        def run():
            sheet = css.parse_stylesheet(source)
            (rule,) = sheet.style_rules()
            for lh in rule.longhands:
                serialize.serialize_specified(lh.name, lh.value)

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 6, f"4x the template rows took {large / small:.1f}x as long"


@pytest.mark.slow
def test_alternating_logical_and_physical_declarations_are_linear():
    def build(n):
        decls = []
        for i in range(n):
            if i % 2 == 0:
                decls.append(f"margin-top: {i}px")
            else:
                decls.append(f"margin-block-start: {i}px")
        return "; ".join(decls)

    def measure(n):
        source = f"p {{ {build(n)} }}"

        def run():
            sheet = css.parse_stylesheet(source)
            (rule,) = sheet.style_rules()
            serialize.serialize_declaration_block(rule.longhands)
            doc = parse("<!DOCTYPE html><html><body><p></p></body></html>")
            css.StyleResolver(user_agent=(), author=sheet).computed_style(
                doc.query_selector("p")
            )

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 6, f"4x declarations took {large / small:.1f}x as long"


@pytest.mark.slow
def test_deep_alternating_direction_tree_is_linear():
    def measure(depth):
        open_tags = []
        for i in range(depth):
            cls = "l" if i % 2 == 0 else "r"
            open_tags.append(f'<div class="{cls}">')
        html = (
            "<!DOCTYPE html><html><body>"
            + "".join(open_tags)
            + "</div>" * depth
            + "</body></html>"
        )
        sheet = css.parse_stylesheet(
            ".l { direction: ltr; margin-inline-start: 4px; } "
            ".r { direction: rtl; margin-inline-start: 4px; }"
        )

        def run():
            doc = parse(html)
            node = doc.query_selector("body")
            while node.children:
                node = node.children[0]
            style = css.StyleResolver(user_agent=(), author=sheet).computed_style(node)
            assert style["margin-right"] == 4.0

        return _best_time(run, runs=3)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 6, f"4x tree depth took {large / small:.1f}x as long"


@pytest.mark.slow
@pytest.mark.parametrize(
    ("prop", "unit_fn", "item_text"),
    [
        ("filter", lambda n: " ".join(["blur(1px)"] * n), None),
        ("counter-reset", lambda n: " ".join(f"c{i} {i}" for i in range(n)), None),
        (
            "font-feature-settings",
            lambda n: ", ".join(
                f'"a{i % 10}{i // 10 % 10}{i // 100 % 10}" 1' for i in range(n)
            ),
            None,
        ),
        ("content", lambda n: " ".join(["counter(c)"] * n), None),
    ],
)
def test_9h_10000_item_lists_are_linear(prop, unit_fn, item_text):
    def measure(n):
        decl = f"p {{ {prop}: {unit_fn(n)}; }}"

        def run():
            sheet = css.parse_stylesheet(decl)
            assert sheet.dropped_rules == 0
            doc = parse("<!DOCTYPE html><html><body><p>x</p></body></html>")
            style = css.StyleResolver(user_agent=(), author=sheet).computed_style(
                doc.query_selector("p")
            )
            serialized = serialize.serialize_computed(prop, style[prop])
            assert serialized

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 6, f"4x {prop} items took {large / small:.1f}x as long"


def test_deeply_nested_calc_in_filter_does_not_raise_recursion_error():
    expr = "1px"
    for _ in range(80):
        expr = f"({expr})"
    assert properties.parse_declaration("filter", f"blur(calc({expr}))") is None


@pytest.mark.slow
def test_large_polygon_is_linear():
    def measure(n):
        pts = ", ".join(f"{i}px {i % 100}px" for i in range(n))
        decl = f"p {{ clip-path: polygon({pts}); }}"

        def run():
            sheet = css.parse_stylesheet(decl)
            assert sheet.dropped_rules == 0
            doc = parse("<!DOCTYPE html><html><body><p>x</p></body></html>")
            style = css.StyleResolver(user_agent=(), author=sheet).computed_style(
                doc.query_selector("p")
            )
            assert serialize.serialize_computed("clip-path", style["clip-path"])

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 6, f"4x polygon points took {large / small:.1f}x as long"


@pytest.mark.slow
def test_large_mask_layers_is_linear():
    def measure(n):
        layers = ", ".join("url(a.png) center / cover no-repeat" for _ in range(n))
        decl = f"p {{ mask: {layers}; }}"

        def run():
            sheet = css.parse_stylesheet(decl)
            assert sheet.dropped_rules == 0
            doc = parse("<!DOCTYPE html><html><body><p>x</p></body></html>")
            style = css.StyleResolver(user_agent=(), author=sheet).computed_style(
                doc.query_selector("p")
            )
            assert serialize.serialize_computed("mask-image", style["mask-image"])

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < small * 6, f"4x mask layers took {large / small:.1f}x as long"


@pytest.mark.slow
def test_large_font_face_src_and_rules_are_linear():
    def measure_src(n):
        items = ", ".join(f"url(f{i}.woff2) format(woff2)" for i in range(n))
        src_css = f"@font-face {{ font-family: Big; src: {items}; }}"

        def run():
            sheet = css.parse_stylesheet(src_css)
            assert len(sheet.rules) == 1
            faces = css.StyleResolver(user_agent=(), author=sheet).font_faces("Big")
            assert len(faces) == 1
            assert serialize.serialize_rule(faces[0])

        return _best_time(run, runs=2)

    small = measure_src(2_500)
    large = measure_src(10_000)
    assert large < small * 6, f"4x src items took {large / small:.1f}x as long"

    def measure_rules(n):
        rules_css = "\n".join(
            f"@font-face {{ font-family: F{i % 10}; src: url(f{i}.woff2); }}"
            for i in range(n)
        )

        def run():
            sheet = css.parse_stylesheet(rules_css)
            assert len(sheet.rules) == n
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            assert len(resolver.font_faces()) == n
            assert serialize.serialize_stylesheet(sheet)

        return _best_time(run, runs=2)

    small_r = measure_rules(2_500)
    large_r = measure_rules(10_000)
    assert large_r < small_r * 6, (
        f"4x @font-face rules took {large_r / small_r:.1f}x as long"
    )


def test_deeply_nested_calc_in_shape_does_not_raise_recursion_error():
    expr = "1px"
    for _ in range(80):
        expr = f"({expr})"
    assert properties.parse_declaration("clip-path", f"inset(calc({expr}))") is None


# -- Step 11a: math functions, relative colours, env(), all, image-set() -------


def _computed_p(declarations, rules=""):
    sheet = css.parse_stylesheet(f"p {{ {declarations} }} {rules}")
    resolver = css.StyleResolver(author=sheet)
    return resolver.computed_style(parse("<p>x</p>").query_selector("p"))


def _bounded(function, seconds=5.0):
    start = time.perf_counter()
    result = function()
    assert time.perf_counter() - start < seconds
    return result


def _finite(value):
    return isinstance(value, str) or abs(value) < float("inf")


@pytest.mark.parametrize(
    "function", ["abs(", "sqrt(", "sin(", "round(up, ", "hypot(", "calc("]
)
def test_deeply_nested_math_is_rejected_without_recursion(function):
    value = function * DEPTH + "1" + ")" * DEPTH
    style = _bounded(lambda: _computed_p(f"opacity: {value}; width: {value}"))
    assert style["opacity"] == 1.0
    assert style["width"] == "auto"


@pytest.mark.parametrize(
    "origin",
    [
        "rgb(from " * DEPTH + "red" + " r g b)" * DEPTH,
        "rgb(from " * 30 + "currentcolor" + " r g b)" * 30,
        "contrast-color(" * DEPTH + "red" + ")" * DEPTH,
    ],
    ids=["too-deep", "currentcolor", "contrast"],
)
def test_deeply_nested_relative_colours(origin):
    style = _bounded(lambda: _computed_p(f"color: {origin}; border-color: {origin}"))
    serialize.serialize_computed("color", style["color"])


@pytest.mark.parametrize(
    "expression",
    [
        "round(1px, 1e-300px)",
        "round(1e300px, 1e-300px)",
        "mod(1e300px, 1e-300px)",
        "rem(-1e300px, 3e-300px)",
        "calc(pow(1e300, 1e300) * 1px)",
        "calc(exp(1e300) * 1px)",
        "calc(log(-1) * 1px)",
        "calc(sqrt(-1) * 1px)",
        "calc(tan(90deg) * 1px)",
        "calc(asin(2) / 1deg * 1px)",
        "hypot(1e300px, 1e300px)",
        "calc(sign(0px / 0) * 1px)",
        "calc(pow(0, -1) * 1px)",
        "round(to-zero, 1px, infinity * 1px)",
    ],
)
def test_extreme_math_stays_finite(expression):
    style = _computed_p(
        f"margin-left: {expression}; width: {expression};"
        f" color: rgb(from red calc({expression} / 1px) g b)"
    )
    for name in ("margin-left", "width"):
        assert _finite(style[name]), (expression, style[name])
        serialize.serialize_computed(name, style[name])


def test_env_chains_that_grow_stay_within_the_size_limit():
    links = "--v0: env(safe-area-inset-top) x;" + "".join(
        f"--v{i}: var(--v{i - 1}) env(nope, var(--v{i - 1}));" for i in range(1, 64)
    )
    style = _bounded(lambda: _computed_p(links + "width: var(--v63)"))
    assert style["width"] == "auto"


def test_deeply_nested_env_fallbacks_do_not_recurse():
    value = "env(nope, " * DEPTH + "1px" + ")" * DEPTH
    _bounded(lambda: _computed_p(f"width: {value}; --x: {value}; height: var(--x)"))


@pytest.mark.slow
def test_thousands_of_all_declarations():
    sheet = "".join(f".c{i} {{ all: unset; color: red }}" for i in range(2000))
    declarations = "all: initial; " * 2000 + "all: revert; all: unset"
    classes = " ".join(f"c{i}" for i in range(2000))

    def run():
        resolver = css.StyleResolver(
            author=css.parse_stylesheet(f"{sheet} p {{ {declarations} }}")
        )
        element = parse(f'<p class="{classes}">x</p>').query_selector("p")
        return resolver.computed_style(element)

    assert _bounded(run)["display"] == "inline"


@pytest.mark.slow
def test_an_image_set_with_100_000_options():
    options = ", ".join(f'"{i}.png" {i + 1}x' for i in range(100_000))

    def run():
        style = _computed_p(f"background-image: image-set({options})")
        (image,) = style["background-image"]
        serialize.serialize_computed("background-image", style["background-image"])
        return css.select_image_option(image, 2.0)

    assert _bounded(run, 20.0).image.value == "1.png"


def test_deeply_nested_image_set_is_rejected():
    value = "image-set(" * DEPTH + '"a"' + ")" * DEPTH
    resolution = 'image-set("a" ' + "calc(" * DEPTH + "1x" + ")" * DEPTH + ")"
    for text in (value, resolution):
        assert properties.parse_declaration("background-image", text) is None


@pytest.mark.slow
@pytest.mark.parametrize(
    "text",
    [":lang(en)", ":dir(ltr)", "[dir=auto]:dir(ltr)"],
)
def test_inherited_language_and_direction_on_a_deep_chain(text):
    from fastenough.dom import Document

    document = Document()
    node = document
    for _ in range(10_000):
        child = document.create_element("div")
        child.set_attribute("dir", "auto")
        child.set_attribute("lang", "en")
        node.append(child)
        node = child
    node.append(document.create_text_node("a"))
    compiled = selectors.compile(text)
    start = time.perf_counter()
    assert sum(1 for _ in compiled.select(document)) == 10_000
    assert time.perf_counter() - start < 5


def test_ten_thousand_radio_buttons_in_one_form():
    from fastenough.dom import parse

    buttons = "<input type=radio name=q>" * 10_000
    document = parse(f"<form>{buttons}</form>")
    start = time.perf_counter()
    found = selectors.compile(":indeterminate").select(document)
    assert sum(1 for _ in found) == 10_000
    assert time.perf_counter() - start < 5


def test_deeply_nested_host_arguments_are_rejected():
    for text in (":host(" * 100_000, ":-webkit-any(" * 100_000):
        with pytest.raises(selectors.SelectorError):
            selectors.compile(text)


def test_many_namespace_declarations_parse_linearly():
    # Every selector is compiled with the sheet's prefixes, so their number is
    # limited: 20,000 of them took more than a minute.
    text = "".join(f'@namespace n{i} "u{i}";' for i in range(20_000))
    start = time.perf_counter()
    sheet = css.parse_stylesheet(text + "n5|a {} n19999|a {} n5|b {}")
    assert time.perf_counter() - start < 15
    assert len(list(sheet.style_rules())) == 2
    assert sheet.dropped_rules == 20_000 - 256 + 1


def _time_quirks_layout(depth: int) -> float:
    from fastenough import renderer

    # Every other level is "auto" and passes the basis of its parent on.
    html = "<div style='height:50%'><div>" * (depth // 2)
    page = renderer.Page(dom.parse(html))
    start = time.perf_counter()
    page.layout()
    return time.perf_counter() - start


@pytest.mark.slow
def test_nested_quirks_percentage_heights_are_linear():
    small = _time_quirks_layout(2_500)
    large = _time_quirks_layout(10_000)
    assert large < max(small, 0.05) * 12


def test_margin_quirk_over_many_siblings_is_linear():
    def run(count: int) -> float:
        document = dom.parse("<table><tr><td>" + "<p></p>" * count + "</table>")
        resolver = css.StyleResolver(document_mode=document.mode)
        cells = document.query_selector_all("p")
        start = time.perf_counter()
        for element in cells:
            resolver.computed_style(element)
        return time.perf_counter() - start

    small = run(5_000)
    large = run(20_000)
    assert large < max(small, 0.05) * 10


def _property(name, syntax="<length>", inherits="false", initial="1px"):
    return (
        f'@property {name}{{syntax:"{syntax}";inherits:{inherits};'
        f"initial-value:{initial}}}"
    )


def _property_style(sheet):
    document = dom.parse("<!DOCTYPE html><p>x")
    resolver = css.StyleResolver(author=css.parse_stylesheet(sheet))
    return resolver.computed_style(document.query_selector("p"))


@pytest.mark.parametrize(
    "syntax",
    ["a|" * 50_000 + "a", "<length>" + " " * 100_000 + "| a", "<" * 100_000],
)
def test_long_syntax_strings_are_bounded(syntax):
    start = time.perf_counter()
    _property_style(_property("--x", syntax, initial="a") + "p { --x: a }")
    assert time.perf_counter() - start < 10


@pytest.mark.slow
def test_many_property_rules_are_bounded():
    rules = "".join(_property(f"--p{n}") for n in range(20_000))
    start = time.perf_counter()
    style = _property_style(rules + "p { --p1: 2px }")
    assert len(style) == len(list(style)) > 20_000
    assert time.perf_counter() - start < 30


@pytest.mark.parametrize("closed", [False, True])
def test_long_chains_of_registered_properties_are_bounded(closed):
    count = 5000
    rules = "".join(_property(f"--p{n}") for n in range(count))
    links = [f"--p{n}: var(--p{(n + 1) % count})" for n in range(count)]
    if not closed:
        links[-1] = f"--p{count - 1}: 2em"
    sheet = rules + "p { " + "; ".join(links) + "; font-size: var(--p0) }"
    start = time.perf_counter()
    style = _property_style(sheet)
    # A chain ends in a cycle through font-size, which is then invalid. In a
    # cycle among the properties font-size is outside it, and reads 1px.
    assert style["font-size"] == (1.0 if closed else 16.0)
    assert serialize.serialize_computed("--p0", style["--p0"]) == "1px"
    assert time.perf_counter() - start < 20


@pytest.mark.slow
def test_a_long_registered_list_is_bounded():
    sheet = _property("--x", "<length>+") + "p { --x: " + "1em " * 100_000 + "}"
    start = time.perf_counter()
    style = _property_style(sheet)
    assert len(style["--x"]) == 199_999
    assert time.perf_counter() - start < 30


@pytest.mark.slow
def test_nested_registered_em_lengths_are_bounded():
    document = dom.parse("<!DOCTYPE html>" + "<div>" * 10_000)
    sheet = _property("--x", inherits="true") + (
        "div { --x: 2em; --y: var(--x); font-size: 1.001em }"
    )
    resolver = css.StyleResolver(author=css.parse_stylesheet(sheet))
    start = time.perf_counter()
    for element in document.query_selector_all("div"):
        resolver.computed_style(element)
    assert time.perf_counter() - start < 60


@pytest.mark.slow
@pytest.mark.parametrize(
    "page",
    [
        "<body>" + "<div>" * 10_000 + "<p>x",
        "<body>" + "<p></p>" * 10_000 + "x",
        "<body><i style=float:left></i>" + "<p></p><div></div>" * 5000 + "x",
    ],
    ids=["nested", "siblings", "siblings-float"],
)
def test_blank_blocks_in_quirks_mode_are_bounded(page):
    start = time.perf_counter()
    renderer.Page(dom.parse(page)).layout()
    assert time.perf_counter() - start < 30


def test_many_id_pseudo_element_rules_scale_linearly():
    def measure(count: int) -> float:
        sheet = css.parse_stylesheet(
            "".join(f"#e{i}::before {{ content: 'x' }}" for i in range(count))
        )
        document = dom.parse("".join(f"<b id=e{i}></b>" for i in range(count)))
        elements = document.query_selector_all("b")

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for element in elements:
                resolver.computed_style(element, "::before")

        return _best_time(run, runs=2)

    small = measure(1_000)
    large = measure(4_000)
    assert large < 2.0, f"4,000 id ::before rules took {large:.2f}s"
    assert large < max(small, 0.02) * 6, (
        f"4x the rules took {large / small:.1f}x as long"
    )


def test_many_class_pseudo_element_rules_scale_linearly():
    def measure(count: int) -> tuple[float, float]:
        rules = css.parse_stylesheet(
            "".join(f".c{i}::before {{ content: 'x' }}" for i in range(count))
        )
        empty = css.parse_stylesheet("")
        matched = count * 2 // 3
        total = count * 10 // 3
        document = dom.parse(
            "".join(
                f'<div class="c{i % count}"></div>' if i < matched else "<div></div>"
                for i in range(total)
            )
        )
        elements = document.query_selector_all("div")

        def run(sheet):
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for element in elements:
                resolver.computed_style(element, "::before")

        return _best_time(lambda: run(empty), runs=2), _best_time(
            lambda: run(rules), runs=2
        )

    _, small_with = measure(375)
    large_without, large_with = measure(1_500)
    assert large_with < max(large_without, 0.02) * 5
    assert large_with < max(small_with, 0.02) * 6


def test_form_and_nested_fieldset_validity_scale_linearly():
    def measure(controls: int, fieldsets: int) -> float:
        opens = "<fieldset>" * fieldsets
        closes = "</fieldset>" * fieldsets
        inputs = "<input type=text required>" * controls
        document = dom.parse(f"<!DOCTYPE html><form>{opens}{inputs}{closes}</form>")
        sheet = css.parse_stylesheet("form:invalid, fieldset:invalid { color: red }")

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for el in document.query_selector_all("form, fieldset"):
                resolver.computed_style(el)

        return _best_time(run, runs=2)

    small = measure(2_500, 250)
    large = measure(10_000, 1_000)
    assert large < 5.0, f"10,000 controls + 1,000 fieldsets took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.parametrize("checked", [False, True])
def test_ten_thousand_radios_validity_scales_linearly(checked):
    def measure(count: int) -> float:
        head = "<input type=radio name=g required" + (" checked>" if checked else ">")
        rest = "<input type=radio name=g>" * (count - 1)
        document = dom.parse(f"<!DOCTYPE html><form>{head}{rest}</form>")
        selector = selectors.compile(":invalid" if not checked else ":valid")

        def run():
            found = sum(1 for _ in selector.select(document))
            assert found == (count + 1)

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < 5.0, f"10,000 radios took {large:.2f}s"
    assert large < max(small, 0.02) * 6


def test_extreme_step_and_max_validity_do_not_overflow_or_hang():
    document = dom.parse(
        "<!DOCTYPE html>"
        '<input id=a type=number min=0 max="1e308" step="1e-300" value="1e308">'
        '<input id=b type=number min=0 max="1e308" step="1e-300" value="1.5e-300">'
    )
    a = document.query_selector("#a")
    b = document.query_selector("#b")
    start = time.perf_counter()
    assert a.matches(":valid") is True
    assert b.matches(":invalid") is True
    assert time.perf_counter() - start < 1.0


def test_long_email_and_url_values_scale_linearly():
    def measure(length: int) -> float:
        local = "a" * length
        url_path = "a" * length
        document = dom.parse(
            f"<!DOCTYPE html>"
            f'<input id=e1 type=email value="{local}@example.com">'
            f'<input id=e2 type=email value="{local}@bad..com">'
            f'<input id=u1 type=url value="https://example.com/{url_path}">'
            f'<input id=u2 type=url value="http://example.com:99999/{url_path}">'
        )
        els = document.query_selector_all("input")

        def run():
            cache = {}
            valid = selectors.compile(":valid")
            assert [valid.matches(el, cache) for el in els] == [
                True,
                False,
                True,
                False,
            ]

        return _best_time(run, runs=2)

    small = measure(25_000)
    large = measure(100_000)
    assert large < 2.0, f"100,000-char email/url took {large:.2f}s"
    assert large < max(small, 0.01) * 6


def test_quirks_mixed_case_classes_scale_linearly():
    def measure(count: int) -> float:
        html = "".join(f'<div class="ClS{i % 500}"></div>' for i in range(count))
        document = dom.parse(html)
        sheet = css.parse_stylesheet(
            "".join(f".cls{i} {{ color: rgb({i % 200}, 0, 0) }}" for i in range(500)),
            document_mode="quirks",
        )
        divs = document.query_selector_all("div")

        def run():
            resolver = css.StyleResolver(
                user_agent=(), author=sheet, document_mode="quirks"
            )
            for div in divs:
                resolver.computed_style(div)

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < 5.0, f"10,000 quirks mixed-case classes took {large:.2f}s"
    assert large < max(small, 0.02) * 6


def _deep_div_chain(
    depth: int,
    *,
    x_at: int | None = None,
    y_from: int | None = None,
    div_class: str | None = None,
):
    """Build a chain of ``depth`` nested ``div``s ending with a ``p.y``."""
    root_attrs = {"class": div_class} if div_class else {}
    root = _node("div", root_attrs)
    cur = root
    nodes = [root]
    for i in range(1, depth):
        attrs = {"class": div_class} if div_class else {}
        if x_at is not None and i == x_at:
            attrs["class"] = "x"
        elif y_from is not None and i >= y_from:
            attrs["class"] = "y"
        child = _node("div", attrs)
        child.parent_element = cur
        cur._children.append(child)
        nodes.append(child)
        cur = child
    leaf = _node("p", {"class": "y"})
    leaf.parent_element = cur
    cur._children.append(leaf)
    nodes.append(leaf)
    return root, nodes, leaf


@pytest.mark.parametrize("with_limit", [False, True])
def test_deep_scope_chain_scales_linearly(with_limit):
    css_text = (
        "@scope (div) to (div) { p { color: red; } }"
        if with_limit
        else "@scope (div) { p { color: red; } }"
    )
    sheet = css.parse_stylesheet(css_text)

    def measure(depth: int) -> float:
        _root, nodes, leaf = _deep_div_chain(depth)

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for node in nodes:
                resolver.computed_style(node)
            matched = resolver.matched_rules(leaf)
            assert len(matched) == 1
            assert matched[0].proximity == 1

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < 5.0, f"10,000-deep @scope chain took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.slow
def test_deep_scope_chain_rare_child_selector_scales_linearly():
    sheet = css.parse_stylesheet("@scope (div) { :scope > .x .y { color: red; } }")

    def measure(depth: int) -> float:
        _root, nodes, leaf = _deep_div_chain(depth, x_at=1, y_from=2)

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for node in nodes:
                resolver.computed_style(node)
            matched = resolver.matched_rules(leaf)
            assert len(matched) == 1
            assert matched[0].proximity == depth

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < 5.0, f"10,000-deep :scope > .x .y chain took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.slow
def test_ten_thousand_sibling_scope_roots_with_thousand_rules_scales_linearly():
    sheet = css.parse_stylesheet(
        "\n".join(
            f"@scope (.c-{i}) {{ .item {{ color: rgb({i % 200}, 0, 0); }} }}"
            for i in range(1_000)
        )
    )

    def measure(count: int) -> float:
        root = _node("div")
        items = []
        for i in range(count):
            comp = _node("div", {"class": f"c-{i % 1_000}"})
            comp.parent_element = root
            root._children.append(comp)
            item = _node("p", {"class": "item"})
            item.parent_element = comp
            comp._children.append(item)
            items.append((comp, item))

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for comp, item in items:
                resolver.computed_style(comp)
                style = resolver.computed_style(item)
                assert style["color"].alpha == 1.0

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < 8.0, f"10,000 sibling @scope components took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.slow
def test_nested_scope_depth_limit_32_33_and_100k():
    # 32 nested @scope rules succeed, 33 drop, and 100,000 do not recurse or hang.
    s32 = css.parse_stylesheet("@scope (.a) { " * 32 + "p { color: red; }" + " }" * 32)
    assert s32.dropped_rules == 0
    assert len(list(s32.style_rules())) == 1

    # Match and serialize 32 nested @scope rules without deep recursion.
    root = _node("div", {"class": "a"})
    cur = root
    for _ in range(31):
        child = _node("div", {"class": "a"})
        child.parent_element = cur
        cur._children.append(child)
        cur = child
    leaf = _node("p")
    leaf.parent_element = cur
    cur._children.append(leaf)
    resolver = css.StyleResolver(user_agent=(), author=s32)
    assert resolver.computed_style(leaf)["color"].r == 255.0
    from fastenough.css import serialize

    serialized = serialize.serialize_stylesheet(s32)
    assert serialized.count("@scope (.a)") == 32

    s33 = css.parse_stylesheet("@scope (.a) { " * 33 + "p { color: red; }" + " }" * 33)
    assert s33.dropped_rules == 1
    assert list(s33.style_rules()) == []

    def measure(levels: int) -> float:
        text = "@scope (.a) { " * levels + "p { color: red; }" + " }" * levels

        def run():
            parsed = css.parse_stylesheet(text)
            assert parsed.dropped_rules == 1
            assert list(parsed.style_rules()) == []

        return _best_time(run, runs=2)

    small = measure(25_000)
    large = measure(100_000)
    assert large < 5.0, f"100,000 nested @scope rules took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.parametrize("limit_selector", ["*", ":scope"])
def test_scope_end_matching_every_element_scales_linearly(limit_selector):
    sheet = css.parse_stylesheet(
        f"@scope (div) to ({limit_selector}) {{ p {{ color: red; }} }}"
    )

    def measure(depth: int) -> float:
        _root, nodes, leaf = _deep_div_chain(depth)

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for node in nodes:
                resolver.computed_style(node)
            assert resolver.matched_rules(leaf) == []

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < 5.0, f"10,000-deep @scope to ({limit_selector}) took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.slow
@pytest.mark.parametrize(
    ("scoped_rule", "unscoped_rule"),
    [
        (
            "@scope (div) { :scope:has(> .q) .y { color: red; } }",
            "div:has(> .q) .y { color: red; }",
        ),
        (
            "@scope (div) { :scope:has(.q) .y { color: red; } }",
            "div:has(.q) .y { color: red; }",
        ),
        (
            "@scope (div) { :scope:is(.x, .z) .y { color: red; } }",
            "div:is(.x, .z) .y { color: red; }",
        ),
        (
            "@scope (div) { :scope:is(.q, .z) .y { color: red; } }",
            "div:is(.q, .z) .y { color: red; }",
        ),
        (
            "@scope (div) { :scope:not(.q) .y { color: red; } }",
            "div:not(.q) .y { color: red; }",
        ),
        (
            "@scope (div) { :scope:nth-child(1 of .x) .y { color: red; } }",
            "div:nth-child(1 of .x) .y { color: red; }",
        ),
        (
            "@scope (div) { .x:has(:scope) .y { color: red; } }",
            "div:has(.x) .y { color: red; }",
        ),
    ],
)
def test_scoped_compound_filters_and_has_scale_linearly_with_depth(
    scoped_rule, unscoped_rule
):
    scoped_sheet = css.parse_stylesheet(scoped_rule)
    unscoped_sheet = css.parse_stylesheet(unscoped_rule)

    def measure(sheet, depth: int) -> float:
        _root, nodes, _leaf = _deep_div_chain(depth, div_class="x")

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for node in nodes:
                resolver.computed_style(node)

        return _best_time(run, runs=2)

    small = measure(scoped_sheet, 2_500)
    large = measure(scoped_sheet, 10_000)
    unscoped_large = measure(unscoped_sheet, 10_000)
    assert large < 3.0, f"10,000-deep {scoped_rule} took {large:.2f}s"
    assert large < max(small, 0.02) * 6
    assert large <= max(unscoped_large, 0.05) * 3.0


# -- Container queries (step 11c-1) ------------------------------------------


@pytest.mark.slow
def test_deep_chain_of_named_containers_scales_linearly():
    sheet = css.parse_stylesheet(
        "div { container-name: card; --x: 1; }\n"
        "@container card style(--x: 1) { .y { color: red; } }"
    )

    def measure(depth: int) -> float:
        _root, nodes, _leaf = _deep_div_chain(depth, div_class="y")

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for node in nodes:
                style = resolver.computed_style(node)
            assert style["color"].r == 255.0

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < 5.0, f"10,000-deep named containers took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.slow
def test_deep_chain_root_only_named_container_scales_linearly():
    sheet = css.parse_stylesheet(
        "#root { container-name: card; --x: 1; }\n"
        "@container card style(--x: 1) { .y { color: red; } }"
    )

    def measure(depth: int) -> float:
        root, nodes, leaf = _deep_div_chain(depth, div_class="y")
        root.attributes["id"] = "root"

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            # Match leaf first (worst-case bottom-up walk) then remaining nodes.
            assert resolver.computed_style(leaf)["color"].r == 255.0
            for node in nodes[1:]:
                assert resolver.computed_style(node)["color"].r == 255.0

        return _best_time(run, runs=2)

    small = measure(2_500)
    large = measure(10_000)
    assert large < 5.0, f"10,000-deep root-only named container took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.slow
def test_two_thousand_container_rules_by_two_thousand_elements_scales_linearly():
    def measure(count: int) -> float:
        rules = "\n".join(
            f"@container c{i} style(--x: {i}) {{ .item-{i} {{ color: rgb({i % 200}, 0, 0); }} }}"
            for i in range(count)
        )
        sheet = css.parse_stylesheet(rules)
        root = _node("div")
        items = []
        for i in range(count):
            cont = _node("div", {"style": f"container-name: c{i}; --x: {i};"})
            cont.parent_element = root
            root._children.append(cont)
            item = _node("p", {"class": f"item-{i}"})
            item.parent_element = cont
            cont._children.append(item)
            items.append((cont, item))

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for _cont, item in items:
                style = resolver.computed_style(item)
                assert style["color"].alpha == 1.0

        return _best_time(run, runs=2)

    small = measure(500)
    large = measure(2_000)
    assert large < 5.0, f"2,000 @container rules x 2,000 elements took {large:.2f}s"
    assert large < max(small, 0.02) * 6


@pytest.mark.slow
def test_nested_container_rules_32_33_and_100k_iterative():
    # Unlike @scope, @container rules have no 32-level block nesting limit
    # (matching @media and Chrome); conditions inside a single prelude still
    # cap at MAX_CONDITION_DEPTH, while block nesting runs iteratively to 100k.
    for depth in (32, 33):
        source = (
            "@container (width >= 0px) { " * depth + "p { color: red; }" + " }" * depth
        )
        sheet = css.parse_stylesheet(source)
        assert sheet.dropped_rules == 0
        assert len(list(sheet.style_rules())) == 1
        root = _node("div", {"style": "container-type: inline-size;"})
        leaf = _node("p")
        leaf.parent_element = root
        root._children.append(leaf)
        resolver = css.StyleResolver(
            user_agent=(), author=sheet, container_sizes=lambda el: (100.0, 50.0)
        )
        assert resolver.computed_style(leaf)["color"].r == 255.0
        serialized = serialize.serialize_stylesheet(sheet)
        assert serialized.count("@container (width >= 0px)") == depth

    def measure(levels: int) -> float:
        text = (
            "@container (width >= 0px) { " * levels
            + "p { color: red; }"
            + " }" * levels
        )
        root = _node("div", {"style": "container-type: inline-size;"})
        leaf = _node("p")
        leaf.parent_element = root
        root._children.append(leaf)

        def run():
            parsed = css.parse_stylesheet(text)
            assert parsed.dropped_rules == 0
            assert len(list(parsed.style_rules())) == 1
            resolver = css.StyleResolver(
                user_agent=(), author=parsed, container_sizes=lambda el: (100.0, 50.0)
            )
            assert resolver.computed_style(leaf)["color"].r == 255.0

        return _best_time(run, runs=1)

    small = measure(25_000)
    large = measure(100_000)
    assert large < 15.0, f"100,000 nested @container rules took {large:.2f}s"
    assert large < max(small, 0.02) * 6


def test_style_query_with_50kb_var_chain():
    # ~50 KB value built from a var() chain inside style(--target: var(--v)).
    chunk = " ".join(f"t{i}" for i in range(100))
    decls = [f"--c0: {chunk}"]
    for i in range(1, 5):
        decls.append(f"--c{i}: var(--c{i - 1}) var(--c{i - 1})")
    # ~50 KB of tokens (~16 * 100 tokens * ~4 chars ~ 6.4 KB; repeat 8x -> ~50 KB).
    decls.append("--big: " + " ".join("var(--c4)" for _ in range(8)))
    decls.append("--target: var(--big)")
    sheet = css.parse_stylesheet(
        f"#p {{ {'; '.join(decls)} }}\n"
        "@container style(--target: var(--big)) { #c { color: red; } }"
    )
    root = _node("div", {"id": "p"})
    child = _node("div", {"id": "c"})
    child.parent_element = root
    root._children.append(child)

    def run():
        resolver = css.StyleResolver(user_agent=(), author=sheet)
        assert resolver.computed_style(child)["color"].r == 255.0

    elapsed = _best_time(run, runs=2)
    assert elapsed < 2.0, f"50 KB var() style() query took {elapsed:.2f}s"


def test_style_query_5000_tokens_many_children_scales_linearly():
    tokens = " ".join(f"t{i}" for i in range(5_000))
    sheet = css.parse_stylesheet(
        f".p {{ --x: {tokens}; }}\n"
        f"@container style(--x: {tokens}) {{ .y {{ color: red; }} }}"
    )

    def measure(child_count: int) -> float:
        parent = _node("div", {"class": "p"})
        children = []
        for _ in range(child_count):
            child = _node("div", {"class": "y"})
            child.parent_element = parent
            parent._children.append(child)
            children.append(child)

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            for child in children:
                assert resolver.computed_style(child)["color"].r == 255.0

        return _best_time(run, runs=2)

    small = measure(500)
    large = measure(2_000)
    assert large < 0.5, f"5,000-token style() query x 2,000 children took {large:.2f}s"
    assert large < max(small, 0.02) * 6


# -- :has(:scope ...) inside @scope ------------------------------------------


def _has_scope_chain(depth: int, z_at: str, z_is_sibling: bool):
    """Nested ``div``s, each with a ``p.y``, and ``.z`` children or siblings."""
    doc = dom.parse("<!DOCTYPE html><body></body>")
    parent = doc.query_selector("body")
    subjects = []
    for level in range(depth):
        div = doc.create_element("div")
        if level == 0:
            div.set_attribute("class", "top")
        parent.append(div)
        subject = doc.create_element("p")
        subject.set_attribute("class", "y")
        div.append(subject)
        subjects.append(subject)
        if (
            z_at == "all"
            or (z_at == "top" and level < 3)
            or (z_at == "middle" and level == depth // 2)
        ):
            z = doc.create_element("span")
            z.set_attribute("class", "z")
            # After the div, which is its previous sibling; else inside it.
            (parent if z_is_sibling and level else div).append(z)
        parent = div
    return subjects


@pytest.mark.slow
@pytest.mark.parametrize(
    "rule",
    [
        "div:has(:scope > .z) .y",
        "div:has(:scope .z) .y",
        "div:has(:scope + .z) .y",
        "div:has(:scope ~ .z) .y",
        ".top:has(:scope > .z) .y",
    ],
)
@pytest.mark.parametrize("z_at", ["all", "none", "top", "middle"])
def test_scoped_has_reading_the_root_scales_linearly(rule, z_at):
    sheet = css.parse_stylesheet(f"@scope (div) {{ {rule} {{ color: red }} }}")
    sibling = "+" in rule or "~" in rule

    def measure(depth: int) -> float:
        subjects = _has_scope_chain(depth, z_at, sibling)

        def run():
            resolver = css.StyleResolver(user_agent=(), author=sheet)
            matched = sum(bool(resolver.matched_rules(y)) for y in subjects)
            assert bool(matched) == (z_at != "none")

        return _best_time(run, runs=2)

    small = measure(1_000)
    large = measure(4_000)
    assert large < 2.0, f"4,000-deep {rule} ({z_at}) took {large:.2f}s"
    assert large < max(small, 0.02) * 7
