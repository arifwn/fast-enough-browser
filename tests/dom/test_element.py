import pytest
from cssselect import SelectorSyntaxError

from fastenough.dom.element import DOMElement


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

    assert isinstance(element, DOMElement)
    assert element.tree.tag == expected_tag


def test_queryselector_returns_first_in_document_order(document):
    assert document.queryselector("p").tree.text == "First"


def test_queryselector_returns_none_without_match(document):
    assert document.queryselector(".missing") is None


def test_queryselectorall_returns_matches_in_document_order(document):
    elements = document.queryselectorall("p")

    assert [element.tree.text for element in elements] == ["First", "Second"]
    assert all(isinstance(element, DOMElement) for element in elements)


def test_queryselectorall_returns_empty_list_without_match(document):
    assert document.queryselectorall(".missing") == []


def test_query_is_scoped_to_element(document):
    main = document.queryselector("#main")

    assert main.queryselector("title") is None
    assert len(main.queryselectorall("p")) == 2


def test_invalid_selector_raises(document):
    with pytest.raises(SelectorSyntaxError):
        document.queryselector("p[")


def test_computed_style_is_not_shared_between_elements(document):
    first, second = document.queryselectorall("p")

    first.computed_style["color"] = "red"

    assert second.computed_style == {}
