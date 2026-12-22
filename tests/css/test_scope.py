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


_CHROME_NESTED_DOM1 = (
    "<section id=a><div id=b><div id=c class=comp><i id=d></i></div></div></section>"
)


@pytest.mark.parametrize(
    ("html", "css_text", "expected"),
    [
        # Case 1 (Chrome 158): Chrome colors #c red (proximity 1 = root #b) even
        # though #b is cut off by outer `to (> .comp)` while #a survives; Blink's
        # StyleScopeFrame retains inner activations whenever the outer scope still
        # has any surviving root (inconsistently with case 7 when `:scope` isn't
        # evaluated on the parent element).
        pytest.param(
            _CHROME_NESTED_DOM1,
            "@scope (section *) { > * { color: green } }\n"
            "@scope (section, #b) to (> .comp) { @scope (&) { * { color: red } } }",
            {"a": BLACK, "b": RED, "c": RED, "d": GREEN},
            marks=pytest.mark.xfail(
                strict=True,
                reason="Chrome 158 retains inner @scope (&) root #b at #c even though outer #b is cut off by to (> .comp)",
            ),
            id="case1-chrome-retains-inner-root",
        ),
        pytest.param(
            _CHROME_NESTED_DOM1,
            "@scope (section, section *) to (> .comp) { @scope (&) { * { color: red } } }\n"
            "@scope (section *) { > * { color: green } }",
            {"a": BLACK, "b": RED, "c": GREEN, "d": GREEN},
            id="case2-red-first",
        ),
        pytest.param(
            _CHROME_NESTED_DOM1,
            "@scope (section *) { > * { color: green } }\n"
            "@scope (section, #b) to (> .comp) { * { color: red } }",
            {"a": BLACK, "b": RED, "c": GREEN, "d": GREEN},
            id="case3-unnested",
        ),
        pytest.param(
            _CHROME_NESTED_DOM1,
            "@scope (section *) { > * { color: green } }\n"
            "@scope (#b, #c) to (> .comp) { @scope (&) { * { color: red } } }",
            {"a": BLACK, "b": BLACK, "c": GREEN, "d": RED},
            id="case4-inner-b-c",
        ),
        pytest.param(
            _CHROME_NESTED_DOM1,
            "@scope (div) to (> .comp) { @scope (&) { * { color: red } } }",
            {"a": BLACK, "b": BLACK, "c": BLACK, "d": RED},
            id="case5-div-outer",
        ),
        pytest.param(
            "<div class=outer><div class=inner><p id=ok class=leaf></p>"
            "<div class=stop><p id=stopped class=leaf></p></div></div></div>",
            "@scope (.outer) to (.stop) { .leaf { color: blue }\n"
            "@scope (.inner) { .leaf { color: red } } }",
            {"ok": RED, "stopped": BLACK},
            id="case6-outer-descendant-limit",
        ),
        pytest.param(
            "<div class=o id=X><div class=o id=Y><div class=inner id=I>"
            "<div class=stop id=S><p id=L class=leaf></p></div></div></div></div>",
            "@scope (.o) to (:scope > * > .stop) {\n"
            "  @scope (:scope > .inner) { .leaf { color: red } }\n"
            "}",
            {"L": BLACK},
            id="case7-inner-root-cutoff",
        ),
    ],
)
def test_nested_scope_outer_limits_cases(html, css_text, expected):
    doc, resolver = _resolve(css_text, html)
    for elem_id, expected_color in expected.items():
        el = doc.query_selector(f"#{elem_id}")
        assert resolver.computed_style(el)["color"] == expected_color


@pytest.mark.parametrize(
    "css_text",
    [
        # Chrome 158 (measured): ignores `.q` and resolves `&` to outer `:scope`
        # (`section`), making `section` (and inherited descendants) red. CSS
        # Cascade 6 §3.5.5 + CSS Nesting say `&` binds to `.q`, so nothing matches.
        "@scope (section) { .q { @scope (&) { :scope { color: red } } } }",
        "@scope (section) { .q { @scope (& > div) { i { color: red } } } }",
    ],
)
def test_scope_nested_in_style_rule_inside_scope_binds_amp_to_style_rule(css_text):
    doc, resolver = _resolve(css_text, _CHROME_NESTED_DOM1)
    for elem_id in ("a", "b", "c", "d"):
        el = doc.query_selector(f"#{elem_id}")
        assert resolver.computed_style(el)["color"] == BLACK


def test_scoped_unscoped_arguments_share_memo_while_scoped_arguments_isolate():
    # `:has(> .q)`, `:is(...)`, `:not(...)`, `of S` that never read :scope/&
    # must store single-element memo entries without id(scope), and so must an
    # argument whose only reader is its first compound (`:has(:scope > .q)`,
    # answered from the root alone). Any other argument that reads `:scope`
    # (`:has(:is(:scope) > .q)`) must stay keyed per root.
    css_text = """
    @scope (div) {
      :scope:has(> .q) .y { color: red; }
      :scope:is(.x .x) .y { background-color: blue; }
      :scope:not(.missing .z) .y { margin-top: 4px; }
      :scope:nth-child(1 of .x) .y { margin-bottom: 6px; }
      .x:has(:scope > .q) .y { padding-left: 8px; }
    }
    """
    html = (
        '<div id="r1" class="x">'
        '<div id="r2" class="x"><span class="q"></span></div>'
        '<div id="r3" class="x"><p id="leaf" class="y"></p></div>'
        "</div>"
    )
    doc, resolver = _resolve(css_text, html)
    # Set up <span class=q> inside #r2 (sibling of #r3):
    # Wait: for #leaf under #r1 -> #r3 -> #leaf: neither #r1 nor #r3 has direct child .q.
    st = resolver.computed_style(doc.query_selector("#leaf"))
    assert st["color"] == BLACK
    assert st["padding-left"] == 0.0
    assert st["background-color"] == BLUE
    assert st["margin-top"] == 4.0
    assert st["margin-bottom"] == 6.0

    # Verify memo key shapes on resolver._selector_cache:
    cache = resolver._selector_cache
    has_unscoped = [
        k for k in cache if isinstance(k, tuple) and k[0] == "has" and len(k) == 4
    ]
    has_scoped = [
        k for k in cache if isinstance(k, tuple) and k[0] == "has" and len(k) == 5
    ]
    inner_unscoped = [
        k
        for k in cache
        if isinstance(k, tuple) and len(k) == 2 and isinstance(k[0], int)
    ]
    inner_scoped = [
        k
        for k in cache
        if isinstance(k, tuple) and len(k) == 3 and isinstance(k[0], int)
    ]
    nth_of_scoped = [
        k for k in cache if isinstance(k, tuple) and k[0] == "nth-of" and len(k) == 5
    ]
    assert has_unscoped
    assert not any(len(k) > 4 for k in has_unscoped)
    assert not has_scoped
    assert inner_unscoped
    assert not inner_scoped
    assert not nth_of_scoped

    doc, resolver = _resolve(
        "@scope (div) { .x:has(:is(:scope) > .q) .y { color: red; } }", html
    )
    resolver.computed_style(doc.query_selector("#leaf"))
    keys = [k for k in resolver._selector_cache if isinstance(k, tuple)]
    assert any(k[0] == "has" and len(k) == 5 for k in keys)

    # Now make #r1 also have > .q (so root-guarded nested @scope and :has(:scope > .q)
    # distinguish roots):
    html2 = (
        '<div id="outer1" class="x"><span class="q"></span>'
        '<div id="outer2" class="x"><div id="stop" class="stop">'
        '<div id="in" class="inner"><p id="t" class="y"></p></div>'
        "</div></div></div>"
    )
    css2 = """
    @scope (.x) to (.stop) {
      @scope (:scope:has(> .q) .inner) { .y { color: red; } }
    }
    """
    doc2, res2 = _resolve(css2, html2)
    # outer1 matches `:scope:has(> .q) .inner`, and `to (.stop)` cuts off outer1
    # AND outer2 at `.stop`, so `#t` is black (verifying non-bare guard_sel does
    # not mistakenly use a monotonic `("le", depth)` bound across cutoffs).
    assert res2.computed_style(doc2.query_selector("#t"))["color"] == BLACK

    # Verify root-specific guard selector hits accurately when outer root has > .q:
    html3 = (
        '<div class="x"><span class="q"></span>'
        '<div class="x"><p id="hit" class="y"></p></div></div>'
    )
    css3 = "@scope (div) { :scope:has(> .q) .y { color: red; } }"
    doc3, res3 = _resolve(css3, html3)
    matched = res3.matched_rules(doc3.query_selector("#hit"))
    assert len(matched) == 1
    assert matched[0].proximity == 2
    assert res3.computed_style(doc3.query_selector("#hit"))["color"] == RED


# -- :has(:scope ...) --------------------------------------------------------

_ANCHORED_HTML = """<!DOCTYPE html><body>
<div id=r1 class=a><p id=y1 class=y></p>
  <div id=r2><p id=y2 class=y></p>
    <div id=r3 class=a><p id=y3 class=y></p><p class=z></p>
      <div id=r4><p id=y4 class=y></p>
        <div id=r5><p id=y5 class=y></p></div>
        <span class=z></span>
      </div>
      <span class=z></span>
    </div>
    <span></span><span class=z></span>
  </div>
</div>
<div id=q1><div id=q2><p id=y6 class=y></p></div></div>
</body>"""


@pytest.mark.parametrize(
    ("rule", "proximities"),
    [
        ("div:has(:scope > .z) .y", {"y2": 1, "y3": 1, "y4": 1, "y5": 2}),
        ("div:has(:scope .z) .y", {"y2": 1, "y3": 1, "y4": 1, "y5": 2}),
        ("div:has(:scope + .z) .y", {"y4": 1, "y5": 1}),
        ("div:has(:scope ~ .z) .y", {"y3": 1, "y4": 1, "y5": 1}),
        ("div:has(& > .z) .y", {"y2": 1, "y3": 1, "y4": 1, "y5": 2}),
        (".a:has(:scope > .z) .y", {"y2": 1, "y3": 1, "y4": 1, "y5": 2}),
        ("div:has(:scope.a > .z) .y", {"y3": 1, "y4": 2, "y5": 3}),
        ("div:has(:scope > .no, :scope ~ .z) .y", {"y3": 1, "y4": 1, "y5": 1}),
        ("div:has(:scope > .y):has(:scope + .z) .y", {"y4": 1, "y5": 1}),
        ("body > div:has(:scope > .z) .y", {"y2": 1, "y3": 1, "y4": 1, "y5": 2}),
        ("div:has(:scope > .z) > .y", {}),
        ("div:has(:scope > .z) > div .y", {"y2": 1, "y3": 1, "y4": 1, "y5": 2}),
        ("div:has(> :scope > .z) .y", {"y2": 1, "y3": 1, "y4": 1, "y5": 2}),
        ("div:has(:scope > .z) .y::before", {"y2": 1, "y3": 1, "y4": 1, "y5": 2}),
    ],
)
def test_has_reading_the_scoping_root_matches_and_proximity(rule, proximities):
    doc = dom.parse(_ANCHORED_HTML)
    sheet = css.parse_stylesheet(f"@scope (div) {{ {rule} {{ color: red }} }}")
    resolver = css.StyleResolver(user_agent=(), author=sheet)
    pseudo = "::before" if rule.endswith("::before") else None
    found = {
        element.id: matched[0].proximity
        for element in doc.query_selector_all(".y")
        if (matched := resolver.matched_rules(element, pseudo))
    }
    assert found == proximities


def _elements(node):
    for child in node.element_children():
        yield child
        yield from _elements(child)


def _later_siblings(element):
    element = element.next_element_sibling
    while element is not None:
        yield element
        element = element.next_element_sibling


@pytest.mark.parametrize("lead", ["", ">", "+", "~"])
def test_anchored_has_relations_on_deep_and_wide_trees(lead):
    """``:has(<lead> :scope > .z)`` against a naive reading of the relation.

    The tree is deep enough for several jump pointer levels and wide enough
    for the sibling position table.
    """
    doc = dom.parse("<!DOCTYPE html><body></body>")
    body = doc.query_selector("body")
    parent = body
    for depth in range(70):
        children = []
        for index in range(45 if depth == 3 else 2):
            child = doc.create_element("div")
            if (depth + index) % 3 == 0:
                z = doc.create_element("p")
                z.set_attribute("class", "z")
                child.append(z)
            parent.append(child)
            children.append(child)
        parent = children[depth % 2]
    elements = list(_elements(body))

    def related(anchor, root):
        if lead == ">":
            return root.parent_element is anchor
        if lead == "+":
            return anchor.next_element_sibling is root
        if lead == "~":
            return root in _later_siblings(anchor)
        node = root.parent_element
        while node is not None and node is not anchor:
            node = node.parent_element
        return node is anchor

    selector = css.selectors.compile(f":has({lead} :scope > .z)")
    roots = [e for e in elements if e.query_selector(":scope > .z") is not None]
    for root in [*roots[::7], elements[0], elements[-1]]:
        has_z = root in roots
        cache = {}
        for anchor in elements:
            assert selector.matches(anchor, cache, scope=root) == (
                has_z and related(anchor, root)
            )
