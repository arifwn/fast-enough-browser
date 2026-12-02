import pytest

from fastenough import dom


def find_template(document):
    """The first template element in the document (not inside template contents)."""
    return next(
        node
        for node in document.document_element.descendants()
        if isinstance(node, dom.TemplateElement)
    )


@pytest.mark.parametrize(
    ("html", "parent"),
    [
        pytest.param("<template><p>x</p></template>", "head", id="head"),
        pytest.param("<body><template><p>x</p></template></body>", "body", id="body"),
    ],
)
def test_template_children_go_into_its_contents(html, parent):
    document = dom.parse(html)
    template = getattr(document, parent).children[-1]

    assert isinstance(template, dom.TemplateElement)
    assert template.child_nodes == []
    assert template.text_content == ""
    assert template.content.inner_html == "<p>x</p>"


def test_query_selector_does_not_look_inside_template_contents():
    document = dom.parse("<body><template><p id=inside>x</p></template></body>")

    template = document.query_selector("template")

    assert document.query_selector("#inside") is None
    assert template.query_selector("p") is None
    assert template.content.query_selector("#inside").text_content == "x"


def test_nested_templates_nest_their_contents():
    document = dom.parse(
        "<body><template><template><b>x</b></template></template></body>"
    )
    outer = find_template(document)

    inner = outer.content.child_nodes[0]

    assert isinstance(inner, dom.TemplateElement)
    assert inner.content.inner_html == "<b>x</b>"
    assert inner.outer_html == "<template><b>x</b></template>"


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        pytest.param(
            "<template><tr><td>x</td></tr></template>",
            "<tr><td>x</td></tr>",
            id="tr-and-td",
        ),
        pytest.param("<template><td>x</td></template>", "<td>x</td>", id="td"),
        pytest.param(
            "<template><thead></thead><tfoot></tfoot></template>",
            "<thead></thead><tfoot></tfoot>",
            id="sections",
        ),
    ],
)
def test_table_parts_inside_a_template_skip_implicit_wrappers(html, expected):
    template = dom.parse(html).query_selector("template")

    assert template.content.inner_html == expected


def test_foster_parenting_stays_inside_the_template_contents():
    html = "<body><template><table><div>x</div></table></template></body>"

    template = dom.parse(html).query_selector("template")

    assert template.content.inner_html == "<div>x</div><table></table>"


def test_template_contents_keep_text_and_comments():
    html = "<body><template>a<!--c-->b</template></body>"

    template = dom.parse(html).query_selector("template")

    assert [type(child) for child in template.content.child_nodes] == [
        dom.Text,
        dom.Comment,
        dom.Text,
    ]
    assert template.content.text_content == "ab"
    assert template.content.child_nodes[1].data == "c"


def test_a_stray_template_end_tag_is_ignored():
    document = dom.parse("<div></template></div>after")

    assert document.query_selector("template") is None
    assert document.body.inner_html == "<div></div>after"


def test_an_unclosed_template_is_closed_at_the_end_of_the_file():
    document = dom.parse("<template><div>x")

    template = find_template(document)

    assert template.content.inner_html == "<div>x</div>"
    assert document.body.child_nodes == []


def test_create_element_returns_a_template_element_with_empty_contents(document):
    element = document.create_element("TEMPLATE")

    assert isinstance(element, dom.TemplateElement)
    assert element.local_name == "template"
    assert element.content.child_nodes == []


def test_a_template_clone_copies_the_contents_only_when_deep():
    template = dom.parse("<template><b>x</b></template>").query_selector("template")

    shallow = template.clone()
    deep = template.clone(deep=True)

    assert shallow.content.child_nodes == []
    assert deep.content.inner_html == "<b>x</b>"
    assert deep.content.child_nodes[0] is not template.content.child_nodes[0]


def test_inner_html_and_outer_html_serialize_template_contents():
    template = dom.parse("<template><b>x</b><!--c--></template>").query_selector(
        "template"
    )

    assert template.inner_html == "<b>x</b><!--c-->"
    assert template.outer_html == "<template><b>x</b><!--c--></template>"


def test_document_serialization_includes_the_template_contents():
    document = dom.parse("<template><b>x</b></template>")

    assert document.outer_html == (
        "<html><head><template><b>x</b></template></head><body></body></html>"
    )


def test_inner_html_setter_replaces_the_template_contents():
    template = dom.parse("<template><p>old</p></template>").query_selector("template")

    template.inner_html = "<span>new</span>"

    assert template.child_nodes == []
    assert template.content.inner_html == "<span>new</span>"


def test_inner_html_setter_parses_with_the_template_as_the_context():
    template = dom.parse("<template></template>").query_selector("template")

    template.inner_html = "<td>cell</td>"

    assert template.content.inner_html == "<td>cell</td>"


def test_parse_fragment_with_a_template_context_uses_the_in_template_mode():
    fragment = dom.parse_fragment("<td>cell</td>", context="template")

    assert fragment.inner_html == "<td>cell</td>"


def test_parse_fragment_with_a_template_context_keeps_form_elements():
    html = "<form><input name=q></form><div>after</div>"

    fragment = dom.parse_fragment(html, context="template")

    assert fragment.inner_html == '<form><input name="q"></form><div>after</div>'


def test_parse_fragment_with_a_template_context_closes_a_form_like_the_pointer_would():
    # The fragment context is not on the stack of open elements, so the form
    # end tag takes the no-template step: it removes the form element pointer's
    # element from the stack and leaves the open div alone.
    fragment = dom.parse_fragment("<form><div></form>x", context="template")

    assert fragment.inner_html == "<form><div>x</div></form>"


def test_parse_fragment_with_a_template_context_ignores_a_nested_form():
    fragment = dom.parse_fragment("<form><form>", context="template")

    assert fragment.inner_html == "<form></form>"


def test_form_start_tag_in_a_template_table_is_ignored():
    # "In table" ignores a form start tag while a template is on the stack, so
    # the table gets no form element (unlike the "in body" step).
    document = dom.parse("<template><table><form></table></template>")

    template = find_template(document)

    assert template.content.query_selector("form") is None
    assert template.content.inner_html == "<table></table>"


def test_parse_fragment_with_a_template_inside_a_form_ignores_a_form_start_tag():
    document = dom.parse("<form><template></template></form>")
    context = document.query_selector("template")

    fragment = dom.parse_fragment("<form><p>x", context=context)

    assert fragment.inner_html == "<p>x</p>"
