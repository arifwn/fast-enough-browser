"""``var()`` substitution for custom properties (roadmap step 4c)."""

import random

import pytest

from fastenough import css
from fastenough.css import parser, properties, values
from fastenough.dom import parse

RED = properties.parse_declaration("color", "red")["color"]
GREEN = properties.parse_declaration("color", "green")["color"]
BLUE = properties.parse_declaration("color", "blue")["color"]
BLACK = properties.parse_declaration("color", "black")["color"]


def resolve(html, style, *, user=None, user_agent=None):
    document = parse(html)
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(style),
        user=user,
        user_agent=() if user_agent is None else user_agent,
    )
    return document, resolver


def computed(document, resolver, selector):
    return resolver.computed_style(document.query_selector(selector))


def test_a_custom_property_string_is_trimmed():
    parsed = properties.parse_declaration("--x", " a ")

    assert [item.value for item in parsed["--x"]] == ["a"]


def test_custom_property_from_the_root():
    document, resolver = resolve("<p>", ":root { --c: green } p { color: var(--c) }")

    assert computed(document, resolver, "p")["color"] == GREEN


def test_missing_property_uses_its_fallback():
    document, resolver = resolve("<p>", "p { color: var(--missing, blue) }")

    assert computed(document, resolver, "p")["color"] == BLUE


def test_empty_fallback_is_invalid_for_the_property():
    document, resolver = resolve("<p>", "p { color: var(--x,) }")

    assert computed(document, resolver, "p")["color"] == BLACK


def test_nested_fallbacks():
    document, resolver = resolve(
        "<p>", "p { color: var(--a, var(--b, var(--c, red))) }"
    )

    assert computed(document, resolver, "p")["color"] == RED


def test_var_inside_a_function():
    document, resolver = resolve(
        "<p>", ":root { --r: 255 } p { background-color: rgb(var(--r), 0, 0) }"
    )

    assert computed(document, resolver, "p")["background-color"] == values.Color(
        255, 0, 0, 1.0
    )


def test_invalid_substitution_does_not_fall_back_to_an_earlier_declaration():
    document, resolver = resolve(
        "<div><p>x</p></div>",
        "div { color: red } p { color: green; color: var(--missing) }",
    )

    assert computed(document, resolver, "p")["color"] == RED


def test_invalid_substitution_of_a_non_inherited_property_is_initial():
    document, resolver = resolve(
        "<p>", "p { margin-top: 5px; margin-top: var(--missing) }"
    )

    assert computed(document, resolver, "p")["margin-top"] == 0.0


def test_substitution_is_token_level():
    document, resolver = resolve("<p>", "p { --gap: 20; margin-top: var(--gap)px }")

    assert computed(document, resolver, "p")["margin-top"] == 0.0


def test_a_shorthand_is_substituted_once_per_element():
    document, resolver = resolve(
        "<p>",
        "p { --x: 5px; margin: var(--x) 0; margin-top: 1px }",
    )
    style = computed(document, resolver, "p")

    assert style["margin-top"] == 1.0
    assert style["margin-right"] == 0.0
    assert style["margin-bottom"] == 5.0
    assert style["margin-left"] == 0.0


def test_keywords_after_substitution():
    document, resolver = resolve(
        "<div><p class=inherit>x</p><p class=initial>y</p><p class=revert>z</p></div>",
        """
        div { color: red; margin-top: 4px }
        .inherit { color: var(--u, inherit) }
        .initial { margin-top: var(--u, initial) }
        .revert { color: var(--u, revert) }
        """,
    )

    assert computed(document, resolver, ".inherit")["color"] == RED
    assert computed(document, resolver, ".initial")["margin-top"] == 0.0
    # ``revert`` from substitution acts as ``unset``, so the inherited color.
    assert computed(document, resolver, ".revert")["color"] == RED


def test_children_inherit_the_substituted_value():
    document, resolver = resolve(
        "<div><p>x</p></div>",
        """
        div { --b: red; --a: var(--b); color: var(--a) }
        p { --b: blue }
        """,
    )

    assert computed(document, resolver, "p")["color"] == RED
    assert (
        computed(document, resolver, "p")["--a"]
        == computed(document, resolver, "div")["--a"]
    )


def test_a_cycle_makes_both_properties_absent():
    document, resolver = resolve(
        "<p>",
        "p { --a: var(--b); --b: var(--a); color: var(--a, green) }",
    )
    style = computed(document, resolver, "p")

    assert "--a" not in style
    assert "--b" not in style
    assert style["color"] == GREEN


def test_a_self_reference_does_not_use_the_parent_value():
    document, resolver = resolve(
        "<div><p>x</p></div>",
        "div { --x: red } p { --x: var(--x); color: var(--x, green) }",
    )
    style = computed(document, resolver, "p")

    assert "--x" not in style
    assert style["color"] == GREEN


def test_the_divergent_graph_case():
    document, resolver = resolve(
        "<p>",
        """
        p {
          --a: var(--c, var(--b));
          --b: var(--a);
          --c: 1;
          color: var(--a, green);
        }
        """,
    )
    style = computed(document, resolver, "p")

    # The graph says --a and --b form a cycle, so both are invalid. The
    # draft's lazy evaluation would give both the value 1 (see css.md).
    assert "--a" not in style
    assert "--b" not in style
    assert parser.source_text(style["--c"]) == "1"
    assert style["color"] == GREEN


def test_a_property_referencing_a_cycle_member_uses_its_fallback():
    document, resolver = resolve(
        "<p>",
        """
        p {
          --a: var(--b);
          --b: var(--a);
          --d: var(--a, blue);
          color: var(--d);
        }
        """,
    )
    style = computed(document, resolver, "p")

    assert parser.source_text(style["--d"]).strip() == "blue"
    assert style["color"] == BLUE


def test_substitution_in_the_style_attribute():
    document, resolver = resolve("<p style='--c: blue; color: var(--c)'>", "")

    assert computed(document, resolver, "p")["color"] == BLUE


def test_substitution_inside_media_rules():
    document, resolver = resolve(
        "<p>",
        ":root { --c: green } @media (min-width: 1px) { p { color: var(--c) } }",
    )

    assert computed(document, resolver, "p")["color"] == GREEN


@pytest.mark.parametrize("origin", ["user", "user_agent"])
def test_substitution_in_the_user_and_user_agent_origins(origin):
    sheet = css.parse_stylesheet(
        ":root { --c: green } p { color: var(--c) }",
        origin=css.Origin.AUTHOR if origin == "user" else css.Origin.USER_AGENT,
    )
    document = parse("<p>")
    if origin == "user":
        resolver = css.StyleResolver(
            user_agent=(), user=sheet, author=css.parse_stylesheet("")
        )
    else:
        resolver = css.StyleResolver(user_agent=sheet, author=())

    assert resolver.computed_style(document.query_selector("p"))["color"] == GREEN


def test_two_elements_and_two_resolvers_share_no_mutable_state():
    style = "p { --c: green; color: var(--c) }"
    sheet = css.parse_stylesheet(style)
    document = parse("<div><p>a</p><p>b</p></div>")
    rule = next(sheet.style_rules())
    before = [
        parser.source_text(declaration.value) for declaration in rule.declarations
    ]

    first = css.StyleResolver(author=sheet, user_agent=())
    one = first.computed_style(document.query_selector("p"))
    two = first.computed_style(document.query_selector_all("p")[1])
    again = css.StyleResolver(author=sheet, user_agent=()).computed_style(
        document.query_selector("p")
    )

    assert one["color"] == two["color"] == again["color"] == GREEN
    assert [parser.source_text(d.value) for d in rule.declarations] == before


# A slow reference for the dependency graph semantics of decision 5.


def _slow_reachable(graph, start):
    seen = set()
    stack = [start]
    while stack:
        node = stack.pop()
        for child in graph.get(node, ()):
            if child not in seen:
                seen.add(child)
                stack.append(child)
    return seen


def _slow_substitute(items, lookup):
    output = []
    for item in items:
        if isinstance(item, parser.Function):
            if item.name.lower() == "var":
                name, fallback = properties._split_var(item)
                value = lookup(name)
                if value is None:
                    if fallback is None:
                        return None
                    value = _slow_substitute(fallback, lookup)
                    if value is None:
                        return None
                output.extend(value)
            else:
                output.append(
                    parser.Function(
                        item.name, _slow_substitute(item.arguments, lookup), item.closed
                    )
                )
        elif isinstance(item, parser.SimpleBlock):
            output.append(
                parser.SimpleBlock(
                    item.type, _slow_substitute(item.content, lookup), item.closed
                )
            )
        else:
            output.append(item)
    return output


def _slow_custom_properties(cascaded, inherited):
    values = dict(inherited)
    raw = {}
    for name, declaration in cascaded.items():
        if not name.startswith("--"):
            continue
        value = declaration.value
        if isinstance(value, str) and value in properties.CSS_WIDE_KEYWORDS:
            if value == "initial" or name not in inherited:
                values.pop(name, None)
            else:
                values[name] = inherited[name]
            continue
        if properties._contains_var(value):
            raw[name] = value
            values.pop(name, None)
        else:
            values[name] = value

    graph = {
        name: {
            reference
            for reference in properties.var_references(value)
            if reference in raw
        }
        for name, value in raw.items()
    }
    cycles = {name for name in graph if name in _slow_reachable(graph, name)}
    for name in cycles:
        values.pop(name, None)

    unresolved = set(raw) - cycles
    while unresolved:
        progressed = False
        for name in list(unresolved):
            if graph[name] & unresolved:
                continue
            value = _slow_substitute(raw[name], values.get)
            if value is not None:
                values[name] = value
            unresolved.remove(name)
            progressed = True
        if not progressed:
            raise AssertionError("the reference got stuck on a dependency")
    return values


def _reference_color(custom, parent_color):
    items = properties._component_list("var(--c, green)")
    substituted = _slow_substitute(items, custom.get)
    if substituted is None:
        return parent_color
    parsed = properties.parse_declaration("color", substituted)
    if parsed is None or not isinstance(parsed.get("color"), values.Color):
        return parent_color
    return parsed["color"]


def _random_case(rng):
    names = ["--a", "--b", "--c", "--d"]
    declarations = []
    for name in names:
        if rng.random() < 0.35:
            continue
        roll = rng.random()
        if roll < 0.4:
            value = rng.choice(["red", "blue", "green", "1px", "2"])
        elif roll < 0.7:
            value = f"var({rng.choice(names)})"
        else:
            fallback = rng.choice(["red", "blue", "green", "var(--e)", "var(--c, red)"])
            value = f"var({rng.choice(names)}, {fallback})"
        declarations.append(f"{name}: {value}")
    if rng.random() < 0.2:
        declarations.append("--e: var(--a, blue)")
    declarations.append("color: var(--c, green)")
    return "; ".join(declarations)


def test_randomized_cases_match_a_slow_reference():
    rng = random.Random(20261204)
    for _case in range(300):
        document = parse("<div><div><div></div><div></div></div></div>")
        elements = [
            document.query_selector("div"),
            document.query_selector_all("div")[1],
            document.query_selector_all("div")[2],
            document.query_selector_all("div")[3],
        ]
        # The last two are siblings that share a stylesheet rule, so they use
        # the same declaration objects and the same parent. The second one
        # therefore hits the custom property caches inside one resolver.
        shared = _random_case(rng)
        for element in elements[:2]:
            element.set_attribute("style", _random_case(rng))
        for element in elements[2:]:
            element.set_attribute("class", "shared")

        resolver = css.StyleResolver(
            author=css.parse_stylesheet(".shared { " + shared + " }"), user_agent=()
        )
        inherited = {}
        parent_color = BLACK
        sibling_values = None
        for index, element in enumerate(elements):
            style = resolver.computed_style(element)
            reference = _slow_custom_properties(
                resolver.cascaded_values(element), inherited
            )

            assert sorted(name for name in style if name.startswith("--")) == sorted(
                reference
            )
            for name in reference:
                assert parser.source_text(style[name]) == parser.source_text(
                    reference[name]
                )

            if index == 2:
                sibling_values = {
                    name: style[name] for name in style if name.startswith("--")
                }
            elif index == 3:
                assert set(sibling_values) == {
                    name for name in style if name.startswith("--")
                }
                for name, value in sibling_values.items():
                    assert style[name] is value

            parent_color = _reference_color(reference, parent_color)
            assert style["color"] == parent_color
            inherited = reference


def test_computed_custom_values_do_not_alias_the_stylesheet():
    sheet = css.parse_stylesheet("div { --a: red }")
    document = parse("<div></div><div></div>")
    resolver = css.StyleResolver(author=sheet, user_agent=())
    first, second = document.query_selector_all("div")

    value = resolver.computed_style(first)["--a"]

    assert isinstance(value, tuple)
    assert isinstance(properties.parse_declaration("--a", "red")["--a"], tuple)
    with pytest.raises(AttributeError):
        value.clear()
    assert parser.source_text(resolver.computed_style(second)["--a"]) == "red"
    fresh = css.StyleResolver(author=sheet, user_agent=())
    assert parser.source_text(fresh.computed_style(second)["--a"]) == "red"


def _declaration_chain(levels=16):
    declarations = ["--p1: lol"]
    for index in range(2, levels + 1):
        declarations.append(f"--p{index}: var(--p{index - 1}) var(--p{index - 1})")
    return "* { " + "; ".join(declarations) + " }"


def test_a_shared_declaration_set_shares_resolved_values():
    html = (
        "<div id='root'>"
        + "<div>" * 48
        + "<div id='deep'></div>"
        + "</div>" * 48
        + "<div id='sibling'></div>"
        + "<div id='cousin-a'><div id='cousin-a2'></div></div>"
        + "<div id='cousin-b'><div id='cousin-b2'></div></div>"
        + "</div>"
    )
    document = parse(html)
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(_declaration_chain()), user_agent=()
    )

    def value(selector):
        element = document.query_selector(selector)
        return resolver.computed_style(element)["--p16"]

    root = value("#root")
    sibling = value("#sibling")
    cousin_a2 = value("#cousin-a2")

    assert value("#deep") is root  # parent and child along the chain
    assert sibling is root  # siblings
    assert value("#cousin-a") is root
    assert value("#cousin-b2") is cousin_a2  # cousins


def test_a_large_inherited_value_is_shared():
    big = "a " * 25_000 + "a"
    document, resolver = resolve(
        "<div><p>a</p><p>b</p></div>",
        ":root { --big: " + big + " } * { --copy: var(--big) }",
    )
    first, second = document.query_selector_all("p")

    one = resolver.computed_style(first)
    two = resolver.computed_style(second)
    container = resolver.computed_style(document.query_selector("div"))

    assert one["--big"] is two["--big"] is container["--big"]
    assert one["--copy"] is two["--copy"] is container["--copy"]


def test_custom_value_caches_are_per_resolver():
    sheet = css.parse_stylesheet("* { --x: red; --y: var(--x) }")
    element = parse("<p>").query_selector("p")

    first = css.StyleResolver(author=sheet, user_agent=()).computed_style(element)
    second = css.StyleResolver(author=sheet, user_agent=()).computed_style(element)

    assert first["--y"] == second["--y"]
    assert first["--y"] is not second["--y"]


def test_inline_var_values_on_many_siblings_stay_independent():
    children = "".join(
        f"<div style='--v: {index}; --copy: var(--v)'></div>" for index in range(200)
    )
    document = parse("<section>" + children + "</section>")
    resolver = css.StyleResolver(author=css.parse_stylesheet(""), user_agent=())

    for index, element in enumerate(document.query_selector_all("div")):
        style = resolver.computed_style(element)
        assert parser.source_text(style["--copy"]).strip() == str(index)


def test_an_over_long_reference_does_not_use_its_fallback():
    big = "a " * 30_000 + "a"
    document, resolver = resolve(
        "<p>",
        "p { --big: " + big + "; --two: var(--big) var(--big, x);"
        " margin-top: var(--big) var(--big, 1px) }",
    )

    style = computed(document, resolver, "p")

    assert "--two" not in style
    assert style["margin-top"] == 0.0


def test_substitution_keeps_escaped_function_names():
    # The decoded name of \\28 x( is "(x"; a rebuilt function must still
    # write the escape, or the substituted value reads back differently.
    items = parser.parse_component_value_list("f(var(--a)) \\28 x(var(--a))")
    lookup = {"--a": ((_ident("b"),), 1)}.get

    result, _ = properties.substitute_vars(items, lookup)

    assert parser.source_text(result) == "f(b) \\28 x(b)"


def _ident(value):
    (token,) = parser.parse_component_value_list(value)
    return token


# -- Step 11a: env() ----------------------------------------------------------


def _env_style(style, html="<div><p>x</p></div>", selector="p"):
    document = parse(html)
    resolver = css.StyleResolver(author=css.parse_stylesheet(style))
    return resolver.computed_style(document.query_selector(selector))


@pytest.mark.parametrize(
    ("declarations", "expected"),
    [
        ("width: env(safe-area-inset-top)", 0.0),
        ("width: env(safe-area-inset-right, 5px)", 0.0),
        ("width: calc(env(safe-area-inset-bottom) + 7px)", 7.0),
        ("width: env(unknown, 5px)", 5.0),
        ("width: env(unknown 1 2, 5px)", 5.0),
        # The insets have no dimensions, so an index names another variable.
        ("width: env(safe-area-inset-left 0, 5px)", 5.0),
        # Names are case-sensitive.
        ("width: env(SAFE-AREA-INSET-TOP, 5px)", 5.0),
        ("width: ENV(safe-area-inset-top)", 0.0),
        ("--a: 9px; width: env(unknown, var(--a))", 9.0),
        ("width: var(--missing, env(unknown, 8px))", 8.0),
        ("--a: env(safe-area-inset-top); width: var(--a)", 0.0),
        ("--a: env(unknown, 4px); --b: var(--a); width: var(--b)", 4.0),
        ("--a: env(unknown); width: var(--a, 3px)", 3.0),
        # Invalid at computed-value time behaves as unset.
        ("width: 1px; width: env(unknown)", "auto"),
        # A fallback that refers to itself is a cycle.
        ("--a: env(unknown, var(--a)); width: var(--a, 2px)", 2.0),
    ],
)
def test_env_substitution(declarations, expected):
    assert _env_style(f"p {{ {declarations} }}")["width"] == expected


def test_env_in_a_shorthand_and_an_inherited_custom_property():
    style = _env_style(
        "div { --gap: env(safe-area-inset-top, 1px) } "
        "p { margin: var(--gap) env(unknown, 3px) }"
    )
    assert [style[f"margin-{side}"] for side in ("top", "right")] == [0.0, 3.0]


@pytest.mark.parametrize(
    "value",
    [
        "env()",
        "env(, 1px)",
        "env(1px)",
        "env(a b)",
        "env(a 1.5)",
        "env(a -1)",
        "env(initial)",
        "env(default, 1px)",
        "var(--x, env(2))",
    ],
)
def test_a_malformed_env_is_invalid_at_parse_time(value):
    assert properties.parse_declaration("width", value) is None
    assert properties.parse_declaration("--a", value) is None
    assert not css.supports.supports("width", value)


def test_env_is_kept_by_supports_and_the_serializer():
    assert css.supports.supports("width", "env(safe-area-inset-top)")
    rule = css.parse_stylesheet("p { margin: env(a, 1px) 2px }").rules[0]
    assert "margin: env(a, 1px) 2px;" in css.serialize.serialize_rule(rule)


def test_env_fallback_respects_the_substitution_limit():
    big = "1px " * 50_000
    style = _env_style(f"p {{ --a: {big}; --b: env(x, var(--a) var(--a) var(--a)) }}")
    assert "--a" in style
    assert "--b" not in style
