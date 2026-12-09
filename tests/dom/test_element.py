import pytest

from fastenough import dom


@pytest.mark.parametrize(
    ("selector", "expected_tag"),
    [
        ("#main", "div"),
        (".intro", "p"),
        ("div > p", "p"),
        ("a[href='/about']", "a"),
    ],
)
def test_query_selector_returns_first_match(document, selector, expected_tag):
    element = document.query_selector(selector)

    assert isinstance(element, dom.Element)
    assert element.tag_name == expected_tag


def test_query_selector_returns_first_in_document_order(document):
    assert document.query_selector("p").text_content == "First"


def test_query_selector_returns_none_without_match(document):
    assert document.query_selector(".missing") is None


def test_query_selector_returns_the_same_object_each_time(document):
    assert document.query_selector("#main") is document.query_selector("div")


def test_query_selector_all_returns_matches_in_document_order(document):
    elements = document.query_selector_all("p")

    assert [element.text_content for element in elements] == ["First", "Second"]


def test_query_selector_all_returns_empty_list_without_match(document):
    assert document.query_selector_all(".missing") == []


def test_query_is_scoped_to_element(document):
    main = document.query_selector("#main")

    assert main.query_selector("title") is None
    assert main.query_selector("div") is None
    assert len(main.query_selector_all("p")) == 2


def test_scoped_query_can_match_ancestors_outside_scope(document):
    main = document.query_selector("#main")

    assert len(main.query_selector_all("body p")) == 2


def test_query_selector_scopes_to_the_element(document):
    """An element is its own scoping root: :scope and & match it."""
    main = document.query_selector("#main")

    first = document.query_selector("p")
    assert main.query_selector(":scope > p") is first
    assert main.query_selector("& > p") is first
    assert main.query_selector_all(":scope > p") == document.query_selector_all(
        "#main > p"
    )
    assert main.matches(":scope")
    assert main.matches("&")
    # No descendant of the scope is the scope itself.
    assert main.query_selector(":scope") is None


def test_has_queries_are_scoped_to_the_element(document):
    """:has() anchors at the candidate, and :scope keeps the outer root."""
    main = document.query_selector("#main")
    body = document.query_selector("body")

    assert document.query_selector(":has(> p)") is main
    assert body.query_selector(":has(> p)") is main
    # An element is its own scoping root for matches(), and no element is
    # its own descendant, so :has(:scope) can never match it.
    assert main.matches(":has(:scope)") is False


def test_has_does_not_look_into_template_contents():
    document = dom.parse(
        "<body><template><p>x</p></template><div><p>y</p></div></body>"
    )

    assert document.query_selector_all("template:has(p)") == []
    assert [
        element.tag_name for element in document.query_selector_all("body :has(p)")
    ] == ["div"]


def test_document_query_scope_is_the_root_element(document):
    """A document passes no scope, so :scope means the tree root."""
    html = document.query_selector("html")

    assert document.query_selector(":scope") is html
    assert document.query_selector(":scope > body > #main") is document.query_selector(
        "#main"
    )


def test_empty_pseudo_class_on_a_dom_tree():
    """Comments do not count and template contents are not children."""
    document = dom.parse(
        "<div><p></p><p> </p><p><!-- c --></p><p>x</p><p><span></span></p>"
        "<template><b>t</b></template></div>"
    )

    empty = document.query_selector_all("div > :empty")

    assert [element.tag_name for element in empty] == ["p", "p", "template"]


def test_invalid_selector_raises(document):
    with pytest.raises(dom.SelectorError, match="expected an identifier"):
        document.query_selector("p[")


def test_matches(document):
    intro = document.query_selector("p")

    assert intro.matches("#main > .intro")
    assert not intro.matches("a")


def test_attributes(document):
    link = document.query_selector("a")

    assert dict(link.attributes) == {"href": "/about"}
    assert link.get_attribute("HREF") == "/about"
    assert link.get_attribute("title") is None


def test_attributes_mapping_is_read_only(document):
    link = document.query_selector("a")

    with pytest.raises(TypeError):
        link.attributes["href"] = "/"


def test_set_and_remove_attribute(document):
    link = document.query_selector("a")

    link.set_attribute("Title", "About us")
    assert link.has_attribute("title")
    assert link.get_attribute("title") == "About us"

    link.remove_attribute("title")
    assert not link.has_attribute("title")


def test_id_and_class_list(document):
    main = document.query_selector("div")

    assert main.id == "main"
    assert main.class_list == ["container", "wide"]
    assert document.query_selector("a").id == ""
    assert document.query_selector("a").class_list == []


def test_children_are_elements_only(document):
    main = document.query_selector("#main")

    assert [child.tag_name for child in main.children] == ["p", "p", "a"]
    assert any(isinstance(node, dom.Text) for node in main.child_nodes)


def test_parent_and_siblings(document):
    first, second = document.query_selector_all("p")

    assert first.parent_element is document.query_selector("#main")
    assert first.next_element_sibling is second
    assert second.previous_element_sibling is first
    assert isinstance(first.next_sibling, dom.Text)


def test_text_content_concatenates_descendant_text(document):
    assert (
        " ".join(document.query_selector("#main").text_content.split())
        == "First Second About"
    )


def test_append_moves_node(document):
    main = document.query_selector("#main")
    link = document.query_selector("a")

    document.body.append(link)

    assert link.parent is document.body
    assert link not in main.children


def test_append_rejects_cycles(document):
    main = document.query_selector("#main")

    with pytest.raises(ValueError, match="itself or its descendant"):
        main.query_selector("p").append(main)


def test_remove_detaches_node(document):
    link = document.query_selector("a")

    link.remove()

    assert link.parent is None
    assert document.query_selector("a") is None


def test_computed_style_is_not_shared_between_elements(document):
    first, second = document.query_selector_all("p")

    first.computed_style["color"] = "red"

    assert second.computed_style == {}


def test_a_pseudo_element_selector_never_matches_or_queries(document):
    """The DOM rule: a pseudo-element is not a node, so matching it is
    false and querying for it finds nothing, without raising."""
    paragraph = document.query_selector("p")

    assert paragraph.matches("p::before") is False
    assert paragraph.matches("p:first-line") is False
    assert document.query_selector_all("p::before") == []
    assert document.query_selector("::backdrop") is None
    with pytest.raises(dom.SelectorError):
        document.query_selector_all("p::selection")


def test_child_text_content_reads_direct_text_nodes_only():
    doc = dom.parse("<style>p { color: red; }</style>")
    style = doc.query_selector("style")
    span = doc.create_element("span")
    span.append(doc.create_text_node("/* nested */"))
    style.append(span)
    style.append(doc.create_comment("ignored"))
    style.append(doc.create_text_node(" a { color: blue; }"))

    assert style.child_text_content == "p { color: red; } a { color: blue; }"
    assert style.text_content == "p { color: red; }/* nested */ a { color: blue; }"
