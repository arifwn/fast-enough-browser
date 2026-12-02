import time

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
        pytest.param(
            "<head></div> <meta>",
            "html(head(' ' meta) body)",
            id="in-head-ignores-other-end-tags",
        ),
        pytest.param(
            "<div><desc></div>after",
            "html(head body(div(desc) 'after'))",
            id="html-desc-is-not-a-scope-boundary",
        ),
        pytest.param(
            "<p><mi></p>",
            "html(head body(p(mi)))",
            id="html-mi-is-not-a-scope-boundary",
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
            "html(head body(table(tbody(tr(td('a') td('b')) tr(td('c'))))))",
            id="table-cells",
        ),
        pytest.param(
            "<select><option>a<option>b</select>",
            "html(head body(select(option('a') option('b'))))",
            id="option-closes-option",
        ),
        pytest.param(
            "<select><optgroup><option>a<option>b</select>",
            "html(head body(select(optgroup(option('a') option('b')))))",
            id="option-inside-optgroup",
        ),
        pytest.param(
            "<select><select>x",
            "html(head body(select 'x'))",
            id="nested-select-is-ignored",
        ),
        pytest.param(
            "<select><input>x",
            "html(head body(select input 'x'))",
            id="input-closes-select",
        ),
        pytest.param(
            "<select><hr>",
            "html(head body(select(hr)))",
            id="hr-stays-in-select",
        ),
        pytest.param(
            "<select><b><option>x",
            "html(head body(select(b(option('x')))))",
            id="formatting-element-in-select",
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
            "html(head body(b div(b('a') 'c')))",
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


@pytest.mark.parametrize(
    ("html", "mode"),
    [
        pytest.param("<!doctype html>", "no-quirks", id="html5"),
        pytest.param(
            "<!doctype html SYSTEM 'about:legacy-compat'>",
            "no-quirks",
            id="legacy-compat",
        ),
        pytest.param("", "quirks", id="missing-doctype"),
        pytest.param("<!DOCTYPE>", "quirks", id="missing-name"),
        pytest.param("<!DOCTYPE foo>", "quirks", id="not-html"),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//W3O//DTD W3 HTML Strict 3.0//EN//">',
            "quirks",
            id="quirks-public-id",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-/W3C/DTD HTML 4.0 Transitional/EN">',
            "quirks",
            id="quirks-public-id-transitional",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "HTML">',
            "quirks",
            id="quirks-public-id-html",
        ),
        pytest.param(
            '<!DOCTYPE html SYSTEM "http://www.ibm.com/data/dtd/v11/'
            'ibmxhtml1-transitional.dtd">',
            "quirks",
            id="quirks-system-id",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//IETF//DTD HTML 2.0//">',
            "quirks",
            id="quirks-public-prefix",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN">',
            "quirks",
            id="quirks-html401-transitional-without-system-id",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" '
            '"http://www.w3.org/TR/html4/loose.dtd">',
            "limited-quirks",
            id="limited-quirks-html401-transitional-with-system-id",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01 Frameset//EN">',
            "quirks",
            id="quirks-html401-frameset-without-system-id",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01 Frameset//EN" '
            '"http://www.w3.org/TR/html4/frameset.dtd">',
            "limited-quirks",
            id="limited-quirks-html401-frameset-with-system-id",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN">',
            "limited-quirks",
            id="limited-quirks-xhtml10-transitional",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Frameset//EN">',
            "limited-quirks",
            id="limited-quirks-xhtml10-frameset",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "-//w3c//dtd html 3.2//en">',
            "quirks",
            id="case-insensitive",
        ),
    ],
)
def test_document_mode_comes_from_the_doctype(html, mode):
    assert dom.parse(html + "<p>x").mode == mode


def test_table_closes_p_only_outside_quirks_mode():
    standards = dom.parse("<!doctype html><p><table>")
    quirks = dom.parse('<!DOCTYPE HTML PUBLIC "html"><p><table>')

    assert standards.mode == "no-quirks"
    assert standards.query_selector("p > table") is None
    assert standards.body.children[-1].tag_name == "table"
    assert quirks.mode == "quirks"
    assert quirks.query_selector("p > table") is not None


def test_end_tag_p_without_an_open_p_inserts_an_empty_p():
    document = dom.parse("<div></p></div>")

    assert document.body.inner_html == "<div><p></p></div>"


def test_frameset_start_tag_is_ignored_after_body_content():
    document = dom.parse("<!doctype html><body>x<frameset><frame>")

    assert document.query_selector("frameset") is None
    assert document.body.text_content == "x"


def test_frameset_replaces_an_empty_body():
    document = dom.parse("<!doctype html><frameset><frame></frameset>")

    assert document.body is None
    assert [child.tag_name for child in document.document_element.children] == [
        "head",
        "frameset",
    ]


def test_text_after_the_html_end_tag_is_appended_to_the_body():
    document = dom.parse("<!doctype html><html><body>a</body></html>b")

    assert document.body.text_content == "ab"
    assert [child.tag_name for child in document.document_element.children] == [
        "head",
        "body",
    ]


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        pytest.param(
            "<!doctype html><body><p><b>x</p></body>\n",
            "<p><b>x</b></p><b>\n</b>",
            id="after-body",
        ),
        pytest.param(
            "<!doctype html><body><b>x</html>\n",
            "<b>x\n</b>",
            id="after-after-body",
        ),
    ],
)
def test_whitespace_after_the_body_reconstructs_formatting_elements(html, expected):
    # "After body" and "after after body" process whitespace with the "in body"
    # rules, which reconstruct the active formatting elements first.
    assert dom.parse(html).body.inner_html == expected


def test_noscript_in_head_is_parsed_as_markup():
    document = dom.parse(
        "<!doctype html><head><noscript><link href=x></noscript></head><p>y"
    )

    noscript = document.head.query_selector("noscript")
    assert noscript.query_selector("link").get_attribute("href") == "x"
    assert document.body.query_selector("p").text_content == "y"


def _text_split_by_stray_end_tags(size):
    return "<p>" + "a</x>" * size


def _text_split_by_comments(size):
    return "<p>" + "a<!--x-->" * size


def _deeply_nested_elements(size):
    return "<div>" * size


def _unclosed_formatting_elements(size):
    return "<b>" * size


def _repeated_misnesting(size):
    return "<b><p>x</b>y</p>" * size


def _furthest_block_with_many_children(size):
    return "<b><div>" + "<i>x</i>" * size + "</b>"


def _repeated_a_elements(size):
    return "<a>x" * size


def _text_after_formatting_elements_closed_by_a_block(size):
    return "<p><b>x</p>" + "y" * size


def _text_split_inside_reconstructed_formatting(size):
    return "<b><p>" + "a</x>" * size


def _text_merged_into_one_node(size):
    # Each meta flushes text into the same Text node while it stays the last
    # child of <html>, so merging must not copy the growing string every time.
    return "<head></head>" + "\n<meta>" * size


def _table_rows_and_cells(size):
    return "<table>" + "<tr><td>x</td></tr>" * size


def _table_rows_and_cells_with_implied_end_tags(size):
    return "<table>" + "<tr><td>x" * size


def _fostered_text_and_elements(size):
    return "<table>" + "x<b>y</b>" * size


def _fostered_paragraphs(size):
    return "<div><table>" + "<p>z" * size


def _table_whitespace_text(size):
    return "<table>" + " <tr> " * size


def _many_tables(size):
    return "<table><td>x</table>" * size


def _deeply_nested_a_and_div(size):
    return "<a><div>" * size


def _many_distinct_formatting_elements(size):
    return "".join(f"<b id={index}>" for index in range(size)) + "<p>x" + "</b>" * size


def _many_sibling_templates(size):
    return "<div>" + "<template><p>x</p></template>" * size


def _deeply_nested_templates(size):
    return "<template>" * size + "x" + "</template>" * size


def _text_split_by_tags_inside_a_template(size):
    return "<template><p>" + "a</x>" * size


def _many_sibling_svgs(size):
    return "<svg><path></path></svg>" * size


def _deeply_nested_svg_elements(size):
    return "<svg>" + "<g>" * size


def _long_text_inside_svg(size):
    return "<svg><text>" + "x" * size


def _many_foreign_breakouts(size):
    return "<svg><p>" * size


def _best_parse_time(html, runs=3):
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        dom.parse(html)
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


@pytest.mark.slow
@pytest.mark.parametrize(
    ("build", "size"),
    [
        pytest.param(_text_split_by_stray_end_tags, 50_000, id="stray-end-tags"),
        pytest.param(_text_split_by_comments, 20_000, id="comments"),
        pytest.param(_deeply_nested_elements, 5_000, id="deep-nesting"),
        pytest.param(_unclosed_formatting_elements, 2_000, id="unclosed-formatting"),
        pytest.param(_repeated_misnesting, 2_000, id="repeated-misnesting"),
        pytest.param(
            _furthest_block_with_many_children, 2_000, id="furthest-block-children"
        ),
        pytest.param(_repeated_a_elements, 2_000, id="repeated-a"),
        pytest.param(
            _text_after_formatting_elements_closed_by_a_block,
            20_000,
            id="text-after-formatting",
        ),
        pytest.param(
            _text_split_inside_reconstructed_formatting,
            20_000,
            id="text-in-reconstructed-formatting",
        ),
        pytest.param(_text_merged_into_one_node, 20_000, id="text-merge"),
        pytest.param(_table_rows_and_cells, 2_000, id="table-rows-and-cells"),
        pytest.param(
            _table_rows_and_cells_with_implied_end_tags,
            2_000,
            id="table-implied-end-tags",
        ),
        pytest.param(
            _fostered_text_and_elements, 2_000, id="fostered-text-and-elements"
        ),
        pytest.param(_fostered_paragraphs, 2_000, id="fostered-paragraphs"),
        pytest.param(_table_whitespace_text, 2_000, id="table-whitespace-text"),
        pytest.param(_many_tables, 2_000, id="many-tables"),
        pytest.param(_deeply_nested_a_and_div, 2_000, id="nested-a-and-div"),
        pytest.param(
            _many_distinct_formatting_elements, 2_000, id="distinct-formatting"
        ),
        pytest.param(_many_sibling_templates, 2_000, id="sibling-templates"),
        pytest.param(_deeply_nested_templates, 2_000, id="nested-templates"),
        pytest.param(
            _text_split_by_tags_inside_a_template, 20_000, id="text-in-template"
        ),
        pytest.param(_many_sibling_svgs, 2_000, id="sibling-svgs"),
        pytest.param(_deeply_nested_svg_elements, 2_000, id="nested-svg"),
        pytest.param(_long_text_inside_svg, 50_000, id="text-in-svg"),
        pytest.param(_many_foreign_breakouts, 2_000, id="foreign-breakouts"),
    ],
)
def test_parsing_time_grows_linearly(build, size):
    small = build(size)
    large = build(size * 4)

    small_time = _best_parse_time(small)
    large_time = _best_parse_time(large)

    assert large_time < small_time * 6, (
        f"parsing 4x the input took {large_time / small_time:.1f}x as long"
    )
