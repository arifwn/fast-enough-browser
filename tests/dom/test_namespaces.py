"""Element and attribute namespaces (roadmap step 6e, part 1)."""

import pytest

from fastenough import dom


def test_elements_default_to_the_html_namespace(document):
    element = document.create_element("DIV")

    assert element.namespace_uri == dom.HTML_NAMESPACE
    assert element.local_name == "div"
    assert element.tag_name == "div"


def test_the_parser_creates_foreign_elements_in_their_namespaces():
    document = dom.parse("<svg><circle cx=1></circle></svg><math><mi>x</mi></math>")

    assert document.query_selector("svg").namespace_uri == dom.SVG_NAMESPACE
    assert document.query_selector("circle").namespace_uri == dom.SVG_NAMESPACE
    assert document.query_selector("math").namespace_uri == dom.MATHML_NAMESPACE
    assert document.query_selector("mi").namespace_uri == dom.MATHML_NAMESPACE


def test_create_element_ns_keeps_the_case_outside_html(document):
    svg = document.create_element_ns(dom.SVG_NAMESPACE, "foreignObject")
    mathml = document.create_element_ns(dom.MATHML_NAMESPACE, "mi")
    html = document.create_element_ns(dom.HTML_NAMESPACE, "DIV")

    assert svg.namespace_uri == dom.SVG_NAMESPACE
    assert svg.local_name == "foreignObject"
    assert svg.tag_name == "foreignObject"
    assert mathml.namespace_uri == dom.MATHML_NAMESPACE
    assert mathml.local_name == "mi"
    assert html.namespace_uri == dom.HTML_NAMESPACE
    assert html.local_name == "div"


def test_create_element_ns_does_not_create_a_template_outside_html(document):
    element = document.create_element_ns(dom.SVG_NAMESPACE, "template")

    assert not isinstance(element, dom.TemplateElement)
    assert element.namespace_uri == dom.SVG_NAMESPACE


def test_create_element_ns_rejects_a_prefix(document):
    with pytest.raises(ValueError, match="prefixed"):
        document.create_element_ns(dom.SVG_NAMESPACE, "svg:rect")


def test_create_element_ns_validates_the_name(document):
    with pytest.raises(TypeError, match="qualified name"):
        document.create_element_ns(dom.SVG_NAMESPACE, 1)
    with pytest.raises(ValueError, match="invalid qualified name"):
        document.create_element_ns(dom.SVG_NAMESPACE, "")


def test_html_attribute_names_are_lowercased():
    element = dom.Element("div", {"DATA-X": "1"})

    assert dict(element.attributes) == {"data-x": "1"}
    assert element.get_attribute("DATA-X") == "1"
    assert element.has_attribute("Data-X")

    element.set_attribute("TITLE", "t")

    assert element.get_attribute("title") == "t"
    element.remove_attribute("Title")
    assert element.get_attribute("title") is None


def test_foreign_attribute_names_keep_their_case():
    element = dom.Element("svg", {"viewBox": "0 0 10 10"}, dom.SVG_NAMESPACE)

    assert dict(element.attributes) == {"viewBox": "0 0 10 10"}
    assert element.get_attribute("viewBox") == "0 0 10 10"
    assert element.get_attribute("viewbox") is None
    assert not element.has_attribute("VIEWBOX")

    element.set_attribute("VIEWBOX", "x")

    assert element.get_attribute("VIEWBOX") == "x"
    assert element.get_attribute("viewbox") is None


def test_set_attribute_ns_records_the_namespace():
    element = dom.Element("use", None, dom.SVG_NAMESPACE)

    element.set_attribute_ns(dom.XLINK_NAMESPACE, "xlink:href", "#shape")

    assert element.get_attribute("xlink:href") == "#shape"
    assert element.get_attribute_ns(dom.XLINK_NAMESPACE, "href") == "#shape"
    assert element.get_attribute_ns(dom.XML_NAMESPACE, "href") is None
    assert element.attribute_namespace_uri("xlink:href") == dom.XLINK_NAMESPACE
    assert element.attribute_namespace_uri("href") is None
    assert dict(element.attributes) == {"xlink:href": "#shape"}


def test_set_attribute_ns_does_not_lowercase_the_name(document):
    element = document.create_element("div")

    element.set_attribute_ns(dom.XML_NAMESPACE, "xml:lang", "en")

    assert element.get_attribute("xml:lang") == "en"
    assert element.get_attribute_ns(dom.XML_NAMESPACE, "lang") == "en"
    assert element.attribute_namespace_uri("xml:lang") == dom.XML_NAMESPACE


def test_set_attribute_replaces_a_namespaced_attribute_and_its_namespace():
    element = dom.Element("use", None, dom.SVG_NAMESPACE)
    element.set_attribute_ns(dom.XLINK_NAMESPACE, "xlink:href", "#a")

    element.set_attribute("xlink:href", "#b")

    assert element.get_attribute("xlink:href") == "#b"
    assert element.attribute_namespace_uri("xlink:href") is None
    assert element.get_attribute_ns(dom.XLINK_NAMESPACE, "href") is None


def test_remove_attribute_drops_the_namespace():
    element = dom.Element("use", None, dom.SVG_NAMESPACE)
    element.set_attribute_ns(dom.XLINK_NAMESPACE, "xlink:href", "#a")

    element.remove_attribute("xlink:href")

    assert element.get_attribute("xlink:href") is None
    assert element.attribute_namespace_uri("xlink:href") is None
    assert element.get_attribute_ns(dom.XLINK_NAMESPACE, "href") is None


def test_set_attribute_ns_without_a_namespace_clears_the_namespace():
    element = dom.Element("use", None, dom.SVG_NAMESPACE)
    element.set_attribute_ns(dom.XLINK_NAMESPACE, "xlink:href", "#a")

    element.set_attribute_ns(None, "xlink:href", "#b")

    assert element.get_attribute("xlink:href") == "#b"
    assert element.attribute_namespace_uri("xlink:href") is None
    assert element.get_attribute_ns(None, "xlink:href") == "#b"


def test_deep_clone_copies_the_namespace_and_attribute_namespaces():
    element = dom.Element("use", {"viewBox": "0 0 10 10"}, dom.SVG_NAMESPACE)
    element.set_attribute_ns(dom.XLINK_NAMESPACE, "xlink:href", "#shape")
    element.append(dom.Element("title", None, dom.SVG_NAMESPACE))

    clone = element.clone(deep=True)

    assert clone.namespace_uri == dom.SVG_NAMESPACE
    assert clone.local_name == "use"
    assert clone.get_attribute("viewBox") == "0 0 10 10"
    assert clone.attribute_namespace_uri("xlink:href") == dom.XLINK_NAMESPACE
    assert clone.get_attribute_ns(dom.XLINK_NAMESPACE, "href") == "#shape"
    assert clone.children[0].namespace_uri == dom.SVG_NAMESPACE

    clone.remove_attribute("xlink:href")

    assert element.get_attribute_ns(dom.XLINK_NAMESPACE, "href") == "#shape"
