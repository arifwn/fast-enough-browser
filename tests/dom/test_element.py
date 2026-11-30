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
def test_queryselector_returns_first_match(document, selector, expected_tag):
    element = document.queryselector(selector)

    assert isinstance(element, dom.Element)
    assert element.tag_name == expected_tag


def test_queryselector_returns_first_in_document_order(document):
    assert document.queryselector("p").text_content == "First"


def test_queryselector_returns_none_without_match(document):
    assert document.queryselector(".missing") is None


def test_queryselector_returns_the_same_object_each_time(document):
    assert document.queryselector("#main") is document.queryselector("div")


def test_queryselectorall_returns_matches_in_document_order(document):
    elements = document.queryselectorall("p")

    assert [element.text_content for element in elements] == ["First", "Second"]


def test_queryselectorall_returns_empty_list_without_match(document):
    assert document.queryselectorall(".missing") == []


def test_query_is_scoped_to_element(document):
    main = document.queryselector("#main")

    assert main.queryselector("title") is None
    assert main.queryselector("div") is None
    assert len(main.queryselectorall("p")) == 2


def test_scoped_query_can_match_ancestors_outside_scope(document):
    main = document.queryselector("#main")

    assert len(main.queryselectorall("body p")) == 2


def test_invalid_selector_raises(document):
    with pytest.raises(dom.SelectorError, match="expected an identifier"):
        document.queryselector("p[")


def test_matches(document):
    intro = document.queryselector("p")

    assert intro.matches("#main > .intro")
    assert not intro.matches("a")


def test_attributes(document):
    link = document.queryselector("a")

    assert dict(link.attributes) == {"href": "/about"}
    assert link.get_attribute("HREF") == "/about"
    assert link.get_attribute("title") is None


def test_attributes_mapping_is_read_only(document):
    link = document.queryselector("a")

    with pytest.raises(TypeError):
        link.attributes["href"] = "/"


def test_set_and_remove_attribute(document):
    link = document.queryselector("a")

    link.set_attribute("Title", "About us")
    assert link.has_attribute("title")
    assert link.get_attribute("title") == "About us"

    link.remove_attribute("title")
    assert not link.has_attribute("title")


def test_id_and_class_list(document):
    main = document.queryselector("div")

    assert main.id == "main"
    assert main.class_list == ["container", "wide"]
    assert document.queryselector("a").id == ""
    assert document.queryselector("a").class_list == []


def test_children_are_elements_only(document):
    main = document.queryselector("#main")

    assert [child.tag_name for child in main.children] == ["p", "p", "a"]
    assert any(isinstance(node, dom.Text) for node in main.child_nodes)


def test_parent_and_siblings(document):
    first, second = document.queryselectorall("p")

    assert first.parent_element is document.queryselector("#main")
    assert first.next_element_sibling is second
    assert second.previous_element_sibling is first
    assert isinstance(first.next_sibling, dom.Text)


def test_text_content_concatenates_descendant_text(document):
    assert (
        " ".join(document.queryselector("#main").text_content.split())
        == "First Second About"
    )


def test_append_moves_node(document):
    main = document.queryselector("#main")
    link = document.queryselector("a")

    document.body.append(link)

    assert link.parent is document.body
    assert link not in main.children


def test_append_rejects_cycles(document):
    main = document.queryselector("#main")

    with pytest.raises(ValueError, match="itself or its descendant"):
        main.queryselector("p").append(main)


def test_remove_detaches_node(document):
    link = document.queryselector("a")

    link.remove()

    assert link.parent is None
    assert document.queryselector("a") is None


def test_computed_style_is_not_shared_between_elements(document):
    first, second = document.queryselectorall("p")

    first.computed_style["color"] = "red"

    assert second.computed_style == {}
