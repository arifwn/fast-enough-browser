from fastenough.dom.element import DOMElement
from fastenough.dom.loader import DOMLoader


def test_from_string_returns_dom_element(loader):
    document = loader.from_string("<p>hello</p>")

    assert isinstance(document, DOMElement)
    assert document.tree is loader.tree


def test_from_string_wraps_fragment_in_html_document(loader):
    document = loader.from_string("<p>hello</p>")

    assert document.tree.getroot().tag == "html"
    assert document.queryselector("body > p") is not None


def test_from_string_tolerates_malformed_html(loader):
    document = loader.from_string("<div><p>unclosed<span>tags")

    assert document.queryselector("div p span") is not None


def test_loaders_do_not_share_parser():
    assert DOMLoader().parser is not DOMLoader().parser
