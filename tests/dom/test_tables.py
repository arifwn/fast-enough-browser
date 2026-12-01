"""Tests for the table insertion modes and foster parenting (roadmap step 6c)."""

import pytest

from fastenough import dom


def body_html(html):
    return dom.parse(html).body.inner_html


def test_a_row_inserts_an_implicit_tbody():
    assert (
        body_html("<table><tr><td>x")
        == "<table><tbody><tr><td>x</td></tr></tbody></table>"
    )


def test_a_cell_inserts_an_implicit_tbody_and_row():
    assert (
        body_html("<table><td>x") == "<table><tbody><tr><td>x</td></tr></tbody></table>"
    )


def test_a_col_inserts_an_implicit_colgroup():
    assert body_html("<table><col>") == "<table><colgroup><col></colgroup></table>"


def test_a_stray_table_end_tag_is_ignored():
    document = dom.parse("</table>x")

    assert document.query_selector("table") is None
    assert document.body.text_content == "x"


def test_a_new_cell_closes_the_open_cell():
    assert (
        body_html("<table><tr><td>a<td>b")
        == "<table><tbody><tr><td>a</td><td>b</td></tr></tbody></table>"
    )


def test_a_table_can_nest_inside_a_cell():
    assert (
        body_html("<table><tr><td><table><tr><td>x") == "<table><tbody><tr><td>"
        "<table><tbody><tr><td>x</td></tr></tbody></table>"
        "</td></tr></tbody></table>"
    )


def test_a_nested_table_closes_the_outer_table():
    assert (
        body_html("<table><tr><td><table></table>x")
        == "<table><tbody><tr><td><table></table>x</td></tr></tbody></table>"
    )


def test_text_in_a_table_is_foster_parented_before_it():
    document = dom.parse("<table>x</table>")

    assert document.body.inner_html == "x<table></table>"
    assert [type(child).__name__ for child in document.body.child_nodes] == [
        "Text",
        "Element",
    ]


def test_foster_parented_text_merges_into_the_previous_text_node():
    assert body_html("<div>x<table>y") == "<div>xy<table></table></div>"


def test_foster_parented_children_keep_their_order_before_the_table():
    document = dom.parse("<table>x<b>y</b>z</table>")

    # Text, element, text: three siblings before the table, not one merged text
    # node, because each was inserted at a different time.
    assert [type(child).__name__ for child in document.body.child_nodes] == [
        "Text",
        "Element",
        "Text",
        "Element",
    ]
    assert document.body.child_nodes[0].data == "x"
    assert document.body.child_nodes[1].tag_name == "b"
    assert document.body.child_nodes[2].data == "z"
    assert document.body.inner_html == "x<b>y</b>z<table></table>"


def test_text_inside_a_cell_is_not_foster_parented():
    document = dom.parse("<table><tr><td>x")

    assert document.body.inner_html == (
        "<table><tbody><tr><td>x</td></tr></tbody></table>"
    )


def test_a_formatting_element_in_a_table_is_fostered_and_reconstructed():
    assert body_html("<table><b>x</table>y") == "<b>x</b><table></table><b>y</b>"


def test_a_hidden_input_stays_in_the_table():
    assert (
        body_html("<table><input type=hidden>")
        == '<table><input type="hidden"></table>'
    )


def test_a_visible_input_is_foster_parented():
    assert body_html("<table><input>") == "<input><table></table>"


def test_a_form_in_a_table_is_inserted_and_popped():
    assert body_html("<table><form>") == "<table><form></form></table>"


def test_a_form_in_a_table_is_ignored_when_one_is_already_open():
    assert body_html("<form><table><form>") == "<form><table></table></form>"


def test_a_caption_is_closed_by_a_table_row():
    assert (
        body_html("<table><caption>a<tr><td>b") == "<table><caption>a</caption>"
        "<tbody><tr><td>b</td></tr></tbody></table>"
    )


def test_a_caption_stops_formatting_element_reconstruction():
    assert (
        body_html("<table><caption><b>a</caption>b")
        == "b<table><caption><b>a</b></caption></table>"
    )


def test_an_end_tag_in_a_cell_can_close_the_table():
    assert (
        body_html("<table><tr><td>x</table>y")
        == "<table><tbody><tr><td>x</td></tr></tbody></table>y"
    )


@pytest.mark.parametrize(
    ("html", "context", "expected"),
    [
        pytest.param("<tr><td>x", "tr", "<td>x</td>", id="tr-opens-a-cell"),
        pytest.param("</tr><td>", "tr", "<td></td>", id="tr-ignores-stray-end-tag"),
        pytest.param(
            "<table><td><td>",
            "td",
            "<table><tbody><tr><td></td><td></td></tr></tbody></table>",
            id="td-allows-a-nested-table",
        ),
        pytest.param(
            "<caption>x", "table", "<caption>x</caption>", id="table-starts-a-caption"
        ),
    ],
)
def test_fragment_parsing_in_table_contexts(html, context, expected):
    assert dom.parse_fragment(html, context=context).inner_html == expected
