import pytest

from fastenough import dom


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        pytest.param("", "", id="empty"),
        pytest.param("text", "text", id="text"),
        pytest.param("a & b", "a &amp; b", id="ampersand"),
        pytest.param("a < b > c", "a &lt; b &gt; c", id="angle-brackets"),
        pytest.param("a\u00a0b", "a&nbsp;b", id="no-break-space"),
        pytest.param('a "b"', 'a "b"', id="quote-in-text"),
        pytest.param("<br>", "<br>", id="void-element"),
        pytest.param("<img src='x'>", '<img src="x">', id="void-with-attribute"),
        pytest.param("<input disabled>", '<input disabled="">', id="empty-attribute"),
        pytest.param(
            "<div><span>x</span></div>",
            "<div><span>x</span></div>",
            id="nested-elements",
        ),
        pytest.param("<!--c-->", "<!--c-->", id="comment"),
        pytest.param(
            '<p title="a &amp; b &lt; c &gt; d &quot; e">',
            '<p title="a &amp; b &lt; c &gt; d &quot; e"></p>',
            id="attribute-escaping",
        ),
        pytest.param(
            '<p title="it\'s">', '<p title="it\'s"></p>', id="single-quote-unescaped"
        ),
        pytest.param(
            '<p title="a&nbsp;b">',
            '<p title="a&nbsp;b"></p>',
            id="no-break-space-in-attribute",
        ),
    ],
)
def test_fragment_inner_html(html, expected):
    assert dom.parse_fragment(html).inner_html == expected


@pytest.mark.parametrize(
    ("html", "selector", "expected"),
    [
        ("<div id='x' class='a'>y</div>", "div", '<div id="x" class="a">y</div>'),
        ("<br>", "br", "<br>"),
        ("<p>a & b</p>", "p", "<p>a &amp; b</p>"),
        ("<input value='a'>", "input", '<input value="a">'),
        ("<!--c--><p>x</p>", "p", "<p>x</p>"),
    ],
)
def test_element_outer_html(html, selector, expected):
    element = dom.parse(html).query_selector(selector)

    assert element.outer_html == expected


@pytest.mark.parametrize(
    "tag",
    [
        pytest.param("script", id="script"),
        pytest.param("style", id="style"),
        pytest.param("xmp", id="xmp"),
        pytest.param("iframe", id="iframe"),
        pytest.param("noembed", id="noembed"),
        pytest.param("noframes", id="noframes"),
        pytest.param("plaintext", id="plaintext"),
    ],
)
def test_text_in_raw_text_elements_is_not_escaped(document, tag):
    element = document.create_element(tag)
    element.append(document.create_text_node("a & b < c > d\u00a0e"))

    assert element.inner_html == "a & b < c > d\u00a0e"


def test_text_in_noscript_is_escaped_with_scripting_disabled(document):
    element = document.create_element("noscript")
    element.append(document.create_text_node("a < b & c"))

    assert element.inner_html == "a &lt; b &amp; c"


def test_parsed_script_is_serialized_verbatim():
    document = dom.parse("<script>if (a < b && c) { x = '<p>'; }</script>")
    script = document.head.query_selector("script")

    assert script.outer_html == "<script>if (a < b && c) { x = '<p>'; }</script>"


def test_void_element_does_not_serialize_children(document):
    element = document.create_element("br")
    element.append(document.create_text_node("x"))

    assert element.inner_html == ""
    assert element.outer_html == "<br>"


def test_outer_html_of_a_void_element_has_no_end_tag(document):
    assert document.create_element("meta").outer_html == "<meta>"
    assert document.create_element("frame").outer_html == "<frame>"


def test_attributes_are_serialized_in_insertion_order(document):
    element = document.create_element("div")
    element.set_attribute("data-b", "2")
    element.set_attribute("data-a", "1")

    assert element.outer_html == '<div data-b="2" data-a="1"></div>'


@pytest.mark.parametrize("tag", ["pre", "textarea", "listing"])
def test_no_leading_newline_is_added(document, tag):
    element = document.create_element(tag)
    element.append(document.create_text_node("\ntext"))

    assert element.outer_html == f"<{tag}>\ntext</{tag}>"


def test_document_outer_html_includes_doctype_and_root():
    document = dom.parse("<!DOCTYPE html><title>T</title><p>x")

    assert document.outer_html == (
        "<!DOCTYPE html><html><head><title>T</title></head><body><p>x</p></body></html>"
    )


def test_document_outer_html_keeps_a_comment_before_the_doctype():
    document = dom.parse("<!--c--><!doctype html><p>x")

    assert document.outer_html.startswith("<!--c--><!DOCTYPE html><html>")


def test_outer_html_of_an_empty_document_is_empty():
    assert dom.Document().outer_html == ""


def test_foreign_elements_are_not_void(document):
    element = document.create_element_ns(dom.SVG_NAMESPACE, "br")
    element.append(document.create_text_node("x"))

    assert element.inner_html == "x"
    assert element.outer_html == "<br>x</br>"


@pytest.mark.parametrize("tag", ["script", "style", "plaintext"])
def test_foreign_elements_are_not_raw_text(document, tag):
    element = document.create_element_ns(dom.SVG_NAMESPACE, tag)
    element.append(document.create_text_node("a < b & c"))

    assert element.outer_html == f"<{tag}>a &lt; b &amp; c</{tag}>"


def test_foreign_element_names_keep_their_case(document):
    element = document.create_element_ns(dom.SVG_NAMESPACE, "clipPath")

    assert element.outer_html == "<clipPath></clipPath>"


def test_namespaced_attribute_names_are_serialized_as_qualified_names(document):
    element = document.create_element_ns(dom.SVG_NAMESPACE, "use")
    element.set_attribute_ns(dom.XLINK_NAMESPACE, "xlink:href", "#shape")
    element.set_attribute_ns(dom.XML_NAMESPACE, "xml:lang", "en")
    element.set_attribute_ns(dom.XMLNS_NAMESPACE, "xmlns:xlink", dom.XLINK_NAMESPACE)

    assert element.outer_html == (
        f'<use xlink:href="#shape" xml:lang="en" xmlns:xlink="{dom.XLINK_NAMESPACE}">'
        "</use>"
    )


@pytest.mark.parametrize(
    "html",
    [
        pytest.param(
            "<!doctype html><title>T</title><p class='a'>x &amp; y</p>",
            id="document",
        ),
        pytest.param("<div><br><img src='x'></div>", id="void-elements"),
        pytest.param("<ul><li>a<li>b</ul>", id="implied-end-tags"),
        pytest.param("<!--c--><p>x</p>", id="comment"),
        pytest.param("<script>a < b</script>", id="raw-text"),
        pytest.param("<p>a\u00a0b</p>", id="no-break-space"),
        pytest.param('<p title="a &lt; b">x</p>', id="attribute"),
    ],
)
def test_serializing_a_document_round_trips(html):
    once = dom.parse(html).outer_html

    assert dom.parse(once).outer_html == once
