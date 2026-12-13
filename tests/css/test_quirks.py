"""Quirks mode in the cascade (HTML section 15)."""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.css import serialize, supports


def _style(html: str, selector: str = "#t", mode: str | None = None):
    document = dom.parse(html)
    resolver = css.StyleResolver(
        author=css.document_stylesheets(document),
        document_mode=document.mode if mode is None else mode,
    )
    return resolver.computed_style(document.query_selector(selector))


@pytest.mark.parametrize(
    ("body", "name", "quirks", "standard"),
    [
        ("<form id=t></form>", "margin-bottom", 16.0, 0.0),
        ("<ul><li id=t>x</ul>", "list-style-position", "outside", "outside"),
        ("<li id=t>x</li>", "list-style-position", "inside", "outside"),
        ("<input id=t>", "box-sizing", "border-box", "content-box"),
        ("<textarea id=t></textarea>", "box-sizing", "border-box", "content-box"),
        ("<img id=t align=left>", "margin-right", 3.0, 0.0),
        ("<img id=t align=right>", "margin-left", 3.0, 0.0),
    ],
)
def test_user_agent_rules(body, name, quirks, standard):
    assert _style(body)[name] == quirks
    assert _style("<!DOCTYPE html>" + body)[name] == standard


@pytest.mark.parametrize(
    ("name", "quirks", "standard"),
    [
        ("font-size", 16.0, 20.0),
        ("font-weight", 400, 700),
        ("font-style", "normal", "italic"),
        ("white-space", "normal", "nowrap"),
        ("line-height", "normal", 40.0),
        ("text-align", "start", "center"),
    ],
)
def test_table_resets_inherited_text_properties(name, quirks, standard):
    page = (
        "<style>body { font: italic bold 20px/40px serif; white-space: nowrap;"
        " text-align: center }</style><table id=t><tr><td>x</table>"
    )
    assert _style(page)[name] == quirks
    assert _style("<!DOCTYPE html>" + page)[name] == standard


def test_table_inherits_color_as_in_chrome():
    quirks = _style("<body style=color:red><table id=t></table>")
    assert quirks["color"] == _style("<p id=t style=color:red>")["color"]


@pytest.mark.parametrize("mode", ["no-quirks", "limited-quirks"])
def test_only_quirks_mode_has_the_rules(mode):
    assert _style("<form id=t></form>", mode=mode)["margin-bottom"] == 0.0


def test_no_quirks_rules_without_the_default_user_agent_sheet():
    document = dom.parse("<form id=t></form>")
    resolver = css.StyleResolver(user_agent=(), document_mode="quirks")
    form = document.query_selector("form")
    assert resolver.computed_style(form)["margin-bottom"] == 0.0


@pytest.mark.parametrize(
    ("body", "top", "bottom"),
    [
        # The first thing in the body has no start margin.
        ("<p id=t>x</p><p>y</p>", 0.0, 16.0),
        ("  <!-- c -->\n<p id=t>x</p>", 0.0, 16.0),
        # Text or an element before it keeps the margin.
        ("a<p id=t>x</p>", 16.0, 16.0),
        ("<div></div><p id=t>x</p>", 16.0, 16.0),
        # A blank first child has neither.
        ("<p id=t> </p>", 0.0, 0.0),
        # In a cell, a last p has no end margin, and a last blank one none.
        ("<table><tr><td>a<p id=t>x</p></table>", 16.0, 0.0),
        ("<table><tr><td>a<p id=t></p></table>", 0.0, 0.0),
        ("<table><tr><td>a<p id=t>x</p>b</table>", 16.0, 16.0),
        # Not a child of body or a cell.
        ("<div><p id=t>x</p></div>", 16.0, 16.0),
    ],
)
def test_margin_collapsing_quirks(body, top, bottom):
    style = _style(body)
    assert (style["margin-top"], style["margin-bottom"]) == (top, bottom)


def test_author_margins_beat_the_margin_quirk():
    style = _style("<style>p { margin: 5px }</style><body><p id=t>x</p>")
    assert style["margin-top"] == 5.0


def test_margin_quirk_does_not_leak_through_shared_styles():
    document = dom.parse("<body><p id=a>x</p><p id=b>x</p><p id=c>x</p>")
    resolver = css.StyleResolver(document_mode=document.mode)
    tops = [
        resolver.computed_style(document.query_selector("#" + i))["margin-top"]
        for i in "abc"
    ]
    assert tops == [0.0, 16.0, 16.0]


def test_matched_margin_quirk_serializes():
    document = dom.parse("<body><p>x</p>")
    resolver = css.StyleResolver(document_mode="quirks")
    matched = resolver.matched_rules(document.query_selector("p"))
    texts = [serialize.serialize_rule(m.rule) for m in matched if m.rule]
    assert any("margin-block-start: 0" in text for text in texts)


@pytest.mark.parametrize("keyword", ["-webkit-left", "-webkit-right", "-webkit-center"])
def test_descendant_alignment_keywords_parse_and_serialize(keyword):
    assert supports.supports("text-align", keyword)
    style = _style(f"<div style='text-align:{keyword}'><p id=t>x</p></div>")
    assert serialize.serialize_computed("text-align", style["text-align"]) == keyword


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("<center><table id=t></table></center>", "start"),
        ("<div align=right><table><tr><td id=t>x</table></div>", "start"),
        ("<center><table><tr align=right><td id=t>x</table></center>", "-webkit-right"),
        # A plain alignment from a sheet is inherited into the table.
        ("<div style=text-align:center><table id=t></table></div>", "center"),
        # Only the element, not the display type, ends it.
        ("<center><div id=t style=display:table>x</div></center>", "-webkit-center"),
    ],
)
def test_descendant_alignment_ends_at_a_table(page, expected):
    assert _style("<!DOCTYPE html>" + page)["text-align"] == expected
