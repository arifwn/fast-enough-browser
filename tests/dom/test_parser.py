import pytest

from fastenough import dom


def outline(node):
    """Compact representation of a tree, for readable assertions."""
    parts = []
    for child in node.child_nodes:
        if isinstance(child, dom.Element):
            parts.append(
                f"{child.tag_name}({outline(child)})"
                if child.child_nodes
                else child.tag_name
            )
        elif isinstance(child, dom.Text):
            parts.append(repr(child.data))
        elif isinstance(child, dom.Comment):
            parts.append(f"<!--{child.data}-->")
        elif isinstance(child, dom.DocumentType):
            parts.append(f"!{child.name}")
    return " ".join(parts)


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        pytest.param("", "html(head body)", id="empty"),
        pytest.param("<p>hi</p>", "html(head body(p('hi')))", id="fragment"),
        pytest.param("hi", "html(head body('hi'))", id="bare-text"),
        pytest.param(
            "<!DOCTYPE html><title>T</title><p>x",
            "!html html(head(title('T')) body(p('x')))",
            id="title-goes-in-head",
        ),
        pytest.param(
            "<html><head></head><meta charset=utf-8><body></body></html>",
            "html(head(meta) body)",
            id="head-element-after-head-end",
        ),
        pytest.param("<p>a<p>b", "html(head body(p('a') p('b')))", id="p-closes-p"),
        pytest.param(
            "<p>a<div>b</div>", "html(head body(p('a') div('b')))", id="div-closes-p"
        ),
        pytest.param(
            "<ul><li>a<li>b</ul>",
            "html(head body(ul(li('a') li('b'))))",
            id="li-closes-li",
        ),
        pytest.param(
            "<ul><li>a<ul><li>b</ul></ul>",
            "html(head body(ul(li('a' ul(li('b'))))))",
            id="nested-list-not-closed",
        ),
        pytest.param(
            "<dl><dt>a<dd>b<dt>c</dl>",
            "html(head body(dl(dt('a') dd('b') dt('c'))))",
            id="dt-dd",
        ),
        pytest.param(
            "<h1>a<h2>b",
            "html(head body(h1('a') h2('b')))",
            id="heading-closes-heading",
        ),
        pytest.param(
            "<table><tr><td>a<td>b<tr><td>c</table>",
            "html(head body(table(tr(td('a') td('b')) tr(td('c')))))",
            id="table-cells",
        ),
        pytest.param(
            "<select><option>a<option>b</select>",
            "html(head body(select(option('a') option('b'))))",
            id="option-closes-option",
        ),
        pytest.param(
            "<br>a<img>b", "html(head body(br 'a' img 'b'))", id="void-elements"
        ),
        pytest.param(
            "<div/>a", "html(head body(div('a')))", id="self-closing-flag-ignored"
        ),
        pytest.param(
            "<div><span>a</div>b",
            "html(head body(div(span('a')) 'b'))",
            id="end-tag-closes-children",
        ),
        pytest.param(
            "<b><div>a</b>c</div>",
            "html(head body(b(div('ac'))))",
            id="end-tag-blocked-by-special",
        ),
        pytest.param("a</p>b", "html(head body('a' p 'b'))", id="stray-p-end-tag"),
        pytest.param(
            "<div><p>unclosed<span>tags",
            "html(head body(div(p('unclosed' span('tags')))))",
            id="eof",
        ),
        pytest.param(
            "<!-- c --><p>x",
            "<!-- c --> html(head body(p('x')))",
            id="comment-before-html",
        ),
        pytest.param("</p>", "html(head body)", id="stray-p-end-tag-before-html"),
        pytest.param(
            "</div>hello",
            "html(head body('hello'))",
            id="stray-div-end-tag-before-html",
        ),
        pytest.param(
            "<!doctype html></span><p>x",
            "!html html(head body(p('x')))",
            id="stray-span-end-tag-after-doctype",
        ),
        pytest.param("</head>", "html(head body)", id="end-tag-head-at-start"),
        pytest.param("</body>", "html(head body)", id="end-tag-body-at-start"),
        pytest.param("</html>", "html(head body)", id="end-tag-html-at-start"),
        pytest.param("</br>", "html(head body(br))", id="end-tag-br-at-start"),
    ],
)
def test_tree_construction(html, expected):
    assert outline(dom.parse(html)) == expected


def test_document_accessors():
    document = dom.parse("<!doctype html><title>T</title><p>x")

    assert document.doctype.name == "html"
    assert document.document_element.tag_name == "html"
    assert document.head.query_selector("title").text_content == "T"
    assert document.body.query_selector("p").text_content == "x"


def test_duplicate_doctypes_are_ignored():
    document = dom.parse("<!doctype html><!doctype html><p>x")

    assert document.doctype.name == "html"
    assert len(document.child_nodes) == 2


def test_html_and_body_attributes_are_merged():
    document = dom.parse(
        '<html lang="en"><body class="a"><body id="b" class="ignored">'
    )

    assert document.document_element.get_attribute("lang") == "en"
    assert dict(document.body.attributes) == {"class": "a", "id": "b"}


def test_doctype_public_and_system_ids_are_recorded():
    document = dom.parse(
        '<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01//EN" '
        '"http://www.w3.org/TR/html4/strict.dtd"><p>x'
    )
    doctype = document.doctype

    assert doctype.public_id == "-//W3C//DTD HTML 4.01//EN"
    assert doctype.system_id == "http://www.w3.org/TR/html4/strict.dtd"
    assert doctype.clone().public_id == doctype.public_id
    assert doctype.clone().system_id == doctype.system_id


def test_doctype_ids_default_to_empty_strings():
    doctype = dom.parse("<!doctype html>").doctype

    assert doctype.public_id == ""
    assert doctype.system_id == ""


def test_character_references_are_decoded():
    document = dom.parse('<p title="a &amp; b">&lt;tag&gt; &copy; &#x41;</p>')
    p = document.query_selector("p")

    assert p.text_content == "<tag> © A"
    assert p.get_attribute("title") == "a & b"


def test_script_content_is_raw_text():
    document = dom.parse("<script>if (a < b && c) { x = '<p>'; }</script>")
    script = document.head.query_selector("script")

    assert script.text_content == "if (a < b && c) { x = '<p>'; }"
    assert document.query_selector("p") is None


def test_valueless_and_duplicate_attributes():
    element = dom.parse('<input disabled value="first" value="second">').query_selector(
        "input"
    )

    assert element.get_attribute("disabled") == ""
    assert element.get_attribute("value") == "first"


def test_attribute_and_tag_names_are_lowercased():
    element = dom.parse('<DIV DATA-X="Value">').query_selector("div")

    assert element.tag_name == "div"
    assert element.get_attribute("data-x") == "Value"


def test_adjacent_text_is_merged():
    document = dom.parse("<p>a&amp;b</p>")

    assert len(document.query_selector("p").child_nodes) == 1
