"""Cascade layers: ``@layer`` parsing, ordering, the cascade and rollbacks."""

import gc
import random
import time

import pytest

from fastenough import css
from fastenough.css import media, parser, values
from fastenough.css.stylesheet import (
    AnonymousLayer,
    LayerBlockRule,
    LayerStatementRule,
    MediaRule,
    Origin,
)

GREEN = "rgb(0, 128, 0)"
RED = "rgb(255, 0, 0)"
BLUE = "rgb(0, 0, 255)"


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
    parent = E("section", None, E(name, attributes))
    return parent._children[0]


def sheet(text, origin=Origin.AUTHOR):
    return css.parse_stylesheet(text, origin=origin)


def resolver(**stylesheets):
    return css.StyleResolver(**stylesheets)


def color(element, **stylesheets):
    style = resolver(**stylesheets).computed_style(element)
    return values.serialize_color(style["color"])


# Parsing.


@pytest.mark.parametrize(
    "name",
    ["a", "a.b", "a.b.c", "A.b-c", "--x.y", "layer1.layer2"],
)
def test_valid_layer_names_are_split_into_segments(name):
    parsed = sheet(f"@layer {name} {{ p {{ color: red }} }}")

    assert parsed.dropped_rules == 0
    (block,) = parsed.rules
    assert block.name == tuple(name.split("."))
    assert block.layer == tuple(name.split("."))


@pytest.mark.parametrize(
    "name",
    [
        "a .b",
        "a. b",
        "a.",
        ".a",
        "a..b",
        "1a",
        '"a"',
        "revert",
        "a.INHERIT",
        "revert-layer",
    ],
)
def test_invalid_layer_names_drop_the_block_and_its_contents(name):
    parsed = sheet(f"@layer {name} {{ p {{ color: red }} }} p {{ color: blue }}")

    assert parsed.dropped_rules == 1
    assert [rule.selector_text for rule in parsed.style_rules()] == ["p"]


@pytest.mark.parametrize("name", ["a .b", ".a", "revert", "a.INHERIT"])
def test_invalid_layer_names_drop_a_statement(name):
    parsed = sheet(f"@layer {name}; p {{ color: blue }}")

    assert parsed.dropped_rules == 1
    assert [type(rule).__name__ for rule in parsed.rules] == ["StyleRule"]


def test_a_comma_separated_list_in_a_block_prelude_is_invalid():
    parsed = sheet("@layer a, b { p { color: red } }")

    assert parsed.dropped_rules == 1
    assert parsed.rules == []


def test_a_layer_statement_keeps_its_names_and_full_paths():
    (rule,) = sheet("@layer a, b.c;").rules

    assert isinstance(rule, LayerStatementRule)
    assert rule.names == (("a",), ("b", "c"))
    assert rule.layers == (("a",), ("b", "c"))
    assert rule.raw.name.lower() == "layer"


def test_a_layer_statement_inside_a_layer_prefixes_each_name():
    (block,) = sheet("@layer a { @layer b, c.d; }").rules
    (statement,) = block.rules

    assert statement.layers == (("a", "b"), ("a", "c", "d"))


@pytest.mark.parametrize("source", ["@layer;", "@layer a,;", "@layer ,a;"])
def test_an_empty_or_trailing_comma_statement_is_invalid(source):
    parsed = sheet(source)

    assert parsed.dropped_rules == 1


def test_an_anonymous_block_has_no_name_but_a_full_path():
    (block,) = sheet("@layer { p { color: red } }").rules
    (rule,) = block.rules

    assert block.name is None
    assert isinstance(block.layer, tuple)
    assert len(block.layer) == 1
    assert isinstance(block.layer[0], AnonymousLayer)
    assert rule.layer is block.layer


def test_two_anonymous_blocks_are_different_layers():
    first, second = sheet("@layer { } @layer { }").rules

    assert isinstance(first.layer[0], AnonymousLayer)
    assert isinstance(second.layer[0], AnonymousLayer)
    assert first.layer[0] is not second.layer[0]


def test_nested_layer_paths_concatenate():
    (outer,) = sheet("@layer a { @layer b { p { color: red } } }").rules
    (inner,) = outer.rules
    (rule,) = inner.rules

    assert outer.layer == ("a",)
    assert inner.layer == ("a", "b")
    assert rule.layer == ("a", "b")
    assert inner.parent_rule is outer
    assert rule.parent_rule is inner


def test_an_anonymous_parent_prefixes_a_named_child():
    (outer,) = sheet("@layer { @layer x { p { color: red } } }").rules
    (inner,) = outer.rules

    assert inner.layer == (outer.layer[0], "x")


def test_layer_inside_media_and_media_inside_layer_keep_the_path():
    (media_rule,) = sheet("@media print { @layer a { p { color: red } } }").rules
    (layer_block,) = media_rule.rules
    (inside,) = layer_block.rules

    assert isinstance(media_rule, MediaRule)
    assert isinstance(layer_block, LayerBlockRule)
    assert inside.layer == ("a",)

    (layer_block,) = sheet("@layer a { @media print { p { color: red } } }").rules
    (media_rule,) = layer_block.rules
    assert media_rule.parent_rule is layer_block
    (inside,) = media_rule.rules
    assert inside.layer == ("a",)
    assert inside.parent_rule is media_rule


def test_dropped_layer_blocks_still_advance_source_order():
    parsed = sheet(
        "@layer revert { p { color: red } } p { color: blue }"
        " @layer good; p { color: green }"
    )

    assert parsed.dropped_rules == 1
    assert [rule.source_order for rule in parsed.style_rules()] == [1, 3]
    statement = parsed.rules[1]
    assert isinstance(statement, LayerStatementRule)
    assert statement.source_order == 2


def test_style_rules_descend_into_layer_blocks_in_document_order():
    parsed = sheet("@layer a { p { color: red } @layer b { q { color: blue } } } r { }")

    assert [rule.selector_text for rule in parsed.style_rules()] == ["p", "q", "r"]


# Layer order.


def test_the_spec_layer_ordering_example():
    parsed = sheet(
        """
        h1 { color: darkslateblue; }
        @layer reset.type { strong { font-weight: bold; } }
        @layer framework {
            .title { font-weight: 100; }
            @layer theme { h1, h2 { color: maroon; } }
        }
        @layer reset { [hidden] { display: none; } }
        """
    )

    assert resolver(user_agent=(), author=parsed).layer_order() == (
        ("reset", "type"),
        ("reset",),
        ("framework", "theme"),
        ("framework",),
    )


def test_statement_order_wins_over_block_order():
    parsed = sheet(
        "@layer b, a;@layer a { p { color: red } }@layer b { p { color: green } }"
    )
    style = resolver(user_agent=(), author=parsed)

    assert style.layer_order() == (("b",), ("a",))
    assert values.serialize_color(style.computed_style(E("p"))["color"]) == RED


def test_the_same_name_in_two_author_sheets_is_one_layer():
    first = sheet("@layer a { p { color: red } } @layer b { p { color: green } }")
    second = sheet("@layer a { p { color: blue } }")
    style = resolver(user_agent=(), author=(first, second))

    assert style.layer_order() == (("a",), ("b",))
    assert values.serialize_color(style.computed_style(E("p"))["color"]) == GREEN


def test_layer_order_is_per_origin():
    style = resolver(
        user_agent=(),
        user=sheet("@layer b, a;"),
        author=sheet("@layer a, b;"),
    )

    assert style.layer_order(Origin.USER) == (("b",), ("a",))
    assert style.layer_order(Origin.AUTHOR) == (("a",), ("b",))


def test_a_layer_in_a_false_media_query_does_not_declare_it():
    parsed = sheet(
        "@media print { @layer a { p { color: red } } }"
        "@layer b { p { color: green } }"
        "@layer a { p { color: blue } }"
    )
    screen = resolver(user_agent=(), author=parsed)
    printed = resolver(
        user_agent=(),
        author=parsed,
        media=media.MediaContext(media_type="print"),
    )

    assert screen.layer_order() == (("b",), ("a",))
    assert values.serialize_color(screen.computed_style(E("p"))["color"]) == BLUE
    assert printed.layer_order() == (("a",), ("b",))
    assert values.serialize_color(printed.computed_style(E("p"))["color"]) == GREEN


def test_a_layer_only_declared_in_a_false_condition_never_appears():
    parsed = sheet(
        "@media print { @layer a { p { color: red } } }@layer b { p { color: green } }"
    )
    style = resolver(user_agent=(), author=parsed)

    assert style.layer_order() == (("b",),)
    assert [entry.layer for entry in style.matched_rules(E("p"))] == [("b",)]


# The cascade.


def test_a_later_layer_wins_for_normal_declarations():
    parsed = sheet("@layer a { p { color: red } } @layer b { p { color: green } }")

    assert color(E("p"), user_agent=(), author=parsed) == GREEN


def test_an_earlier_layer_wins_for_important_declarations():
    parsed = sheet(
        "@layer a { p { color: red !important } }"
        "@layer b { p { color: green !important } }"
    )

    assert color(E("p"), user_agent=(), author=parsed) == RED


def test_unlayered_rules_beat_every_layer_when_normal():
    parsed = sheet(
        "@layer a { p { color: red } } @layer b { p { color: green } }"
        " p { color: blue }"
    )

    assert color(E("p"), user_agent=(), author=parsed) == BLUE


def test_unlayered_important_rules_lose_to_layered_important_rules():
    parsed = sheet(
        "@layer a { p { color: red !important } }p { color: green !important }"
    )

    assert color(E("p"), user_agent=(), author=parsed) == RED


def test_specificity_does_not_cross_layers():
    parsed = sheet("@layer a { p#x { color: red } } p { color: green }")

    assert color(E("p", {"id": "x"}), user_agent=(), author=parsed) == GREEN


def test_inline_normal_beats_a_layered_rule():
    parsed = sheet("@layer a { p { color: green } }")
    element = E("p", {"style": "color: red"})

    assert color(element, user_agent=(), author=parsed) == RED


def test_a_layered_important_rule_beats_an_inline_normal_declaration():
    parsed = sheet("@layer a { p { color: green !important } }")
    element = E("p", {"style": "color: red"})

    assert color(element, user_agent=(), author=parsed) == GREEN


def test_inline_important_beats_a_layered_important_rule():
    parsed = sheet("@layer a { p { color: green !important } }")
    element = E("p", {"style": "color: red !important"})

    assert color(element, user_agent=(), author=parsed) == RED


def test_user_origin_layers_use_their_own_order():
    normal = sheet(
        "@layer a { p { color: red } } @layer b { p { color: green } }",
        origin=Origin.USER,
    )
    important = sheet(
        "@layer a { p { color: red !important } }"
        "@layer b { p { color: green !important } }",
        origin=Origin.USER,
    )

    assert color(E("p"), user_agent=(), user=normal) == GREEN
    assert color(E("p"), user_agent=(), user=important) == RED


# revert-layer.


def test_the_spec_revert_layer_height_example():
    parsed = sheet(
        "@layer one { div { height: 100px } }"
        "@layer two { div { height: 200px } div { height: revert-layer } }"
    )

    style = resolver(user_agent=(), author=parsed).computed_style(E("div"))

    assert style["height"] == 100.0


def test_revert_layer_rolls_back_across_several_layers():
    parsed = sheet(
        "@layer one { p { color: red } }"
        "@layer two { p { color: green } }"
        "@layer three { p { color: blue } p { color: revert-layer } }"
    )

    assert color(E("p"), user_agent=(), author=parsed) == GREEN


def test_revert_layer_in_unlayered_rules_rolls_into_the_layers():
    parsed = sheet("@layer a { p { color: red } } p { color: revert-layer }")

    assert color(E("p"), user_agent=(), author=parsed) == RED


def test_revert_layer_with_no_lower_layer_falls_back_to_the_previous_origin():
    user = sheet("p { color: green }", origin=Origin.USER)
    author = sheet("@layer a { p { color: revert-layer } }")

    assert color(E("p"), user_agent=(), user=user, author=author) == GREEN


def test_an_important_revert_layer_rolls_back_to_a_normal_lower_layer():
    parsed = sheet(
        "@layer a { p { color: green } }"
        "@layer b { p { color: red !important } p { color: revert-layer !important } }"
    )

    assert color(E("p"), user_agent=(), author=parsed) == GREEN


def test_a_normal_inline_revert_layer_sees_every_author_layer():
    parsed = sheet("@layer a { p { color: green } }")
    element = E("p", {"style": "color: revert-layer"})

    assert color(element, user_agent=(), author=parsed) == GREEN


def test_an_important_inline_revert_layer_sees_author_important_rules():
    parsed = sheet("@layer a { p { color: green !important } }")
    element = E("p", {"style": "color: revert-layer !important"})

    assert color(element, user_agent=(), author=parsed) == GREEN


def test_revert_and_revert_layer_chain_together():
    user = sheet("p { color: green }", origin=Origin.USER)
    author = sheet(
        "@layer a { p { color: red } }"
        "@layer b { p { color: revert-layer } }"
        "p { color: revert }"
    )

    assert color(E("p"), user_agent=(), user=user, author=author) == GREEN


def test_a_chain_of_revert_layers_walks_down_one_layer_at_a_time():
    parsed = sheet(
        "@layer a { p { color: red } }"
        "@layer b { p { color: green } }"
        "@layer c { p { color: blue } p { color: revert-layer }"
        " p { color: revert-layer } }"
    )

    assert color(E("p"), user_agent=(), author=parsed) == GREEN


def test_a_shorthand_revert_layer_rolls_back_every_longhand():
    parsed = sheet(
        "@layer a { p { margin: 1px } } @layer b { p { margin: revert-layer } }"
    )
    style = resolver(user_agent=(), author=parsed).computed_style(E("p"))

    assert [style[f"margin-{side}"] for side in ("top", "right", "bottom", "left")] == [
        1.0,
        1.0,
        1.0,
        1.0,
    ]


# matched_rules.


def test_matched_rules_sort_by_layer_and_carry_the_path():
    parsed = sheet(
        "@layer a { p { color: red } } @layer b { p { color: green } }"
        " p { color: blue }"
    )
    rules = resolver(user_agent=(), author=parsed).matched_rules(E("p"))

    assert [rule.layer for rule in rules] == [("a",), ("b",), ()]


def test_matched_rules_reverse_the_layer_order_for_important_rules():
    parsed = sheet(
        "@layer a { p { color: red !important } }"
        "@layer b { p { color: green !important } }"
    )
    rules = resolver(user_agent=(), author=parsed).matched_rules(E("p"))

    assert [rule.layer for rule in rules] == [("b",), ("a",)]


def test_the_inline_pseudo_entry_is_last_and_unlayered():
    parsed = sheet("@layer a { p { color: red } }")
    rules = resolver(user_agent=(), author=parsed).matched_rules(
        E("p", {"style": "color: blue"})
    )

    assert rules[-1].inline is True
    assert rules[-1].layer == ()


# A brute-force comparison against a literal, slow implementation.

_NORMAL = {Origin.USER_AGENT: 0, Origin.USER: 10, Origin.AUTHOR: 20}
_IMPORTANT = {Origin.AUTHOR: 30, Origin.USER: 40, Origin.USER_AGENT: 50}
_INLINE_NORMAL = 25
_INLINE_IMPORTANT = 35
_REVERT_KEYWORDS = ("revert", "revert-layer")


class _Entry:
    __slots__ = ("declaration", "inline", "key", "origin", "position")

    def __init__(self, origin, position, declaration, inline, key):
        self.origin = origin
        self.position = position
        self.declaration = declaration
        self.inline = inline
        self.key = key


def _earlier_than(origin, winner):
    """Whether ``origin`` has lower precedence than ``winner``."""
    order = (Origin.AUTHOR, Origin.USER, Origin.USER_AGENT)
    return order.index(origin) > order.index(winner)


def _reference_cascaded_values(resolver, element):
    """List every declaration, sort it, and apply decisions 16 and 19 literally."""
    orders = {origin: resolver.layer_order(origin) for origin in Origin}
    positions = {
        origin: {path: index for index, path in enumerate(orders[origin])}
        for origin in Origin
    }
    entries = []
    for matched in resolver.matched_rules(element):
        if matched.inline:
            origin = Origin.AUTHOR
            position = None
        else:
            origin = matched.origin
            position = positions[origin].get(matched.layer, len(orders[origin]))
        for declaration in matched.longhands:
            if matched.inline:
                rank = _INLINE_IMPORTANT if declaration.important else _INLINE_NORMAL
                layer_key = 0
            else:
                rank = (_IMPORTANT if declaration.important else _NORMAL)[origin]
                layer_key = -position if declaration.important else position
            key = (
                rank,
                layer_key,
                matched.specificity,
                matched.sheet_order,
                matched.source_order,
                declaration.index,
            )
            entries.append(_Entry(origin, position, declaration, matched.inline, key))

    result = {}
    for name in {entry.declaration.name for entry in entries}:
        remaining = [entry for entry in entries if entry.declaration.name == name]
        winner = max(remaining, key=lambda entry: entry.key)
        while winner is not None:
            value = winner.declaration.value
            if value not in _REVERT_KEYWORDS:
                result[name] = winner.declaration
                break
            if value == "revert":
                if winner.origin is Origin.USER_AGENT:
                    result[name] = winner.declaration
                    break
                remaining = [
                    entry
                    for entry in remaining
                    if _earlier_than(entry.origin, winner.origin)
                ]
            elif winner.inline:
                subset = [
                    entry
                    for entry in remaining
                    if entry.origin is Origin.AUTHOR and not entry.inline
                ]
                if not winner.declaration.important:
                    subset = [
                        entry for entry in subset if not entry.declaration.important
                    ]
                if subset:
                    remaining = subset
                else:
                    remaining = [
                        entry
                        for entry in remaining
                        if _earlier_than(entry.origin, Origin.AUTHOR)
                    ]
            else:
                position = winner.position
                subset = [
                    entry
                    for entry in remaining
                    if entry.origin is winner.origin
                    and not entry.inline
                    and not entry.declaration.important
                    and entry.position < position
                ]
                if subset:
                    remaining = subset
                elif winner.origin is Origin.USER_AGENT:
                    result[name] = winner.declaration
                    break
                else:
                    remaining = [
                        entry
                        for entry in remaining
                        if _earlier_than(entry.origin, winner.origin)
                    ]
            winner = max(remaining, key=lambda entry: entry.key) if remaining else None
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

_LAYER_NAMES = ("a", "b", "c")


def _random_declaration(rng):
    name, choices = rng.choice(_PROPERTIES)
    value = rng.choice(choices)
    if rng.random() < 0.4:
        value = rng.choice(["revert", "revert-layer", "initial", "inherit", "unset"])
    important = " !important" if rng.random() < 0.25 else ""
    return f"{name}: {value}{important}"


def _random_rule(rng):
    selector = rng.choice(["p", "div", "*", ".x", "p.x"])
    declarations = "; ".join(_random_declaration(rng) for _ in range(rng.randrange(4)))
    return f"{selector} {{{declarations}}}"


def _random_layer_name(rng):
    count = 1 + (1 if rng.random() < 0.3 else 0)
    return ".".join(rng.choice(_LAYER_NAMES) for _ in range(count))


def _random_layer_content(rng, depth):
    parts = []
    for _ in range(rng.randrange(1, 4)):
        roll = rng.random()
        if roll < 0.6 or depth == 0:
            parts.append(_random_rule(rng))
        elif roll < 0.78:
            names = ", ".join(
                _random_layer_name(rng) for _ in range(rng.randrange(1, 3))
            )
            parts.append(f"@layer {names};")
        elif rng.random() < 0.5:
            parts.append(
                f"@layer {_random_layer_name(rng)}"
                f" {{ {_random_layer_content(rng, depth - 1)} }}"
            )
        else:
            parts.append(f"@layer {{ {_random_layer_content(rng, depth - 1)} }}")
    return " ".join(parts)


def test_cascaded_values_agrees_with_a_literal_reference():
    for seed in range(300):
        rng = random.Random(seed)
        child = E("p", {"class": "x"})
        E("div", {"class": "x"}, child)
        if rng.random() < 0.4:
            child.attributes["style"] = "; ".join(
                _random_declaration(rng) for _ in range(rng.randrange(1, 3))
            )
        sheets = {
            "user_agent": sheet(
                _random_layer_content(rng, 3), origin=Origin.USER_AGENT
            ),
            "user": sheet(_random_layer_content(rng, 3), origin=Origin.USER),
            "author": (
                sheet(_random_layer_content(rng, 3), origin=Origin.AUTHOR),
                sheet(_random_layer_content(rng, 3), origin=Origin.AUTHOR),
            ),
        }
        style = css.StyleResolver(**sheets)

        actual = {
            name: _canonical(declaration)
            for name, declaration in style.cascaded_values(child).items()
        }
        expected = {
            name: _canonical(declaration)
            for name, declaration in _reference_cascaded_values(style, child).items()
        }

        assert actual == expected, f"seed {seed}"


# Adversarial nesting and scaling.

DEPTH = 10_000


def test_20000_nested_layer_blocks_are_rejected_quickly():
    source = "@layer x {" * 20_000 + "p { color: red }" + "}" * 20_000
    start = time.perf_counter()
    parsed = sheet(source)
    style = resolver(user_agent=(), author=parsed)
    style.cascaded_values(E("p"))
    elapsed = time.perf_counter() - start

    # The first 32 blocks are kept; the 33rd is dropped with its contents.
    assert parsed.dropped_rules == 1
    assert list(parsed.style_rules()) == []
    assert len(style.layer_order()) == 32
    assert elapsed < 1.0


def test_a_layer_name_with_10000_segments_is_rejected_quickly():
    name = ".".join(["a"] * DEPTH)
    start = time.perf_counter()
    parsed = sheet(f"@layer {name} {{ p {{ color: red }} }}")
    resolver(user_agent=(), author=parsed).cascaded_values(E("p"))
    elapsed = time.perf_counter() - start

    assert parsed.dropped_rules == 1
    assert parsed.rules == []
    assert elapsed < 1.0


def test_a_layer_path_at_the_depth_limit_is_kept():
    name = ".".join(["a"] * 32)
    parsed = sheet(f"@layer {name} {{ p {{ color: red }} }}")

    assert parsed.dropped_rules == 0
    assert len(resolver(user_agent=(), author=parsed).layer_order()) == 32


def test_a_layer_path_one_past_the_depth_limit_is_dropped():
    name = ".".join(["a"] * 33)
    parsed = sheet(f"@layer {name} {{ p {{ color: red }} }} p {{ color: blue }}")

    assert parsed.dropped_rules == 1
    assert [rule.selector_text for rule in parsed.style_rules()] == ["p"]


def test_a_block_that_would_pass_the_depth_limit_is_dropped():
    source = "@layer x {" * 33 + "p { color: red }" + "}" * 33 + "p { color: blue }"
    parsed = sheet(source)

    assert parsed.dropped_rules == 1
    assert [rule.selector_text for rule in parsed.style_rules()] == ["p"]
    assert len(resolver(user_agent=(), author=parsed).layer_order()) == 32


def test_a_statement_with_a_too_deep_name_is_dropped_as_a_whole():
    name = ".".join(["a"] * 33)
    parsed = sheet(f"@layer b, {name}; p {{ color: blue }}")

    assert parsed.dropped_rules == 1
    assert [type(rule).__name__ for rule in parsed.rules] == ["StyleRule"]


def _best_time(operation, runs=3):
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


def _resolve_many_layers(count):
    source = " ".join(f"@layer l{index};" for index in range(count))
    source += " p { color: red }"
    parsed = sheet(source)
    style = resolver(user_agent=(), author=parsed)
    style.layer_order()
    style.cascaded_values(E("p"))


@pytest.mark.slow
def test_many_layer_statements_scale_roughly_linearly():
    small = _best_time(lambda: _resolve_many_layers(2500))
    large = _best_time(lambda: _resolve_many_layers(10_000))

    assert large < small * 12 + 0.1


def _revert_chain_named(count):
    names = ", ".join(f"l{index}" for index in range(count))
    rules = " ".join(
        f"@layer l{index} {{ p {{ margin-top: revert-layer }} }}"
        for index in range(count)
    )
    parsed = sheet(f"@layer {names}; {rules}")
    return resolver(user_agent=(), author=parsed)


def _revert_chain_anonymous(count):
    rules = " ".join("@layer { p { margin-top: revert-layer } }" for _ in range(count))
    parsed = sheet(rules)
    return resolver(user_agent=(), author=parsed)


@pytest.mark.slow
@pytest.mark.parametrize(
    "build", [_revert_chain_named, _revert_chain_anonymous], ids=["named", "anonymous"]
)
def test_a_revert_layer_chain_in_every_layer_scales_roughly_linearly(build):
    small = _best_time(lambda: build(5000).cascaded_values(E("p")))
    large = _best_time(lambda: build(20_000).cascaded_values(E("p")))

    assert large < small * 12 + 0.2


@pytest.mark.slow
@pytest.mark.parametrize(
    "build", [_revert_chain_named, _revert_chain_anonymous], ids=["named", "anonymous"]
)
def test_a_revert_layer_chain_across_40000_layers_resolves_quickly(build):
    style = build(40_000)

    assert _best_time(lambda: style.cascaded_values(E("p")), runs=2) < 1.0


@pytest.mark.slow
def test_one_element_across_10000_layers_resolves():
    source = " ".join(
        f"@layer l{index} {{ p {{ color: red; margin-top: {index}px }} }}"
        for index in range(DEPTH)
    )
    parsed = sheet(source)
    style = resolver(user_agent=(), author=parsed).computed_style(E("p"))

    assert style["margin-top"] == float(DEPTH - 1)


def test_revert_layer_across_logical_and_physical_pair():
    # CSS Cascade 5 §7.3.5 example: block-size: revert-layer reverts height
    # in the same layer and rolls back to layer one.
    parsed = sheet(
        """
        @layer one {
            p { height: 100px; margin-left: 12px; }
        }
        @layer two {
            p {
                height: 200px;
                block-size: revert-layer;
                margin-inline-start: 30px;
                margin-left: revert-layer;
            }
        }
        """
    )
    style = resolver(user_agent=(), author=parsed).computed_style(E("p"))
    assert style["height"] == 100.0
    assert style["block-size"] == 100.0
    assert style["margin-left"] == 12.0
    assert style["margin-inline-start"] == 12.0
