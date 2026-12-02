from fastenough import dom


def test_svg_foreign_object_switches_back_to_html():
    document = dom.parse("<svg><foreignObject><p>x</p></foreignObject></svg>")

    svg = document.query_selector("svg")
    foreign_object = svg.children[0]
    paragraph = foreign_object.children[0]

    assert svg.namespace_uri == dom.SVG_NAMESPACE
    assert svg.local_name == "svg"
    assert foreign_object.namespace_uri == dom.SVG_NAMESPACE
    assert foreign_object.local_name == "foreignObject"
    assert paragraph.namespace_uri == dom.HTML_NAMESPACE
    assert paragraph.local_name == "p"


def test_annotation_xml_with_an_html_encoding_is_an_html_integration_point():
    document = dom.parse(
        '<math><mi>x</mi><annotation-xml encoding="text/html"><div>y</div>'
        "</annotation-xml></math>"
    )

    annotation = document.query_selector("annotation-xml")
    div = annotation.children[0]

    assert annotation.namespace_uri == dom.MATHML_NAMESPACE
    assert div.namespace_uri == dom.HTML_NAMESPACE
    assert div.parent is annotation


def test_annotation_xml_without_an_encoding_is_not_an_integration_point():
    document = dom.parse(
        "<math><mi>x</mi><annotation-xml><div>y</div></annotation-xml></math>"
    )

    annotation = document.query_selector("annotation-xml")
    div = document.query_selector("div")

    assert annotation.child_nodes == []
    assert div.namespace_uri == dom.HTML_NAMESPACE
    assert div.parent is document.body


def test_annotation_xml_with_the_xhtml_encoding_is_an_html_integration_point():
    document = dom.parse(
        '<math><annotation-xml encoding="application/xhtml+xml"><div>y</div>'
        "</annotation-xml></math>"
    )

    div = document.query_selector("div")

    assert div.parent is document.query_selector("annotation-xml")
    assert div.namespace_uri == dom.HTML_NAMESPACE


def test_mathml_text_integration_points_parse_html_children():
    document = dom.parse("<math><mi><b>x</b></mi></math>")

    bold = document.query_selector("b")

    assert bold.namespace_uri == dom.HTML_NAMESPACE
    assert bold.parent is document.query_selector("mi")


def test_mglyph_at_a_mathml_text_integration_point_stays_mathml():
    document = dom.parse("<math><mi><mglyph></mi></math>")

    mglyph = document.query_selector("mglyph")

    assert mglyph.namespace_uri == dom.MATHML_NAMESPACE
    assert mglyph.parent is document.query_selector("mi")


def test_svg_attributes_are_adjusted_to_their_case():
    document = dom.parse('<svg viewbox="0 0 1 1" preserveaspectratio="none"></svg>')

    svg = document.query_selector("svg")

    assert list(svg.attributes) == ["viewBox", "preserveAspectRatio"]
    assert svg.get_attribute("viewBox") == "0 0 1 1"


def test_mathml_attributes_are_adjusted_to_their_case():
    document = dom.parse('<math definitionurl="http://example.com/"></math>')

    math = document.query_selector("math")

    assert list(math.attributes) == ["definitionURL"]
    assert math.get_attribute("definitionURL") == "http://example.com/"


def test_svg_tag_names_are_adjusted_to_their_case():
    document = dom.parse(
        "<svg><foreignobject></foreignobject><lineargradient></lineargradient></svg>"
    )

    names = [child.local_name for child in document.query_selector("svg").children]

    assert names == ["foreignObject", "linearGradient"]


def test_foreign_attributes_keep_their_qualified_name_and_get_a_namespace():
    document = dom.parse(
        '<svg><a xlink:href="u" xml:lang="en" xmlns:xlink="n"></a></svg>'
    )

    link = document.query_selector("a")

    assert list(link.attributes) == ["xlink:href", "xml:lang", "xmlns:xlink"]
    assert link.get_attribute_ns(dom.XLINK_NAMESPACE, "href") == "u"
    assert link.attribute_namespace_uri("xlink:href") == dom.XLINK_NAMESPACE
    assert link.get_attribute_ns(dom.XML_NAMESPACE, "lang") == "en"
    assert link.attribute_namespace_uri("xml:lang") == dom.XML_NAMESPACE
    assert link.attribute_namespace_uri("xmlns:xlink") == dom.XMLNS_NAMESPACE


def test_html_elements_get_no_foreign_attribute_adjustment():
    document = dom.parse('<div viewbox="a" definitionurl="b" xlink:href="c"></div>')

    div = document.query_selector("div")

    assert list(div.attributes) == ["viewbox", "definitionurl", "xlink:href"]
    assert div.attribute_namespace_uri("xlink:href") is None
    assert div.get_attribute_ns(dom.XLINK_NAMESPACE, "href") is None


def test_a_paragraph_start_tag_breaks_out_of_svg():
    document = dom.parse("<svg><p>x")

    svg = document.query_selector("svg")
    paragraph = document.query_selector("p")

    assert svg.child_nodes == []
    assert paragraph.namespace_uri == dom.HTML_NAMESPACE
    assert paragraph.parent is document.body


def test_a_font_start_tag_with_a_presentation_attribute_breaks_out_of_svg():
    document = dom.parse("<svg><font color=red>x")

    svg = document.query_selector("svg")
    font = document.query_selector("font")

    assert svg.child_nodes == []
    assert font.namespace_uri == dom.HTML_NAMESPACE
    assert font.parent is document.body


def test_a_font_start_tag_without_presentation_attributes_stays_in_svg():
    document = dom.parse("<svg><font>x")

    font = document.query_selector("font")

    assert font.namespace_uri == dom.SVG_NAMESPACE
    assert font.parent is document.query_selector("svg")


def test_a_breakout_end_tag_breaks_out_of_svg():
    document = dom.parse("<svg></p>x")

    svg = document.query_selector("svg")
    paragraph = document.query_selector("p")

    assert svg.child_nodes == []
    assert paragraph.namespace_uri == dom.HTML_NAMESPACE
    assert paragraph.parent is document.body


def test_a_self_closing_svg_element_is_popped():
    document = dom.parse("<svg/>x")

    svg = document.query_selector("svg")

    assert svg.child_nodes == []
    assert svg.parent is document.body
    assert document.body.text_content == "x"


def test_a_self_closing_mathml_text_integration_point_is_popped():
    document = dom.parse("<math><mi/></math>")

    mi = document.query_selector("mi")

    assert mi.child_nodes == []
    assert mi.parent is document.query_selector("math")


def test_cdata_content_inside_svg_becomes_text():
    document = dom.parse("<svg><![CDATA[x < y]]></svg>")

    svg = document.query_selector("svg")

    assert svg.text_content == "x < y"
    assert len(svg.child_nodes) == 1
    assert isinstance(svg.child_nodes[0], dom.Text)


def test_cdata_outside_foreign_content_is_a_bogus_comment():
    document = dom.parse("<![CDATA[x]]>")

    comment = document.child_nodes[0]

    assert isinstance(comment, dom.Comment)
    assert comment.data == "[CDATA[x]]"


def test_a_svg_title_is_not_the_html_title_end_tag_target():
    document = dom.parse("<svg><title><span></title>after")

    title = document.query_selector("title")
    span = document.query_selector("span")

    assert title.namespace_uri == dom.SVG_NAMESPACE
    assert span.namespace_uri == dom.HTML_NAMESPACE
    assert span.parent is title
    assert span.text_content == "after"


def test_a_svg_anchor_is_not_the_html_anchor():
    document = dom.parse("<a><svg><a></svg></a>")

    html_anchor = document.query_selector("a")
    svg_anchor = document.query_selector("svg").query_selector("a")

    assert html_anchor.namespace_uri == dom.HTML_NAMESPACE
    assert svg_anchor.namespace_uri == dom.SVG_NAMESPACE
    assert svg_anchor.parent is document.query_selector("svg")


def test_a_svg_template_is_an_ordinary_element_without_contents():
    document = dom.parse("<svg><template><desc>d</desc></template></svg>")

    template = document.query_selector("template")

    assert type(template) is dom.Element
    assert template.namespace_uri == dom.SVG_NAMESPACE
    assert template.inner_html == "<desc>d</desc>"
    assert template.child_nodes[0].local_name == "desc"


def test_parse_fragment_with_an_svg_svg_context():
    context = dom.Document().create_element_ns(dom.SVG_NAMESPACE, "svg")

    fragment = dom.parse_fragment(
        "<circle></circle><foreignObject><p>x</p></foreignObject>", context=context
    )

    assert fragment.inner_html == (
        "<circle></circle><foreignObject><p>x</p></foreignObject>"
    )
    assert fragment.query_selector("circle").namespace_uri == dom.SVG_NAMESPACE
    assert fragment.query_selector("p").namespace_uri == dom.HTML_NAMESPACE


def test_parse_fragment_with_a_mathml_math_context():
    context = dom.Document().create_element_ns(dom.MATHML_NAMESPACE, "math")

    fragment = dom.parse_fragment("<mi>x</mi></math>", context=context)

    assert fragment.inner_html == "<mi>x</mi>"
    assert fragment.query_selector("mi").namespace_uri == dom.MATHML_NAMESPACE


def test_a_string_fragment_context_stays_html():
    fragment = dom.parse_fragment("<circle></circle>", context="svg")

    assert fragment.query_selector("circle").namespace_uri == dom.HTML_NAMESPACE


def test_serialization_keeps_foreign_case_and_namespaced_attributes():
    document = dom.parse(
        '<svg viewBox="0 0 1 1" xlink:href="u"><foreignObject></foreignObject></svg>'
    )

    svg = document.query_selector("svg")

    assert svg.outer_html == (
        '<svg viewBox="0 0 1 1" xlink:href="u"><foreignObject></foreignObject></svg>'
    )
