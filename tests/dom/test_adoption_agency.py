"""Tests for the list of active formatting elements and the adoption agency."""

from fastenough import dom


def body_html(html):
    return dom.parse(html).body.inner_html


def test_repeated_a_closes_the_previous_a():
    assert body_html("<a><a>x") == "<a></a><a>x</a>"


def test_repeated_nobr_closes_the_previous_nobr():
    assert body_html("<nobr><nobr>x") == "<nobr></nobr><nobr>x</nobr>"


def test_adoption_agency_moves_the_furthest_block():
    assert body_html("<b><p>x</b>y") == "<b></b><p><b>x</b>y</p>"


def test_text_after_a_closed_p_reconstructs_the_formatting_elements():
    assert body_html("<p><b>x</p>y") == "<p><b>x</b></p><b>y</b>"


def test_object_marker_stops_reconstruction():
    assert body_html("<object><b>x</object>y") == "<object><b>x</b></object>y"


def test_noahs_ark_drops_the_earliest_of_four_identical_elements():
    # The first paragraph leaves three <b> entries on the list. The fourth <b>
    # drops the earliest one, so the second paragraph reconstructs three
    # elements, not four.
    document = dom.parse("<p><b><b><b><b><p>x")
    second_paragraph = document.body.children[-1]

    assert len(second_paragraph.query_selector_all("b")) == 3


def test_noahs_ark_compares_attributes_without_order():
    html = "<p><b class=x a=1><b a=1 class=x><b a=1 class=x><b class=x a=1><p>x"
    document = dom.parse(html)
    second_paragraph = document.body.children[-1]

    assert len(second_paragraph.query_selector_all("b")) == 3


def test_adoption_agency_stops_after_eight_outer_loops():
    document = dom.parse("<div><a><b>" + "<div>" * 10 + "</a>")

    # The original <a> plus one clone per outer loop pass, up to eight.
    assert len(document.query_selector_all("a")) == 9
