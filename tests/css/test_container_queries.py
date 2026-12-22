"""Tests for CSS Conditional 5 container queries, style(), and container units."""

from __future__ import annotations

import pytest

from fastenough import css
from fastenough.css import serialize, supports
from fastenough.css.media import MediaContext
from fastenough.dom import parse


def _el(document, selector):
    el = document.query_selector(selector)
    assert el is not None, selector
    return el


def _resolve(html, css_text, *, sizes_by_id=None, viewport=(1000, 800)):
    doc = parse(html)
    sheet = css.parse_stylesheet(css_text)

    if sizes_by_id is None:
        size_fn = None
    else:
        el_map = {_el(doc, f"#{eid}"): size for eid, size in sizes_by_id.items()}

        def size_fn(element):
            return el_map.get(element)

    resolver = css.StyleResolver(
        author=sheet,
        viewport=viewport,
        container_sizes=size_fn,
    )
    return doc, resolver


# -- Properties and CSS.supports() -------------------------------------------


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("container-type: size", True),
        ("container-type: inline-size", True),
        ("container-type: normal", True),
        ("container-type: scroll-state", True),
        ("container-type: anchored", True),
        ("container-type: size scroll-state", True),
        ("container-type: inline-size scroll-state", True),
        ("container-type: scroll-state inline-size", True),
        ("container-type: size scroll-state anchored", True),
        ("container-type: size inline-size", False),
        ("container-type: normal size", False),
        ("container-type: size size", False),
        ("container-type: block-size", False),
        ("container-name: a", True),
        ("container-name: a b", True),
        ("container-name: none", True),
        ("container-name: none a", False),
        ("container-name: and", False),
        ("container-name: or", False),
        ("container-name: not", False),
        ("container-name: default", False),
        ("container: a / size", True),
        ("container: a b / inline-size", True),
        ("container: a b", True),
        ("container: none", True),
        ("container: none / size", True),
        ("container: a / size scroll-state", True),
        ("container: / size", False),
        ("container: a / invalid", False),
    ],
)
def test_container_properties_supports(declaration, expected):
    assert supports.supports(declaration) is expected


def test_container_properties_initial_non_inherited_and_computed():
    html = '<div id="p" style="container: a b / scroll-state inline-size"><div id="c"></div></div>'
    doc, resolver = _resolve(html, "")
    p_style = resolver.computed_style(_el(doc, "#p"))
    c_style = resolver.computed_style(_el(doc, "#c"))

    assert p_style["container-name"] == ("a", "b")
    assert p_style["container-type"] == "inline-size scroll-state"
    assert c_style["container-name"] == "none"
    assert c_style["container-type"] == "normal"

    # Shorthand without slash resets container-type to normal.
    doc2, resolver2 = _resolve('<div id="x" style="container: card"></div>', "")
    x_style = resolver2.computed_style(_el(doc2, "#x"))
    assert x_style["container-name"] == ("card",)
    assert x_style["container-type"] == "normal"


def test_container_property_serialization_round_trip():
    for source in (
        "a { container-name: card; }",
        "a { container-name: card sidebar; }",
        "a { container-type: size; }",
        "a { container-type: inline-size scroll-state; }",
        "a { container: card / inline-size; }",
        "a { container: none / size; }",
        "a { container: card; }",
    ):
        sheet = css.parse_stylesheet(source)
        text = serialize.serialize_stylesheet(sheet)
        reparsed = css.parse_stylesheet(text)
        assert serialize.serialize_stylesheet(reparsed) == text


# -- Prelude parsing, conditionText, and dropped rules -----------------------


@pytest.mark.parametrize(
    ("prelude", "expected_text", "expected_name"),
    [
        ("(width > 100px)", "(width > 100px)", ""),
        ("not (width < 1px)", "not (width < 1px)", ""),
        ("(100px < width < 200px)", "(100px < width < 200px)", ""),
        ("(width: 100px)", "(width: 100px)", ""),
        ("(min-width: 10px)", "(min-width: 10px)", ""),
        ("card (width > 100px)", "card (width > 100px)", "card"),
        ("card", "card", "card"),
        ("a (width>1px), b (height>1px)", "a (width > 1px), b (height > 1px)", ""),
        ("style(--x: 1)", "style(--x: 1)", ""),
        ("style(--x)", "style(--x)", ""),
        ("style(--x > 3)", "style(--x > 3)", ""),
        ("style(color: red)", "style(color: red)", ""),
        ("style(--x: var(--y))", "style(--x: var(--y))", ""),
        ("style(--empty: )", "style(--empty: )", ""),
        ("scroll-state(stuck: top)", "scroll-state(stuck: top)", ""),
        ("foo(bar)", "foo(bar)", ""),
        ("(unknown-feature: 1)", "(unknown-feature: 1)", ""),
        (
            "(inline-size >= 10em) and style(--a: b)",
            "(inline-size >= 10em) and style(--a: b)",
            "",
        ),
        ("(aspect-ratio > 1/2)", "(aspect-ratio > 1 / 2)", ""),
        ("(width > calc(1px + 1em))", "(width > calc(1em + 1px))", ""),
    ],
)
def test_container_rule_parsing_and_condition_text(
    prelude, expected_text, expected_name
):
    sheet = css.parse_stylesheet(f"@container {prelude} {{ .a {{ color: red }} }}")
    assert sheet.dropped_rules == 0
    (rule,) = sheet.rules
    assert isinstance(rule, css.ContainerRule)
    assert rule.condition_text == expected_text
    assert rule.container_name == expected_name
    text = serialize.serialize_rule(rule)
    assert (
        text == f"@container {expected_text} {{\n  .a {{ color: rgb(255, 0, 0); }}\n}}"
    )
    reparsed = css.parse_stylesheet(text)
    assert serialize.serialize_stylesheet(reparsed) == text


@pytest.mark.parametrize(
    "bad_prelude",
    [
        "(width > 1px) and (height > 1px) or (width < 5px)",
        "none (width > 1px)",
        "and (width > 1px)",
        "or (width > 1px)",
        "default (width > 1px)",
        "initial (width > 1px)",
        "card card (width > 1px)",
        "",
        "   ",
        ", (width > 1px)",
        "(width > 1px),",
        "(width > 1px), , (height > 1px)",
    ],
)
def test_invalid_container_prelude_drops_whole_rule(bad_prelude):
    sheet = css.parse_stylesheet(
        f"@container {bad_prelude} {{ .a {{ color: red }} }} .b {{ color: blue }}"
    )
    assert sheet.dropped_rules == 1
    assert len(sheet.rules) == 1
    assert sheet.rules[0].selector_text == ".b"


def test_container_statement_without_block_is_dropped():
    sheet = css.parse_stylesheet("@container (width > 10px); .b { color: blue }")
    assert sheet.dropped_rules == 1
    assert len(sheet.rules) == 1


def test_container_ends_import_section_while_dropped_does_not():
    s_valid = css.parse_stylesheet(
        "@container (width > 1px) { } @import 'a.css';",
        loader=lambda _u: "p { color: red }",
    )
    assert s_valid.dropped_rules == 1

    s_dropped = css.parse_stylesheet(
        "@container none (width > 1px) { } @import 'a.css';",
        loader=lambda _u: "p { color: red }",
    )
    assert s_dropped.dropped_rules == 1
    assert isinstance(s_dropped.rules[0], css.ImportRule)
    assert s_dropped.rules[0].stylesheet is not None


# -- style() evaluation (Chrome 158 table) -----------------------------------


@pytest.mark.parametrize(
    ("condition", "expected_match"),
    [
        ("style(--x: 5)", True),
        ("style(--x > 3)", True),
        ("style(--x)", True),
        ("style(--s: foo)", True),
        ("style(--n:   10px )", True),
        ("style(--e)", True),
        ("style(--e: )", True),
        ("style(--x: var(--x))", True),
        ("style(--y: initial)", True),
        ("style(--x: 05)", False),
        ("style(--x: inherit)", False),
        ("style(color: red)", False),
        ("not style(color: red)", False),
        ("style(--x: 5) or style(color: red)", False),
        ("style(--missing)", False),
        ("not style(--missing)", True),
        ("card", True),
        ("other", False),
        ("nope, style(--x: 5)", True),
        ("card style(--x: 5)", True),
        ("style(--self: 1)", False),
        ("(width >= 0px)", False),
        ("not (width < 0px)", False),
        ("style(--x: 5) and (width >= 0px)", False),
        ("style(--x: 5) or (width >= 0px)", False),
        ("scroll-state(stuck: top)", False),
        ("not scroll-state(stuck: top)", False),
        ("foo(bar)", False),
        ("(unknown-feature: 1)", False),
        ("style(--missing: var(--missing))", True),
        ("style(--e: var(--missing))", False),
        ("style(--x = 5)", True),
        ("style(3 < --x < 10)", True),
        ("style(--zero: 0px)", False),
        ("style(--zero = 0px)", True),
        ("style(--zpx = 0)", True),
        ("style(--sum > 2)", True),
        ("style(--x: revert)", False),
        ("style(--x: revert-layer)", False),
        ("not style(--x: revert)", True),
    ],
)
def test_style_query_evaluation_matches_chrome(condition, expected_match):
    html = '<div id="p"><div id="t" style="--self: 1"></div></div>'
    css_text = f"""
    #p {{
        --x: 5;
        --s: foo;
        --e: ;
        --n: 10px;
        --zero: 0;
        --zpx: 0px;
        --sum: calc(1 + 2);
        color: red;
        container-name: card;
    }}
    #t {{ color: rgb(1, 0, 0); }}
    @container {condition} {{ #t {{ color: rgb(0, 128, 0); }} }}
    """
    doc, resolver = _resolve(html, css_text)
    target = _el(doc, "#t")
    color = resolver.computed_style(target)["color"]
    expected = (0.0, 128.0, 0.0) if expected_match else (1.0, 0.0, 0.0)
    assert (color.r, color.g, color.b) == expected


def test_style_query_inherit_matches_grandparent_and_registered_property():
    html = '<div id="gp"><div id="p"><div id="t"></div></div></div>'
    css_text = """
    @property --len { syntax: "<length>"; inherits: true; initial-value: 0px; }
    #gp { --inh: 5; }
    #p { --inh: 5; font-size: 20px; --len: 10em; --num: calc(1 + 2); }
    #t { color: rgb(1, 0, 0); }
    @container style(--inh: inherit) and style(--len: 200px) and style(--len: 10em) and style(--len > 100px) {
        #t { color: rgb(0, 128, 0); }
    }
    """
    doc, resolver = _resolve(html, css_text)
    # Standalone matched_rules on a fresh resolver must compute container ancestors first.
    matched = resolver.matched_rules(_el(doc, "#t"))
    assert any(
        m.origin is css.Origin.AUTHOR
        and "rgb(0, 128, 0)" in serialize.serialize_rule(m.rule)
        for m in matched
    )
    color = resolver.computed_style(_el(doc, "#t"))["color"]
    assert (color.r, color.g, color.b) == (0.0, 128.0, 0.0)


# -- Size queries, container units, writing modes, pseudo-elements -----------


def test_size_queries_and_em_against_container_font_size():
    html = '<div id="c"><div id="t"></div></div>'
    css_text = """
    #c { container-type: inline-size; font-size: 20px; }
    #t { font-size: 10px; color: rgb(1, 0, 0); }
    @container (width > 10em) and (width < 15em) {
        #t { color: rgb(0, 128, 0); }
    }
    """
    doc, resolver = _resolve(html, css_text, sizes_by_id={"c": (250.0, 100.0)})
    color = resolver.computed_style(_el(doc, "#t"))["color"]
    assert (color.r, color.g, color.b) == (0.0, 128.0, 0.0)


def test_container_units_and_ancestor_lookup_and_viewport_fallback():
    html = (
        '<div id="outer"><div id="c"><div id="t"></div></div></div><div id="noc"></div>'
    )
    css_text = """
    #outer { container-type: inline-size; }
    #c { container-type: inline-size; width: 10cqw; }
    #t { width: 50cqw; }
    #noc { width: 10cqw; height: 10cqh; }
    """
    doc, resolver = _resolve(
        html,
        css_text,
        sizes_by_id={"outer": (500.0, 200.0), "c": (400.0, 100.0)},
        viewport=(1000, 600),
    )
    # Container #c itself uses #outer (500), never itself (400).
    assert resolver.computed_style(_el(doc, "#c"))["width"] == 50.0
    # Child #t uses #c (400).
    assert resolver.computed_style(_el(doc, "#t"))["width"] == 200.0
    # Without container, uses small viewport.
    assert resolver.computed_style(_el(doc, "#noc"))["width"] == 100.0
    assert resolver.computed_style(_el(doc, "#noc"))["height"] == 60.0


def test_size_container_units_and_vertical_writing_mode():
    html = (
        '<div id="c_size"><div id="t_size"></div></div>'
        '<div id="c_vert"><div id="t_vert"></div></div>'
    )
    css_text = """
    #c_size { container-type: size; }
    #t_size { width: 10cqi; height: 10cqh; margin-left: 10cqmin; margin-top: 10cqmax; }
    #c_vert { container-type: inline-size; writing-mode: vertical-rl; }
    #t_vert {
        width: 10cqi; height: 10cqb; margin-left: 10cqw; margin-top: 10cqh;
        color: rgb(1, 0, 0);
    }
    @container (inline-size > 50px) and (height > 50px) {
        #t_vert { color: rgb(0, 128, 0); }
    }
    @container (width > 50px) {
        #t_vert { background-color: rgb(0, 0, 255); }
    }
    """
    doc, resolver = _resolve(
        html,
        css_text,
        sizes_by_id={"c_size": (300.0, 100.0), "c_vert": (300.0, 100.0)},
        viewport=(1000, 800),
    )
    ts = resolver.computed_style(_el(doc, "#t_size"))
    assert ts["width"] == 30.0
    assert ts["height"] == 10.0
    assert ts["margin-left"] == 10.0
    assert ts["margin-top"] == 30.0

    tv = resolver.computed_style(_el(doc, "#t_vert"))
    # Vertical-rl inline-size container contains vertical axis (100px), not horizontal.
    assert tv["width"] == 10.0  # 10cqi -> vertical -> 10% of 100
    assert tv["height"] == 100.0  # 10cqb -> horizontal -> viewport 1000 * 0.1
    assert tv["margin-left"] == 100.0  # 10cqw -> viewport 1000 * 0.1
    assert tv["margin-top"] == 10.0  # 10cqh -> vertical -> 10% of 100
    assert (tv["color"].r, tv["color"].g, tv["color"].b) == (0.0, 128.0, 0.0)
    assert tv["background-color"].alpha == 0.0


def test_pseudo_elements_query_originating_container():
    html = '<div id="c"></div>'
    css_text = """
    #c { container-type: inline-size; }
    #c::before { content: "x"; width: 25cqw; }
    @container (width > 350px) {
        #c::after { content: "y"; color: rgb(0, 128, 0); }
    }
    """
    doc, resolver = _resolve(html, css_text, sizes_by_id={"c": (400.0, 100.0)})
    c = _el(doc, "#c")
    assert resolver.computed_style(c, "::before")["width"] == 100.0
    after_color = resolver.computed_style(c, "::after")["color"]
    assert (after_color.r, after_color.g, after_color.b) == (0.0, 128.0, 0.0)


def test_display_contents_is_style_container_but_not_size_container():
    html = '<div id="dc"><div id="t"></div></div>'
    css_text = """
    #dc { display: contents; container: box / inline-size; --x: 1; }
    #t { color: rgb(1, 0, 0); width: 10cqw; }
    @container box style(--x: 1) { #t { color: rgb(0, 128, 0); } }
    @container (width > 10px) { #t { background-color: rgb(0, 0, 255); } }
    """
    doc, resolver = _resolve(
        html, css_text, sizes_by_id={"dc": (300.0, 100.0)}, viewport=(1000, 800)
    )
    t = resolver.computed_style(_el(doc, "#t"))
    assert (t["color"].r, t["color"].g, t["color"].b) == (0.0, 128.0, 0.0)
    assert t["background-color"].alpha == 0.0
    assert t["width"] == 100.0


def test_default_container_sizes_none_falls_back_to_viewport():
    html = '<div id="c"><div id="t"></div></div>'
    css_text = """
    #c { container-type: size; }
    #t { width: 10cqw; color: rgb(1, 0, 0); }
    @container (width >= 0px) { #t { color: rgb(0, 128, 0); } }
    """
    doc = parse(html)
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(css_text),
        media=MediaContext(width=800, height=600),
    )
    t = resolver.computed_style(_el(doc, "#t"))
    assert t["width"] == 80.0
    assert (t["color"].r, t["color"].g, t["color"].b) == (1.0, 0.0, 0.0)


# -- Nesting, @layer, @keyframes, !important, revert-layer, @scope -----------


def test_layers_and_keyframes_inside_non_matching_container_still_apply():
    html = '<div id="p"><div id="t"></div></div>'
    css_text = """
    @container style(--q: 1) {
        @layer b { #t { color: rgb(0, 0, 255); } }
        @keyframes fade { from { opacity: 0 } to { opacity: 1 } }
    }
    @layer a { #t { color: rgb(0, 128, 0); } }
    """
    doc, resolver = _resolve(html, css_text)
    assert resolver.layer_order() == (("b",), ("a",))
    assert resolver.keyframes("fade") is not None
    color = resolver.computed_style(_el(doc, "#t"))["color"]
    assert (color.r, color.g, color.b) == (0.0, 128.0, 0.0)


def test_important_and_revert_layer_and_scope_with_container():
    html = '<div id="c"><div class="card"><span id="t"></span></div></div>'
    css_text = """
    #c { container-type: inline-size; --mode: compact; }
    @layer base, theme;
    @layer base {
        #t { color: rgb(1, 0, 0); }
    }
    @layer theme {
        @container (width > 300px) {
            #t { color: rgb(0, 0, 255); }
            @container style(--mode: compact) {
                #t { color: revert-layer; }
            }
        }
    }
    @scope (.card) {
        @container (width > 300px) {
            span { margin-left: 12px; }
        }
    }
    .card {
        @container (width > 300px) {
            padding-left: 8px;
        }
    }
    """
    doc, resolver = _resolve(html, css_text, sizes_by_id={"c": (400.0, 100.0)})
    t = resolver.computed_style(_el(doc, "#t"))
    card = resolver.computed_style(_el(doc, ".card"))
    assert (t["color"].r, t["color"].g, t["color"].b) == (1.0, 0.0, 0.0)
    assert t["margin-left"] == 12.0
    assert card["padding-left"] == 8.0


# -- The style-sharing trap --------------------------------------------------


def test_sharing_trap_identical_containers_different_sizes():
    html = (
        '<div id="c1"><div class="item" id="i1"></div></div>'
        '<div id="c2"><div class="item" id="i2a"></div><div class="item" id="i2b"></div></div>'
        '<div id="c3"><div class="plain" id="p1"></div></div>'
        '<div id="c4"><div class="plain" id="p2"></div></div>'
    )
    css_text = """
    @property --rlen { syntax: "<length>"; inherits: true; initial-value: 0px; }
    #c1, #c2, #c3, #c4 { container-type: inline-size; --vw: 50cqw; }
    .item { width: 50cqw; --rlen: 25cqw; height: var(--vw); }
    .plain { color: rgb(0, 128, 0); }
    """
    doc, resolver = _resolve(
        html,
        css_text,
        sizes_by_id={
            "c1": (200.0, 100.0),
            "c2": (400.0, 100.0),
            "c3": (200.0, 100.0),
            "c4": (400.0, 100.0),
        },
    )
    # Containers themselves have identical computed styles and intern to one object.
    assert resolver.computed_style(_el(doc, "#c1")) is resolver.computed_style(
        _el(doc, "#c2")
    )

    s1 = resolver.computed_style(_el(doc, "#i1"))
    s2a = resolver.computed_style(_el(doc, "#i2a"))
    s2b = resolver.computed_style(_el(doc, "#i2b"))
    assert s1["width"] == 100.0
    assert s2a["width"] == 200.0
    assert s1["height"] == 100.0
    assert s2a["height"] == 200.0
    assert serialize.serialize_computed("--rlen", s1["--rlen"]) == "50px"
    assert serialize.serialize_computed("--rlen", s2a["--rlen"]) == "100px"
    assert s1 is not s2a
    # Siblings inside the same container still share.
    assert s2a is s2b

    # Elements without container units still share across different-sized containers.
    p1 = resolver.computed_style(_el(doc, "#p1"))
    p2 = resolver.computed_style(_el(doc, "#p2"))
    assert p1 is p2


def test_invalidate_container_equals_fresh_resolver():
    html = (
        '<div id="outer">'
        '<div id="c1"><div class="item" id="i1"></div>'
        '<div id="nested"><span class="deep" id="d1"></span></div></div>'
        '<div id="c2"><div class="item" id="i2"></div></div>'
        "</div>"
    )
    css_text = """
    @property --rlen { syntax: "<length>"; inherits: true; initial-value: 0px; }
    #outer, #c1, #c2 { container-type: inline-size; }
    #nested { container-type: size; }
    #c1::before { content: ""; width: 10cqw; }
    @container (width > 250px) {
        #c1::before { color: rgb(255, 0, 0); }
        .item { width: 50cqw; color: rgb(0, 128, 0); --rlen: 20cqi; }
    }
    @container (width <= 250px) {
        #c1::before { color: rgb(0, 0, 255); }
        .item { width: 25cqw; color: rgb(128, 0, 0); --rlen: 10cqi; }
    }
    @container (width > 100px) and (height > 50px) {
        .deep { margin-left: 10cqh; }
    }
    """
    doc = parse(html)
    sheet = css.parse_stylesheet(css_text)
    sizes = {
        _el(doc, "#outer"): (800.0, 600.0),
        _el(doc, "#c1"): (300.0, 100.0),
        _el(doc, "#nested"): (150.0, 80.0),
        _el(doc, "#c2"): (200.0, 100.0),
    }
    resolver = css.StyleResolver(
        author=sheet, viewport=(1000, 800), container_sizes=sizes.get
    )
    # Prime caches at the initial sizes.
    for eid in ("outer", "c1", "i1", "nested", "d1", "c2", "i2"):
        resolver.computed_style(_el(doc, f"#{eid}"))
    resolver.computed_style(_el(doc, "#c1"), "::before")

    # Mutate c1 (and nested under it) and invalidate only c1.
    sizes[_el(doc, "#c1")] = (200.0, 100.0)
    sizes[_el(doc, "#nested")] = (150.0, 40.0)
    resolver.invalidate_container(_el(doc, "#c1"))

    fresh = css.StyleResolver(
        author=sheet, viewport=(1000, 800), container_sizes=dict(sizes).get
    )

    def _dump(style):
        return {k: serialize.serialize_computed(k, style[k]) for k in style}

    for eid in ("outer", "c1", "i1", "nested", "d1", "c2", "i2"):
        el = _el(doc, f"#{eid}")
        assert _dump(resolver.computed_style(el)) == _dump(fresh.computed_style(el)), (
            eid
        )
    assert _dump(resolver.computed_style(_el(doc, "#c1"), "::before")) == _dump(
        fresh.computed_style(_el(doc, "#c1"), "::before")
    )
