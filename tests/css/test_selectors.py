"""Selector engine tests, run against a minimal fake tree to keep css independent of dom."""

import random

import pytest

from fastenough.css import selectors
from fastenough.css.selectors import SelectorError


class FakeElement:
    """Smallest object implementing the element protocol."""

    def __init__(self, local_name, attributes=None, *children):
        self.local_name = local_name
        self.attributes = attributes or {}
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


class FakeDocument:
    def __init__(self, root):
        self.root = root

    def element_children(self):
        return iter([self.root])


def E(name, attributes=None, *children):
    return FakeElement(name, attributes, *children)


@pytest.fixture
def tree():
    """html > body > (ul#list > li*5, p.note, p[lang=en-US], span)"""
    items = [
        E("li", {"id": f"i{n}", "class": "item odd" if n % 2 else "item"})
        for n in range(1, 6)
    ]
    body = E(
        "body",
        None,
        E("ul", {"id": "list"}, *items),
        E("p", {"class": "note  important", "title": "Hello World"}),
        E("p", {"lang": "en-US", "data-x": ""}),
        E("span"),
    )
    return FakeDocument(E("html", None, body))


def ids(tree, selector, **kwargs):
    return [
        el.get_attribute("id") or el.local_name
        for el in selectors.compile(selector).select(tree, **kwargs)
    ]


@pytest.mark.parametrize(
    ("selector", "expected"),
    [
        ("li", ["i1", "i2", "i3", "i4", "i5"]),
        ("LI#i2", ["i2"]),
        ("*#list", ["list"]),
        (".odd", ["i1", "i3", "i5"]),
        (".item.odd#i3", ["i3"]),
        ("p.note.important", ["p"]),
        ("ul > li:first-child", ["i1"]),
        ("li:last-child", ["i5"]),
        ("li:nth-child(2n+1)", ["i1", "i3", "i5"]),
        ("li:nth-child(odd)", ["i1", "i3", "i5"]),
        ("li:nth-child(even)", ["i2", "i4"]),
        ("li:nth-child(3)", ["i3"]),
        ("li:nth-child(-n + 2)", ["i1", "i2"]),
        ("li:nth-child(n+4)", ["i4", "i5"]),
        ("li:nth-last-child(2)", ["i4"]),
        ("p:first-of-type", ["p"]),
        ("p:nth-of-type(2)", ["p"]),
        ("span:only-of-type", ["span"]),
        ("span:last-child", ["span"]),
        ("li:only-child", []),
        (":root", ["html"]),
        ("body > *:not(ul, p)", ["span"]),
        ("li:not(.odd)", ["i2", "i4"]),
        (":is(span, #i1)", ["i1", "span"]),
        (":where(#list) li:nth-child(1)", ["i1"]),
        ("html li#i1", ["i1"]),
        ("body > li", []),
        ("#i1 + li", ["i2"]),
        ("#i3 ~ li", ["i4", "i5"]),
        ("ul ~ p + p", ["p"]),
        ("span, #i1", ["i1", "span"]),
    ],
)
def test_select(tree, selector, expected):
    assert ids(tree, selector) == expected


@pytest.mark.parametrize(
    ("selector", "matches"),
    [
        ("[title]", True),
        ("[data-x]", True),
        ("[data-x='']", True),
        ("[TITLE='Hello World']", True),
        ("[title='hello world']", False),
        ("[title='hello world' i]", True),
        ("[title='Hello World' s]", True),
        ("[title~=World]", True),
        ("[title~='Hello World']", False),
        ("[title|=Hello]", False),
        ("[lang|=en]", True),
        ("[title^=Hell]", True),
        ("[title$=rld]", True),
        ("[title*='o W']", True),
        ("[title^='']", False),
        ('[title="Hello\\20World"]', True),
        ("[class~=important]", True),
    ],
)
def test_attribute_selectors(tree, selector, matches):
    assert bool(ids(tree, f"p{selector}")) == matches


@pytest.mark.parametrize(
    ("selector", "name", "href", "expected"),
    [
        pytest.param(":link", "a", "/page", True, id="a-with-href"),
        pytest.param(":any-link", "a", "/page", True, id="any-link-a"),
        pytest.param(":link", "area", "/page", True, id="area-with-href"),
        pytest.param(":link", "a", None, False, id="a-without-href"),
        pytest.param(":any-link", "div", "/page", False, id="not-a-link-element"),
        pytest.param(":visited", "a", "/page", False, id="visited-never-matches"),
    ],
)
def test_link_pseudo_classes(selector, name, href, expected):
    attributes = {"href": href} if href is not None else {}

    assert selectors.compile(selector).matches(E(name, attributes)) is expected


def test_link_pseudo_classes_do_not_match_foreign_elements():
    element = E("a", {"href": "/page"})
    element.namespace_uri = "http://www.w3.org/2000/svg"

    assert not selectors.compile(":link").matches(element)


def test_select_excludes_root(tree):
    ul = selectors.compile("#list").select(tree).__next__()

    assert ids(ul, "ul") == []
    assert ids(ul, "body li:first-child") == ["i1"]


@pytest.mark.parametrize(
    ("selector", "specificity"),
    [
        ("*", (0, 0, 0)),
        ("li", (0, 0, 1)),
        ("ul li", (0, 0, 2)),
        (".a", (0, 1, 0)),
        ("li.a[href]:first-child", (0, 3, 1)),
        ("#x", (1, 0, 0)),
        ("#x li.a", (1, 1, 1)),
        (":not(#x, .a)", (1, 0, 0)),
        (":is(li, .a)", (0, 1, 0)),
        (":where(#x) li", (0, 0, 1)),
        ("li:nth-child(2n)", (0, 1, 1)),
        (":link", (0, 1, 0)),
        (":any-link", (0, 1, 0)),
        (":visited", (0, 1, 0)),
        (":heading", (0, 1, 0)),
        (":heading(1, 2)", (0, 1, 0)),
        ("h1:heading(1)", (0, 1, 1)),
        (":scope", (0, 1, 0)),
        (":empty", (0, 1, 0)),
        (":nth-child(2n of .x)", (0, 2, 0)),
        ("li:nth-child(2n of .x)", (0, 2, 1)),
        (":nth-child(2n of #a, .b)", (1, 1, 0)),
        (":where(.x):nth-child(2n of .x)", (0, 2, 0)),
    ],
)
def test_specificity(selector, specificity):
    (compiled,) = selectors.compile(selector).selectors

    assert compiled.specificity == specificity


@pytest.mark.parametrize(
    ("selector", "message"),
    [
        ("", "expected a selector"),
        ("   ", "expected a selector"),
        ("p[", "expected an identifier"),
        ("p >", "expected a selector"),
        ("> p", "expected a selector"),
        ("p,", "expected a selector"),
        ("p..a", "expected an identifier"),
        ("#1a", "expected an identifier"),
        ("[a=]", "expected an identifier"),
        ("[a='b]", "unterminated string"),
        ("[a=b x]", "unknown attribute selector flag"),
        ("p::before", "pseudo-elements are not supported"),
        ("p:valid", "unsupported pseudo-class"),
        ("p:has(a)", "unsupported pseudo-class"),
        ("li:nth-child(2 n)", "invalid :nth argument"),
        ("li:nth-child(2n", r"expected '\)'"),
        (":not(p", "unexpected end"),
        ("svg|rect", "namespaces are not supported"),
        ("p }", "expected a selector"),
        ("p}", "unexpected '}'"),
    ],
)
def test_invalid_selectors_raise(selector, message):
    with pytest.raises(SelectorError, match=message):
        selectors.compile(selector)


def test_identifier_escapes():
    element = E("div", {"class": "a:b 1x", "id": "é"})
    document = FakeDocument(E("html", None, element))

    assert ids(document, ".a\\:b") == ["é"]
    assert ids(document, ".\\31 x") == ["é"]
    assert ids(document, "#\\e9") == ["é"]


def test_heading_pseudo_classes():
    document = FakeDocument(
        E("html", None, E("body", None, E("h1"), E("h2"), E("h6"), E("h3")))
    )

    assert ids(document, ":heading") == ["h1", "h2", "h6", "h3"]
    assert ids(document, ":heading(1)") == ["h1"]
    assert ids(document, ":heading(2, 6)") == ["h2", "h6"]
    assert ids(document, ":heading(7)") == []
    assert ids(document, ":heading(3)") == ["h3"]


def test_heading_does_not_match_other_elements_or_foreign_elements():
    document = FakeDocument(
        E("html", None, E("body", None, E("div"), E("p"), foreign("h1")))
    )

    assert ids(document, ":heading") == []
    assert ids(document, ":heading(1)") == []


def test_heading_accepts_signed_integer_levels():
    document = FakeDocument(E("html", None, E("h2")))

    assert ids(document, ":heading(+2)") == ["h2"]
    assert ids(document, ":heading(-2)") == []


@pytest.mark.parametrize(
    "selector", [":heading()", ":heading(a)", ":heading(1 2)", ":heading(1,)"]
)
def test_invalid_heading_arguments_raise(selector):
    with pytest.raises(SelectorError, match="invalid :heading argument"):
        selectors.compile(selector)


def test_compile_is_cached():
    assert selectors.compile("ul li") is selectors.compile("ul li")


SVG_NAMESPACE = "http://www.w3.org/2000/svg"


def foreign(name, attributes=None, *children):
    element = E(name, attributes, *children)
    element.namespace_uri = SVG_NAMESPACE
    return element


def test_type_selectors_are_case_insensitive_for_html_elements():
    document = FakeDocument(E("html", None, E("div")))

    assert ids(document, "DIV") == ["div"]
    assert ids(document, "Div") == ["div"]


def test_type_selectors_are_case_sensitive_for_foreign_elements():
    document = FakeDocument(E("html", None, E("svg", None, foreign("foreignObject"))))

    assert ids(document, "foreignObject") == ["foreignObject"]
    assert ids(document, "foreignobject") == []
    assert ids(document, "FOREIGNOBJECT") == []


def test_attribute_selectors_are_case_sensitive_for_foreign_elements():
    document = FakeDocument(E("html", None, foreign("svg", {"viewBox": "0 0 10 10"})))

    assert ids(document, "[viewBox]") == ["svg"]
    assert ids(document, "[viewbox]") == []
    assert ids(document, "[VIEWBOX]") == []


def test_nth_of_type_compares_the_namespace():
    document = FakeDocument(
        E("html", None, E("head", None, E("title"), foreign("title")))
    )

    assert ids(document, "title:nth-of-type(1)") == ["title", "title"]
    assert ids(document, "title:nth-of-type(2)") == []


@pytest.mark.parametrize("selector", ["svg|rect", "*|*", "|div", "[xlink|href]"])
def test_namespace_prefixes_raise(selector):
    with pytest.raises(SelectorError):
        selectors.compile(selector)


def test_split_ascii_whitespace_keeps_non_ascii_spaces():
    assert selectors.split_ascii_whitespace(" a\tb\u00a0c\n") == ["a", "b\u00a0c"]


# The nesting selector and relative selectors.


def _nesting_tree():
    leaf = E("p", {"class": "c", "id": "leaf", "title": "&"})
    inner = E("div", {"class": "b", "id": "inner"}, leaf)
    outer = E("div", {"class": "a", "id": "outer"}, inner)
    return FakeDocument(E("html", None, E("body", None, outer)))


def _relative_ids(tree, text, parent):
    return [
        element.get_attribute("id") or element.local_name
        for element in selectors.compile_relative(text, parent).select(tree)
    ]


def test_nesting_selector_forms():
    tree = _nesting_tree()
    parent = selectors.compile("div")

    assert _relative_ids(tree, "&", parent) == ["outer", "inner"]
    assert _relative_ids(tree, "& > &", parent) == ["inner"]
    assert _relative_ids(tree, "> &", parent) == ["inner"]
    assert _relative_ids(tree, "> p", parent) == ["leaf"]
    assert _relative_ids(tree, ".c", parent) == ["leaf"]
    assert _relative_ids(tree, "& .c", parent) == ["leaf"]
    assert _relative_ids(tree, ":is(&) > p", parent) == ["leaf"]
    assert _relative_ids(tree, "div&", parent) == ["outer", "inner"]
    assert _relative_ids(tree, ".b&", parent) == ["inner"]
    assert _relative_ids(tree, "&&", parent) == ["outer", "inner"]
    assert _relative_ids(tree, ":not(&)", parent) == ["html", "body", "leaf"]


def test_a_leading_combinator_selects_a_relative_relationship():
    tree = _nesting_tree()
    parent = selectors.compile("#outer")

    assert _relative_ids(tree, "> div", parent) == ["inner"]
    assert _relative_ids(tree, "+ div", parent) == []
    assert _relative_ids(tree, "~ div", parent) == []


def test_an_invalid_relative_item_invalidates_the_whole_list():
    parent = selectors.compile("div")

    with pytest.raises(SelectorError):
        selectors.compile_relative("& > p, &div", parent)


def test_the_ampersand_must_not_start_a_type_position():
    with pytest.raises(SelectorError):
        selectors.compile("&div")

    selectors.compile("div&")


def test_an_escaped_ampersand_is_an_identifier():
    (complex_selector,) = selectors.compile(r"\26").selectors

    assert complex_selector.compounds[0].type_name == "&"
    assert not any(
        isinstance(item, selectors._Nesting)
        for item in complex_selector.compounds[0].filters
    )


def test_an_ampersand_in_an_attribute_string_is_not_nesting():
    (complex_selector,) = selectors.compile('[title="&"]').selectors

    assert not any(
        isinstance(item, selectors._Nesting)
        for item in complex_selector.compounds[0].filters
    )


def test_a_top_level_nesting_selector_is_the_root():
    tree = _nesting_tree()
    html = tree.root

    assert selectors.compile("&").matches(html)
    assert not selectors.compile("&").matches(html._children[0])
    assert [
        element.local_name for element in selectors.compile("& > body").select(tree)
    ] == ["body"]


def test_nesting_specificity_is_the_parent_list_maximum():
    parent = selectors.compile("#a, b")

    assert selectors.compile_relative("& c", parent).selectors[0].specificity == (
        1,
        0,
        1,
    )
    assert selectors.compile("&").selectors[0].specificity == (0, 0, 0)
    assert selectors.compile(":where(&)").selectors[0].specificity == (0, 0, 0)
    assert (
        selectors.compile_relative("> .bar", parent).selectors[0].specificity
        == selectors.compile_relative("& > .bar", parent).selectors[0].specificity
    )


def test_rightmost_keys_include_a_single_parent_for_a_bare_nesting_selector():
    single = selectors.compile("#p .foo")
    multi = selectors.compile("#p, .foo")

    assert selectors.compile_relative("&", single).selectors[0].rightmost_keys() == (
        ("class", "foo"),
    )
    assert selectors.compile_relative("&", multi).selectors[0].rightmost_keys() == ()
    assert selectors.compile_relative("div&", single).selectors[0].rightmost_keys() == (
        ("type", "div"),
        ("class", "foo"),
    )
    assert selectors.compile_relative("&.x", single).selectors[0].rightmost_keys() == (
        ("class", "x"),
        ("class", "foo"),
    )


def test_nesting_depth_is_capped():
    tree = _nesting_tree()
    parent = None
    for _ in range(selectors.MAX_NESTING_DEPTH):
        parent = selectors.compile_relative("&", parent)

    assert parent.selectors[0].depth == selectors.MAX_NESTING_DEPTH
    assert parent.matches(tree.root)
    assert not parent.matches(tree.root._children[0])

    with pytest.raises(SelectorError, match="deeper than"):
        selectors.compile_relative("&", parent)


# Forgiving :is()/:where() lists (Selectors 4 §16.1) and strict mode.


def test_forgiving_lists_drop_invalid_items():
    document = FakeDocument(E("html", None, E("body", None, E("div", {"class": "a"}))))

    assert ids(document, ":is(.a, :bogus)") == ["div"]
    assert ids(document, ":where(:bogus, .a)") == ["div"]


def test_an_empty_forgiving_list_matches_nothing():
    element = E("div")

    for text in (":is()", ":where()", ":is(:bogus)", ":where(:bogus, :x(1,2))"):
        compiled = selectors.compile(text)

        assert compiled.matches(element) is False
        assert compiled.selectors[0].specificity == (0, 0, 0)


def test_forgiving_specificity_comes_from_the_kept_items_only():
    compiled = selectors.compile(":is(.a, #b:bogus)")

    assert compiled.selectors[0].specificity == (0, 1, 0)


@pytest.mark.parametrize(
    "text", [":not(:bogus)", ":not(.a, :bogus)", "p, :bogus", ":is(.a", ":is(:bogus"]
)
def test_unforgiving_lists_still_raise(text):
    with pytest.raises(SelectorError):
        selectors.compile(text)


def test_forgiving_items_may_contain_commas_and_parens():
    document = FakeDocument(
        E(
            "html",
            None,
            E("body", None, E("p", {"title": "a,b)"}), E("div", {"class": "c"})),
        )
    )

    assert ids(document, ':is([title="a,b)"], :x(1,2), .c)') == ["p", "div"]


def test_forgiving_lists_drop_pseudo_element_items():
    document = FakeDocument(E("html", None, E("body", None, E("div", {"class": "a"}))))

    assert ids(document, ":is(::before, .a)") == ["div"]


def test_a_depth_error_is_never_forgiven():
    """Every level has a ", .x" item after it, and the depth error still wins."""
    text = ":is(:bogus, .x)"
    for _ in range(selectors.MAX_NESTING_DEPTH):
        text = f":is({text}, .x)"

    with pytest.raises(SelectorError, match="deeper than"):
        selectors.compile(text)


@pytest.mark.parametrize(
    "text",
    [
        ":is(.a, :bogus)",
        ":is(:bogus)",
        ":is()",
        ":where()",
        ":is(::before, .a)",
        ":where(:bogus, .a)",
    ],
)
def test_strict_mode_parses_forgiving_lists_unforgivingly(text):
    with pytest.raises(SelectorError):
        selectors.compile(text, strict=True)


def test_a_dropped_nesting_selector_does_not_decide_implicit_nesting():
    """A dropped ``&`` must not make a relative item count as parented."""
    parent = selectors.compile(".a")
    one = FakeDocument(
        E(
            "html",
            None,
            E("body", None, E("div", {"class": "a"}, E("div", {"class": "b"}))),
        )
    )
    two = FakeDocument(
        E(
            "html",
            None,
            E(
                "body",
                None,
                E(
                    "div",
                    {"class": "a"},
                    E("div", {"class": "a"}, E("div", {"class": "b"})),
                ),
            ),
        )
    )

    def selected(selector, document):
        return [element.get_attribute("class") for element in selector.select(document)]

    child = selectors.compile_relative(":is(&:bogus, .a) .b", parent)
    reference = selectors.compile_relative(":is(.a) .b", parent)
    explicit = selectors.compile_relative(":is(&) .b", parent)

    # The implicit descendant & is added: .b must descend from a .a that
    # itself descends from a .a, so the one-level tree matches nothing.
    assert selected(child, two) == selected(reference, two) == ["b"]
    assert selected(child, one) == selected(reference, one) == []
    # An explicit & is used as written, without an implicit one.
    assert selected(explicit, one) == ["b"]


# :scope, the unparented & and the memo's scope record.


def test_scope_without_a_scoping_root_is_the_tree_root():
    tree = _nesting_tree()

    assert ids(tree, ":scope") == ["html"]
    assert ids(tree, "body :not(:scope)") == ["outer", "inner", "leaf"]


def test_scope_matches_the_scoping_root_itself():
    tree = _nesting_tree()
    outer = tree.root._children[0]._children[0]  # div.a

    assert selectors.compile(":scope").matches(outer, scope=outer) is True
    assert selectors.compile(":scope").matches(outer, scope=tree.root) is False


def test_scope_in_compound_positions():
    tree = _nesting_tree()
    outer = tree.root._children[0]._children[0]  # div.a#outer

    assert ids(outer, ":scope > div", scope=outer) == ["inner"]
    assert ids(outer, ":is(:scope) div", scope=outer) == ["inner"]
    assert ids(outer, ":not(:scope)", scope=outer) == ["inner", "leaf"]
    assert ids(tree, ":is(:scope) div", scope=outer) == ["inner"]


def test_an_unparented_nesting_selector_means_scope():
    tree = _nesting_tree()
    outer = tree.root._children[0]._children[0]  # div.a

    assert selectors.compile("&").matches(outer, scope=outer) is True
    assert selectors.compile("&").matches(tree.root, scope=outer) is False
    assert ids(outer, "& > div", scope=outer) == ["inner"]
    assert ids(tree, "& > body", scope=tree.root) == ["body"]


def test_a_memo_cannot_serve_two_scopes():
    tree = _nesting_tree()
    outer = tree.root._children[0]._children[0]
    inner = outer._children[0]
    cache = {}

    selectors.compile(":is(:scope) .b").matches(inner, cache, scope=outer)

    with pytest.raises(ValueError, match="different scope"):
        selectors.compile(":is(:scope) .b").matches(inner, cache, scope=inner)
    with pytest.raises(ValueError, match="different scope"):
        # A call without a scope is a different scope too.
        selectors.compile(":is(:scope) .b").matches(inner, cache)


def test_a_top_level_match_with_a_scope_and_a_shared_dict():
    tree = _nesting_tree()
    body = tree.root._children[0]
    outer = body._children[0]  # div.a#outer
    inner = outer._children[0]  # div.b#inner
    leaf = inner._children[0]  # p.c#leaf
    cache = {}
    selector = selectors.compile(":is(:scope > div) .b")

    assert selector.matches(inner, cache, scope=body) is True
    assert selector.matches(inner, cache, scope=body) is True
    assert selector.matches(leaf, cache, scope=body) is False

    # :scope > div is an inner selector; it matched against the div.a while
    # walking up from .b, and the memo holds that answer plus the scope
    # record.
    inner_selector = selector.selectors[0].compounds[0].filters[0][1][0]
    assert set(cache) == {
        selectors._SCOPE_KEY,
        (id(inner_selector), id(outer)),
    }


def test_empty_pseudo_class():
    class TextElement(FakeElement):
        """An element whose optional ``text_content`` is under the test's control."""

        def __init__(self, local_name, attributes=None, text="", *children):
            super().__init__(local_name, attributes, *children)
            self.text = text

        @property
        def text_content(self):
            return self.text

    selector = selectors.compile(":empty")

    # No children: empty, with or without the optional text_content property.
    assert selector.matches(E("p")) is True
    assert selector.matches(TextElement("p")) is True
    assert selector.matches(TextElement("p", None, "")) is True
    # Text counts, white space included: browsers do not ship the draft's
    # "document white space is allowed" rule.
    assert selector.matches(TextElement("p", None, "x")) is False
    assert selector.matches(TextElement("p", None, " ")) is False
    # An element child counts, empty or not.
    assert selector.matches(TextElement("p", None, "", E("b"))) is False
    assert selector.matches(TextElement("p", None, "", E("b"), E("span"))) is False


# :nth-child(An+B of S) and :nth-last-child(An+B of S).


def test_nth_of_s_matches_a_brute_force_reference():
    rng = random.Random(1234)
    for _ in range(60):
        length = rng.choice([1, 31, 32, 33, 100])
        children = []
        for _ in range(length):
            classes = [name for name in ("x", "y") if rng.random() < 0.4]
            attributes = {"class": " ".join(classes)} if classes else {}
            children.append(E(rng.choice(["li", "span"]), attributes))
        parent = E("ul", None, *children)
        document = FakeDocument(E("html", None, parent))

        kind = rng.choice(["nth-child", "nth-last-child"])
        a = rng.choice([-3, -2, -1, 0, 0, 1, 2, 3])
        b = rng.choice([-7, -1, 0, 1, 2, 5, 31, 33])
        selectors_text = rng.choice(
            [".x", "li", ".x, li", "li:nth-child(2n)", ":not(.x)"]
        )
        text = f"ul > *:{kind}({a}n{b:+d} of {selectors_text})"

        matching = [
            child
            for child in children
            if selectors.compile(selectors_text).matches(child)
        ]
        expected = [
            child
            for child in matching
            if _reference_matches(a, b, _reference_position(child, matching, kind))
        ]

        assert list(selectors.compile(text).select(document)) == expected


@pytest.mark.parametrize(
    "text",
    [
        "li:nth-child(odd of .x)",
        "li:nth-child(2n+1 of p, .a)",
        "li:nth-child(-n+3 of :not(.a))",
        "li:nth-last-child(2n of li)",
        "li:nth-child(ODD OF .X)",
    ],
)
def test_nth_of_s_parse_cases(text):
    assert selectors.compile(text).selectors[0].specificity is not None


@pytest.mark.parametrize(
    "text",
    [
        "li:nth-child(2n of )",
        "li:nth-child(2nof .a)",
        "li:nth-child(2n ofx .a)",
        "li:nth-of-type(1 of p)",
        "li:nth-last-of-type(1 of p)",
        "li:nth-child(2n of .a",
    ],
)
def test_invalid_nth_of_s_raises(text):
    with pytest.raises(SelectorError):
        selectors.compile(text)


def test_nth_of_s_keeps_the_case_of_s():
    (compiled,) = selectors.compile("li:nth-child(2n of .X)").selectors
    (inner,) = compiled.compounds[0].filters[0][4]

    assert inner.compounds[0].filters[0] == ("class", "X")


# Only inner selectors go through the match memo.


def test_a_top_level_match_never_touches_the_memo():
    tree = _nesting_tree()
    body = tree.root._children[0]
    outer = body._children[0]  # div.a
    inner = outer._children[0]  # div.b
    cache = {}

    assert selectors.compile("div .b").matches(inner, cache)
    assert selectors.compile("div").matches(outer, cache)
    assert selectors.compile("#outer, div.a").matches(outer, cache)
    # No selector result was stored, and none of them can read a scoping
    # root, so the memo carries no scope record either.
    assert cache == {}


def test_only_inner_selectors_fill_the_memo():
    tree = _nesting_tree()
    leaf = tree.root._children[0]._children[0]._children[0]._children[0]
    # :is(.a .b) is matched against the ancestors while walking up from
    # the leaf, and it matches the div.b one, which is what gets memoized.
    inner_element = leaf.parent_element
    compound = selectors.compile(":is(.a .b) .c").selectors[0].compounds[0]
    (inner_selector,) = compound.filters[0][1]
    cache = {}

    assert selectors.compile(":is(.a .b) .c").matches(leaf, cache)

    assert set(cache) == {(id(inner_selector), id(inner_element))}
    result, stored_selector, stored_element = cache[
        (id(inner_selector), id(inner_element))
    ]
    assert result is True
    assert stored_selector is inner_selector
    assert stored_element is inner_element


def test_a_nesting_parent_is_memoized_through_inner_matches():
    tree = _nesting_tree()
    inner = tree.root._children[0]._children[0]._children[0]  # body .a > div.b
    # & (here "body .a") is matched against inner's ancestors while walking
    # up, and it matches the div.a one, which is what gets memoized.
    parent = selectors.compile("body .a")
    assert parent.selectors[0].memoize  # multi-compound, so worth memoizing
    child = selectors.compile_relative("& .b", parent)
    cache = {}

    assert child.matches(inner, cache)

    # The top-level match itself is not stored, only the & parent is.
    assert set(cache) == {(id(parent.selectors[0]), id(inner.parent_element))}


# :nth-* positions, against a brute-force reference. The lengths straddle the
# 32-sibling walk limit, so some elements take the position-table path.


def _namespace(element):
    return getattr(element, "namespace_uri", "http://www.w3.org/1999/xhtml")


def _reference_position(element, siblings, kind):
    """The position counted by walking the whole sibling list."""
    if kind.endswith("of-type"):
        siblings = [
            child
            for child in siblings
            if child.local_name == element.local_name
            and _namespace(child) == _namespace(element)
        ]
    index = siblings.index(element)
    return len(siblings) - index if "last" in kind else index + 1


def _reference_matches(a, b, position):
    return any(a * n + b == position for n in range(position + abs(b) + 2))


@pytest.mark.parametrize("length", [1, 31, 32, 33, 100])
def test_nth_pseudo_classes_match_a_brute_force_reference(length):
    rng = random.Random(length)
    names = ["li", "span", "em"]
    children = []
    for _ in range(length):
        if rng.random() < 0.25:
            children.append(foreign(rng.choice(names)))
        else:
            children.append(E(rng.choice(names)))
    parent = E("ul", None, *children)
    document = FakeDocument(E("html", None, parent))
    siblings = list(parent.element_children())

    for _ in range(60):
        kind = rng.choice(
            ["nth-child", "nth-last-child", "nth-of-type", "nth-last-of-type"]
        )
        a = rng.choice([-3, -2, -1, 0, 0, 1, 2, 3, 7])
        b = rng.choice([-7, -1, 0, 1, 2, 5, 31, 33, 1000])
        selector = selectors.compile(f"ul > *:{kind}({a}n{b:+d})")

        expected = [
            child
            for child in children
            if _reference_matches(a, b, _reference_position(child, siblings, kind))
        ]

        assert list(selector.select(document)) == expected


# State pseudo-classes and the pseudo_class_state hook (ADR 0014).


class HookedElement(FakeElement):
    """An element whose ``pseudo_class_state`` answers from a dict.

    A name missing from the dict returns ``None``, the "use the default"
    answer, like an element without the method.
    """

    def __init__(self, local_name, attributes=None, *children):
        super().__init__(local_name, attributes, *children)
        self.states = {}

    def pseudo_class_state(self, name):
        return self.states.get(name)


INTERACTION_PSEUDO_CLASSES = [
    "hover",
    "active",
    "focus",
    "focus-visible",
    "focus-within",
    "target",
    "popover-open",
    "modal",
    "fullscreen",
    "autofill",
]


@pytest.mark.parametrize("name", INTERACTION_PSEUDO_CLASSES)
def test_interaction_pseudo_classes_are_decided_by_the_hook(name):
    element = HookedElement("div")
    selector = selectors.compile(f":{name}")

    assert selector.matches(element) is False
    element.states[name] = True
    assert selector.matches(element) is True
    element.states[name] = False
    assert selector.matches(element) is False
    del element.states[name]
    assert selector.matches(element) is False


def test_a_missing_hook_means_the_default():
    document = FakeDocument(E("html", None, E("body", None, E("div"))))

    assert ids(document, ":hover") == []
    assert ids(document, ":modal") == []


def test_webkit_autofill_asks_for_autofill():
    element = HookedElement("input")
    selector = selectors.compile("input:-webkit-autofill")

    assert selector.matches(element) is False
    element.states["autofill"] = True
    assert selector.matches(element) is True
    assert selectors.compile(":autofill").matches(element) is True


@pytest.mark.parametrize(
    "selector",
    [
        *(
            f":{name}"
            for name in [
                *INTERACTION_PSEUDO_CLASSES,
                "disabled",
                "enabled",
                "checked",
                "default",
                "required",
                "optional",
                "read-write",
                "read-only",
                "placeholder-shown",
            ]
        ),
        ":-webkit-autofill",
        ":defined",
        ":open",
    ],
)
def test_state_pseudo_classes_have_pseudo_class_specificity(selector):
    (compiled,) = selectors.compile(selector).selectors

    assert compiled.specificity == (0, 1, 0)


def test_not_hover_matches_everything_without_a_hook():
    plain, hovered = E("div"), HookedElement("div")
    hovered.states["hover"] = True
    document = FakeDocument(E("html", None, E("body", None, plain, hovered)))

    selected = list(selectors.compile(":not(:hover)").select(document))

    assert hovered not in selected
    assert plain in selected


def test_is_with_a_state_pseudo_class():
    element = HookedElement("div")
    selector = selectors.compile(":is(:focus, .x)")

    assert selector.matches(element) is False
    element.states["focus"] = True
    assert selector.matches(element) is True
    element.states["focus"] = False
    assert selector.matches(element) is False
    assert selector.matches(E("div", {"class": "x"})) is True


def test_defined_default_comes_from_the_tree():
    selector = selectors.compile(":defined")

    assert selector.matches(E("div")) is True
    assert selector.matches(E("my-element")) is False
    assert selector.matches(E("font-face")) is True  # a reserved name
    assert selector.matches(E("button", {"is": "x-y"})) is False
    assert selector.matches(foreign("my-element")) is True
    assert selector.matches(E("my-Élement")) is False


def test_defined_can_be_overridden_by_the_hook():
    element = HookedElement("my-element")
    selector = selectors.compile(":defined")

    assert selector.matches(element) is False
    element.states["defined"] = True
    assert selector.matches(element) is True
    plain = HookedElement("div")
    plain.states["defined"] = False
    assert selector.matches(plain) is False


def test_open_pseudo_class():
    selector = selectors.compile(":open")

    assert selector.matches(E("details", {"open": ""})) is True
    assert selector.matches(E("details")) is False
    assert selector.matches(E("dialog", {"open": ""})) is True
    assert selector.matches(E("dialog")) is False
    assert selector.matches(E("select")) is False
    assert selector.matches(foreign("details", {"open": ""})) is False


def test_open_can_be_answered_by_the_hook():
    element = HookedElement("select")
    selector = selectors.compile("select:open")

    assert selector.matches(element) is False
    element.states["open"] = True
    assert selector.matches(element) is True


@pytest.mark.parametrize(
    "selector",
    [
        "p:valid",
        "p:invalid",
        "p:user-valid",
        "p:user-invalid",
        "p:in-range",
        "p:out-of-range",
        "p:indeterminate",
        "p:state(x)",
        "p:dir(ltr)",
        "p:lang(en)",
        "p:has(a)",
        "p:target-within",
        ":local-link",
        "p:playing",
        "p:paused",
        "p:muted",
        "p:seeking",
        "p:buffering",
        "p:stalled",
        "p:volume-locked",
        "p:-ms-whatever",
    ],
)
def test_unsupported_state_pseudo_classes_still_raise(selector):
    with pytest.raises(SelectorError):
        selectors.compile(selector)
