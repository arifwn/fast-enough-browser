"""Tests for CSS Cascade 6 ``@scope`` and scope proximity (step 11g).

Expected values follow CSS Cascade 6 §3.5 and measurements in headless
Chrome 158 where the spec is silent or subtle (noted per test).
"""

import pytest

from fastenough import css, dom
from fastenough.css.stylesheet import (
    KeyframesRule,
    LayerBlockRule,
    MediaRule,
    NestedDeclarationsRule,
    PropertyRule,
    ScopeRule,
    StyleRule,
)
from fastenough.css.values import Color

RED = Color(255.0, 0.0, 0.0, alpha=1.0)
GREEN = Color(0.0, 128.0, 0.0, alpha=1.0)
BLUE = Color(0.0, 0.0, 255.0, alpha=1.0)
YELLOW = Color(255.0, 255.0, 0.0, alpha=1.0)
PURPLE = Color(128.0, 0.0, 128.0, alpha=1.0)
BLACK = Color(0.0, 0.0, 0.0, alpha=1.0)


def _resolve(css_text: str, html: str):
    doc = dom.parse(
        f"<!DOCTYPE html><html><head><style>{css_text}</style></head><body>{html}</body></html>"
    )
    sheets = css.document_stylesheets(doc)
    return doc, css.StyleResolver(user_agent=(), author=sheets)


def _color(css_text: str, html: str, selector: str = "#t", pseudo: str | None = None):
    doc, resolver = _resolve(css_text, html)
    el = doc.query_selector(selector)
    return resolver.computed_style(el, pseudo)["color"]


# -- Parsing and dropping ------------------------------------------------------


def test_scope_rule_fields_and_style_rules_traversal():
    source = """
    @scope (.card) to (.limit) {
      color: red;
      p { color: blue; }
      @media all { span { color: green; } }
    }
    """
    sheet = css.parse_stylesheet(source)
    assert sheet.dropped_rules == 0
    (scope_rule,) = sheet.rules
    assert isinstance(scope_rule, ScopeRule)
    assert scope_rule.start is not None
    assert scope_rule.end is not None
    assert scope_rule.layer == ()
    assert scope_rule.parent_rule is None
    assert len(scope_rule.rules) == 3
    assert isinstance(scope_rule.rules[0], NestedDeclarationsRule)
    assert isinstance(scope_rule.rules[1], StyleRule)
    assert isinstance(scope_rule.rules[2], MediaRule)
    for child in scope_rule.rules:
        assert child.parent_rule is scope_rule
    assert [r.source_order for r in sheet.style_rules()] == [1, 2, 4]


@pytest.mark.parametrize(
    "bad_rule",
    [
        # Measured in Chrome 158: all of these drop the whole @scope rule.
        "@scope (.a); p { color: red; }",
        "@scope (.a, :bogus) { p { color: red; } }",
        "@scope (.a) to (.b, :bogus) { p { color: red; } }",
        "@scope (p::before) { p { color: red; } }",
        "@scope (.a) to (p::after) { p { color: red; } }",
        "@scope () { p { color: red; } }",
        "@scope (.a) to () { p { color: red; } }",
        "@scope to () { p { color: red; } }",
        "@scope to (.b) (.a) { p { color: red; } }",
        "@scope (.a) foo { p { color: red; } }",
        "@scope (.a) to (.b) to (.c) { p { color: red; } }",
        "@scope to(.b) { p { color: red; } }",
        "@scope (.a) to(.b) { p { color: red; } }",
    ],
)
def test_invalid_scope_rule_is_dropped(bad_rule):
    sheet = css.parse_stylesheet(bad_rule)
    assert sheet.dropped_rules == 1
    assert not any(isinstance(r, ScopeRule) for r in sheet.rules)


def test_scope_at_depth_32_parses_and_33_drops():
    prefix = "@scope (.a) { " * 32
    suffix = " }" * 32
    ok_sheet = css.parse_stylesheet(f"{prefix}p {{ color: red; }}{suffix}")
    assert ok_sheet.dropped_rules == 0
    assert len(list(ok_sheet.style_rules())) == 1

    deep_sheet = css.parse_stylesheet(
        f"@scope (.a) {{ {prefix}p {{ color: red; }}{suffix} }}"
    )
    assert deep_sheet.dropped_rules == 1
    assert list(deep_sheet.style_rules()) == []


def test_scope_ends_import_section_like_other_group_rules():
    sheet = css.parse_stylesheet('@scope (.a) { p { color: red; } } @import "x.css";')
    assert sheet.dropped_rules == 1
    assert len(sheet.rules) == 1
    assert isinstance(sheet.rules[0], ScopeRule)


def test_scope_no_space_before_start_is_valid():
    # Measured in Chrome 158: @scope(.a) parses cleanly.
    sheet = css.parse_stylesheet("@scope(.a) { p { color: red; } }")
    assert sheet.dropped_rules == 0
    assert isinstance(sheet.rules[0], ScopeRule)


# -- Specificity ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("scoped_rule", "competing_rule", "target", "expected"),
    [
        # Implicit :scope has (0,0,0), so p has (0,0,1) regardless of #hero prelude;
        # .cls (0,1,0) beats it even though #hero has (1,0,0).
        ("@scope (#hero) { p { color: red; } }", ".cls { color: blue; }", "#t", BLUE),
        # Unscoped p vs scoped p: equal specificity (0,0,1), scoped wins by proximity.
        ("p { color: blue; } @scope (#hero) { p { color: red; } }", "", "#t", RED),
        ("@scope (#hero) { p { color: red; } }", "p { color: blue; }", "#t", RED),
        # & means :where(:scope), specificity (0,0,0), so & p has (0,0,1).
        ("@scope (#hero) { & p { color: red; } }", ".cls { color: blue; }", "#t", BLUE),
        # :scope has specificity (0,1,0), so :scope p is (0,1,1), beating .cls (0,1,0).
        (
            "@scope (#hero) { :scope p { color: red; } }",
            ".cls { color: blue; }",
            "#t",
            RED,
        ),
        # Direct declarations have specificity (0,0,0) on the root: beat * by proximity, lose to .hero.
        ("@scope (#hero) { color: red; }", "* { color: blue; }", "#hero", RED),
        ("@scope (#hero) { color: red; }", ".hero { color: blue; }", "#hero", BLUE),
        # Combinator-leading selector > p has specificity (0,0,1).
        ("@scope (#hero) { > p { color: red; } }", ".cls { color: blue; }", "#t", BLUE),
    ],
)
def test_scope_specificity_rules(scoped_rule, competing_rule, target, expected):
    html = '<div id="hero" class="hero"><p id="t" class="cls"></p></div>'
    assert _color(f"{scoped_rule}\n{competing_rule}", html, target) == expected


def test_direct_declarations_match_scoping_root_with_zero_specificity():
    html = '<div id="hero" class="box"><span></span></div>'
    doc, resolver = _resolve("@scope (.box) { color: red; }\n* { color: blue; }", html)
    hero = doc.query_selector("#hero")
    matched = [m for m in resolver.matched_rules(hero) if m.origin == css.Origin.AUTHOR]
    assert any(m.specificity == (0, 0, 0) and m.proximity == 0 for m in matched)
    assert resolver.computed_style(hero)["color"] == RED


# -- Roots, limits, and owner-node root ---------------------------------------


@pytest.mark.parametrize(
    ("css_text", "target_id", "expected"),
    [
        # Scoping limit stops inclusive descendants of the limit.
        (
            "@scope (.card) to (.stop) { .item { color: red; } }",
            "#in",
            RED,
        ),
        (
            "@scope (.card) to (.stop) { .item { color: red; } }",
            "#on_stop",
            BLACK,
        ),
        (
            "@scope (.card) to (.stop) { .item { color: red; } }",
            "#after_stop",
            BLACK,
        ),
        # Chrome 158: to (.card) uses implicit :scope .card, so outer .card stays active.
        (
            "@scope (.card) to (.card) { .item { color: red; } }",
            "#in",
            RED,
        ),
        # Chrome 158: to (:scope) and to (&) match the root itself, cutting off everything.
        (
            "@scope (.card) to (:scope) { .item { color: red; } }",
            "#in",
            BLACK,
        ),
        (
            "@scope (.card) to (&) { .item { color: red; } }",
            "#in",
            BLACK,
        ),
        # :scope in <scope-end> can reference ancestors outside the root.
        (
            "@scope (.card) to (.outside :scope .stop) { .item { color: red; } }",
            "#after_stop",
            BLACK,
        ),
        (
            "@scope (.card) to (.missing :scope .stop) { .item { color: red; } }",
            "#after_stop",
            RED,
        ),
        # Top-level :scope and & in <scope-start> match the document root.
        (
            "@scope (:scope .card) { .item { color: red; } }",
            "#in",
            RED,
        ),
        (
            "@scope (& .card) { .item { color: red; } }",
            "#in",
            RED,
        ),
    ],
)
def test_scope_roots_and_limits(css_text, target_id, expected):
    html = """
    <div class="outside">
      <div class="card">
        <p id="in" class="item"></p>
        <div id="on_stop" class="stop item">
          <p id="after_stop" class="item"></p>
        </div>
      </div>
    </div>
    """
    assert _color(css_text, html, target_id) == expected


def test_owner_node_root_style_link_import_and_ownerless():
    html = """<!DOCTYPE html><html><head></head><body>
      <div id="box">
        <style>@scope { .p { color: red; } :scope { background-color: blue; } }</style>
        <p id="inside" class="p"></p>
      </div>
      <p id="outside" class="p"></p>
    </body></html>"""
    doc = dom.parse(html)
    sheets = css.document_stylesheets(doc)
    resolver = css.StyleResolver(user_agent=(), author=sheets)
    assert resolver.computed_style(doc.query_selector("#inside"))["color"] == RED
    assert resolver.computed_style(doc.query_selector("#outside"))["color"] == BLACK
    assert (
        resolver.computed_style(doc.query_selector("#box"))["background-color"] == BLUE
    )

    # Imported stylesheet inherits the importing <style>'s owner_node root (Chrome 158).
    html_imp = """<!DOCTYPE html><html><head></head><body>
      <div id="box">
        <style>@import "local.css";</style>
        <p id="inside" class="p"></p>
      </div>
      <p id="outside" class="p"></p>
    </body></html>"""
    doc_imp = dom.parse(html_imp)
    sheets_imp = css.document_stylesheets(
        doc_imp, loader=lambda url: "@scope { .p { color: green; } }"
    )
    res_imp = css.StyleResolver(user_agent=(), author=sheets_imp)
    assert res_imp.computed_style(doc_imp.query_selector("#inside"))["color"] == GREEN
    assert res_imp.computed_style(doc_imp.query_selector("#outside"))["color"] == BLACK

    # Chrome 158: no owner_node or owner_node with no parentElement matches nothing.
    ownerless_sheet = css.parse_stylesheet("@scope { p { color: red; } }")
    res_ownerless = css.StyleResolver(user_agent=(), author=ownerless_sheet)
    assert res_ownerless.computed_style(doc.query_selector("#inside"))["color"] == BLACK


def test_style_with_document_parent_matches_nothing():
    # Measured in Chrome 158: a <style> directly under document (no parentElement)
    # cannot match @scope { ... }.
    doc = dom.parse("<!DOCTYPE html><html><body><p id='t'></p></body></html>")
    style_el = doc.create_element("style")
    span = doc.create_element("span")
    style_el.append(span)
    doc.replace_child(style_el, doc.document_element)
    sheet = css.parse_stylesheet("@scope { span { color: red; } }")
    sheet.owner_node = style_el
    resolver = css.StyleResolver(user_agent=(), author=sheet)
    assert resolver.computed_style(span)["color"] == BLACK


# -- Nesting in style rules and @scope ----------------------------------------


def test_scope_nested_in_style_rule():
    css_text = """
    .parent {
      @scope (.child) {
        .leaf { color: red; }
        & { background-color: blue; }
        :scope { border-top-color: green; }
      }
      @scope (& > .direct) {
        .leaf { color: purple; }
      }
    }
    """
    html = """
    <div class="parent">
      <div id="root" class="child"><p id="in_leaf" class="leaf"></p></div>
      <div class="direct"><p id="direct_leaf" class="leaf"></p></div>
      <div><div class="direct"><p id="indirect_leaf" class="leaf"></p></div></div>
    </div>
    <div class="child"><p id="out_leaf" class="leaf"></p></div>
    """
    doc, resolver = _resolve(css_text, html)
    assert resolver.computed_style(doc.query_selector("#in_leaf"))["color"] == RED
    assert resolver.computed_style(doc.query_selector("#out_leaf"))["color"] == BLACK
    assert (
        resolver.computed_style(doc.query_selector("#root"))["background-color"] == BLUE
    )
    assert (
        resolver.computed_style(doc.query_selector("#root"))["border-top-color"]
        == GREEN
    )
    assert (
        resolver.computed_style(doc.query_selector("#direct_leaf"))["color"] == PURPLE
    )
    assert (
        resolver.computed_style(doc.query_selector("#indirect_leaf"))["color"] == BLACK
    )


def test_nested_scope_uses_innermost_proximity_and_outer_limits():
    css_text = """
    @scope (.outer) to (.stop) {
      .leaf { color: blue; }
      @scope (.inner) {
        .leaf { color: red; }
      }
    }
    """
    html = """
    <div class="outer">
      <div class="inner">
        <p id="ok" class="leaf"></p>
        <div class="stop"><p id="stopped" class="leaf"></p></div>
      </div>
    </div>
    <div class="inner"><p id="no_outer" class="leaf"></p></div>
    """
    doc, resolver = _resolve(css_text, html)
    assert resolver.computed_style(doc.query_selector("#ok"))["color"] == RED
    assert resolver.computed_style(doc.query_selector("#stopped"))["color"] == BLACK
    assert resolver.computed_style(doc.query_selector("#no_outer"))["color"] == BLACK


def test_global_at_rules_and_conditionals_inside_scope():
    css_text = """
    @scope (.card) {
      @keyframes fade { from { opacity: 0; } to { opacity: 1; } }
      @property --accent { syntax: "<color>"; inherits: false; initial-value: purple; }
      @media all { .m { color: red; } }
      @supports (color: red) { .s { color: green; } }
      @layer l1 { .lay { color: blue; } }
      .nested_parent {
        .child { color: yellow; }
      }
    }
    """
    html = '<div class="card"><p id="m" class="m"></p><p id="s" class="s"></p><p id="lay" class="lay"></p><div class="nested_parent"><p id="nc" class="child"></p></div></div>'
    doc, resolver = _resolve(css_text, html)
    assert isinstance(resolver.keyframes("fade"), KeyframesRule)
    assert resolver.registered_property("--accent") is not None
    assert resolver.computed_style(doc.query_selector("#m"))["color"] == RED
    assert resolver.computed_style(doc.query_selector("#s"))["color"] == GREEN
    assert resolver.computed_style(doc.query_selector("#lay"))["color"] == BLUE
    assert resolver.computed_style(doc.query_selector("#nc"))["color"] == YELLOW
    (scope_rule,) = resolver.stylesheets[css.Origin.AUTHOR][0].rules
    assert isinstance(scope_rule.rules[0], KeyframesRule)
    assert isinstance(scope_rule.rules[1], PropertyRule)
    assert isinstance(scope_rule.rules[4], LayerBlockRule)


# -- Proximity, layers, !important, pseudo-elements, revert-layer --------------


def test_proximity_beats_order_but_loses_to_specificity_and_layers():
    css_text = """
    @scope (.inner) { .t { color: red; } }
    @scope (.outer) { .t { color: blue; } }
    @scope (.outer) { #t_spec { color: green; } }
    @scope (.inner) { .t_spec { color: red; } }
    @layer base { @scope (.inner) { .t_layer { color: red; } } }
    @layer top { @scope (.outer) { .t_layer { color: blue; } } }
    """
    html = """
    <div class="outer">
      <div class="inner">
        <p id="t" class="t"></p>
        <p id="t_spec" class="t_spec"></p>
        <p id="t_layer" class="t_layer"></p>
      </div>
    </div>
    """
    doc, resolver = _resolve(css_text, html)
    # Closer root (.inner, 1 hop) beats .outer (2 hops) even when .outer comes later.
    assert resolver.computed_style(doc.query_selector("#t"))["color"] == RED
    # Higher specificity (#t_spec) beats closer proximity.
    assert resolver.computed_style(doc.query_selector("#t_spec"))["color"] == GREEN
    # Higher cascade layer (top) beats closer proximity in earlier layer (base).
    assert resolver.computed_style(doc.query_selector("#t_layer"))["color"] == BLUE


def test_important_does_not_reverse_proximity():
    # Measured in Chrome 158: closer proximity still wins for !important.
    css_text = """
    @scope (.inner) { #t { color: red !important; } }
    @scope (.outer) { #t { color: blue !important; } }
    @scope (.outer) { #t2 { color: blue !important; } }
    @scope (.inner) { #t2 { color: red !important; } }
    """
    html = '<div class="outer"><div class="inner"><p id="t"></p><p id="t2"></p></div></div>'
    doc, resolver = _resolve(css_text, html)
    assert resolver.computed_style(doc.query_selector("#t"))["color"] == RED
    assert resolver.computed_style(doc.query_selector("#t2"))["color"] == RED


def test_pseudo_elements_in_scope_and_proximity():
    css_text = """
    @scope (.inner) { #p::before { content: "x"; color: red; } }
    @scope (.outer) { #p::before { content: "x"; color: blue; } }
    @scope (.outer) to (#p) { #p::before { content: "x"; background-color: green; } }
    """
    html = '<div class="outer"><div class="inner"><p id="p"></p></div></div>'
    doc, resolver = _resolve(css_text, html)
    before = resolver.computed_style(doc.query_selector("#p"), "::before")
    assert before["color"] == RED
    assert before["background-color"] == Color(0.0, 0.0, 0.0, alpha=0.0)


def test_revert_layer_and_revert_with_scope():
    css_text = """
    @layer a { @scope (.card) { #t { color: green; } } }
    @layer b { @scope (.card) { #t { color: revert-layer; } } }
    @scope (.outer) { #t2 { color: blue; } }
    @scope (.inner) { #t2 { color: revert-layer; } }
    @scope (.card) { #t3 { color: revert; } }
    """
    html = '<div class="outer"><div class="inner card"><p id="t"></p><p id="t2"></p><p id="t3"></p></div></div>'
    doc = dom.parse(
        f"<!DOCTYPE html><html><head><style>{css_text}</style></head><body>{html}</body></html>"
    )
    ua = css.parse_stylesheet("p { color: purple; }", origin=css.Origin.USER_AGENT)
    resolver = css.StyleResolver(user_agent=ua, author=css.document_stylesheets(doc))
    assert resolver.computed_style(doc.query_selector("#t"))["color"] == GREEN
    # Same unlayered layer: revert-layer discards entire author unlayered.
    assert resolver.computed_style(doc.query_selector("#t2"))["color"] == PURPLE
    assert resolver.computed_style(doc.query_selector("#t3"))["color"] == PURPLE


# -- Sharing caches and multi-root selector memo -------------------------------


def test_sharing_caches_distinguish_proximity_and_agree_with_fresh_resolver():
    css_text = """
    @scope (.a) { .x { color: red; } }
    @scope (.b) { .x { color: blue; } }
    """
    html = """
    <div class="a"><div class="b"><p id="p1" class="x"></p></div></div>
    <div class="b"><div class="a"><p id="p2" class="x"></p></div></div>
    <div class="a"><div class="b"><p id="p3" class="x"></p></div></div>
    """
    doc = dom.parse(
        f"<!DOCTYPE html><html><head><style>{css_text}</style></head><body>{html}</body></html>"
    )
    sheets = css.document_stylesheets(doc)
    shared = css.StyleResolver(user_agent=(), author=sheets)
    p1 = doc.query_selector("#p1")
    p2 = doc.query_selector("#p2")
    p3 = doc.query_selector("#p3")

    s1 = shared.computed_style(p1)
    s2 = shared.computed_style(p2)
    s3 = shared.computed_style(p3)

    # p1 (.b is closer -> blue) and p2 (.a is closer -> red) match the exact same
    # rules at different proximities, so they must not share a style.
    assert s1["color"] == BLUE
    assert s2["color"] == RED
    assert s1 is not s2
    # p3 has the same rules and proximities as p1, so sharing works.
    assert s3 is s1

    for el in (p1, p2, p3):
        fresh = css.StyleResolver(user_agent=(), author=sheets)
        assert dict(shared.computed_style(el)) == dict(fresh.computed_style(el))
        assert [m.proximity for m in shared.matched_rules(el)] == [
            m.proximity for m in fresh.matched_rules(el)
        ]


def test_multi_root_memo_with_inner_logical_has_and_nth_of():
    css_text = """
    @scope (.r) {
      :is(:scope > .m) { color: red; }
      :scope:has(> .flag) { background-color: blue; }
      :nth-child(1 of :scope > .item) { margin-top: 12px; }
    }
    """
    html = """
    <div id="r1" class="r"><span class="flag"></span><p id="m1" class="m item"></p></div>
    <div id="r2" class="r"><p id="m2" class="item"></p><p id="m3" class="m item"></p></div>
    """
    doc, resolver = _resolve(css_text, html)
    assert (
        resolver.computed_style(doc.query_selector("#r1"))["background-color"] == BLUE
    )
    assert resolver.computed_style(doc.query_selector("#r2"))[
        "background-color"
    ] == Color(0.0, 0.0, 0.0, alpha=0.0)
    assert resolver.computed_style(doc.query_selector("#m1"))["color"] == RED
    assert resolver.computed_style(doc.query_selector("#m1"))["margin-top"] == 12.0
    assert resolver.computed_style(doc.query_selector("#m2"))["margin-top"] == 12.0
    assert resolver.computed_style(doc.query_selector("#m3"))["margin-top"] == 0.0


def test_matched_rules_reports_scoped_rules_in_cascade_order():
    css_text = """
    @scope (.inner) { .t { color: red; } }
    @scope (.outer) { .t { color: blue; } }
    .t { color: green; }
    """
    html = '<div class="outer"><div class="inner"><p id="t" class="t" style="color: yellow"></p></div></div>'
    doc, resolver = _resolve(css_text, html)
    matched = resolver.matched_rules(doc.query_selector("#t"))
    assert [(m.proximity, m.inline) for m in matched] == [
        (None, False),  # unscoped .t (infinite hops)
        (2, False),  # @scope (.outer) (2 hops)
        (1, False),  # @scope (.inner) (1 hop)
        (None, True),  # inline style last
    ]
