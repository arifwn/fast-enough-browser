import pytest

from fastenough import dom


def child_types(node):
    return [type(child).__name__ for child in node.child_nodes]


def test_parse_fragment_returns_a_detached_document_fragment():
    fragment = dom.parse_fragment("<li>a</li>")

    assert isinstance(fragment, dom.DocumentFragment)
    assert fragment.parent is None


def test_parse_fragment_with_a_list_context_returns_sibling_items():
    fragment = dom.parse_fragment("<li>a</li><li>b</li>", context="ul")

    assert [child.tag_name for child in fragment.children] == ["li", "li"]
    assert [child.text_content for child in fragment.children] == ["a", "b"]
    assert all(child.parent is fragment for child in fragment.children)


def test_parse_fragment_keeps_text_comments_and_nested_elements():
    fragment = dom.parse_fragment("before<!--note--><p>a<span>b</span></p>after")

    assert child_types(fragment) == ["Text", "Comment", "Element", "Text"]
    assert fragment.child_nodes[0].data == "before"
    assert fragment.child_nodes[1].data == "note"
    assert fragment.query_selector("span").text_content == "b"
    assert fragment.child_nodes[-1].data == "after"


@pytest.mark.parametrize(
    "context",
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
def test_raw_text_context_keeps_markup_as_one_text_node(context):
    fragment = dom.parse_fragment("<b>x</b>", context=context)

    assert child_types(fragment) == ["Text"]
    assert fragment.child_nodes[0].data == "<b>x</b>"


@pytest.mark.parametrize(
    "context",
    [
        pytest.param("title", id="title"),
        pytest.param("textarea", id="textarea"),
    ],
)
def test_rcdata_context_decodes_character_references(context):
    fragment = dom.parse_fragment("a &amp; b <b>", context=context)

    assert child_types(fragment) == ["Text"]
    assert fragment.child_nodes[0].data == "a & b <b>"


@pytest.mark.parametrize(
    ("context", "end_tag"),
    [
        pytest.param("script", "</script>", id="script"),
        pytest.param("style", "</style>", id="style"),
        pytest.param("title", "</title>", id="title"),
        pytest.param("textarea", "</textarea>", id="textarea"),
    ],
)
def test_end_tag_matching_the_context_stays_text(context, end_tag):
    # "Parsing HTML fragments" does not set the tokenizer's last start tag, so
    # no end tag is "appropriate" and the matching end tag stays text.
    fragment = dom.parse_fragment(f"a{end_tag}b", context=context)

    assert child_types(fragment) == ["Text"]
    assert fragment.child_nodes[0].data == f"a{end_tag}b"


def test_parse_fragment_accepts_an_element_as_the_context(document):
    ul = document.create_element("ul")

    fragment = dom.parse_fragment("<li>a<li>b", context=ul)

    assert [child.tag_name for child in fragment.children] == ["li", "li"]


def test_parse_fragment_uses_the_form_pointer_of_the_context_ancestors():
    document = dom.parse("<form><div id=x></div></form>")
    context = document.query_selector("#x")

    fragment = dom.parse_fragment("<form><input></form>", context=context)

    assert [child.tag_name for child in fragment.children] == ["input"]


def test_parse_fragment_with_a_form_as_the_context_ignores_a_form_start_tag():
    document = dom.parse("<form id=f></form>")
    context = document.query_selector("form")

    fragment = dom.parse_fragment("<form><input>", context=context)

    assert [child.tag_name for child in fragment.children] == ["input"]


def test_parse_fragment_takes_the_document_mode_from_the_context_element():
    document = dom.parse('<!DOCTYPE HTML PUBLIC "html"><div id=t></div>')
    context = document.query_selector("#t")

    fragment = dom.parse_fragment("<p><table>", context=context)

    assert document.mode == "quirks"
    assert fragment.query_selector("p > table") is not None


def test_parse_fragment_rejects_a_non_string_context():
    with pytest.raises(TypeError, match="context"):
        dom.parse_fragment("x", context=1)


def test_inner_html_setter_replaces_children_and_detaches_the_old_ones(document):
    main = document.query_selector("#main")
    old_children = list(main.child_nodes)

    main.inner_html = "<p>new</p><em>text</em>"

    assert all(child.parent is None for child in old_children)
    assert [child.tag_name for child in main.children] == ["p", "em"]
    assert main.query_selector("p").text_content == "new"
    assert main.query_selector("em").text_content == "text"


def test_inner_html_setter_uses_the_element_as_the_parsing_context(document):
    ul = document.create_element("ul")

    ul.inner_html = "<li>a<li>b"

    assert [child.tag_name for child in ul.children] == ["li", "li"]
    assert [child.text_content for child in ul.children] == ["a", "b"]


def test_setting_inner_html_to_its_own_value_keeps_the_serialization(document):
    main = document.query_selector("#main")
    before = main.inner_html

    main.inner_html = main.inner_html

    assert main.inner_html == before


def test_setting_inner_html_to_an_empty_string_removes_the_children(document):
    main = document.query_selector("#main")

    main.inner_html = ""

    assert main.child_nodes == []


def test_setting_inner_html_on_a_void_element_does_not_crash(document):
    image = document.create_element("img")

    image.inner_html = "<b>x</b>"

    assert image.inner_html == ""
    assert image.outer_html == "<img>"
